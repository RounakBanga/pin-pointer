"""
Hide-event builder and graph attachment extractor.

Given a ParsedDesign, extracts all (chip_key, pin_key) -> AttachmentSignature
events and constructs hide-and-predict training/evaluation examples with
leakage guards.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from ..features.roles import AttachmentSignature, infer_role
from ..normalize.anchors import AnchorRegistry
from ..normalize.values import detect_family, get_value_bucket, is_stoplist, normalize_part_key
from ..parse.kicad_parser import ParsedDesign, Pin, PlacedPart


def extract_design_attachments(
    design: ParsedDesign,
    anchors: AnchorRegistry,
) -> list[dict[str, Any]]:
    """
    Extract all anchor-chip pin attachments from a ParsedDesign.

    Returns list of dicts, one per (anchor_part, pin, attached_component):
      design_uid, chip_ref, chip_key, chip_family, pin_key, pin_functions,
      pin_etype, label, family, role, value_bucket, part_key, attached_ref,
      net_id, net_name, net_attachments, board_parts, hints
    """
    part_by_id: dict[str, PlacedPart] = {p.part_id: p for p in design.parts}
    pins_by_part: dict[str, list[Pin]] = defaultdict(list)
    for pin in design.pins:
        pins_by_part[pin.part_id].append(pin)

    net_by_id = {n.net_id: n for n in design.nets}
    pins_by_net: dict[str, list[Pin]] = defaultdict(list)
    for pin in design.pins:
        nid = design.pin_net.get(pin.pin_id)
        if nid:
            pins_by_net[nid].append(pin)

    # Precompute board-level part summaries (excluding stoplist/power)
    board_parts: list[dict[str, Any]] = []
    for p in design.parts:
        if p.is_power:
            continue
        fam = detect_family(p.ref, p.lib_id, p.value, p.keywords)
        if is_stoplist(p.ref, fam, p.value, p.keywords):
            continue
        board_parts.append({
            "part_id": p.part_id,
            "ref": p.ref,
            "lib_id": p.lib_id,
            "value": p.value,
            "family": fam,
            "part_key": normalize_part_key(p.lib_id, p.value),
        })

    events: list[dict[str, Any]] = []

    for part in design.parts:
        if part.is_power:
            continue
        chip_key = anchors.resolve_chip(part.lib_id, part.value)
        if not chip_key:
            continue
        chip_family = anchors.get_family(chip_key)

        for pin in pins_by_part.get(part.part_id, []):
            nid = design.pin_net.get(pin.pin_id)
            if not nid:
                continue
            net = net_by_id.get(nid)
            if not net:
                continue

            pin_key = anchors.canonicalize_pin(chip_key, pin.name, pin.number)
            pin_funcs = anchors.get_pin_functions(chip_key, pin_key)
            net_pins = pins_by_net.get(nid, [])

            # Find all other components connected to this net
            other_part_pins: dict[str, list[Pin]] = defaultdict(list)
            for npin in net_pins:
                if npin.part_id == part.part_id:
                    continue
                opart = part_by_id.get(npin.part_id)
                if not opart or opart.is_power:
                    continue
                other_part_pins[npin.part_id].append(npin)

            # Build attachment signature for each other component
            attachments_on_net: list[dict[str, Any]] = []
            for opart_id, opins in other_part_pins.items():
                opart = part_by_id[opart_id]
                ofam = detect_family(opart.ref, opart.lib_id, opart.value, opart.keywords)
                if is_stoplist(opart.ref, ofam, opart.value, opart.keywords):
                    continue

                # Other nets touched by opart's OTHER pins
                other_nets = []
                for op_pin in pins_by_part.get(opart_id, []):
                    if op_pin.pin_id == opins[0].pin_id:
                        continue
                    onid = design.pin_net.get(op_pin.pin_id)
                    if onid and onid in net_by_id:
                        onet = net_by_id[onid]
                        other_nets.append({
                            "name": onet.name,
                            "is_power_rail": onet.is_power_rail,
                            "rail_kind": onet.rail_kind,
                            "name_is_auto": onet.name_is_auto,
                        })

                role = infer_role(
                    component_family=ofam,
                    component_ref=opart.ref,
                    component_value=opart.value,
                    target_net_name=net.name,
                    other_nets=other_nets,
                    target_net_members=len(net_pins),
                )
                vbucket = get_value_bucket(opart.value, ofam)
                pkey = normalize_part_key(opart.lib_id, opart.value)
                sig = AttachmentSignature(
                    part_key=pkey,
                    family=ofam,
                    value=opart.value,
                    value_bucket=vbucket,
                    role=role,
                    c_pin_name=opins[0].name,
                    c_pin_function=opins[0].etype,
                    connection_note=f"{opins[0].name or opart.ref} -> {pin_key}",
                )
                attachments_on_net.append({
                    "part_id": opart_id,
                    "ref": opart.ref,
                    "lib_id": opart.lib_id,
                    "value": opart.value,
                    "family": ofam,
                    "role": role,
                    "part_key": pkey,
                    "label": sig.label_full,
                    "label_l1": sig.label_l1,
                    "label_l2": sig.label_l2,
                    "c_pin_name": opins[0].name,
                    "description": opart.description,
                    "keywords": opart.keywords,
                })

            for idx, att in enumerate(attachments_on_net):
                # Hide-event: remove att from net_attachments and board_parts
                remaining_net = [a for j, a in enumerate(attachments_on_net) if j != idx]
                remaining_board = [b for b in board_parts if b["part_id"] != att["part_id"]]

                # Leakage guard: mask hidden part's strings from hints
                masked_hints = mask_hints_for_part(
                    design.hints,
                    hidden_ref=att["ref"],
                    hidden_value=att["value"],
                    hidden_lib_id=att["lib_id"],
                )

                events.append({
                    "design_uid": design.design_uid,
                    "chip_ref": part.ref,
                    "chip_key": chip_key,
                    "chip_family": chip_family,
                    "pin_key": pin_key,
                    "pin_functions": pin_funcs,
                    "pin_etype": pin.etype,
                    "label": att["label"],
                    "label_l1": att["label_l1"],
                    "family": att["family"],
                    "role": att["role"],
                    "part_key": att["part_key"],
                    "attached_ref": att["ref"],
                    "net_name": "" if net.name_is_auto else net.name,
                    "net_attachments": remaining_net,
                    "board_parts": remaining_board,
                    "hints": masked_hints,
                })

    return events


def mask_hints_for_part(
    hints: list[dict[str, str]],
    hidden_ref: str,
    hidden_value: str,
    hidden_lib_id: str,
) -> list[dict[str, str]]:
    """
    Leakage guard: mask auto-generated net names and any occurrence of the
    hidden component's ref, value, or lib_id in hint strings.
    """
    tokens_to_mask = [t for t in [hidden_value, hidden_lib_id, hidden_ref] if t and len(t) >= 2]
    masked: list[dict[str, str]] = []
    for h in hints:
        text = str(h.get("text", ""))
        kind = h.get("kind", "")
        if text.startswith("Net-(") or text.startswith("unconnected-("):
            continue
        for tok in tokens_to_mask:
            if tok.lower() in text.lower():
                text = text.replace(tok, "<MASKED>")
                text = text.replace(tok.lower(), "<MASKED>").replace(tok.upper(), "<MASKED>")
        masked.append({"kind": kind, "text": text})
    return masked

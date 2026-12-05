#!/usr/bin/env python3
"""
Hide-and-predict events whose NETS COME FROM KICAD, not from this project's parser.

Why: the shipped models were trained on nets found by `pinpointer.parse` (91 % of KiCad's nets are reproduced exactly,
see docs/RESULTS.md "Parser versus KiCad"), but the Eeschema integration serves facts from KiCad's own connectivity.
This script rebuilds the events for the TRAIN and VALIDATION designs (the frozen test split is never read) using
`kicad-cli sch export netlist` as the net source.  Parts, pins, hints, board summary and the event logic are the same
code as before; only `design.nets` / `design.pin_net` are replaced.

A design falls back to the parser's own nets (and is counted) when the netlist cannot be produced, or when the two
disagree on which parts exist (duplicate or missing references).

  build_dataset_kicad.py [--workers 5] [--limit N]    ->  data/processed/events_kicad_{train,val}.pkl
"""
from __future__ import annotations

import argparse
import json
import pickle
import re
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pinpointer.examples.hide_events import extract_design_attachments  # noqa: E402
from pinpointer.normalize.anchors import AnchorRegistry  # noqa: E402
from pinpointer.parse import parse_schematic  # noqa: E402
from pinpointer.parse.kicad_parser import Net  # noqa: E402
from pinpointer.parse.sexpr import find_all, parse_sexpr  # noqa: E402

POWER_PATTERNS = [
    (r'^\+?3\.?3V?$|^3V3$|^\+3V3$', '+3V3'), (r'^\+?5V?$|^5V$|^\+5V$', '+5V'), (r'^GND$|^DGND$|^AGND$|^VSS$', 'GND'),
    (r'^\+?12V$', '+12V'), (r'^VBAT$|^V_BAT$', 'VBAT'), (r'^VCC$|^VDD$', 'VCC'), (r'^VBUS$', 'VBUS'),
]
_ANCHORS = None


def init(anchors_path):
    global _ANCHORS
    _ANCHORS = AnchorRegistry(Path(anchors_path))


def kicad_nets(sch_path: Path):
    """name -> set of (ref, pin) for every net of the netlist (single-pin nets included, power symbols excluded)."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "o.net"
        try:
            r = subprocess.run(["kicad-cli", "sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(out),
                                str(sch_path)], capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            return None
        if r.returncode != 0 or not out.exists():
            return None
        sexpr = parse_sexpr(out.read_text(errors="replace"))
    nets = {}
    for net_expr in find_all(sexpr, "net"):
        name, nodes = "", set()
        for item in net_expr:
            if isinstance(item, list) and len(item) >= 2:
                if item[0] == "name":
                    name = str(item[1])
                elif item[0] == "node":
                    ref = pin = ""
                    for sub in item:
                        if isinstance(sub, list) and len(sub) >= 2:
                            if sub[0] == "ref":
                                ref = str(sub[1])
                            elif sub[0] == "pin":
                                pin = str(sub[1])
                    if ref and pin and not ref.startswith("#"):
                        nodes.add((ref, pin))
        if name:
            nets.setdefault(name, set()).update(nodes)
    return nets


def tidy(name: str) -> str:
    """KiCad prefixes root-sheet net names with '/'; the parser does not."""
    return name[1:] if name.startswith("/") and name.count("/") == 1 else name


def override_nets(design, nets_k):
    """Replace design.nets / pin_net by KiCad's.  Returns (ok, unmapped_fraction)."""
    part_by_id = {p.part_id: p for p in design.parts}
    real = [p for p in design.parts if not p.is_power]
    refs = Counter(p.ref for p in real)
    if any(c > 1 for c in refs.values()):
        return False, 1.0                                    # ambiguous references: cannot map nodes to parts
    new_nets, node_net, by_name = [], {}, {}
    for i, (name, nodes) in enumerate(nets_k.items()):
        nm = tidy(name)
        is_auto = nm.startswith("Net-(") or nm.startswith("unconnected-(")
        kind = ""
        for pat, k in POWER_PATTERNS:
            if re.match(pat, nm, re.IGNORECASE):
                kind = k
                break
        net = Net(net_id=f"k{i}", name=nm, name_is_auto=is_auto, is_power_rail=bool(kind), rail_kind=kind)
        new_nets.append(net)
        by_name[nm] = net.net_id
        for node in nodes:
            node_net[node] = net.net_id
    pin_net, unmapped, total = {}, 0, 0
    for pin in design.pins:
        part = part_by_id[pin.part_id]
        if part.is_power:
            nid = by_name.get(part.value.strip())
        else:
            total += 1
            nid = node_net.get((part.ref, pin.number))
            if nid is None:
                unmapped += 1
        if nid is None:                                      # alone: its own net, like the parser's singletons
            nid = f"s_{pin.pin_id}"
            new_nets.append(Net(net_id=nid, name=f"Net-({pin.part_id}-{pin.number})", name_is_auto=True))
        pin_net[pin.pin_id] = nid
    design.nets, design.pin_net = new_nets, pin_net
    return True, unmapped / max(1, total)


def one(job):
    uid, split, gid = job
    raw = ROOT / "data" / "raw" / f"{uid}.kicad_sch"
    try:
        text = raw.read_text(encoding="utf-8", errors="replace")
        design = parse_schematic(text, design_uid=uid, file_name=f"{uid}.kicad_sch")
        source = "kicad"
        with tempfile.TemporaryDirectory() as tmp:
            sch = Path(tmp) / "s.kicad_sch"
            sch.write_text(text)
            nets_k = kicad_nets(sch)
        if nets_k is None:
            source = "fallback_no_netlist"
        else:
            ok, frac = override_nets(design, nets_k)
            if not ok:
                source = "fallback_duplicate_refs"
            elif frac > 0.02:
                source = "fallback_unmapped"
                design = parse_schematic(text, design_uid=uid, file_name=f"{uid}.kicad_sch")
        events = extract_design_attachments(design, _ANCHORS)
        for ev in events:
            ev["split"], ev["group_id"], ev["net_source"] = split, gid, source
        return uid, source, events
    except Exception as exc:
        return uid, f"error:{exc!r}"[:80], []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=5)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    jobs, seen = [], set()
    for split in ("train", "val"):                          # never "test"
        for ev in pickle.load(open(ROOT / "data" / "processed" / f"events_{split}.pkl", "rb")):
            if ev["design_uid"] not in seen:
                seen.add(ev["design_uid"])
                jobs.append((ev["design_uid"], split, ev["group_id"]))
    if a.limit:
        jobs = jobs[:a.limit]
    print(f"{len(jobs)} designs ({sum(1 for j in jobs if j[1] == 'train')} train, "
          f"{sum(1 for j in jobs if j[1] == 'val')} val)", flush=True)
    out = {"train": [], "val": []}
    status = Counter()
    with ProcessPoolExecutor(a.workers, initializer=init, initargs=(str(ROOT / "configs" / "anchors.yaml"),)) as pool:
        for i, (uid, src, events) in enumerate(pool.map(one, jobs, chunksize=4), 1):
            status[src] += 1
            if events:
                out[events[0]["split"]].extend(events)
            if i % 100 == 0:
                print(f"{i}/{len(jobs)} {dict(status)}", flush=True)
    for split, evs in out.items():
        with open(ROOT / "data" / "processed" / f"events_kicad_{split}.pkl", "wb") as f:
            pickle.dump(evs, f)
        print(f"{split}: {len(evs)} events")
    print(json.dumps(dict(status)))
    (ROOT / "data" / "processed" / "build_summary_kicad.json").write_text(
        json.dumps({"designs": len(jobs), "status": dict(status), "events": {k: len(v) for k, v in out.items()}}, indent=1))


if __name__ == "__main__":
    main()

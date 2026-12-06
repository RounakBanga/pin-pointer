#!/usr/bin/env python3
"""
The deployment condition: the editor feeds the model KiCad's connectivity, the models were trained on this project's parser.
For the validation split and the external set this builds, per design, BOTH what the model sees in the editor:

  * hide-events whose nets come from `kicad-cli` (as scripts/build_dataset_kicad.py does), and
  * for each hidden part, the context with that part physically removed (as scripts/build_loo.py does), again on KiCad's nets.

  build_kicad_world.py {val|external|train} [--workers 5]   ->  data/processed/kw_<split>.pkl  {"events", "loo", "status"}

Designs the netlist cannot be mapped for (duplicate references, failed export) keep the parser's nets and are counted.
"""
from __future__ import annotations

import argparse
import dataclasses
import pickle
import sys
import tempfile
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import build_dataset_kicad as bk  # noqa: E402

from pinpointer.examples.hide_events import extract_design_attachments  # noqa: E402
from pinpointer.normalize.anchors import AnchorRegistry  # noqa: E402
from pinpointer.parse import parse_schematic  # noqa: E402

ANCHORS = None


def init():
    global ANCHORS
    ANCHORS = AnchorRegistry(ROOT / "configs" / "anchors.yaml")


def raw_path(split: str, uid: str) -> Path:
    return (ROOT / "data" / "external" / "raw" / uid) if split == "external" else ROOT / "data" / "raw" / f"{uid}.kicad_sch"


def one(job):
    split, uid, group = job
    text = raw_path(split, uid).read_text(errors="replace")
    design = parse_schematic(text, design_uid=uid, file_name=uid)
    status = "kicad"
    with tempfile.TemporaryDirectory() as tmp:
        sch = Path(tmp) / "s.kicad_sch"
        sch.write_text(text)
        nets = bk.kicad_nets(sch)
    if nets is None:
        status = "fallback_no_netlist"
    else:
        ok, frac = bk.override_nets(design, nets)
        if not ok:
            status = "fallback_duplicate_refs"
        elif frac > 0.02:
            status = "fallback_unmapped"
    if status.startswith("fallback_") and status != "fallback_no_netlist":
        design = parse_schematic(text, design_uid=uid, file_name=uid)
    elif status == "fallback_no_netlist":
        design = parse_schematic(text, design_uid=uid, file_name=uid)
    events = extract_design_attachments(design, ANCHORS)
    for e in events:
        e["split"], e["group_id"] = split, group
    loo = {}
    for ref in sorted({e["attached_ref"] for e in events}):
        gone = {p.part_id for p in design.parts if p.ref == ref}
        reduced = dataclasses.replace(design, parts=[p for p in design.parts if p.part_id not in gone],
                                      pins=[p for p in design.pins if p.part_id not in gone])
        by_chip = defaultdict(lambda: {"net": defaultdict(dict), "parts": {}})
        for e in extract_design_attachments(reduced, ANCHORS):
            c = by_chip[e["chip_ref"]]
            c["net"][e["pin_key"]][e["attached_ref"]] = {"ref": e["attached_ref"], "label": e["label"], "role": e["role"],
                                                         "family": e["family"]}
            p = c["parts"].setdefault(e["attached_ref"], {"label": e["label"], "pins": set(), "funcs": set()})
            p["pins"].add(e["pin_key"])
            p["funcs"].update(e["pin_functions"][:1])
        for chip_ref, c in by_chip.items():
            loo[(uid, chip_ref, ref)] = {"net": {k: list(v.values()) for k, v in c["net"].items()}, "parts": c["parts"]}
    return uid, status, events, loo


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("split", choices=["val", "external", "train"])
    ap.add_argument("--workers", type=int, default=5)
    a = ap.parse_args()
    src = ROOT / "data" / ("external/events_external.pkl" if a.split == "external" else f"processed/events_{a.split}.pkl")
    group = {}
    for e in pickle.load(open(src, "rb")):
        group.setdefault(e["design_uid"], e["group_id"])
    jobs = [(a.split, uid, g) for uid, g in sorted(group.items())]
    path = ROOT / "data" / "processed" / f"kw_{a.split}.pkl"
    part = path.with_suffix(".part")
    state = pickle.load(open(part, "rb")) if part.exists() else {"events": [], "loo": {}, "status": {}}
    jobs = [j for j in jobs if j[1] not in state["status"]]
    print(f"{len(jobs)} designs to do", flush=True)
    with ProcessPoolExecutor(a.workers, initializer=init) as pool:
        for i, (uid, status, events, loo) in enumerate(pool.map(one, jobs, chunksize=1), 1):
            state["status"][uid] = status
            state["events"].extend(events)
            state["loo"].update(loo)
            if i % 50 == 0:
                pickle.dump(state, open(part, "wb"))
                print(f"{i}/{len(jobs)} {dict(Counter(state['status'].values()))}", flush=True)
    pickle.dump(state, open(path, "wb"))
    part.unlink(missing_ok=True)
    print(f"wrote {path}: {len(state['events'])} events, {dict(Counter(state['status'].values()))}")


if __name__ == "__main__":
    main()

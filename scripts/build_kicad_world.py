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
    shard_dir = path.with_suffix(".shards")            # batches of finished designs: the parent never holds the whole result
    shard_dir.mkdir(exist_ok=True)
    status: dict[str, str] = {}
    for shard in sorted(shard_dir.glob("shard_*.pkl")):
        with open(shard, "rb") as fh:
            status.update(pickle.load(fh)["status"])
    jobs = [j for j in jobs if j[1] not in status]
    print(f"{len(jobs)} designs to do ({len(status)} done in earlier runs)", flush=True)
    batch = {"events": [], "loo": {}, "status": {}}
    n_batch = len(list(shard_dir.glob("shard_*.pkl")))

    def flush():
        nonlocal batch, n_batch
        if not batch["status"]:
            return
        tmp = shard_dir / f"shard_{n_batch:05d}.tmp"
        with open(tmp, "wb") as fh:
            pickle.dump(batch, fh)
        tmp.replace(shard_dir / f"shard_{n_batch:05d}.pkl")      # atomic: a kill mid-write cannot corrupt a shard
        n_batch += 1
        batch = {"events": [], "loo": {}, "status": {}}

    with ProcessPoolExecutor(a.workers, initializer=init) as pool:
        for i, (uid, st, events, loo) in enumerate(pool.map(one, jobs, chunksize=1), 1):
            batch["status"][uid] = st
            batch["events"].extend(events)
            batch["loo"].update(loo)
            status[uid] = st
            if i % 25 == 0:
                flush()
                print(f"{i}/{len(jobs)} {dict(Counter(status.values()))}", flush=True)
    flush()
    del batch
    merged = {"events": [], "loo": {}, "status": {}}
    for shard in sorted(shard_dir.glob("shard_*.pkl")):
        with open(shard, "rb") as fh:
            part = pickle.load(fh)
        merged["events"].extend(part["events"])
        merged["loo"].update(part["loo"])
        merged["status"].update(part["status"])
    with open(path, "wb") as fh:
        pickle.dump(merged, fh)
    print(f"wrote {path}: {len(merged['events'])} events, {dict(Counter(merged['status'].values()))}")
    for shard in shard_dir.glob("shard_*"):
        shard.unlink()
    shard_dir.rmdir()


if __name__ == "__main__":
    main()

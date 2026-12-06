#!/usr/bin/env python3
"""
Hide-by-removal context for the context ranker (docs/EVAL_PROTOCOL.md, Amendment 2).

A hide-event normally keeps the hidden part in the net while the roles of the OTHER parts are inferred, and a role such as
"divider leg" depends on how many parts share the net.  The editor never has that: the part is simply not there yet.  Here
every distinct hidden part (design, chip, attached part) is physically removed from the parsed design, the attachment
extraction is run again, and what the ranker is allowed to see (the parts on the pin's net, the parts on the chip's other
pins, with roles inferred WITHOUT the hidden part) is stored.

  build_loo.py {train|val|external} [--workers 5]      ->  data/processed/loo_<split>.pkl
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import pickle
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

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
    split, uid, hidden = job
    design = parse_schematic(raw_path(split, uid).read_text(errors="replace"), design_uid=uid, file_name=uid)
    out = {}
    for ref in hidden:
        gone = {p.part_id for p in design.parts if p.ref == ref}
        reduced = dataclasses.replace(design, parts=[p for p in design.parts if p.part_id not in gone],
                                      pins=[p for p in design.pins if p.part_id not in gone])
        events = extract_design_attachments(reduced, ANCHORS)
        by_chip: dict[str, dict] = defaultdict(lambda: {"net": defaultdict(dict), "parts": {}})
        for e in events:
            c = by_chip[e["chip_ref"]]
            c["net"][e["pin_key"]][e["attached_ref"]] = {"ref": e["attached_ref"], "label": e["label"], "role": e["role"],
                                                         "family": e["family"]}
            p = c["parts"].setdefault(e["attached_ref"], {"label": e["label"], "pins": set(), "funcs": set()})
            p["pins"].add(e["pin_key"])
            p["funcs"].update(e["pin_functions"][:1])
        for chip_ref, c in by_chip.items():
            out[(uid, chip_ref, ref)] = {"net": {k: list(v.values()) for k, v in c["net"].items()}, "parts": c["parts"]}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("split", choices=["train", "val", "external"])
    ap.add_argument("--workers", type=int, default=5)
    a = ap.parse_args()
    if a.split == "external":
        events = pickle.load(open(ROOT / "data" / "external" / "events_external.pkl", "rb"))
        assert json.loads((ROOT / "data" / "external" / "MANIFEST.json").read_text())["events_sha256"], "external set not frozen"
    else:
        events = pickle.load(open(ROOT / "data" / "processed" / f"events_{a.split}.pkl", "rb"))
    hidden: dict[str, set[str]] = defaultdict(set)
    for e in events:
        hidden[e["design_uid"]].add(e["attached_ref"])
    jobs = [(a.split, uid, sorted(refs)) for uid, refs in sorted(hidden.items())]
    print(f"{len(jobs)} designs, {sum(len(j[2]) for j in jobs)} hidden parts", flush=True)
    path = ROOT / "data" / "processed" / f"loo_{a.split}.pkl"
    part = path.with_suffix(".part")
    result = pickle.load(open(part, "rb")) if part.exists() else {}     # resume after a crash (flaky RAM)
    done = {k[0] for k in result}
    jobs = [j for j in jobs if j[1] not in done]
    print(f"{len(jobs)} designs left", flush=True)
    with ProcessPoolExecutor(a.workers, initializer=init) as pool:
        for i, res in enumerate(pool.map(one, jobs, chunksize=1), 1):
            result.update(res)
            if i % 50 == 0:
                pickle.dump(result, open(part, "wb"))
                print(f"{i}/{len(jobs)}", flush=True)
    pickle.dump(result, open(path, "wb"))
    part.unlink(missing_ok=True)
    print(f"wrote {path} with {len(result)} entries")


if __name__ == "__main__":
    main()

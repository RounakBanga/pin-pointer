#!/usr/bin/env python3
"""
Whole-corpus parity fixtures for the native engine, CROSS-PIN CONTEXT model (models/v3/pinpointer-model-v3.json).

For every event of the TRAIN and VALIDATION splits (the frozen test split is never read here) the Python reference
engine produces its full suggestion payload.  The native `pp_corpus_sweep` binary replays the same queries and has to
reproduce them (labels, scores, evidence, reasons, flags) and must never emit NaN/inf or crash.

  make_corpus_sweep_v3.py OUT_DIR [--splits val,train] [--limit N] [--workers N]

Output: OUT_DIR/<split>-<k>.ndjson, one {"query":..., "expect":...} per line (same schema as the golden engine cases).
"""
from __future__ import annotations

import argparse
import multiprocessing as mp
import os
import pickle
import sys
import types
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "1")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import json  # noqa: E402

from pinpointer.service.engine import PinPointerEngine  # noqa: E402
from pinpointer.stage2.reranker import Stage2Reranker  # noqa: E402

EVENTS = None
ENG = None
LOO = None
CHUNK = 5000


def make_engine():
    import json

    import lightgbm as lgb
    eng = PinPointerEngine(ROOT)
    eng.stage1 = pickle.load(open(ROOT / "models" / "stage1.pkl", "rb"))
    s2 = Stage2Reranker()
    s2.model = lgb.Booster(model_file=str(ROOT / "models" / "v3-context-removal" / "ranker.txt"))
    eng.stage2 = s2
    eng.ctx_vocab = json.loads((ROOT / "models" / "v3-context-removal" / "vocab.json").read_text())
    eng.embedder = None
    eng.models_loaded = True
    return eng


def one(ev, uid):
    rec = LOO.get((ev["design_uid"], ev["chip_ref"], ev["attached_ref"]))
    if rec is None:
        return None
    # the editor's situation: the part is not there yet, every input is computed without it
    labels = [a["label"] for a in rec["net"].get(ev["pin_key"], [])]
    parts = {r: {"label": p["label"], "pins": sorted(p["pins"]), "funcs": sorted(p["funcs"])} for r, p in rec["parts"].items()}
    design = types.SimpleNamespace(design_uid=uid, file_name=ev.get("file_name", "corpus.kicad_sch"), hints=ev["hints"])
    chips = {ev["chip_ref"]: {
        "chip_ref": ev["chip_ref"], "chip_key": ev["chip_key"], "chip_family": ev["chip_family"],
        "attachments_by_pin": {ev["pin_key"]: labels}, "board_parts": ev["board_parts"], "hints": ev["hints"],
        "context_parts": parts}}
    payload = ENG.suggest_for_pin(design, chips, ev["chip_ref"], ev["pin_key"])
    return {
        "query": {
            "chip_ref": ev["chip_ref"], "chip_key": ev["chip_key"], "chip_family": ev["chip_family"],
            "pin_key": ev["pin_key"], "pin_functions": ev["pin_functions"], "file_name": design.file_name,
            "net_attachments": [{"label": lb, "role": lb.split(":")[1] if ":" in lb else "", "family": lb.split(":")[0]}
                                for lb in labels],
            "board_parts": [{"family": p["family"], "value": p["value"], "lib_id": p["lib_id"]} for p in ev["board_parts"]],
            "hints": ev["hints"], "attachments_by_pin": {ev["pin_key"]: labels},
            "chip_parts": list(parts.values())},
        "expect": {"abstain": payload["abstain"], "top3": payload["top3"], "flags": payload["flags"],
                   "pin": payload["target"]["pin"]},
    }


def work(job):
    split, k, lo, hi, out_dir = job
    path = Path(out_dir) / f"{split}-{k:04d}.ndjson"
    if path.exists():                        # finished by an earlier run (shards are renamed into place when complete)
        return split, k, sum(1 for _ in open(path))
    tmp = path.with_suffix(".tmp")
    n = 0
    with open(tmp, "w") as f:
        for i in range(lo, hi):
            row = one(EVENTS[i], f"{split}{i}")
            if row is not None:
                f.write(json.dumps(row, separators=(",", ":"), ensure_ascii=False) + "\n")
                n += 1
    tmp.rename(path)
    return split, k, n


def init():
    global ENG
    ENG = make_engine()


def main():
    global EVENTS, LOO
    ap = argparse.ArgumentParser()
    ap.add_argument("out_dir")
    ap.add_argument("--splits", default="val,train")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    Path(a.out_dir).mkdir(parents=True, exist_ok=True)
    total = 0
    for split in a.splits.split(","):
        assert split in ("train", "val"), "the frozen test split must not be used"
        EVENTS = pickle.load(open(ROOT / "data" / "processed" / f"events_{split}.pkl", "rb"))
        LOO = pickle.load(open(ROOT / "data" / "processed" / f"loo_{split}.pkl", "rb"))
        n = min(len(EVENTS), a.limit) if a.limit else len(EVENTS)
        jobs = [(split, k, lo, min(lo + CHUNK, n), a.out_dir) for k, lo in enumerate(range(0, n, CHUNK))]
        print(f"{split}: {n} events in {len(jobs)} shards", flush=True)
        with ProcessPoolExecutor(a.workers, mp_context=mp.get_context("fork"), initializer=init) as pool:
            for s, k, c in pool.map(work, jobs):
                total += c
                print(f"  {s} shard {k} done ({c}); total {total}", flush=True)
        EVENTS = None
    print("DONE", total)


if __name__ == "__main__":
    main()

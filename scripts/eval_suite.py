#!/usr/bin/env python3
"""
Score the baseline and shipped systems with the harness of docs/EVAL_PROTOCOL.md.

  eval_suite.py --split val                      baselines + shipped stack on validation
  eval_suite.py --split external                 on the frozen external set
  eval_suite.py --split test --second-look       the old frozen test split (its second look; flag is mandatory)

Writes results/eval_<split>.md (tables) and results/eval_<split>.json (numbers), caches predictions under
$PP_CACHE (default /home/rounak-banga/src/scratch/eval_cache).
"""
from __future__ import annotations

import argparse
import gc
import json
import os
import pickle
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pinpointer.eval import suite  # noqa: E402
from pinpointer.eval.systems import baseline_systems, stage1_systems  # noqa: E402

gc.set_threshold(500000, 50, 100)      # CPython 3.14.4 crashes in the collector on these heaps (see scripts/run_with_retry.sh)
CACHE = Path(os.environ.get("PP_CACHE", "/home/rounak-banga/src/scratch/eval_cache"))
SPLIT_FILES = {"val": "events_val.pkl", "test": "events_test.pkl", "train": "events_train.pkl",
               "external": "../external/events_external.pkl", "kicad_val": "events_kicad_val.pkl"}


def load(path: Path):
    with open(path, "rb") as f:
        return pickle.load(f)


def cached_hits(name: str, split: str, system, table, depth: int = 20):
    f = CACHE / f"{split}__{name.replace('/', '_')}.pkl"
    if f.exists():
        return pickle.load(open(f, "rb"))
    h = suite.hits(system, table, depth)
    CACHE.mkdir(parents=True, exist_ok=True)
    pickle.dump(h, open(f, "wb"))
    return h


def fmt(t):
    return f"{100 * t[0]:.1f}% ({100 * t[1]:.1f}-{100 * t[2]:.1f})"


def markdown(res: dict, split: str) -> str:
    out = [f"# Evaluation on `{split}`", "",
           f"{res['n_events']:,} events, {res['n_dedup']:,} distinct (design, chip, pin, label) tuples, {res['n_designs']} designs, "
           f"{res['n_clusters']} groups. 95 % group-bootstrap intervals in brackets.", ""]
    names = list(res["systems"])
    for weighting, title in (("event", "event-weighted"), ("design", "design-deduplicated")):
        out += [f"## {title}, all pins", "", "| system | level | Top-1 | Top-3 |", "|---|---|---|---|"]
        for n in names:
            for lv in suite.LEVELS:
                r = res["systems"][n][weighting]["all"][lv]
                out.append(f"| {n} | {lv} | {fmt(r[1])} | {fmt(r[3])} |")
        out.append("")
    out += ["## Top-3 by slice (full label, design-deduplicated)", "",
            "| system | " + " | ".join(s for s in res["systems"][names[0]]["design"] if not s.startswith("chip:")) + " |",
            "|---|" + "---|" * len([s for s in res["systems"][names[0]]["design"] if not s.startswith("chip:")])]
    for n in names:
        row = [fmt(res["systems"][n]["design"][s]["full"][3]) for s in res["systems"][n]["design"] if not s.startswith("chip:")]
        out.append(f"| {n} | " + " | ".join(row) + " |")
    out += ["", "## Top-3 per anchor chip (full label, design-deduplicated)", ""]
    chips = [s for s in res["systems"][names[0]]["design"] if s.startswith("chip:")]
    out += ["| system | " + " | ".join(c[5:] for c in chips) + " |", "|---|" + "---|" * len(chips)]
    for n in names:
        out.append(f"| {n} | " + " | ".join(fmt(res["systems"][n]["design"][c]["full"][3]) for c in chips) + " |")
    out += ["", "## Macro average over (chip, pin), Top-3", "", "| system | full | family:role | family |", "|---|---|---|---|"]
    for n in names:
        out.append(f"| {n} | " + " | ".join(fmt(res["macro"][n][lv][3]) for lv in suite.LEVELS) + " |")
    return "\n".join(out) + "\n"


def strip(res: dict) -> dict:
    return {k: v for k, v in res.items() if not k.startswith("_")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="val", choices=sorted(SPLIT_FILES))
    ap.add_argument("--second-look", action="store_true", help="required for the old frozen test split")
    ap.add_argument("--no-stage2", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    if a.split == "test" and not a.second_look:
        sys.exit("The old test split has been looked at once; evaluating it again needs --second-look (see the protocol).")
    train = load(ROOT / "data" / "processed" / SPLIT_FILES["train"])
    events = load(ROOT / "data" / "processed" / SPLIT_FILES[a.split])
    if a.limit:
        events = events[:a.limit]
    systems = {**baseline_systems(train), **stage1_systems(ROOT, with_stage2=not a.no_stage2)}
    table = suite.EventTable(events)
    pre = {n: cached_hits(n, a.split if not a.limit else f"{a.split}{a.limit}", s, table) for n, s in systems.items()}
    res = suite.evaluate(systems, events, precomputed=pre)
    out_dir = ROOT / "results"
    out_dir.mkdir(exist_ok=True)
    (out_dir / f"eval_{a.split}.md").write_text(markdown(res, a.split))
    (out_dir / f"eval_{a.split}.json").write_text(json.dumps(strip(res), default=float, indent=1))
    CACHE.mkdir(parents=True, exist_ok=True)
    pickle.dump(res, open(CACHE / f"result_{a.split}.pkl", "wb"))
    print(markdown(res, a.split))
    sys.stdout.flush()
    os._exit(0)        # skip interpreter shutdown: CPython 3.14.4 sometimes crashes there after loading big pickles


if __name__ == "__main__":
    main()

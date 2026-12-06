#!/usr/bin/env python3
"""
Deployment-condition check: score the frozen models on events built from KiCad's connectivity
(scripts/build_kicad_world.py), which is what the editor feeds them, instead of this project's parser.

  eval_kicad_world.py {val|external}

The models are NOT retrained or tuned; this only measures how much the parser-to-KiCad difference costs.  Reported
next to the parser-world numbers in docs/RESULTS.md; it is not part of the frozen decision (docs/EVAL_PROTOCOL.md).
"""
from __future__ import annotations

import json
import os
import pickle
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import eval_external as ee  # noqa: E402
import eval_suite as es  # noqa: E402

from pinpointer.eval import suite  # noqa: E402
from pinpointer.eval.candidates_robust import LooIndex, LooRanker  # noqa: E402
from pinpointer.eval.systems import baseline_systems, stage1_systems  # noqa: E402
from pinpointer.rules.engine import RulesEngine  # noqa: E402
from pinpointer.stage1.shortlist import Stage1Model  # noqa: E402


def main(split: str):
    kw = pickle.load(open(ROOT / "data" / "processed" / f"kw_{split}.pkl", "rb"))
    events, loo = kw["events"], kw["loo"]
    train = es.load(ROOT / "data" / "processed" / "events_train.pkl")
    rules = RulesEngine(ROOT / "knowledge" / "chips")
    s1 = Stage1Model.load(ROOT / "models" / "stage1.pkl")
    b_dir = ROOT / "models" / "v3-context-removal"
    systems = {**baseline_systems(train), **stage1_systems(ROOT)}
    systems["ctx-B (hidden part removed)"] = LooRanker(
        s1, rules, ee.Booster(b_dir / "ranker.txt"), json.loads((b_dir / "vocab.json").read_text()), LooIndex(loo))
    table = suite.EventTable(events)
    pre = {n: es.cached_hits(n, f"kw_{split}", s, table) for n, s in systems.items()}
    res = suite.evaluate(systems, events, precomputed=pre)
    out = ROOT / "results"
    (out / f"eval_kicadworld_{split}.md").write_text(es.markdown(res, f"{split}, KiCad nets"))
    (out / f"eval_kicadworld_{split}.json").write_text(json.dumps(es.strip(res), default=float, indent=1))
    d = suite.decide(res, "ctx-B (hidden part removed)", ["B0", "B1", "B1-dedup", "S1+rules"])
    (out / f"decision_kicadworld_{split}.json").write_text(json.dumps(d, default=float, indent=1))

    def f(t):
        return f"{100 * t[0]:+.1f} pt ({100 * t[1]:.1f} to {100 * t[2]:.1f})"
    print(f"{split} (KiCad nets): best simple {d['best_simple']}; event Top-3 {f(d['event_top3_gain'])}; "
          f"design Top-3 {f(d['design_top3_gain'])}; Top-1 {f(d['event_top1_gain'])}; checks {d['checks']}")
    for n in ("B1", "S1+S2+rules", "ctx-B (hidden part removed)"):
        r = res["systems"][n]
        print(f"  {n:30s} event Top-3 {es.fmt(r['event']['all']['full'][3])}  design Top-3 {es.fmt(r['design']['all']['full'][3])}")
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    main(sys.argv[1])

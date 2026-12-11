#!/usr/bin/env python3
"""
Amendment 4: score the frozen candidate C and candidate B ONCE on the external set in the deployment condition
(KiCad nets, hidden part removed) and apply the adoption rule: C replaces B only if its design-deduplicated Top-3 is at least
1.0 point above B's and its event-weighted Top-3 is not lower.  Writes results/candidate_c_external.json.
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
from pinpointer.rules.engine import RulesEngine  # noqa: E402
from pinpointer.stage1.shortlist import Stage1Model  # noqa: E402


def main():
    for d in ("v3-context-removal", "v3-context-kicad"):
        ee.verify(ROOT / "models" / d)
    kw = pickle.load(open(ROOT / "data" / "processed" / "kw_external.pkl", "rb"))
    events = kw["events"]
    rules = RulesEngine(ROOT / "knowledge" / "chips")
    s1 = Stage1Model.load(ROOT / "models" / "stage1.pkl")
    index = LooIndex(kw["loo"])
    systems = {}
    for name, d in (("B", "v3-context-removal"), ("C", "v3-context-kicad")):
        dd = ROOT / "models" / d
        systems[name] = LooRanker(s1, rules, ee.Booster(dd / "ranker.txt"), json.loads((dd / "vocab.json").read_text()), index)
    res = suite.evaluate(systems, events)
    g = {f"{w} Top-{k}": suite.paired_difference(res, "C", "B", w, "all", "full", k) for w in ("event", "design") for k in (1, 3)}
    adopt = bool(g["design Top-3"][0] >= 0.01 and g["event Top-3"][0] >= 0)
    out = {"C minus B": g, "adopt_C": adopt,
           "C design Top-3": es.fmt(res["systems"]["C"]["design"]["all"]["full"][3]),
           "B design Top-3": es.fmt(res["systems"]["B"]["design"]["all"]["full"][3])}
    (ROOT / "results" / "candidate_c_external.json").write_text(json.dumps(out, default=float, indent=1))
    print(json.dumps(out, default=float, indent=1))
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    main()

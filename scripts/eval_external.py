#!/usr/bin/env python3
"""
Score the baselines, the shipped model and the two frozen candidates ONCE on the frozen external set
(docs/EVAL_PROTOCOL.md, Amendments 1 and 2), then apply the decision rule to candidate B.

Verifies the event file against the committed sha256 and the frozen models against their SHA256 files first.
Writes results/eval_external.md / .json and results/decision.json.
"""
from __future__ import annotations

import hashlib
import json
import os
import pickle
import sys
from pathlib import Path

import lightgbm as lgb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import eval_suite as es  # noqa: E402

from pinpointer.eval import suite  # noqa: E402
from pinpointer.eval.candidates import ContextIndex, ContextRanker  # noqa: E402
from pinpointer.eval.candidates_robust import LooIndex, LooRanker  # noqa: E402
from pinpointer.eval.systems import baseline_systems, stage1_systems  # noqa: E402
from pinpointer.rules.engine import RulesEngine  # noqa: E402
from pinpointer.stage1.shortlist import Stage1Model  # noqa: E402


class Booster:
    def __init__(self, path):
        self.m = lgb.Booster(model_file=str(path))

    def predict(self, x):
        return self.m.predict(x)


def verify(dirpath: Path):
    for line in (dirpath / "SHA256").read_text().split("\n"):
        if line.strip():
            digest, name = line.split()
            assert hashlib.sha256((dirpath / name).read_bytes()).hexdigest() == digest, f"{dirpath / name} changed since it was frozen"


def main():
    ext_file = ROOT / "data" / "external" / "events_external.pkl"
    want = (ROOT / "data" / "external" / "events_external.sha256").read_text().strip()
    assert hashlib.sha256(ext_file.read_bytes()).hexdigest() == want, "external events changed since they were frozen"
    for d in ("v3-context", "v3-context-removal"):
        verify(ROOT / "models" / d)
    events = pickle.load(open(ext_file, "rb"))
    train = es.load(ROOT / "data" / "processed" / "events_train.pkl")
    loo = es.load(ROOT / "data" / "external" / "../processed/loo_external.pkl")
    rules = RulesEngine(ROOT / "knowledge" / "chips")
    s1 = Stage1Model.load(ROOT / "models" / "stage1.pkl")
    systems = {**baseline_systems(train), **stage1_systems(ROOT)}
    a_dir, b_dir = ROOT / "models" / "v3-context", ROOT / "models" / "v3-context-removal"
    systems["ctx-A (roles with hidden part; not deployable)"] = ContextRanker(
        s1, rules, Booster(a_dir / "ranker.txt"), json.loads((a_dir / "vocab.json").read_text()), ContextIndex(events))
    systems["ctx-B (hidden part removed)"] = LooRanker(
        s1, rules, Booster(b_dir / "ranker.txt"), json.loads((b_dir / "vocab.json").read_text()), LooIndex(loo))
    table = suite.EventTable(events)
    pre = {n: es.cached_hits(n, "external", s, table) for n, s in systems.items()}
    res = suite.evaluate(systems, events, precomputed=pre)
    out = ROOT / "results"
    (out / "eval_external.md").write_text(es.markdown(res, "external"))
    (out / "eval_external.json").write_text(json.dumps(es.strip(res), default=float, indent=1))
    simple = ["B0", "B1", "B1-dedup", "S1+rules"]
    d = suite.decide(res, "ctx-B (hidden part removed)", simple)
    (out / "decision.json").write_text(json.dumps(d, default=float, indent=1))
    print(es.markdown(res, "external"))
    print(json.dumps(d, default=float, indent=1))
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    main()

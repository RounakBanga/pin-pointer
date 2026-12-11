#!/usr/bin/env python3
"""
Candidate C of docs/EVAL_PROTOCOL.md (Amendment 4): candidate B's recipe trained on KiCad-derived hide-by-removal data
(data/processed/kw_train.pkl).  Reports C minus B on the KiCad-world validation split and saves the frozen model to
models/v3-context-kicad/.  Never reads the external set or the old test split.
"""
from __future__ import annotations

import hashlib
import json
import os
import pickle
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import eval_external as ee  # noqa: E402
import eval_suite as es  # noqa: E402
import train_candidates as tc  # noqa: E402

from pinpointer.eval import suite  # noqa: E402
from pinpointer.eval.candidates import build_vocab  # noqa: E402
from pinpointer.eval.candidates_robust import LooIndex, LooRanker  # noqa: E402
from pinpointer.rules.engine import RulesEngine  # noqa: E402
from pinpointer.stage1.shortlist import Stage1Model  # noqa: E402


def main():
    kw_train = pickle.load(open(ROOT / "data/processed/kw_train.pkl", "rb"))
    kw_val = pickle.load(open(ROOT / "data/processed/kw_val.pkl", "rb"))
    rules = RulesEngine(ROOT / "knowledge/chips")
    s1 = Stage1Model.load(ROOT / "models/stage1.pkl")
    train, val = kw_train["events"], kw_val["events"]
    vocab = build_vocab(train)
    cfg = yaml.safe_load(open(ROOT / "configs/stage2.yaml"))["model"]
    params = {k: cfg[k] for k in ("objective", "metric", "eval_at", "max_depth", "learning_rate", "num_leaves",
                                  "min_child_samples", "subsample", "colsample_bytree", "reg_alpha", "reg_lambda", "seed", "verbose")}
    params["num_threads"] = 6
    shell = LooRanker(s1, rules, None, vocab, LooIndex(kw_train["loo"]))
    X, y, sizes, gid = tc.matrix(shell, train, "kw_train_removal", True)
    model = tc.Booster(tc.fit_ranker(X, y, sizes, gid, params))
    dest = ROOT / "models" / "v3-context-kicad"
    dest.mkdir(parents=True, exist_ok=True)
    model.m.save_model(str(dest / "ranker.txt"))
    (dest / "vocab.json").write_text(json.dumps(vocab))
    (dest / "SHA256").write_text("\n".join(f"{hashlib.sha256((dest / n).read_bytes()).hexdigest()}  {n}"
                                           for n in ("ranker.txt", "vocab.json")) + "\n")
    print("best iteration", model.m.best_iteration, flush=True)

    b_dir = ROOT / "models" / "v3-context-removal"
    index = LooIndex(kw_val["loo"])
    systems = {
        "B": LooRanker(s1, rules, ee.Booster(b_dir / "ranker.txt"), json.loads((b_dir / "vocab.json").read_text()), index),
        "C": LooRanker(s1, rules, model, vocab, index),
    }
    table = suite.EventTable(val)
    pre = {n: es.cached_hits(f"cand_{n}", "kw_val_c", s, table) for n, s in systems.items()}
    res = suite.evaluate(systems, val, precomputed=pre)

    def f(t):
        return f"{100 * t[0]:+.1f} pt ({100 * t[1]:.1f} to {100 * t[2]:.1f})"
    out = {"best_iteration": model.m.best_iteration}
    for w in ("event", "design"):
        for k in (1, 3):
            out[f"C minus B, {w} Top-{k}"] = f(suite.paired_difference(res, "C", "B", w, "all", "full", k))
        out[f"C {w} Top-3"] = es.fmt(res["systems"]["C"][w]["all"]["full"][3])
        out[f"B {w} Top-3"] = es.fmt(res["systems"]["B"][w]["all"]["full"][3])
    (ROOT / "results" / "candidate_c_val.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1), flush=True)
    os._exit(0)


if __name__ == "__main__":
    main()

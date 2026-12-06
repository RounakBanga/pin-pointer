#!/usr/bin/env python3
"""
Candidate B of docs/EVAL_PROTOCOL.md (Amendment 2): the context ranker with every input computed with the hidden part
physically removed (scripts/build_loo.py).  Trains on train, scores on VALIDATION, saves the frozen model to
models/v3-context-removal/.  Never reads the old test split or the external set.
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

import eval_suite as es  # noqa: E402
import train_candidates as tc  # noqa: E402

from pinpointer.eval import suite  # noqa: E402
from pinpointer.eval.candidates import build_vocab  # noqa: E402
from pinpointer.eval.candidates_robust import LooIndex, LooRanker  # noqa: E402
from pinpointer.rules.engine import RulesEngine  # noqa: E402
from pinpointer.stage1.shortlist import Stage1Model  # noqa: E402


def main():
    train = es.load(ROOT / "data/processed/events_train.pkl")
    val = es.load(ROOT / "data/processed/events_val.pkl")
    loo_train = es.load(ROOT / "data/processed/loo_train.pkl")
    loo_val = es.load(ROOT / "data/processed/loo_val.pkl")
    rules = RulesEngine(ROOT / "knowledge/chips")
    s1 = Stage1Model.load(ROOT / "models/stage1.pkl")
    vocab = build_vocab(train)
    cfg = yaml.safe_load(open(ROOT / "configs/stage2.yaml"))["model"]
    params = {k: cfg[k] for k in ("objective", "metric", "eval_at", "max_depth", "learning_rate", "num_leaves",
                                  "min_child_samples", "subsample", "colsample_bytree", "reg_alpha", "reg_lambda", "seed", "verbose")}
    params["num_threads"] = 6
    shell = LooRanker(s1, rules, None, vocab, LooIndex(loo_train))
    X, y, sizes, gid = tc.matrix(shell, train, "train_removal", True)
    model = tc.Booster(tc.fit_ranker(X, y, sizes, gid, params))
    dest = ROOT / "models" / "v3-context-removal"
    dest.mkdir(parents=True, exist_ok=True)
    model.m.save_model(str(dest / "ranker.txt"))
    (dest / "vocab.json").write_text(json.dumps(vocab))
    (dest / "SHA256").write_text("\n".join(f"{hashlib.sha256((dest / n).read_bytes()).hexdigest()}  {n}"
                                           for n in ("ranker.txt", "vocab.json")) + "\n")
    print("best iteration", model.m.best_iteration, flush=True)

    cand = LooRanker(s1, rules, model, vocab, LooIndex(loo_val))
    table = suite.EventTable(val)
    h = suite.hits(cand, table)
    prev = pickle.load(open(es.CACHE / "result_candidates_val_all.pkl", "rb"))["_hits"]
    names = ["S1+rules", "B1", "B1-dedup", "S1+LGBM+cross-pin context"]
    systems = {n: None for n in names + ["ctx-removal"]}
    pre = {n: prev[n] for n in names}
    pre["ctx-removal"] = h
    res = suite.evaluate(systems, val, precomputed=pre)
    d = suite.decide(res, "ctx-removal", ["B1", "B1-dedup", "S1+rules"])

    def f(t):
        return f"{100 * t[0]:+.1f} pt ({100 * t[1]:.1f} to {100 * t[2]:.1f})"
    out = {"best_iteration": model.m.best_iteration, "best_simple": d["best_simple"], "checks": d["checks"],
           "pass_validation": d["pass"]}
    for lvl in ("full", "family_role"):
        for w in ("event", "design"):
            for sl in ("all", "signal_pins", "power_pins"):
                out[f"{lvl}/{w}/{sl}/top3_vs_{d['best_simple']}"] = f(suite.paired_difference(res, "ctx-removal", d["best_simple"], w, sl, lvl, 3))
    out["full/event/all/top1_vs_best"] = f(suite.paired_difference(res, "ctx-removal", d["best_simple"], "event", "all", "full", 1))
    out["leak_effect_full/event/all/top3 (A minus B)"] = f(suite.paired_difference(res, "S1+LGBM+cross-pin context", "ctx-removal",
                                                                                   "event", "all", "full", 3))
    r = res["systems"]["ctx-removal"]
    for w in ("event", "design"):
        out[f"{w}/top1"] = es.fmt(r[w]["all"]["full"][1])
        out[f"{w}/top3"] = es.fmt(r[w]["all"]["full"][3])
    (ROOT / "results" / "candidate_b_val.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1), flush=True)
    os._exit(0)


if __name__ == "__main__":
    main()

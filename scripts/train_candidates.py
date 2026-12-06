#!/usr/bin/env python3
"""
Candidate pipelines of docs/EVAL_PROTOCOL.md, scored on VALIDATION with the harness (never on test or external here).

  train_candidates.py ctx      cross-pin context ranker (+ a control ranker without the context features)
  train_candidates.py knn      design-similarity retrieval blended with Stage 1 (grid of weights, all reported)
  train_candidates.py curve    learning curve of Stage 1 and the frequency baselines (10/25/50/100 % of train groups)
  train_candidates.py all

Writes results/candidates_val.md and results/candidates_val.json.  CPython 3.14 sometimes crashes on these heaps:
run through scripts/run_with_retry.sh; matrices are cached under $PP_CACHE.
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import json
import os
import pickle
import sys
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import eval_suite as es  # noqa: E402
from train_models import train_stage1  # noqa: E402

from pinpointer.eval import suite  # noqa: E402
from pinpointer.eval.candidates import ContextIndex, ContextRanker, KnnBlend, build_vocab  # noqa: E402
from pinpointer.eval.systems import baseline_systems, stage1_systems  # noqa: E402
from pinpointer.rules.engine import RulesEngine  # noqa: E402
from pinpointer.stage1.shortlist import Stage1Model  # noqa: E402

gc.set_threshold(500000, 50, 100)
CACHE = Path(os.environ.get("PP_CACHE", "/home/rounak-banga/src/scratch/eval_cache"))
OUT = ROOT / "results"


def fold(group_id: str, n: int = 5) -> int:
    return int(hashlib.md5(group_id.encode()).hexdigest(), 16) % n


def matrix(ranker: ContextRanker, events, name: str, with_context: bool):
    """Feature rows for every Stage 1 shortlist candidate; cached.  Returns X, y, group sizes, event cluster per group."""
    f = CACHE / f"cand_matrix__{name}.npz"
    if f.exists():
        z = np.load(f)
        return z["X"], z["y"], z["sizes"], z["gid"]
    X, y, sizes, gid = [], [], [], []
    for ev in events:
        cands = ranker.candidates(ev)
        if not cands:
            continue
        rows = ranker.rows(ev, cands)
        if not with_context:
            rows = rows[:, :50]
        X.append(rows)
        y.extend(1 if c["label"] == ev["label"] else 0 for c in cands)
        sizes.append(len(cands))
        gid.append(fold(ev["group_id"]))
    X = np.vstack(X).astype(np.float32)
    y = np.array(y, dtype=np.int8)
    sizes = np.array(sizes)
    gid = np.array(gid)
    CACHE.mkdir(parents=True, exist_ok=True)
    np.savez(CACHE / f"cand_matrix__{name}.tmp.npz", X=X, y=y, sizes=sizes, gid=gid)
    (CACHE / f"cand_matrix__{name}.tmp.npz").rename(f)
    return X, y, sizes, gid


def fit_ranker(X, y, sizes, gid, params, rounds=600):
    import lightgbm as lgb
    row_gid = np.repeat(gid, sizes)
    has_pos = np.repeat(np.array([y[s:s + n].any() for s, n in zip(np.cumsum(np.r_[0, sizes[:-1]]), sizes, strict=True)]), sizes)
    tr = (row_gid != 0) & has_pos
    es_ = (row_gid == 0) & has_pos
    def groups(mask):
        keep = np.repeat(np.arange(len(sizes)), sizes)[mask]
        _, counts = np.unique(keep, return_counts=True)
        return counts
    dtr = lgb.Dataset(X[tr], label=y[tr], group=groups(tr))
    des = lgb.Dataset(X[es_], label=y[es_], group=groups(es_), reference=dtr)
    return lgb.train(params, dtr, num_boost_round=rounds, valid_sets=[des], valid_names=["es"],
                     callbacks=[lgb.early_stopping(50, verbose=False)])


class Booster:
    def __init__(self, m):
        self.m = m

    def predict(self, x):
        return self.m.predict(x)


def run_ctx(train, val, s1, rules, base):
    vocab = build_vocab(train)
    idx_train, idx_val = ContextIndex(train), ContextIndex(val)
    s2_cfg = yaml.safe_load(open(ROOT / "configs" / "stage2.yaml"))["model"]
    params = {k: s2_cfg[k] for k in ("objective", "metric", "eval_at", "max_depth", "learning_rate", "num_leaves",
                                     "min_child_samples", "subsample", "colsample_bytree", "reg_alpha", "reg_lambda",
                                     "seed", "verbose")}
    params["num_threads"] = 6
    out = {}
    for name, with_ctx in (("S1+LGBM (control, no context)", False), ("S1+LGBM+cross-pin context", True)):
        tag = "ctx" if with_ctx else "ctl"
        shell = ContextRanker(s1, rules, None, vocab, idx_train)
        X, y, sizes, gid = matrix(shell, train, f"train_{tag}", with_ctx)
        model = Booster(fit_ranker(X, y, sizes, gid, params))
        out[name] = ContextRanker(s1, rules, model, vocab, idx_val)
        if not with_ctx:      # control model sees only the 50 original features
            r = out[name]
            r.rows = (lambda ev, cands, _r=r: ContextRanker.rows(_r, ev, cands)[:, :50])
        print(name, "best iteration", model.m.best_iteration, flush=True)
        if with_ctx:                          # the frozen candidate: saved so that it can be scored later without retraining
            dest = ROOT / "models" / "v3-context"
            dest.mkdir(parents=True, exist_ok=True)
            model.m.save_model(str(dest / "ranker.txt"))
            (dest / "vocab.json").write_text(json.dumps(vocab))
            (dest / "SHA256").write_text("\n".join(f"{hashlib.sha256((dest / n).read_bytes()).hexdigest()}  {n}"
                                                    for n in ("ranker.txt", "vocab.json")) + "\n")
    return out


def run_knn(train, s1, rules):
    out = {}
    for k, w in ((20, 0.5), (20, 1.0), (20, 2.0), (50, 1.0)):
        out[f"S1+kNN(k={k}, w={w})"] = KnnBlend(s1, rules, train, k, w)
    return out


def run_curve(train, val, rules):
    out = {}
    s1_cfg = yaml.safe_load(open(ROOT / "configs" / "stage1.yaml"))
    for frac in (0.10, 0.25, 0.50, 1.00):
        sub = [e for e in train if fold(e["group_id"], 100) < int(frac * 100)]
        s1 = train_stage1(sub, s1_cfg)
        pct = int(frac * 100)
        out[f"S1+rules@{pct}%"] = (lambda ev, _s1=s1: [c["label"] for c in rules.filter_and_annotate(
            ev["chip_key"], ev["pin_key"], _s1.predict(ev["chip_key"], ev["chip_family"], ev["pin_key"], ev["pin_functions"]))])
        out[f"B1-dedup@{pct}%"] = baseline_systems(sub)["B1-dedup"]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("which", choices=["ctx", "knn", "curve", "all"])
    a = ap.parse_args()
    train = es.load(ROOT / "data" / "processed" / "events_train.pkl")
    val = es.load(ROOT / "data" / "processed" / "events_val.pkl")
    rules = RulesEngine(ROOT / "knowledge" / "chips")
    s1 = Stage1Model.load(ROOT / "models" / "stage1.pkl")
    systems = {k: v for k, v in baseline_systems(train).items() if k in ("B1", "B1-dedup")}
    systems.update({k: v for k, v in stage1_systems(ROOT).items() if k in ("S1+rules", "S1+rules+filters", "S1+S2+rules")})
    if a.which in ("ctx", "all"):
        systems.update(run_ctx(train, val, s1, rules, systems))
    if a.which in ("knn", "all"):
        systems.update(run_knn(train, s1, rules))
    if a.which in ("curve", "all"):
        systems.update(run_curve(train, val, rules))
    table = suite.EventTable(val)
    pre = {n: es.cached_hits(n, "val_cand", s, table) for n, s in systems.items()}
    res = suite.evaluate(systems, val, precomputed=pre)
    OUT.mkdir(exist_ok=True)
    name = f"candidates_val_{a.which}"
    (OUT / f"{name}.md").write_text(es.markdown(res, f"val ({a.which})"))
    (OUT / f"{name}.json").write_text(json.dumps(es.strip(res), default=float, indent=1))
    pickle.dump(res, open(CACHE / f"result_{name}.pkl", "wb"))
    print(es.markdown(res, f"val ({a.which})"))
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    main()

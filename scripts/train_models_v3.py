#!/usr/bin/env python3
"""
Model v3 CANDIDATE: does Stage 2 improve when it is trained on all train events with out-of-fold Stage-1 features?

Background.  Stage 1 (backoff counts) is trained on the train split; v1/v2 then trained Stage 2 on the first 50,000 train
events using that same Stage 1, so every Stage-2 training row saw Stage-1 statistics that already contained its own
design (in-sample).  At serve time the statistics never contain the queried design.  This script measures what closes
that gap, using ONLY train + validation (the frozen test split is never read):

  A  v2 recipe            first 50k train events, in-sample Stage 1, early stopping on val[:10000]      (reference)
  B  all train in-sample  219k events, in-sample Stage 1, early stopping on a held-out train fold
  C  all train OOF        219k events, 5-fold out-of-fold Stage 1 (folds by design group), same early stopping fold
  D..  C with larger / smaller boosters

Every variant is scored on the FULL validation split (45,831 events, not the 5,000 of earlier reports), at Stage 2
level (rules-filtered shortlist re-ranked), with 95 % cluster-bootstrap intervals (resampling near-duplicate groups) and
a paired difference against variant A.  Nothing here overwrites a shipped model; the best candidate goes to
models/v3-candidate/.

  train_models_v3.py [--quick]
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import json
import logging
import pickle
import sys
import time
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

from train_models import train_stage1  # noqa: E402

from pinpointer.features.builder import build_feature_vector  # noqa: E402
from pinpointer.rules.engine import RulesEngine  # noqa: E402
from pinpointer.stage1.shortlist import Stage1Model  # noqa: E402
from pinpointer.stage2.reranker import Stage2Reranker  # noqa: E402

gc.set_threshold(500000, 50, 100)   # far fewer collections: CPython 3.14.4 crashes in the collector on these heaps
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
log = logging.getLogger("v3")
SCRATCH = Path("/home/rounak-banga/src/scratch/v3")
N_FOLDS = 5


def load_events(path):
    """Unpickle a large list of dicts (CPython 3.14 crashes now and then in the collector here: run_v3.sh retries)."""
    with open(path, "rb") as f:
        return pickle.load(f)


def cached(name, make):
    """Matrices are cached on disk: CPython 3.14 crashes now and then, and a retry should resume, not restart."""
    f = SCRATCH / f"{name}.npz"
    if f.exists():
        z = np.load(f)
        return z["X"], z["y"], z["sizes"], z["idx"]
    X, y, sizes, idx = make()
    np.savez(SCRATCH / f"{name}.tmp.npz", X=X, y=y, sizes=sizes, idx=idx)
    (SCRATCH / f"{name}.tmp.npz").rename(f)
    return X, y, sizes, idx


def fold_of(group_id: str) -> int:
    return int(hashlib.md5(group_id.encode()).hexdigest(), 16) % N_FOLDS


def build(events, s1, rules):
    """Feature rows for every event with a non-empty shortlist.  Returns X, y, group sizes, event index per group."""
    X, y, sizes, idx = [], [], [], []
    for i, ev in enumerate(events):
        cands = s1.predict(ev["chip_key"], ev["chip_family"], ev["pin_key"], ev["pin_functions"])
        if not cands:
            continue
        cands = rules.filter_and_annotate(ev["chip_key"], ev["pin_key"], cands)
        if not cands:
            continue
        for c in cands:
            X.append(build_feature_vector(
                stage1_candidate=c, pin_functions=ev["pin_functions"], net_attachments=ev["net_attachments"],
                board_parts=ev["board_parts"], hints=ev["hints"], constraint_ok=c.get("constraints", {}).get("ok", True)))
            y.append(1 if c["label"] == ev["label"] else 0)
        sizes.append(len(cands))
        idx.append(i)
    return np.vstack(X).astype(np.float32), np.array(y, dtype=np.int8), np.array(sizes), np.array(idx)


def trainable(X, y, sizes):
    """Drop query groups without a positive in the shortlist (as the original training does)."""
    keep, start = [], 0
    for n in sizes:
        keep.append(bool(y[start:start + n].any()))
        start += n
    keep = np.array(keep)
    rows = np.repeat(keep, sizes)
    return X[rows], y[rows], sizes[keep]


def hits(scores, y, sizes):
    """Per-group top-1 / top-3 hit at the Stage-2 ranking."""
    h1 = np.zeros(len(sizes), dtype=np.int8)
    h3 = np.zeros(len(sizes), dtype=np.int8)
    start = 0
    for g, n in enumerate(sizes):
        order = np.argsort(-scores[start:start + n], kind="stable")
        ys = y[start:start + n][order]
        h1[g] = ys[:1].any()
        h3[g] = ys[:3].any()
        start += n
    return h1, h3


def boot_ci(per_event, clusters, n_boot=1000, seed=1):
    """Cluster bootstrap of the mean of per_event (resample clusters with replacement)."""
    rng = np.random.default_rng(seed)
    uniq, inv = np.unique(clusters, return_inverse=True)
    sums = np.bincount(inv, weights=per_event, minlength=len(uniq))
    cnt = np.bincount(inv, minlength=len(uniq)).astype(float)
    n = len(uniq)
    draws = rng.integers(0, n, size=(n_boot, n))
    means = sums[draws].sum(1) / cnt[draws].sum(1)
    return float(per_event.mean()), float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def paired_ci(a, b, clusters, n_boot=1000, seed=2):
    return boot_ci(a - b, clusters, n_boot, seed)


def fit(params, X, y, sizes, Xe, ye, se, rounds, patience):
    import lightgbm as lgb
    names = Stage2Reranker.FEATURE_NAMES[:X.shape[1]]
    dtr = lgb.Dataset(X, label=y, group=sizes, feature_name=names)
    dev = lgb.Dataset(Xe, label=ye, group=se, feature_name=names, reference=dtr)
    m = lgb.train(params, dtr, num_boost_round=rounds, valid_sets=[dev], valid_names=["es"],
                  callbacks=[lgb.early_stopping(patience, verbose=False), lgb.log_evaluation(0)])
    s2 = Stage2Reranker()
    s2.model = m
    return s2


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="20k train events, for a smoke test")
    a = ap.parse_args()
    SCRATCH.mkdir(parents=True, exist_ok=True)
    proc = ROOT / "data" / "processed"
    train = load_events(proc / "events_train.pkl")
    val = load_events(proc / "events_val.pkl")
    if a.quick:
        train, val = train[:20000], val[:5000]
    rules = RulesEngine(ROOT / "knowledge" / "chips")
    s1_cfg = yaml.safe_load(open(ROOT / "configs" / "stage1.yaml"))
    s2_cfg = yaml.safe_load(open(ROOT / "configs" / "stage2.yaml"))["model"]
    s1_full = Stage1Model.load(ROOT / "models" / "stage1.pkl")
    log.info("train %d events, val %d events", len(train), len(val))

    # ---- validation matrix with the full Stage 1 (what serving does) -----------------------------------
    t = time.time()
    Xv, yv, sv, iv = cached(f"val{'_quick' if a.quick else ''}", lambda: build(val, s1_full, rules))
    covered = len(sv)
    clusters = np.array([val[i]["group_id"] for i in iv])
    log.info("val matrix %s rows, %d covered events (%.0fs)", Xv.shape, covered, time.time() - t)

    def score(s2):
        h1, h3 = hits(s2.model.predict(Xv), yv, sv)
        return h1, h3

    # ---- A: v2 recipe -----------------------------------------------------------------------------------
    t = time.time()
    Xa, ya, sa, _ = cached(f"A_train{'_quick' if a.quick else ''}", lambda: build(train[:50000], s1_full, rules))
    Xa, ya, sa = trainable(Xa, ya, sa)
    n_es = min(10000, len(val))
    Xe, ye, se, _ = cached(f"A_es{'_quick' if a.quick else ''}", lambda: build(val[:n_es], s1_full, rules))
    Xe, ye, se = trainable(Xe, ye, se)
    base_params = {k: s2_cfg[k] for k in ("objective", "metric", "eval_at", "max_depth", "learning_rate", "num_leaves",
                                          "min_child_samples", "subsample", "colsample_bytree", "reg_alpha",
                                          "reg_lambda", "seed", "verbose")}
    base_params["num_threads"] = 8
    s2_a = fit(base_params, Xa, ya, sa, Xe, ye, se, s2_cfg["n_estimators"], 50)
    results = {}
    ha = score(s2_a)
    results["A_v2_recipe"] = {"best_iter": s2_a.model.best_iteration, "sec": round(time.time() - t)}
    log.info("A done %s", results["A_v2_recipe"])

    # ---- early-stopping fold held out of train (fold 0), training folds 1..4 ----------------------------
    folds = np.array([fold_of(e["group_id"]) for e in train])
    t = time.time()
    oof, ins = {}, {}
    q = "_quick" if a.quick else ""
    for k in range(N_FOLDS):
        held = [e for e, f in zip(train, folds) if f == k]

        def make_oof(k=k):
            s1_k = train_stage1([e for e, f in zip(train, folds) if f != k], s1_cfg)
            return build([e for e, f in zip(train, folds) if f == k], s1_k, rules)

        oof[k] = cached(f"oof{q}_{k}", make_oof)[:3]
        log.info("OOF fold %d: %d events -> %d rows (%.0fs)", k, len(held), len(oof[k][0]), time.time() - t)
        ins[k] = cached(f"ins{q}_{k}", lambda k=k: build([e for e, f in zip(train, folds) if f == k], s1_full, rules))[:3]
        log.info("in-sample fold %d done (%.0fs)", k, time.time() - t)

    def stack(parts, ks):
        Xs = np.vstack([parts[k][0] for k in ks])
        ys = np.concatenate([parts[k][1] for k in ks])
        ss = np.concatenate([parts[k][2] for k in ks])
        return trainable(Xs, ys, ss)

    es_oof = trainable(*oof[0])
    es_ins = trainable(*ins[0])
    train_ks = [1, 2, 3, 4]
    variants = {
        "B_all_insample": ("ins", dict(base_params), 300),
        "C_all_oof": ("oof", dict(base_params), 300),
        "D_oof_deeper": ("oof", dict(base_params, num_leaves=63, max_depth=8, learning_rate=0.05, min_child_samples=40), 800),
        "E_oof_slow": ("oof", dict(base_params, num_leaves=63, max_depth=-1, learning_rate=0.02, min_child_samples=60,
                                   subsample=0.7, colsample_bytree=0.7), 2000),
        "F_oof_small": ("oof", dict(base_params, num_leaves=15, max_depth=5, learning_rate=0.05), 500),
    }
    fitted = {"A_v2_recipe": s2_a}
    for name, (kind, params, rounds) in variants.items():
        t = time.time()
        parts, es = (ins, es_ins) if kind == "ins" else (oof, es_oof)
        X, y, s = stack(parts, train_ks)
        s2 = fit(params, X, y, s, *es, rounds, 50)
        fitted[name] = s2
        results[name] = {"best_iter": s2.model.best_iteration, "train_groups": int(len(s)), "sec": round(time.time() - t)}
        log.info("%s %s", name, results[name])
        json.dump(results, open(SCRATCH / "partial.json", "w"), indent=1)

    # ---- score everything on the full validation split ---------------------------------------------------
    out = {"val_events": len(val), "val_covered": covered, "variants": {}}
    h1a, h3a = ha
    for name, s2 in fitted.items():
        h1, h3 = score(s2)
        r = {**results.get(name, {}), "top1": boot_ci(h1.astype(float), clusters), "top3": boot_ci(h3.astype(float), clusters)}
        if name != "A_v2_recipe":
            r["top3_minus_A"] = paired_ci(h3.astype(float), h3a.astype(float), clusters)
            r["top1_minus_A"] = paired_ci(h1.astype(float), h1a.astype(float), clusters)
        out["variants"][name] = r
        log.info("%s top1 %.4f top3 %.4f (%s)", name, r["top1"][0], r["top3"][0], r.get("top3_minus_A"))
    best = max(out["variants"], key=lambda n: out["variants"][n]["top3"][0])
    out["best"] = best
    json.dump(out, open(SCRATCH / ("quick.json" if a.quick else "result.json"), "w"), indent=1)
    if not a.quick:
        dest = ROOT / "models" / "v3-candidate"
        dest.mkdir(parents=True, exist_ok=True)
        fitted[best].save(dest / "stage2.pkl")
        json.dump(out, open(dest / "val_metrics_full.json", "w"), indent=1)
    log.info("best %s", best)
    logging.shutdown()
    import os
    os._exit(0)   # CPython 3.14 sometimes crashes in interpreter-shutdown GC after loading huge pickles


if __name__ == "__main__":
    main()

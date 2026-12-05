#!/usr/bin/env python3
"""
Model v4 CANDIDATE: train and test on nets that come from KiCad (what the Eeschema integration serves).

Needs data/processed/events_kicad_{train,val}.pkl (scripts/build_dataset_kicad.py).  Train + validation only; the frozen
test split is never read.  All variants are scored on the SAME KiCad-derived validation events, Stage-2 level, with
95 % cluster-bootstrap intervals and paired differences against M0:

  M0  shipped v2 (Stage 1 and Stage 2 trained on the parser's nets)
  M1  Stage 1 retrained on KiCad nets; Stage 2 = v2 recipe (50k events, in-sample Stage 1, early stop on a train fold)
  M2  Stage 1 retrained; Stage 2 on ALL train events with 5-fold out-of-fold Stage 1 (like v3's winner, if any)

  train_models_v4.py
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import train_models_v3 as v3  # noqa: E402
from train_models import train_stage1  # noqa: E402

from pinpointer.rules.engine import RulesEngine  # noqa: E402
from pinpointer.stage1.shortlist import Stage1Model  # noqa: E402
from pinpointer.stage2.reranker import Stage2Reranker  # noqa: E402

log = logging.getLogger("v4")
SCRATCH = Path("/home/rounak-banga/src/scratch/v4")
v3.SCRATCH = SCRATCH      # matrix cache lives here


def main():
    SCRATCH.mkdir(parents=True, exist_ok=True)
    proc = ROOT / "data" / "processed"
    train = v3.load_events(proc / "events_kicad_train.pkl")
    val = v3.load_events(proc / "events_kicad_val.pkl")
    rules = RulesEngine(ROOT / "knowledge" / "chips")
    s1_cfg = yaml.safe_load(open(ROOT / "configs" / "stage1.yaml"))
    s2_cfg = yaml.safe_load(open(ROOT / "configs" / "stage2.yaml"))["model"]
    log.info("KiCad-derived events: train %d, val %d", len(train), len(val))
    params = {k: s2_cfg[k] for k in ("objective", "metric", "eval_at", "max_depth", "learning_rate", "num_leaves",
                                     "min_child_samples", "subsample", "colsample_bytree", "reg_alpha", "reg_lambda",
                                     "seed", "verbose")}
    params["num_threads"] = 8

    s1_parser = Stage1Model.load(ROOT / "models" / "stage1.pkl")
    s2_v2 = Stage2Reranker.load(ROOT / "models" / "v2" / "stage2.pkl")
    s1_kicad = train_stage1(train, s1_cfg)

    # validation matrices: one with each Stage 1
    Xp, yp, sp, ip = v3.cached("val_s1parser", lambda: v3.build(val, s1_parser, rules))
    Xk, yk, sk, ik = v3.cached("val_s1kicad", lambda: v3.build(val, s1_kicad, rules))
    log.info("val rows: parser-S1 %s, kicad-S1 %s", Xp.shape, Xk.shape)

    folds = np.array([v3.fold_of(e["group_id"]) for e in train])
    held = {k: [e for e, f in zip(train, folds) if f == k] for k in range(v3.N_FOLDS)}
    ins = {k: v3.cached(f"ins_{k}", lambda k=k: v3.build(held[k], s1_kicad, rules))[:3] for k in range(v3.N_FOLDS)}
    oof = {}
    for k in range(v3.N_FOLDS):
        def make(k=k):
            s1_k = train_stage1([e for e, f in zip(train, folds) if f != k], s1_cfg)
            return v3.build(held[k], s1_k, rules)
        oof[k] = v3.cached(f"oof_{k}", make)[:3]
        log.info("OOF fold %d ready", k)

    def stack(parts, ks):
        return v3.trainable(np.vstack([parts[k][0] for k in ks]), np.concatenate([parts[k][1] for k in ks]),
                            np.concatenate([parts[k][2] for k in ks]))

    es_ins, es_oof = v3.trainable(*ins[0]), v3.trainable(*oof[0])
    fitted = {}
    # M1: v2 recipe on a 50k-event slice (folds 1-2 are about 90k events: take events up to ~50k by group order)
    Xa, ya, sa = stack(ins, [1])
    fitted["M1_kicad_s1_v2recipe"] = (v3.fit(dict(params), Xa, ya, sa, *es_ins, 300, 50), "kicad")
    X, y, s = stack(oof, [1, 2, 3, 4])
    fitted["M2_kicad_oof_all"] = (v3.fit(dict(params), X, y, s, *es_oof, 300, 50), "kicad")
    fitted["M3_kicad_oof_deeper"] = (v3.fit(dict(params, num_leaves=63, max_depth=8, min_child_samples=40), X, y, s,
                                            *es_oof, 800, 50), "kicad")
    X, y, s = stack(ins, [1, 2, 3, 4])
    fitted["M4_kicad_insample_all"] = (v3.fit(dict(params), X, y, s, *es_ins, 300, 50), "kicad")

    clusters_p = np.array([val[i]["group_id"] for i in ip])
    clusters_k = np.array([val[i]["group_id"] for i in ik])
    h1_0, h3_0 = v3.hits(s2_v2.model.predict(Xp), yp, sp)
    out = {"val_events": len(val), "variants": {}}
    out["variants"]["M0_shipped_v2"] = {"covered": int(len(sp)), "top1": v3.boot_ci(h1_0.astype(float), clusters_p),
                                        "top3": v3.boot_ci(h3_0.astype(float), clusters_p)}
    # The covered-event sets of the two Stage 1s can differ slightly; pair on events present in both.
    common = np.intersect1d(ip, ik)
    sel_p = np.isin(ip, common)
    sel_k = np.isin(ik, common)
    for name, (s2, _) in fitted.items():
        h1, h3 = v3.hits(s2.model.predict(Xk), yk, sk)
        r = {"covered": int(len(sk)), "best_iter": s2.model.best_iteration,
             "top1": v3.boot_ci(h1.astype(float), clusters_k), "top3": v3.boot_ci(h3.astype(float), clusters_k),
             "top3_minus_M0": v3.paired_ci(h3[sel_k].astype(float), h3_0[sel_p].astype(float), clusters_k[sel_k]),
             "top1_minus_M0": v3.paired_ci(h1[sel_k].astype(float), h1_0[sel_p].astype(float), clusters_k[sel_k])}
        out["variants"][name] = r
        log.info("%s top1 %.4f top3 %.4f vs M0 %s", name, r["top1"][0], r["top3"][0], r["top3_minus_M0"])
    best = max((n for n in out["variants"] if n != "M0_shipped_v2"), key=lambda n: out["variants"][n]["top3"][0])
    out["best"] = best
    json.dump(out, open(SCRATCH / "result.json", "w"), indent=1)
    dest = ROOT / "models" / "v4-candidate"
    dest.mkdir(parents=True, exist_ok=True)
    s1_kicad.save(dest / "stage1.pkl")
    fitted[best][0].save(dest / "stage2.pkl")
    json.dump(out, open(dest / "val_metrics_kicad.json", "w"), indent=1)
    log.info("best %s", best)
    logging.shutdown()
    import os
    os._exit(0)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    main()

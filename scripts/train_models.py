#!/usr/bin/env python3
"""
Train Stage 1 (statistical shortlist) and Stage 2 (LightGBM LambdaRank reranker)
on train split, evaluate on val split, and save models to models/.
"""
from __future__ import annotations

import json
import logging
import pickle
from collections import defaultdict
from pathlib import Path

import numpy as np
import yaml

from pinpointer.features.builder import build_feature_vector
from pinpointer.features.hints import HintEmbedder
from pinpointer.rules.engine import RulesEngine
from pinpointer.stage1.shortlist import Stage1Model
from pinpointer.stage2.reranker import Stage2Reranker

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1]


def train_stage1(train_events: list[dict], cfg: dict) -> Stage1Model:
    s1 = Stage1Model(
        shortlist_size=cfg.get("shortlist_size", 20),
        n_min=cfg.get("n_min", 20),
        n_abstain=cfg.get("n_abstain", 30),
    )

    # Deduplicate at design level: one design counts once per (chip, pin, label)
    seen_denom: set[tuple[str, str, str]] = set()
    seen_obs: set[tuple[str, str, str, str]] = set()

    for ev in train_events:
        duid = ev["design_uid"]
        ck = ev["chip_key"]
        cfam = ev["chip_family"]
        pk = ev["pin_key"]
        pfuncs = ev["pin_functions"]
        lbl = ev["label"]

        dkey = (duid, ck, pk)
        if dkey not in seen_denom:
            seen_denom.add(dkey)
            s1.add_denominator(ck, cfam, pk, pfuncs)

        okey = (duid, ck, pk, lbl)
        if okey not in seen_obs:
            seen_obs.add(okey)
            s1.add_observation(duid, ck, cfam, pk, pfuncs, lbl)

    logger.info(
        f"Stage 1 trained: {len(s1.counts_chip_pin)} (chip,pin) keys, "
        f"{len(seen_obs)} unique design-level observations"
    )
    return s1


def evaluate_top_k(
    events: list[dict],
    s1: Stage1Model,
    s2: Stage2Reranker | None,
    rules: RulesEngine,
    embedder: HintEmbedder | None = None,
    max_events: int = 5000,
) -> dict:
    """Compute top-1, top-3, and recall@20 on a split."""
    sample = events[:max_events]
    hits1_s1, hits3_s1, recall20 = 0, 0, 0
    hits1_s2, hits3_s2 = 0, 0
    covered = 0

    for ev in sample:
        cands = s1.predict(ev["chip_key"], ev["chip_family"], ev["pin_key"], ev["pin_functions"])
        if not cands:
            continue
        covered += 1
        cands = rules.filter_and_annotate(ev["chip_key"], ev["pin_key"], cands)
        labels_s1 = [c["label"] for c in cands]
        target = ev["label"]

        if target in labels_s1[:1]:
            hits1_s1 += 1
        if target in labels_s1[:3]:
            hits3_s1 += 1
        if target in labels_s1[:20]:
            recall20 += 1

        if s2 and s2.model is not None and cands:
            h_emb = embedder.encode_design_hints(ev["hints"]) if embedder else None
            X = np.vstack([
                build_feature_vector(
                    stage1_candidate=c,
                    pin_functions=ev["pin_functions"],
                    net_attachments=ev["net_attachments"],
                    board_parts=ev["board_parts"],
                    hints=ev["hints"],
                    constraint_ok=c.get("constraints", {}).get("ok", True),
                    hint_embedding=h_emb,
                    candidate_embedding=embedder.candidate_desc_embs.get(c["label"]) if embedder else None,
                    profile_embedding=embedder.candidate_profiles.get(c["label"]) if embedder else None,
                )
                for c in cands
            ])
            reranked = s2.rerank(list(cands), X)
            labels_s2 = [c["label"] for c in reranked]
            if target in labels_s2[:1]:
                hits1_s2 += 1
            if target in labels_s2[:3]:
                hits3_s2 += 1

    denom = max(1, covered)
    res = {
        "evaluated_events": len(sample),
        "covered_events": covered,
        "coverage": round(covered / max(1, len(sample)), 4),
        "s1_top1": round(hits1_s1 / denom, 4),
        "s1_top3": round(hits3_s1 / denom, 4),
        "s1_recall20": round(recall20 / denom, 4),
    }
    if s2 and s2.model is not None:
        res["s2_top1"] = round(hits1_s2 / denom, 4)
        res["s2_top3"] = round(hits3_s2 / denom, 4)
    return res


def build_ranking_matrix(
    events: list[dict],
    s1: Stage1Model,
    rules: RulesEngine,
    embedder: HintEmbedder | None = None,
    max_events: int = 40000,
):
    if embedder:
        embedder.encode_texts([embedder.hints_to_text(ev.get("hints", [])) for ev in events[:max_events]])

    X_rows, y_rows, groups = [], [], []
    for ev in events[:max_events]:
        cands = s1.predict(ev["chip_key"], ev["chip_family"], ev["pin_key"], ev["pin_functions"])
        if not cands:
            continue
        cands = rules.filter_and_annotate(ev["chip_key"], ev["pin_key"], cands)
        if not cands:
            continue
        target = ev["label"]
        # Only include query groups that have at least one positive candidate in shortlist
        if not any(c["label"] == target for c in cands):
            continue
        h_emb = embedder.encode_design_hints(ev["hints"]) if embedder else None
        for c in cands:
            vec = build_feature_vector(
                stage1_candidate=c,
                pin_functions=ev["pin_functions"],
                net_attachments=ev["net_attachments"],
                board_parts=ev["board_parts"],
                hints=ev["hints"],
                constraint_ok=c.get("constraints", {}).get("ok", True),
                hint_embedding=h_emb,
                candidate_embedding=embedder.candidate_desc_embs.get(c["label"]) if embedder else None,
                profile_embedding=embedder.candidate_profiles.get(c["label"]) if embedder else None,
            )
            X_rows.append(vec)
            y_rows.append(1 if c["label"] == target else 0)
        groups.append(len(cands))

    if not X_rows:
        return np.empty((0, len(Stage2Reranker.FEATURE_NAMES)), dtype=np.float32), np.empty((0,), dtype=np.int32), []
    return np.vstack(X_rows), np.array(y_rows, dtype=np.int32), groups


def main():
    proc_dir = ROOT / "data" / "processed"
    with open(proc_dir / "events_train.pkl", "rb") as f:
        train_events = pickle.load(f)
    with open(proc_dir / "events_val.pkl", "rb") as f:
        val_events = pickle.load(f)

    with open(ROOT / "configs" / "stage1.yaml") as f:
        s1_cfg = yaml.safe_load(f)
    with open(ROOT / "configs" / "stage2.yaml") as f:
        s2_cfg = yaml.safe_load(f)

    rules = RulesEngine(ROOT / "knowledge" / "chips")

    # 1. Train Stage 1
    s1 = train_stage1(train_events, s1_cfg)
    models_dir = ROOT / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    s1.save(models_dir / "stage1.pkl")

    # 1b. Fit HintEmbedder on train split only
    logger.info("Fitting HintEmbedder on train split...")
    embedder = HintEmbedder()
    embedder.fit_profiles(train_events[:50000])
    embedder.save(models_dir / "hint_embedder.pkl")

    # 2. Build Stage 2 ranking datasets
    logger.info("Building Stage 2 ranking matrices...")
    X_tr, y_tr, g_tr = build_ranking_matrix(train_events, s1, rules, embedder=embedder, max_events=50000)
    X_va, y_va, g_va = build_ranking_matrix(val_events, s1, rules, embedder=embedder, max_events=10000)
    logger.info(f"Stage 2 matrices: train={len(g_tr)} groups ({len(y_tr)} rows), val={len(g_va)} groups ({len(y_va)} rows)")

    s2 = Stage2Reranker()
    if len(g_tr) >= 50 and len(g_va) >= 10:
        s2.train(X_tr, y_tr, g_tr, X_va, y_va, g_va, config=s2_cfg.get("model", {}))
        s2.save(models_dir / "stage2.pkl")
    else:
        logger.warning("Not enough ranking groups for Stage 2; skipping Stage 2")

    # 3. Evaluate on val
    val_metrics = evaluate_top_k(val_events, s1, s2 if s2.model else None, rules, embedder=embedder)
    logger.info(f"Validation metrics: {val_metrics}")

    with open(models_dir / "train_metrics.json", "w") as f:
        json.dump(val_metrics, f, indent=2)


if __name__ == "__main__":
    main()

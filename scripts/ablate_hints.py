#!/usr/bin/env python3
"""
Ablation on the VALIDATION split only (the frozen test set is never touched):
does replacing MiniLM hint embeddings with a deterministic hashed n-gram embedding (or dropping hints) change accuracy?

Same Stage 1 model, same train events (first 50k), same val slice (first 5,000 events) as scripts/train_models.py.
"""
from __future__ import annotations

import json
import logging
import pickle
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

from train_models import build_ranking_matrix, evaluate_top_k  # noqa: E402

from pinpointer.features.hashed_hints import HashedHintEmbedder  # noqa: E402
from pinpointer.rules.engine import RulesEngine  # noqa: E402
from pinpointer.stage1.shortlist import Stage1Model  # noqa: E402
from pinpointer.stage2.reranker import Stage2Reranker  # noqa: E402

logging.basicConfig(level=logging.WARNING)


def run(name, embedder, train, val, s1, rules, s2_cfg):
    t0 = time.time()
    if embedder is not None:
        embedder.fit_profiles(train[:50000])
    X_tr, y_tr, g_tr = build_ranking_matrix(train, s1, rules, embedder=embedder, max_events=50000)
    X_va, y_va, g_va = build_ranking_matrix(val, s1, rules, embedder=embedder, max_events=10000)
    s2 = Stage2Reranker()
    s2.train(X_tr, y_tr, g_tr, X_va, y_va, g_va, config=s2_cfg.get("model", {}))
    m = evaluate_top_k(val, s1, s2, rules, embedder=embedder)
    m["variant"] = name
    m["seconds"] = round(time.time() - t0)
    print(json.dumps(m), flush=True)
    return m


def main():
    proc = ROOT / "data" / "processed"
    train = pickle.load(open(proc / "events_train.pkl", "rb"))
    val = pickle.load(open(proc / "events_val.pkl", "rb"))
    s1 = Stage1Model.load(ROOT / "models" / "stage1.pkl")
    rules = RulesEngine(ROOT / "knowledge" / "chips")
    s2_cfg = yaml.safe_load(open(ROOT / "configs" / "stage2.yaml"))
    base = json.load(open(ROOT / "models" / "train_metrics.json"))
    print(json.dumps({"variant": "minilm (shipped v1, from train_metrics.json)", **base}), flush=True)
    out = [run("no_hints", None, train, val, s1, rules, s2_cfg),
           run("hashed_ngram_v1", HashedHintEmbedder(), train, val, s1, rules, s2_cfg)]
    json.dump({"minilm_v1": base, "variants": out}, open(ROOT / "models" / "ablation_hints_val.json", "w"), indent=2)


if __name__ == "__main__":
    main()

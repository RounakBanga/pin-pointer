#!/usr/bin/env python3
"""
Model v2 for the native (C++) engine: same Stage 1 as v1, Stage 2 trained WITHOUT name-hint features
(the validation ablation showed MiniLM hints add no measurable accuracy: models/ablation_hints_val.json),
exported as one portable JSON bundle (models/v2/pinpointer-model-v2.json).

Only the train and validation splits are read here. The frozen test set is evaluated separately, once.
"""
from __future__ import annotations

import json
import logging
import pickle
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

from train_models import build_ranking_matrix, evaluate_top_k  # noqa: E402

from pinpointer.export.export_model import export_model  # noqa: E402
from pinpointer.rules.engine import RulesEngine  # noqa: E402
from pinpointer.stage1.shortlist import Stage1Model  # noqa: E402
from pinpointer.stage2.reranker import Stage2Reranker  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def main():
    proc = ROOT / "data" / "processed"
    train = pickle.load(open(proc / "events_train.pkl", "rb"))
    val = pickle.load(open(proc / "events_val.pkl", "rb"))
    s1 = Stage1Model.load(ROOT / "models" / "stage1.pkl")
    rules = RulesEngine(ROOT / "knowledge" / "chips")
    s2_cfg = yaml.safe_load(open(ROOT / "configs" / "stage2.yaml"))

    X_tr, y_tr, g_tr = build_ranking_matrix(train, s1, rules, embedder=None, max_events=50000)
    X_va, y_va, g_va = build_ranking_matrix(val, s1, rules, embedder=None, max_events=10000)
    s2 = Stage2Reranker()
    s2.train(X_tr, y_tr, g_tr, X_va, y_va, g_va, config=s2_cfg.get("model", {}))

    out = ROOT / "models" / "v2"
    out.mkdir(parents=True, exist_ok=True)
    s2.save(out / "stage2.pkl")
    metrics = evaluate_top_k(val, s1, s2, rules, embedder=None)
    json.dump(metrics, open(out / "val_metrics.json", "w"), indent=2)
    print(json.dumps(metrics), flush=True)

    path = export_model(ROOT, out / "pinpointer-model-v2.json", s1, s2, None, name="pinpointer-v2-nohints")
    print("exported", path, path.stat().st_size, "bytes", flush=True)


if __name__ == "__main__":
    main()

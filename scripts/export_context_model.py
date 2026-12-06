#!/usr/bin/env python3
"""
Write the native model bundle of the cross-pin context ranker (candidate B, frozen in models/v3-context-removal/):
Stage 1 tables of models/stage1.pkl, the frozen LightGBM ranker and its context vocabulary, anchors, rules, filters.

  export_context_model.py   ->   models/v3/pinpointer-model-v3.json
"""
import hashlib
import json
import sys
from pathlib import Path

import lightgbm as lgb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pinpointer.export.export_model import export_model  # noqa: E402
from pinpointer.stage1.shortlist import Stage1Model  # noqa: E402
from pinpointer.stage2.reranker import Stage2Reranker  # noqa: E402


def load_ranker(directory: Path) -> tuple[Stage2Reranker, list[str]]:
    for line in (directory / "SHA256").read_text().splitlines():     # the frozen files must be the ones that were scored
        digest, name = line.split()
        assert hashlib.sha256((directory / name).read_bytes()).hexdigest() == digest, f"{name} changed since it was frozen"
    s2 = Stage2Reranker()
    s2.model = lgb.Booster(model_file=str(directory / "ranker.txt"))
    return s2, json.loads((directory / "vocab.json").read_text())


def main():
    s1 = Stage1Model.load(ROOT / "models" / "stage1.pkl")
    s2, vocab = load_ranker(ROOT / "models" / "v3-context-removal")
    out = export_model(ROOT, ROOT / "models" / "v3" / "pinpointer-model-v3.json", s1, s2, None,
                       name="pinpointer-v3-context", context_vocab=vocab)
    print("wrote", out, out.stat().st_size, "bytes;", s2.model.num_trees(), "trees;", s2.model.num_feature(), "features")


if __name__ == "__main__":
    main()

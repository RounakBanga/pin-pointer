"""Skip markers for tests that need files the repository does not ship (see REPRODUCE.md)."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

needs_models = pytest.mark.skipif(not (ROOT / "models" / "stage1.pkl").exists(),
                                  reason="needs the trained models (scripts/train_models.py)")


def needs_corpus(sheets: int):
    have = len(list((ROOT / "data" / "raw").glob("*.kicad_sch")))
    return pytest.mark.skipif(have < sheets, reason=f"needs {sheets} schematics in data/raw (scripts/ingest.py)")

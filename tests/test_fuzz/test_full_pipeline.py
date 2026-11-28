"""
CI fuzz test — lightweight version of scripts/fuzz_all.py.

Runs on 50 raw schematics (or all demo files if data/raw/ is absent).
Covers: parser, inference, omission detector, SVG cache.
Intended to run in GitHub Actions where data/raw/ is excluded from git,
so it falls back gracefully to the 6 demo files.
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

DATA_RAW = ROOT / "data" / "raw"
DEMO_DIR = ROOT / "demo"  # demo/ at repo root

N_PARSER = 50
N_INFER = 20
SEED = 42


@pytest.fixture(scope="module")
def all_schematics() -> list[Path]:
    if DATA_RAW.exists():
        files = sorted(DATA_RAW.glob("*.kicad_sch"))
    else:
        files = sorted(DEMO_DIR.glob("*.kicad_sch"))
    assert files, "No .kicad_sch files found — check data/raw/ or demo/"
    return files


@pytest.fixture(scope="module")
def parser_sample(all_schematics) -> list[Path]:
    rng = random.Random(SEED)
    return rng.sample(all_schematics, min(N_PARSER, len(all_schematics)))


@pytest.fixture(scope="module")
def infer_sample(all_schematics) -> list[Path]:
    rng = random.Random(SEED + 1)
    return rng.sample(all_schematics, min(N_INFER, len(all_schematics)))


@pytest.fixture(scope="module")
def engine():
    from pinpointer.service.engine import PinPointerEngine
    eng = PinPointerEngine(ROOT)
    eng.load_models()
    return eng


# ---------------------------------------------------------------------------
# A — Parser must not crash on any schematic
# ---------------------------------------------------------------------------

def test_parser_no_crash(parser_sample):
    from pinpointer.parse import parse_schematic

    errors = []
    for f in parser_sample:
        try:
            content = f.read_text(encoding="utf-8", errors="replace")
            design = parse_schematic(content, file_name=f.name)
            assert hasattr(design, "parts"), f"{f.name}: design missing .parts"
        except Exception as exc:
            errors.append(f"{f.name}: {exc}")

    assert not errors, f"Parser crashed on {len(errors)} files:\n" + "\n".join(errors[:5])


# ---------------------------------------------------------------------------
# C — Inference: schema checks on suggest output
# ---------------------------------------------------------------------------

@pytest.mark.skipif(
    not (ROOT / "models" / "stage1.pkl").exists(),
    reason="Stage 1 model not present",
)
def test_inference_schema(infer_sample, engine):
    from pinpointer.parse import parse_schematic
    from pinpointer.service.engine import collect_chip_pin_attachments

    errors = []
    checked = 0
    for f in infer_sample:
        try:
            content = f.read_text(encoding="utf-8", errors="replace")
            design = parse_schematic(content, file_name=f.name)
            chips_info = collect_chip_pin_attachments(design, engine.anchors)
            for chip_ref, chip in chips_info.items():
                for pin_info in chip["pins"][:2]:
                    result = engine.suggest_for_pin(
                        design, chips_info, chip_ref,
                        pin_info.get("pin_key") or pin_info.get("name", ""),
                    )
                    assert "top3" in result
                    assert "flags" in result
                    for cand in result["top3"]:
                        p = cand["seen_in"]["fraction"]
                        assert 0.0 <= p <= 1.0, f"p_seen {p} out of [0,1]"
                    checked += 1
        except Exception as exc:
            errors.append(f"{f.name}: {exc}")

    assert not errors, f"Inference errors on {len(errors)} files:\n" + "\n".join(errors[:5])
    # At least some suggest calls ran
    assert checked > 0, "No suggest calls executed — check anchor config"


# ---------------------------------------------------------------------------
# E — Omission detector must not crash
# ---------------------------------------------------------------------------

@pytest.mark.skipif(
    not (ROOT / "models" / "stage1.pkl").exists(),
    reason="Stage 1 model not present",
)
def test_omission_detector(infer_sample, engine):
    from pinpointer.omission.detector import detect_omissions
    from pinpointer.parse import parse_schematic
    from pinpointer.service.engine import collect_chip_pin_attachments

    errors = []
    for f in infer_sample:
        try:
            content = f.read_text(encoding="utf-8", errors="replace")
            design = parse_schematic(content, file_name=f.name)
            chips_info = collect_chip_pin_attachments(design, engine.anchors)
            for chip in chips_info.values():
                flags = detect_omissions(
                    chip_key=chip["chip_key"],
                    chip_ref=chip["chip_ref"],
                    pin_attachments=chip["attachments_by_pin"],
                    rules_engine=engine.rules,
                    stage1_model=engine.stage1,
                )
                assert isinstance(flags, list)
                for fl in flags:
                    assert "pin" in fl, f"flag missing 'pin': {fl}"
        except Exception as exc:
            errors.append(f"{f.name}: {exc}")

    assert not errors, "Omission detector errors:\n" + "\n".join(errors[:5])


# ---------------------------------------------------------------------------
# F — SVG cache: store then retrieve
# ---------------------------------------------------------------------------

def test_svg_cache_roundtrip():
    from pinpointer.service.engine import get_cached_svg, store_svg_cache

    content = "<fake_sch_content_12345>"
    fake_svg = "<svg>test</svg>"
    store_svg_cache(content, fake_svg)
    cached = get_cached_svg(content)
    assert cached == fake_svg, "SVG cache roundtrip failed"


# ---------------------------------------------------------------------------
# G — Warm suggest latency p95 < 30 ms
# ---------------------------------------------------------------------------

@pytest.mark.skipif(
    not (ROOT / "models" / "stage1.pkl").exists(),
    reason="Stage 1 model not present",
)
def test_suggest_latency(infer_sample, engine):
    import time

    from pinpointer.parse import parse_schematic
    from pinpointer.service.engine import collect_chip_pin_attachments

    lats = []
    for f in infer_sample[:10]:
        try:
            content = f.read_text(encoding="utf-8", errors="replace")
            design = parse_schematic(content, file_name=f.name)
            chips_info = collect_chip_pin_attachments(design, engine.anchors)
            for chip_ref, chip in chips_info.items():
                for pin_info in chip["pins"][:2]:
                    t0 = time.perf_counter()
                    engine.suggest_for_pin(design, chips_info, chip_ref,
                                           pin_info.get("pin_key") or pin_info.get("name", ""))
                    lats.append((time.perf_counter() - t0) * 1000)
        except Exception:
            pass

    if not lats:
        pytest.skip("No suggest calls executed")

    p95 = sorted(lats)[int(len(lats) * 0.95)]
    assert p95 < 30.0, f"Warm suggest p95={p95:.1f}ms ≥ 30ms regression threshold"

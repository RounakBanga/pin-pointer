"""Hashed name-hint embedding and the portable model bundle (consumed by the native C++ engine)."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import numpy as np

from pinpointer.export.export_model import FORMAT, VERSION, build_bundle
from pinpointer.features.hashed_hints import DIM, HashedHintEmbedder, _fnv1a, embed_text
from pinpointer.stage1.shortlist import Stage1Model

ROOT = Path(__file__).resolve().parents[2]


def test_fnv1a_known_vectors():
    # reference values of 32-bit FNV-1a
    assert _fnv1a(b"") == 2166136261
    assert _fnv1a(b"a") == 0xE40C292C
    assert _fnv1a(b"abc") == 0x1A47E90B


def test_embedding_is_deterministic_normalised_and_case_insensitive():
    v = embed_text("ESP32 audio player")
    assert v.shape == (DIM,)
    assert abs(float(v @ v) - 1.0) < 1e-12
    assert np.array_equal(v, embed_text("esp32 AUDIO player"))
    assert not embed_text("").any()
    assert not embed_text("  --  ").any()  # no word characters -> zero vector


def test_hints_to_text_drops_autonames_and_dedups():
    emb = HashedHintEmbedder()
    text = emb.hints_to_text([
        {"kind": "filename", "text": "my_audio-board.kicad_sch"},
        {"kind": "net_label", "text": "Net-(U1-Pad3)"},
        {"kind": "title", "text": "Same"}, {"kind": "comment", "text": "SAME"},
    ])
    assert text == "my audio board | Same"


def test_bundle_is_json_and_preserves_stage1_order():
    s1 = Stage1Model(shortlist_size=5, n_min=1, n_abstain=1)
    for label, n in [("capacitor:bypass_to_gnd:100nF-1µF", 3), ("resistor:pullup:4.7k-10k", 3), ("switch:user_button", 2)]:
        for i in range(n):
            s1.add_observation(f"d{i}", "ESP32-WROOM-32", "ESP32", "EN", ["reset_enable"], label)
    for i in range(3):
        s1.add_denominator("ESP32-WROOM-32", "ESP32", "EN", ["reset_enable"])

    bundle = json.loads(json.dumps(build_bundle(ROOT, s1, None, None, name="t")))
    assert bundle["format"] == FORMAT and bundle["version"] == VERSION
    row = bundle["stage1"]["tables"]["chip_pin"][0]
    assert row[:2] == ["ESP32-WROOM-32", "EN"] and row[3] == 3
    # most_common() order (ties keep insertion order) must survive the export: ties are broken by it
    assert [lbl for lbl, _ in row[2]] == [lbl for lbl, _ in Counter({
        "capacitor:bypass_to_gnd:100nF-1µF": 3, "resistor:pullup:4.7k-10k": 3, "switch:user_button": 2}).most_common()]
    assert bundle["stage2"]["lightgbm"] is None
    assert {c["key"] for c in bundle["anchors"]["chips"]} >= {"ESP32-WROOM-32", "RP2040", "AMS1117"}
    assert any(r["chip_key"] == "ESP32-WROOM-32" for r in bundle["rules"])

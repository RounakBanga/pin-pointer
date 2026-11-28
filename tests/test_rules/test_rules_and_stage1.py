"""Unit tests for Stage 1, Stage 2, Rules, and Omission Detector."""
from pathlib import Path

from pinpointer.omission.detector import detect_omissions
from pinpointer.rules.engine import RulesEngine
from pinpointer.stage1.shortlist import Stage1Model


def test_rules_and_omissions():
    rules = RulesEngine(Path(__file__).resolve().parents[2] / "knowledge" / "chips")
    assert "ESP32-WROOM-32" in rules.chips

    # Input-only pin should filter out driving indicator/clock loads
    cands = [
        {"label": "led:indicator", "p_seen": 0.3, "n_support": 50},
        {"label": "sensor:peripheral", "p_seen": 0.2, "n_support": 40},
    ]
    filtered = rules.filter_and_annotate("ESP32-WROOM-32", "GPIO34", cands)
    assert len(filtered) == 1
    assert filtered[0]["label"] == "sensor:peripheral"
    assert any("input-only" in n for n in filtered[0]["constraints"]["notes"])

    # Omission detection on ESP32 missing EN pull-up
    flags = detect_omissions(
        chip_key="ESP32-WROOM-32",
        chip_ref="U1",
        pin_attachments={"GPIO25": ["INMP441:peripheral"]},
        rules_engine=rules,
    )
    en_flags = [f for f in flags if f["pin"] == "EN"]
    assert len(en_flags) >= 1


def test_stage1_backoff():
    s1 = Stage1Model(shortlist_size=5, n_min=2, n_abstain=2)
    for i in range(5):
        s1.add_denominator("ESP32-WROOM-32", "ESP32", "EN", ["reset_enable"])
        s1.add_observation(f"d{i}", "ESP32-WROOM-32", "ESP32", "EN", ["reset_enable"], "resistor:pullup:4.7k-10k")
    preds = s1.predict("ESP32-WROOM-32", "ESP32", "EN", ["reset_enable"])
    assert len(preds) == 1
    assert preds[0]["label"] == "resistor:pullup:4.7k-10k"
    assert preds[0]["p_seen"] == 1.0

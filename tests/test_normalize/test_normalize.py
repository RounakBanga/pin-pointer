"""Unit tests for value normalisation, family detection, and hide-event leakage guards."""
from pathlib import Path

from pinpointer.examples.hide_events import extract_design_attachments, mask_hints_for_part
from pinpointer.normalize import detect_family, get_value_bucket, is_stoplist, normalize_value
from pinpointer.normalize.anchors import AnchorRegistry
from pinpointer.parse import parse_schematic
from tests.test_parse.test_parser import SAMPLE_SCH


def test_resistor_and_cap_normalisation():
    assert normalize_value("10K", "resistor") == "10 kΩ"
    assert normalize_value("4k7", "resistor") == "4.7 kΩ"
    assert normalize_value("4R7", "resistor") == "4.7 Ω"
    assert normalize_value("0.1uF", "capacitor") == "100 nF"
    assert normalize_value("100n", "capacitor") == "100 nF"
    assert normalize_value("10uF 16V X7R", "capacitor") == "10 µF"
    assert get_value_bucket("10k", "resistor") == "4.7k-10k"
    assert get_value_bucket("100nF", "capacitor") == "100nF-1µF"


def test_family_and_stoplist():
    assert detect_family("R1", "Device:R", "10k") == "resistor"
    assert detect_family("C4", "Device:C", "100nF") == "capacitor"
    assert detect_family("U1", "RF_Module:ESP32-WROOM-32", "ESP32-WROOM-32") == "ic"
    assert is_stoplist("TP1", "test_point")
    assert is_stoplist("MH1", "mounting_hole")
    assert not is_stoplist("U1", "ic")


def test_leakage_guard():
    hints = [
        {"kind": "filename", "text": "audio_inmp441.kicad_sch"},
        {"kind": "net_label", "text": "Net-(U2-Pad1)"},
        {"kind": "comment", "text": "Uses INMP441 microphone"},
    ]
    masked = mask_hints_for_part(hints, hidden_ref="U2", hidden_value="INMP441", hidden_lib_id="Sensor_Audio:INMP441")
    texts = [h["text"] for h in masked]
    assert not any("Net-(U2" in t for t in texts)
    assert all("INMP441" not in t.upper() for t in texts)


def test_hide_event_extraction():
    design = parse_schematic(SAMPLE_SCH, design_uid="test1", file_name="audio_parser.kicad_sch")
    anchors = AnchorRegistry(Path(__file__).resolve().parents[2] / "configs" / "anchors.yaml")
    events = extract_design_attachments(design, anchors)
    assert len(events) >= 1
    en_event = next(e for e in events if e["pin_key"] == "EN")
    assert en_event["chip_key"] == "ESP32-WROOM-32"
    assert en_event["label"] == "resistor:pullup:4.7k-10k"

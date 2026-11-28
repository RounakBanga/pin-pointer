"""API contract tests for FastAPI inference service."""
from pathlib import Path

from fastapi.testclient import TestClient

from pinpointer.service.app import create_app
from pinpointer.stage1.shortlist import Stage1Model
from tests.test_parse.test_parser import SAMPLE_SCH


def test_api_end_to_end(tmp_path):
    app = create_app()
    state = app.state.pinpointer

    # Inject a tiny Stage 1 model for testing
    s1 = Stage1Model(shortlist_size=5, n_min=2, n_abstain=2)
    for i in range(5):
        s1.add_denominator("ESP32-WROOM-32", "ESP32", "GPIO25", ["gpio", "dac", "adc", "i2s_routable"])
        s1.add_observation(f"d{i}", "ESP32-WROOM-32", "ESP32", "GPIO25", ["gpio", "dac", "adc", "i2s_routable"], "INMP441:peripheral")
    state.stage1 = s1

    client = TestClient(app)
    assert client.get("/health").status_code == 200

    sch_file = tmp_path / "audio_parser.kicad_sch"
    sch_file.write_text(SAMPLE_SCH)

    res = client.post("/designs/load-path", json={"path": str(sch_file)})
    assert res.status_code == 200
    did = res.json()["design_id"]

    pins_res = client.get(f"/designs/{did}/pins")
    assert pins_res.status_code == 200
    chips = pins_res.json()["chips"]
    assert len(chips) == 1
    assert chips[0]["chip_ref"] == "U1"

    sug_res = client.post("/suggest", json={"design_id": did, "chip_ref": "U1", "pin": "IO25"})
    assert sug_res.status_code == 200
    body = sug_res.json()
    assert not body["abstain"]
    assert body["top3"][0]["label"]["raw"] == "INMP441:peripheral"

    flags_res = client.get(f"/designs/{did}/flags")
    assert flags_res.status_code == 200

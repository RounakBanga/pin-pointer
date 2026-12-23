"""Tests for KiCad demo validity, scripting console bridge, and /active API."""
from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from pinpointer.kicad.scripting_console_plugin import (
    flags,
    install_kicad_plugin,
    suggest,
)
from pinpointer.service.app import create_app
from tests._data import needs_models

ROOT = Path(__file__).resolve().parents[2]
DEMO_DIR = ROOT / "demo"


def test_demo_schematics_export_cleanly_in_kicad_cli(tmp_path: Path):
    """Every demo .kicad_sch (including esp32 + power.kicad_sch) must load without missing sheets."""
    assert (DEMO_DIR / "power.kicad_sch").exists()
    for sch in sorted(DEMO_DIR.glob("*.kicad_sch")):
        out = tmp_path / f"{sch.stem}.net"
        proc = subprocess.run(
            ["kicad-cli", "sch", "export", "netlist", "-o", str(out), str(sch)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert proc.returncode == 0, f"{sch.name} failed kicad-cli: {proc.stderr}"


@needs_models
def test_scripting_console_plugin_suggest_flags_and_install(tmp_path: Path):
    sch = DEMO_DIR / "esp32_wroom_32_67c7c4b729df48c2.kicad_sch"

    overview = suggest(None, None, sch, server_url="http://127.0.0.1:59999")
    assert overview["design"]["file"] == sch.name
    assert len(overview["chips"]) >= 1

    first_chip = overview["chips"][0]
    pin_res = suggest(first_chip["chip_ref"], first_chip["pins"][0], sch, server_url="http://127.0.0.1:59999")
    assert pin_res["target"]["chip_ref"] == first_chip["chip_ref"]
    assert "top3" in pin_res

    fl = flags(sch, server_url="http://127.0.0.1:59999")
    assert isinstance(fl, list)

    installed = install_kicad_plugin(extra_dirs=[tmp_path])
    assert len(installed) == 1
    assert installed[0].exists()

    spec = importlib.util.spec_from_file_location("pinpointer_kicad", installed[0])
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert hasattr(mod, "suggest") and hasattr(mod, "apply") and hasattr(mod, "flags")


def test_service_active_endpoint():
    app = create_app()
    client = TestClient(app)

    r_empty = client.get("/active")
    assert r_empty.status_code == 404

    sch = DEMO_DIR / "esp32_wroom_32_67c7c4b729df48c2.kicad_sch"
    r_load = client.post("/designs/load-path", json={"path": str(sch)})
    assert r_load.status_code == 200

    r_active = client.get("/active")
    assert r_active.status_code == 200
    body = r_active.json()
    assert body["file_name"] == sch.name
    assert body["source_path"] == str(sch)

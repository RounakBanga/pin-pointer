"""Tests for interactive KiCad schematic editor primitives (wires, symbols, power, labels, delete)."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from pinpointer.kicad.editor import (
    add_junction,
    add_label,
    add_no_connect,
    add_power_port,
    add_text,
    add_wire,
    create_blank_schematic,
    delete_item_near,
    place_symbol,
    search_installed_symbols,
)
from pinpointer.kicad.writer import restore_backup


def test_editor_full_workflow_and_undo(tmp_path):
    sch = tmp_path / "board.kicad_sch"
    create_blank_schematic(sch)
    assert sch.exists()
    orig = sch.read_bytes()

    # Wire (orthogonal L-route)
    r_wire = add_wire(sch, 100.0, 100.0, 120.0, 110.0)
    assert r_wire.applied
    assert "(wire " in sch.read_text()

    # Junction, No-connect, Label, Text
    assert add_junction(sch, 120.0, 100.0).applied
    assert add_no_connect(sch, 125.0, 100.0).applied
    assert add_label(sch, 120.0, 110.0, "SDA", global_label=True).applied
    assert add_text(sch, 90.0, 90.0, "Test Note").applied

    # Delete wire near (110, 100)
    r_del = delete_item_near(sch, 110.0, 100.0)
    assert r_del.applied
    assert "Deleted wire" in r_del.message

    # Undo back to blank
    restore_backup(sch, Path(r_wire.backup_path))
    assert sch.read_bytes() == orig


@pytest.mark.skipif(
    not Path("/usr/share/kicad/symbols/Device.kicad_sym").exists(),
    reason="KiCad symbol libraries not installed",
)
def test_place_symbol_and_power_kicad_netlist(tmp_path):
    sch = tmp_path / "blank.kicad_sch"
    create_blank_schematic(sch)

    matches = search_installed_symbols("AMS1117-3.3", limit=10)
    assert matches, "Expected AMS1117-3.3 in installed KiCad libraries"
    lib, sym, spath = matches[0]

    r1 = place_symbol(sch, 100.0, 100.0, lib, sym, spath)
    assert r1.applied and r1.new_refs

    r2 = add_power_port(sch, 100.0, 130.0, "GND")
    assert r2.applied

    # Verify KiCad 10 CLI accepts the resulting schematic
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    env.pop("DISPLAY", None)
    net_out = tmp_path / "out.net"
    res = subprocess.run(
        ["kicad-cli", "sch", "export", "netlist", "-o", str(net_out), str(sch)],
        capture_output=True,
        text=True,
        timeout=20,
        env=env,
    )
    assert res.returncode == 0, res.stderr

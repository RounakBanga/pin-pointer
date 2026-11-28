"""Automated GUI test verifying clicking a suggested CardRow modifies the .kicad_sch file and Ctrl+Z undoes it."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import shutil
import sys

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from pinpointer.desktop.card import CardRow
from pinpointer.desktop.main_window import PinPointerWindow


def test_click_suggestion_row_applies_and_undoes(tmp_path):
    app = QApplication.instance() or QApplication(sys.argv)
    work = tmp_path / "sample.kicad_sch"
    shutil.copy2("demo/sample_esp32_audio.kicad_sch", work)
    orig_bytes = work.read_bytes()

    win = PinPointerWindow(schematic_path=work)
    win.engine.load_models()
    win._on_models_loaded()
    win.show()
    win.load_file(work)

    # load_file is always async now — spin processEvents until chips_info populated
    import time as _time
    deadline = _time.monotonic() + 30.0
    while not win.chips_info and _time.monotonic() < deadline:
        app.processEvents()
        _time.sleep(0.05)
    app.processEvents()

    u1_en = next(p for p in win.chips_info["U1"]["pins"] if p["pin_key"] == "EN")
    vp_pt = win.canvas.mapFromScene(u1_en["x"], u1_en["y"])
    g_pt = win.canvas.viewport().mapToGlobal(vp_pt)
    win._show_card_for_pin("U1", u1_en, g_pt)
    app.processEvents()

    assert win.card.isVisible()
    rows = win.card.findChildren(CardRow)
    assert len(rows) == 3

    # Simulate real mouse click on row 0
    QTest.mouseClick(rows[0], Qt.LeftButton)
    app.processEvents()

    assert work.read_bytes() != orig_bytes, "Clicking suggestion row did not modify .kicad_sch!"
    assert len(win._undo_stack) == 1

    # Undo restores byte-identical original
    win._undo_last()
    app.processEvents()
    assert work.read_bytes() == orig_bytes


def test_standalone_editor_tools_wire_power_label_and_undo(tmp_path):
    """Verify standalone schematic editor tools (wire, power, label, junction, undo) work in MainWindow."""
    app = QApplication.instance() or QApplication(sys.argv)
    work = tmp_path / "blank.kicad_sch"
    from pinpointer.kicad.editor import create_blank_schematic

    create_blank_schematic(work)
    win = PinPointerWindow(schematic_path=work)
    win.current_path = work

    assert not bool(win.windowFlags() & Qt.WindowStaysOnTopHint)
    assert set(["select", "wire", "symbol", "power", "label", "junction", "noconnect", "delete"]).issubset(
        win._tool_actions.keys()
    )

    win._on_wire_completed(100.0, 100.0, 125.4, 112.7)
    assert "(wire " in work.read_text(encoding="utf-8")
    assert len(win._undo_stack) == 1

    win._tool_mode = "power"
    win._selected_power_rail = "GND"
    win._on_tool_clicked(125.4, 112.7)
    assert '"power:GND"' in work.read_text(encoding="utf-8")
    assert len(win._undo_stack) == 2

    win._tool_mode = "label"
    win._selected_label_text = "SDA"
    win._on_tool_clicked(100.0, 100.0)
    assert '"SDA"' in work.read_text(encoding="utf-8")
    assert len(win._undo_stack) == 3

    win._undo_last()
    app.processEvents()
    assert len(win._undo_stack) == 2
    win.close()

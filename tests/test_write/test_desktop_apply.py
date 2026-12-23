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
from tests._data import needs_models


@needs_models
def test_click_suggestion_row_applies_and_undoes(tmp_path):
    app = QApplication.instance() or QApplication(sys.argv)
    work = tmp_path / "sample.kicad_sch"
    shutil.copy2("demo/sample_esp32_audio.kicad_sch", work)
    orig_bytes = work.read_bytes()

    win = PinPointerWindow(schematic_path=work, live=False)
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

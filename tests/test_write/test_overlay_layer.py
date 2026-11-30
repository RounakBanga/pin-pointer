"""Tests for KiCad overlay layer features: MRU discovery, clipboard S-expr snippet, compact rail mode."""
from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from pinpointer.desktop.main_window import PinPointerWindow
from pinpointer.kicad.writer import build_kicad_clipboard_snippet, validate_clipboard_payload


def test_kicad_clipboard_snippet_generation():
    for lbl, expected_lib in [
        ("resistor:pullup:4.7k-10k", '"Device:R"'),
        ("capacitor:bypass_to_gnd:100nF-1uF", '"Device:C"'),
        ("AMS1117-3.3:regulator:generic", '"Regulator_Linear:AMS1117-3.3"'),
    ]:
        snip = build_kicad_clipboard_snippet(lbl)
        assert snip.startswith("(lib_symbols"), "KiCad paste takes bare forms, never a (kicad_sch ...) file"
        assert expected_lib in snip
        assert validate_clipboard_payload(snip) == (True, "")


def test_overlay_compact_rail_and_always_on_top():
    _app = QApplication.instance() or QApplication(sys.argv)
    win = PinPointerWindow(always_on_top=True, compact=True)
    assert bool(win.windowFlags() & Qt.WindowStaysOnTopHint)
    assert win._compact_mode is True
    assert win.canvas.isVisible() is False

    win.set_compact_mode(False)
    assert win._compact_mode is False
    win.close()

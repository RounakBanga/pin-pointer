"""End-to-end tests of live hover over real KiCad, driven by real KiCad screenshots.

KiCad itself is replaced by injected seams (window / canvas grab / pointer); everything else
(registration, view-change detection, hit-testing, signals, card lifecycle) is the real code.
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import shutil
import sys
import time
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from pinpointer.kicad.live_sync import KicadWindow
from pinpointer.parse import parse_schematic
from pinpointer.service.engine import PinPointerEngine, collect_chip_pin_attachments, export_kicad_svg

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "tests" / "data"
DEMO = ROOT / "demo" / "esp32_wroom_32_67c7c4b729df48c2.kicad_sch"


def _gray(name: str) -> np.ndarray:
    return np.asarray(Image.open(DATA / name).convert("L"))


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture(scope="module")
def design():
    text = DEMO.read_text(encoding="utf-8", errors="replace")
    svg = export_kicad_svg(text)
    if not svg:
        pytest.skip("kicad-cli not available")
    chips = collect_chip_pin_attachments(parse_schematic(text, file_name=DEMO.name), PinPointerEngine(ROOT).anchors)
    return svg, list(chips.values())


def _spin(app, secs=0.0, until=None, timeout=60.0):
    t0 = time.time()
    while time.time() - t0 < (timeout if until else secs):
        app.processEvents()
        if until and until():
            return True
        time.sleep(0.01)
    return until() if until else True


class FakeKicad:
    """Stands in for the KiCad window: serves a canvas screenshot and a pointer position."""

    def __init__(self, frame: np.ndarray):
        self.pointer = (-1, -1)
        self.set_frame(frame)

    def set_frame(self, frame: np.ndarray) -> None:
        self.frame = frame
        h, w = frame.shape
        self.win = KicadWindow(wid=1, x=0, y=0, w=w, h=h, canvas=(0, 0, w, h))

    def window(self, prev):
        return self.win if prev is None or prev != self.win else prev

    def grab(self):
        return self.frame.copy()

    def point(self):
        return self.pointer


def _make_live(qapp, design, fake):
    from pinpointer.desktop.live import LiveSync

    svg, chips = design
    live = LiveSync(window_fn=fake.window, grab_fn=fake.grab, pointer_fn=fake.point, badge=False)
    events: list[tuple] = []
    live.hovered.connect(lambda c, p, pos: events.append(("hover", c, p["pin_key"])))
    live.left.connect(lambda: events.append(("left",)))
    live.set_design(svg, chips)
    live.start()
    return live, events


def test_live_hover_follows_zoom_and_pan(qapp, design):
    fake = FakeKicad(_gray("kicad_canvas_full.png"))
    live, events = _make_live(qapp, design, fake)
    try:
        t0 = time.time()
        assert _spin(qapp, until=lambda: live.state == "live", timeout=40), "never aligned on full-sheet view"
        assert time.time() - t0 < 25
        assert live._T.score > 0.6

        # pointer on the tip of pin 10 (GPIO25) at the right of the ESP32 symbol
        fake.pointer = (1060, 415)
        assert _spin(qapp, until=lambda: ("hover", "U5", "GPIO25") in events, timeout=5), events
        # ... then away from every pin: card must be dismissed
        fake.pointer = (300, 700)
        assert _spin(qapp, until=lambda: ("left",) in events, timeout=5), events

        # user zooms in: different canvas size + image -> must re-align and hover correctly again
        events.clear()
        fake.set_frame(_gray("kicad_canvas_zoom.png"))
        fake.pointer = (-1, -1)
        assert _spin(qapp, until=lambda: live.state == "calibrating", timeout=10)
        t1 = time.time()
        assert _spin(qapp, until=lambda: live.state == "live", timeout=40), "never re-aligned after zoom"
        assert time.time() - t1 < 20
        fake.pointer = (136, 275)  # tip of pin 17 (SHD/SD2), exactly where the user's crosshair was
        assert _spin(qapp, until=lambda: any(e[0] == "hover" for e in events), timeout=5), events
        assert ("hover", "U5", "SHD/SD2") in events, events
    finally:
        live.stop()


def test_hover_requires_being_on_a_pin(qapp, design):
    fake = FakeKicad(_gray("kicad_canvas_full.png"))
    live, events = _make_live(qapp, design, fake)
    try:
        assert _spin(qapp, until=lambda: live.state == "live", timeout=40)
        fake.pointer = (200, 200)  # empty canvas
        _spin(qapp, secs=0.6)
        assert not [e for e in events if e[0] == "hover"]
    finally:
        live.stop()


def test_card_lifecycle_and_click(qapp, tmp_path, monkeypatch):
    """Card appears on hover, survives the pointer travelling to it, hides when away, click copies."""
    import pinpointer.desktop.main_window as mw
    from pinpointer.desktop.card import CardRow

    work = tmp_path / "sample.kicad_sch"
    shutil.copy2(DEMO, work)
    win = mw.PinPointerWindow(schematic_path=work, live=False)
    win.engine.load_models()
    win._on_models_loaded()
    win.show()
    win.load_file(work)
    assert _spin(qapp, until=lambda: bool(win.chips_info), timeout=60)
    win._live_mode = True
    win._enable_live_card()

    pin = next(p for p in win.chips_info["U5"]["pins"] if p["pin_key"] == "EN")
    cursor = {"pos": QPoint(500, 300)}

    class _Cursor:
        @staticmethod
        def pos():
            return cursor["pos"]

    monkeypatch.setattr(mw, "QCursor", _Cursor)
    win._on_live_hover("U5", pin, QPoint(500, 300))
    assert win.card.isVisible() and win.card.isWindow()

    # pointer leaves the pin and travels toward the card: still inside the keep-open zone
    win._on_pin_left()
    cursor["pos"] = QPoint(win.card.x() - 25, win.card.y() + 40)
    win._maybe_hide_card()
    assert win.card.isVisible(), "card vanished while the pointer travelled to it"

    # pointer clearly away: card goes
    cursor["pos"] = QPoint(win.card.x() - 400, win.card.y() - 300)
    win._maybe_hide_card()
    assert not win.card.isVisible()

    # click a row: part lands on the clipboard and the user is told (KiCad has the file open)
    win._on_live_hover("U5", pin, QPoint(500, 300))
    pasted: list[int] = []
    monkeypatch.setattr(mw, "is_open_in_kicad", lambda p: True)
    monkeypatch.setattr(mw, "paste_into_kicad", lambda wid: pasted.append(wid) or False)
    QTest.mouseClick(win.card.findChildren(CardRow)[0], Qt.LeftButton)
    assert QApplication.clipboard().text().startswith("(kicad_sch")
    assert win._ftoast.isVisible() and "Ctrl+V" in win._ftoast.text()
    win.close()


def test_hover_before_models_loaded_shows_card_once_ready(qapp, tmp_path, monkeypatch):
    import pinpointer.desktop.main_window as mw

    work = tmp_path / "sample.kicad_sch"
    shutil.copy2(DEMO, work)
    win = mw.PinPointerWindow(schematic_path=work, live=False)
    win.show()
    win.load_file(work)
    assert _spin(qapp, until=lambda: bool(win.chips_info), timeout=60)
    assert _spin(qapp, until=lambda: win.engine.models_loaded, timeout=60)
    win._live_mode = True
    win._enable_live_card()
    pin = next(p for p in win.chips_info["U5"]["pins"] if p["pin_key"] == "EN")

    win.engine.models_loaded = False  # simulate: pointer lands on a pin while models are still warming up
    win._on_live_hover("U5", pin, QPoint(500, 300))
    assert not win.card.isVisible()

    win.engine.models_loaded = True
    win._live._active = ("U5", "EN")  # pointer is still on that pin
    monkeypatch.setattr(win, "_refresh_omission_markers", lambda: None)
    win._on_models_loaded()
    assert win.card.isVisible()
    win.close()

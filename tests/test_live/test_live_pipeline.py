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
from tests._data import needs_models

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


@needs_models
def test_card_lifecycle_and_click(qapp, tmp_path, monkeypatch):
    """Card appears on hover, survives the pointer travelling to it, hides when away, click copies."""
    import pinpointer.desktop.main_window as mw
    from pinpointer.desktop.card import CardRow

    work = tmp_path / "sample.kicad_sch"
    shutil.copy2(DEMO, work)
    win = mw.PinPointerWindow(schematic_path=work, live=False, apply_mode="file")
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

    # click a row while KiCad has the file open: part is written (with backup), KiCad is asked
    # to reload it, and the user is told what to do next
    before = work.read_bytes()
    reloads: list[Path] = []
    monkeypatch.setattr(mw, "is_open_in_kicad", lambda p: True)
    monkeypatch.setattr(mw, "kicad_has_unsaved", lambda p: False)
    monkeypatch.setattr(win, "_request_kicad_reload", lambda p: reloads.append(p))
    win._on_live_hover("U5", pin, QPoint(500, 300))
    QTest.mouseClick(win.card.findChildren(CardRow)[0], Qt.LeftButton)
    after = work.read_bytes()
    assert after != before and b"(wire" in after, "click did not write the part into the schematic"
    assert list(tmp_path.glob("sample.kicad_sch.pinpointer.bak.*")), "no backup was made"
    assert reloads == [work.resolve()], reloads
    assert win._ftoast.isVisible() and "kicad" in win._ftoast.text().lower()
    win._on_revert_done("ok", work)
    assert "Undo" in win._ftoast.text()
    win._on_revert_done("prompt", work)
    assert "Yes" in win._ftoast.text()
    # the on-screen Undo button restores the file byte-for-byte and asks KiCad to reload again
    assert win._ftoast_undo.isVisible()
    QTest.mouseClick(win._ftoast_undo, Qt.LeftButton)
    assert work.read_bytes() == before
    assert len(reloads) == 2
    win.close()


@needs_models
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


def test_request_kicad_revert_paths(monkeypatch):
    import pinpointer.kicad.live_sync as ls

    monkeypatch.setattr(ls, "kicad_pid_for", lambda p: None)
    assert ls.request_kicad_revert("/nope.kicad_sch") == "none"  # KiCad not running / file not open
    assert ls.kicad_has_unsaved("/nope.kicad_sch") is False

    class _R:
        def __init__(self, out):
            self.stdout = out

    monkeypatch.setattr(ls, "kicad_pid_for", lambda p: 4242)
    seen = {}
    monkeypatch.setattr(ls.subprocess, "run", lambda cmd, **kw: seen.update(cmd=cmd) or _R("ok\n"))
    assert ls.request_kicad_revert("/x/y.kicad_sch") == "ok"
    assert seen["cmd"][-3:] == ["4242", "revert", "y.kicad_sch"]  # only that KiCad process, only that file
    monkeypatch.setattr(ls.subprocess, "run", lambda cmd, **kw: _R("dirty\n"))
    assert ls.kicad_has_unsaved("/x/y.kicad_sch") is True


@needs_models
def test_unsaved_kicad_edits_block_writes_and_undo(qapp, tmp_path, monkeypatch):
    """Never overwrite or revert a file while KiCad holds unsaved edits."""
    import pinpointer.desktop.main_window as mw
    from pinpointer.desktop.card import CardRow

    work = tmp_path / "sample.kicad_sch"
    shutil.copy2(DEMO, work)
    win = mw.PinPointerWindow(schematic_path=work, live=False, apply_mode="file")
    win.engine.load_models()
    win._on_models_loaded()
    win.show()
    win.load_file(work)
    assert _spin(qapp, until=lambda: bool(win.chips_info), timeout=60)
    win._live_mode = True
    win._enable_live_card()
    pin = next(p for p in win.chips_info["U5"]["pins"] if p["pin_key"] == "EN")
    before = work.read_bytes()
    reloads = []
    monkeypatch.setattr(mw, "is_open_in_kicad", lambda p: True)
    monkeypatch.setattr(mw, "kicad_has_unsaved", lambda p: True)
    monkeypatch.setattr(win, "_request_kicad_reload", lambda p: reloads.append(p))
    win._on_live_hover("U5", pin, QPoint(500, 300))
    QTest.mouseClick(win.card.findChildren(CardRow)[0], Qt.LeftButton)
    assert work.read_bytes() == before and not reloads
    assert "unsaved" in win._ftoast.text().lower()
    win.close()


def test_headless_quits_when_kicad_closes(qapp, tmp_path):
    import pinpointer.desktop.main_window as mw

    win = mw.PinPointerWindow(schematic_path=tmp_path / "none.kicad_sch", live=False)  # never shown = headless
    quits = []
    from PySide6.QtWidgets import QApplication as _QA

    orig = _QA.quit
    _QA.quit = staticmethod(lambda: quits.append(1))
    try:
        win._live._state = "searching"
        win._quit_if_kicad_gone()
        assert quits == [1]
        win.show()
        win._quit_if_kicad_gone()
        assert quits == [1]  # a visible rail window keeps the app alive
    finally:
        _QA.quit = orig
        win.close()


def _paste_window(qapp, tmp_path):
    import pinpointer.desktop.main_window as mw

    work = tmp_path / "sample.kicad_sch"
    shutil.copy2(DEMO, work)
    win = mw.PinPointerWindow(schematic_path=work, live=False)  # default apply mode = "paste"
    assert win._apply_mode == "paste"
    win.engine.load_models()
    win._on_models_loaded()
    win.show()
    win.load_file(work)
    assert _spin(qapp, until=lambda: bool(win.chips_info), timeout=60)
    win._live_mode = True
    win._enable_live_card()
    win._live._win = KicadWindow(wid=77, x=0, y=0, w=100, h=100, canvas=(0, 0, 100, 100))
    pin = next(p for p in win.chips_info["U5"]["pins"] if p["pin_key"] == "EN")
    return win, work, pin


@pytest.mark.parametrize("pasted,expect", [(True, "click to place"), (False, "ctrl+v")])
@needs_models
def test_default_click_pastes_into_kicad_without_touching_the_file(qapp, tmp_path, monkeypatch, pasted, expect):
    """Default accept: no file write, no Revert prompt; full part on the clipboard, Ctrl+V sent to KiCad."""
    import pinpointer.desktop.main_window as mw
    from pinpointer.desktop.card import CardRow

    win, work, pin = _paste_window(qapp, tmp_path)
    before = work.read_bytes()
    sent: list[int] = []
    monkeypatch.setattr(mw, "is_open_in_kicad", lambda p: True)
    monkeypatch.setattr(mw, "paste_into_kicad", lambda wid: sent.append(wid) or pasted)
    monkeypatch.setattr(mw, "kicad_has_unsaved", lambda p: pytest.fail("paste mode must not need the file guard"))
    monkeypatch.setattr(win, "_request_kicad_reload", lambda p: pytest.fail("paste mode must not reload KiCad"))

    win._on_live_hover("U5", pin, QPoint(500, 300))
    QTest.mouseClick(win.card.findChildren(CardRow)[0], Qt.LeftButton)

    assert work.read_bytes() == before, "paste mode must not rewrite the schematic"
    assert not list(tmp_path.glob("*.pinpointer.bak.*")), "paste mode must not create backups"
    clip = QApplication.clipboard().text()
    assert clip.startswith("(lib_symbols") and "(wire" in clip, "KiCad payload must be bare forms with the part wired"
    assert not any(t in clip for t in ("(kicad_sch", "(paper", "(version", "(generator")), "header makes KiCad paste TEXT"
    md = QApplication.clipboard().mimeData()
    assert md.hasFormat("application/kicad") and bytes(md.data("application/kicad")).decode() == clip
    assert sent == [77]
    assert expect in win._ftoast.text().lower()
    win.close()


LABELS = [
    "resistor:pullup:4.7k-10k",
    "resistor:series:100-1k",
    "capacitor:bypass_to_gnd:100nF-1uF",
    "switch:user_button",
    "led:indicator",
    "transistor:npn",
    "connector:header",
]


@pytest.mark.parametrize("label", LABELS)
def test_clipboard_payload_matches_kiCads_paste_rules(label):
    """KiCad's Paste parses bare forms only; anything else is pasted as one giant Text object."""
    from pinpointer.kicad.writer import apply_suggestion, validate_clipboard_payload

    res = apply_suggestion(DEMO, "U5", "EN", label, mode="clipboard")
    doc = res.clipboard_text
    assert doc is not None and not res.applied, res.message
    assert validate_clipboard_payload(doc) == (True, "")
    assert doc.startswith("(lib_symbols")
    for forbidden in ("(kicad_sch", "(version", "(generator", "(paper", "(page", "(title_block"):
        assert forbidden not in doc, forbidden
    assert "(symbol (lib_id" in doc and "(wire" in doc


def test_validator_rejects_what_kicad_would_paste_as_text():
    from pinpointer.kicad.writer import validate_clipboard_payload

    for bad in (
        '(kicad_sch (version 20250114) (generator "eeschema") (lib_symbols) (symbol (lib_id "x")))',
        '(lib_symbols)\n(paper "A4")\n(symbol (lib_id "Device:R"))',
        '(symbol (lib_id "Device:R") (at 0 0 0))',  # library symbol not embedded
        '(lib_symbols (symbol "Device:R"',  # unbalanced
        "",
        "just some text",
    ):
        assert validate_clipboard_payload(bad)[0] is False, bad
    assert validate_clipboard_payload('(lib_symbols (symbol "Device:R" (x)))\n(symbol (lib_id "Device:R"))')[0]


def test_payload_inner_forms_are_valid_kicad_syntax(tmp_path):
    """Wrap the bare payload in a file shell and let KiCad's own loader parse every form."""
    import shutil as _sh
    import subprocess

    from pinpointer.kicad.writer import apply_suggestion

    if not _sh.which("kicad-cli"):
        pytest.skip("kicad-cli not available")
    doc = apply_suggestion(DEMO, "U5", "EN", "resistor:pullup:4.7k-10k", mode="clipboard").clipboard_text
    inner_forms = doc.replace("(lib_symbols", "", 1)  # peel the lib_symbols opener: re-add it inside the shell
    shell = tmp_path / "shell.kicad_sch"
    shell.write_text(
        '(kicad_sch (version 20250114) (generator "eeschema") (generator_version "10.0")\n'
        f'  (uuid "00000000-0000-0000-0000-000000000001")\n  (paper "A4")\n  {doc}\n)\n'
    )
    out = tmp_path / "out.net"
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    r = subprocess.run(
        ["kicad-cli", "sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(out), str(shell)],
        capture_output=True, text=True, env=env, timeout=90,
    )
    assert out.exists() and out.stat().st_size > 0, r.stderr or r.stdout
    assert inner_forms

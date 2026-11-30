"""
Live hover controller: follows the mouse over real KiCad's canvas and reports which
anchor-chip pin it is on, so the suggestion card can pop up next to it.

See ``pinpointer.kicad.live_sync`` for the registration maths. This module only owns timers,
the calibration worker thread and the Qt plumbing.
"""
from __future__ import annotations

import logging
import subprocess
import sys
import time
from typing import Any

import numpy as np
from PySide6.QtCore import QObject, QPoint, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication, QImage
from PySide6.QtWidgets import QLabel

from ..kicad.live_sync import (
    KicadWindow,
    SheetReference,
    ViewTransform,
    find_kicad_window,
    nearest_pin,
    register_canvas,
    request_kicad_revert,
)

logger = logging.getLogger(__name__)

TICK_MS = 40
CHANGE_CHECK_EVERY = 8      # ticks between view-change checks (~320 ms)
HOVER_STABLE_TICKS = 3      # ~120 ms on the same pin before the card shows
LEAVE_STABLE_TICKS = 2
CHANGE_FRACTION = 0.04      # share of changed pixels that means "KiCad panned/zoomed"


class _WindowFinder(QThread):
    found = Signal(object)

    def __init__(self, prev: KicadWindow | None, parent=None):
        super().__init__(parent)
        self.prev = prev

    def run(self):
        try:
            self.found.emit(find_kicad_window(self.prev))
        except Exception:
            logger.debug("find_kicad_window failed", exc_info=True)
            self.found.emit(None)


class _CalibThread(QThread):
    done = Signal(object)

    def __init__(self, gray: np.ndarray, ref: SheetReference, prev: ViewTransform | None, parent=None):
        super().__init__(parent)
        self.gray, self.ref, self.prev = gray, ref, prev

    def run(self):
        try:
            result = None
            if self.prev is not None:
                result = register_canvas(self.gray, self.ref, fixed_scale=self.prev.scale)
                if result is None or result.score < 0.6 * self.prev.score:
                    result = register_canvas(self.gray, self.ref, scale_hint=self.prev.scale)
            else:
                result = register_canvas(self.gray, self.ref)
            self.done.emit(result)
        except Exception:
            logger.debug("calibration failed", exc_info=True)
            self.done.emit(None)


def _qimage_to_gray(img: QImage) -> np.ndarray:
    img = img.convertToFormat(QImage.Format_Grayscale8)
    w, h = img.width(), img.height()
    buf = np.frombuffer(img.constBits(), np.uint8).reshape(h, img.bytesPerLine())
    return buf[:, :w].copy()


def paste_into_kicad(wid: int) -> bool:
    """Press Ctrl+V for KiCad, but only when KiCad's own window has keyboard focus.

    Our popup card never takes focus, so when you hover KiCad's canvas and click the card, KiCad
    (and its canvas) still has it. If anything else is focused we do nothing, so the keystroke can
    never land in another application.
    """
    try:
        focus = subprocess.run(["xdotool", "getwindowfocus"], capture_output=True, text=True, timeout=2).stdout.strip()
        if not focus:
            return False
        pid_f = subprocess.run(["xdotool", "getwindowpid", focus], capture_output=True, text=True, timeout=2).stdout.strip()
        pid_k = subprocess.run(["xdotool", "getwindowpid", str(wid)], capture_output=True, text=True, timeout=2).stdout.strip()
        if focus != str(wid) and (not pid_f or pid_f != pid_k):
            return False
        subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+v"], timeout=2, check=True)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


class RevertThread(QThread):
    """Asks KiCad to reload the file we just wrote (accessibility call; off the GUI thread)."""

    done = Signal(str)

    def __init__(self, path, parent=None):
        super().__init__(parent)
        self.path = path

    def run(self):
        try:
            self.done.emit(request_kicad_revert(self.path))
        except Exception:
            logger.debug("revert request failed", exc_info=True)
            self.done.emit("fail")


class StatusBadge(QLabel):
    """Tiny click-through badge on KiCad's canvas corner: always shows what live sync is doing."""

    STYLES = {
        "live": ("● Pin-Pointer live", "#E5F3E9", "#246A3B"),
        "calibrating": ("◌ Pin-Pointer aligning…", "#FDF1DC", "#A65E00"),
        "lost": ("○ Pin-Pointer: view not recognised", "#FBE4E4", "#841F27"),
        "searching": ("○ Waiting for KiCad…", "#FDF1DC", "#A65E00"),
    }

    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.ToolTip | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def show_state(self, state: str, canvas: tuple[int, int, int, int] | None) -> None:
        text, bg, fg = self.STYLES.get(state, (state, "#FDF1DC", "#A65E00"))
        self.setStyleSheet(
            f"background: {bg}; color: {fg}; border: 1px solid {fg}; border-radius: 5px; "
            "padding: 3px 9px; font-size: 11px; font-weight: 600;"
        )
        self.setText(text)
        self.adjustSize()
        if canvas is not None:
            cx, cy, cw, _ = canvas
            self.move(cx + cw - self.width() - 14, cy + 10)
        self.show()
        self.raise_()


class LiveSync(QObject):
    """Emits ``hovered(chip_ref, pin_info, screen_pos)`` / ``left()`` from real KiCad hover."""

    hovered = Signal(str, dict, QPoint)
    left = Signal()
    state_changed = Signal(str)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        window_fn=None,
        grab_fn=None,
        pointer_fn=None,
        badge: bool = True,
    ):
        """``window_fn(prev)``, ``grab_fn()`` -> gray canvas, ``pointer_fn()`` -> (x, y) are test seams."""
        super().__init__(parent)
        self._window_fn = window_fn
        self._grab_fn = grab_fn
        self._pointer_fn = pointer_fn
        self._badge = StatusBadge() if badge else None
        self._ref: SheetReference | None = None
        self._chips: list[dict[str, Any]] = []
        self._win: KicadWindow | None = None
        self._T: ViewTransform | None = None
        self._snap: np.ndarray | None = None     # downsampled canvas at calibration time
        self._last_snap: np.ndarray | None = None
        self._dirty_since: float | None = None
        self._calib: _CalibThread | None = None
        self._finder: _WindowFinder | None = None
        self._next_find = 0.0
        self._tick_n = 0
        self._cand: tuple[str, str] | None = None
        self._cand_n = 0
        self._miss_n = 0
        self._active: tuple[str, str] | None = None
        self._state = ""
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)

    # ── public ──
    @property
    def window(self) -> KicadWindow | None:
        return self._win

    @property
    def state(self) -> str:
        return self._state

    def start(self) -> None:
        self._set_state("searching")
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        if self._badge is not None:
            self._badge.hide()
        for t in (self._calib, self._finder):
            if t and t.isRunning():
                t.wait(1500)

    def set_design(self, svg_text: str, chips: list[dict[str, Any]]) -> None:
        """New/changed schematic: rebuild the reference raster and re-register."""
        self._chips = chips
        self._ref = SheetReference(svg_text)
        self._request_calibration(full=self._T is None)

    # ── internals ──
    def _set_state(self, s: str) -> None:
        if s != self._state:
            self._state = s
            self._log(f"state={s}")
            self._update_badge()
            self.state_changed.emit(s)

    def _update_badge(self) -> None:
        if self._badge is not None:
            self._badge.show_state(self._state, self._win.canvas if self._win else None)

    @staticmethod
    def _log(msg: str) -> None:
        print(f"[pinpointer live] {msg}", file=sys.stderr, flush=True)

    def _canvas_rel(self) -> tuple[int, int, int, int] | None:
        if not self._win:
            return None
        cx, cy, cw, ch = self._win.canvas
        return cx - self._win.x, cy - self._win.y, cw, ch

    def _grab_canvas_gray(self) -> np.ndarray | None:
        if self._grab_fn is not None:
            return self._grab_fn()
        rel = self._canvas_rel()
        scr = QGuiApplication.primaryScreen()
        if rel is None or scr is None:
            return None
        pm = scr.grabWindow(self._win.wid)
        if pm.isNull():
            return None
        x, y, w, h = rel
        return _qimage_to_gray(pm.toImage().copy(x, y, w, h))

    def _request_calibration(self, full: bool = False) -> None:
        if self._ref is None or self._win is None:
            return
        if self._calib is not None and self._calib.isRunning():
            return
        gray = self._grab_canvas_gray()
        if gray is None:
            return
        self._snap_pending = gray[::4, ::4].astype(np.int16)
        if self._T is None:  # a silent re-align keeps the old (still usable) mapping and the "live" badge
            self._set_state("calibrating")
        self._calib = _CalibThread(gray, self._ref, None if full else self._T, self)
        self._calib.done.connect(self._on_calibrated)
        self._calib.start()

    def _on_calibrated(self, T: ViewTransform | None) -> None:
        if T is None or T.score < 0.35:
            self._log(f"alignment failed (score={0 if T is None else round(T.score, 2)})")
            self._T = None
            self._set_state("lost")
            self._dirty_since = time.monotonic()  # retry once the view settles
            return
        self._T = T
        self._log(f"aligned scale={T.scale:.2f}px/mm score={T.score:.2f}")
        self._snap = self._snap_pending
        self._last_snap = self._snap
        self._dirty_since = None
        self._set_state("live")

    def _tick(self) -> None:
        self._tick_n += 1
        now = time.monotonic()
        if self._window_fn is not None:
            if now >= self._next_find:
                self._next_find = now + 0.5
                self._on_window(self._window_fn(self._win))
        elif now >= self._next_find and (self._finder is None or not self._finder.isRunning()):
            self._next_find = now + 2.0
            self._finder = _WindowFinder(self._win, self)
            self._finder.found.connect(self._on_window)
            self._finder.start()
        if self._win is None:
            self._clear_hover()
            return
        if self._tick_n % CHANGE_CHECK_EVERY == 0:
            self._check_view_change(now)
        if self._T is None:
            self._clear_hover()
            return
        self._hover_tick()

    def _on_window(self, win: KicadWindow | None) -> None:
        if win is None:
            if self._win is not None:
                self._T = None
                self._set_state("searching")
            self._win = None
            return
        changed = self._win is None or win != self._win
        if changed:
            self._log(f"KiCad window {win.w}x{win.h} canvas={win.canvas}{'' if win.exact else ' (guessed)'}")
        self._win = win
        if changed:
            self._update_badge()
        if changed and self._ref is not None:
            self._T = None
            self._request_calibration(full=True)

    def _check_view_change(self, now: float) -> None:
        if self._calib is not None and self._calib.isRunning():
            return
        gray = self._grab_canvas_gray()
        if gray is None:
            return
        cur = gray[::4, ::4].astype(np.int16)
        if self._snap is None or cur.shape != self._snap.shape:
            if self._ref is not None and self._T is None:
                self._request_calibration(full=True)
            return
        moved = float((np.abs(cur - self._snap) > 40).mean()) > CHANGE_FRACTION
        settled = self._last_snap is not None and cur.shape == self._last_snap.shape and \
            float((np.abs(cur - self._last_snap) > 40).mean()) < 0.01
        self._last_snap = cur
        if moved:
            if self._dirty_since is None:
                self._dirty_since = now
            if settled and now - self._dirty_since > 0.25:
                self._request_calibration(full=False)

    def _hover_tick(self) -> None:
        rel = self._canvas_rel()
        if rel is None or self._T is None:
            return
        px_, py_ = self._pointer_fn() if self._pointer_fn else (QCursor.pos().x(), QCursor.pos().y())
        cx, cy, cw, ch = self._win.canvas
        gx, gy = px_ - cx, py_ - cy
        if not (0 <= gx < cw and 0 <= gy < ch):
            self._clear_hover()
            return
        x_mm, y_mm = self._T.to_mm(gx, gy)
        tol = min(2.54, max(0.6, 14.0 / self._T.scale))
        hit = nearest_pin(self._chips, x_mm, y_mm, tol)
        if hit is None:
            self._clear_hover()
            return
        chip_ref, pin = hit
        key = (chip_ref, pin["pin_key"])
        self._miss_n = 0
        if key == self._active:
            return
        if key != self._cand:
            self._cand, self._cand_n = key, 0
        self._cand_n += 1
        if self._cand_n >= HOVER_STABLE_TICKS:
            px, py = self._T.to_px(pin["x"], pin["y"])
            self._active = key
            self.hovered.emit(chip_ref, pin, QPoint(int(cx + px), int(cy + py)))

    def _clear_hover(self) -> None:
        self._cand, self._cand_n = None, 0
        if self._active is not None:
            self._miss_n += 1
            if self._miss_n >= LEAVE_STABLE_TICKS:
                self._active = None
                self._miss_n = 0
                self.left.emit()

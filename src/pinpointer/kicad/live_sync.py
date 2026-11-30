"""
Live sync with a running KiCad 10 Eeschema window.

KiCad 10 exposes no schematic API (IPC arrives in KiCad 11) and its status bar is not
visible to AT-SPI, so we observe it from outside:

1. Locate the Eeschema window (xdotool) and its canvas rectangle (AT-SPI extents).
2. Capture the window (Qt xcb ``QScreen.grabWindow``) and *register* the canvas image
   against our own ``kicad-cli`` render of the same sheet. That yields an affine
   mapping  screen_px = origin + scale * mm  (``ViewTransform``).
3. Convert the mouse position to schematic mm and hit-test it against parsed pins.

Everything here is pure numpy/scipy/Qt so it is unit-testable without KiCad.
"""
from __future__ import annotations

import math
import re
import subprocess
from dataclasses import dataclass
from typing import Any, Iterable

import numpy as np
from scipy import ndimage, signal

# ── view transform ──────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ViewTransform:
    """screen/canvas px = (ox, oy) + scale * (x_mm, y_mm)."""

    scale: float  # px per mm
    ox: float
    oy: float
    score: float = 0.0

    def to_mm(self, px: float, py: float) -> tuple[float, float]:
        return (px - self.ox) / self.scale, (py - self.oy) / self.scale

    def to_px(self, x_mm: float, y_mm: float) -> tuple[float, float]:
        return self.ox + self.scale * x_mm, self.oy + self.scale * y_mm


# ── hit testing ─────────────────────────────────────────────────────────────

def nearest_pin(
    chips: Iterable[dict[str, Any]],
    x_mm: float,
    y_mm: float,
    tol_mm: float = 1.6,
) -> tuple[str, dict[str, Any]] | None:
    """Return (chip_ref, pin_info) of the pin closest to (x_mm, y_mm) within *tol_mm*."""
    best: tuple[float, str, dict[str, Any]] | None = None
    for chip in chips:
        for pin in chip.get("pins", []):
            if "x" not in pin or "y" not in pin:
                continue
            d = math.hypot(pin["x"] - x_mm, pin["y"] - y_mm)
            if d <= tol_mm and (best is None or d < best[0]):
                best = (d, chip["chip_ref"], pin)
    return (best[1], best[2]) if best else None


# ── image registration ──────────────────────────────────────────────────────

def ink_mask(gray: np.ndarray, thresh: int = 170, blur: float = 1.2) -> np.ndarray:
    """Soft mask of dark schematic ink (lines/text) from a grayscale image."""
    m = (gray < thresh).astype(np.float32)
    return ndimage.gaussian_filter(m, blur) if blur else m


def _downsample(a: np.ndarray, f: int) -> np.ndarray:
    if f == 1:
        return a
    h, w = (a.shape[0] // f) * f, (a.shape[1] // f) * f
    return a[:h, :w].reshape(h // f, f, w // f, f).mean(axis=(1, 3))


def _ncc_peak(ref: np.ndarray, probe: np.ndarray) -> tuple[float, int, int]:
    """Best normalised cross-correlation of *probe* inside zero-padded *ref*.

    Returns (score, dy, dx): top-left of probe within ref.
    """
    ph, pw = probe.shape
    padded = np.pad(ref, ((ph // 2, ph // 2), (pw // 2, pw // 2)))
    num = signal.fftconvolve(padded, probe[::-1, ::-1], mode="valid")
    energy = signal.fftconvolve(padded * padded, np.ones_like(probe), mode="valid")
    pn = float(np.sqrt((probe * probe).sum())) + 1e-6
    floor = 0.25 * float((probe * probe).sum())  # ignore windows with almost no reference ink
    score = num / (pn * np.sqrt(np.maximum(energy, floor)))
    iy, ix = np.unravel_index(int(np.argmax(score)), score.shape)
    return float(score[iy, ix]), int(iy) - ph // 2, int(ix) - pw // 2


class SheetReference:
    """Rasterises the kicad-cli SVG of the sheet at arbitrary scales (grayscale)."""

    def __init__(self, svg_text: str):
        from PySide6.QtCore import QByteArray
        from PySide6.QtSvg import QSvgRenderer

        m = re.search(r'viewBox="\s*([\d.\-]+)\s+([\d.\-]+)\s+([\d.\-]+)\s+([\d.\-]+)"', svg_text)
        self.w_mm, self.h_mm = (float(m.group(3)), float(m.group(4))) if m else (297.0, 210.0)
        self._r = QSvgRenderer(QByteArray(svg_text.encode("utf-8")))

    def raster(self, scale: float, width: int, height: int, ox: float, oy: float) -> np.ndarray:
        """Render into a width x height image where mm (0,0) sits at pixel (ox, oy)."""
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QImage, QPainter

        img = QImage(width, height, QImage.Format_Grayscale8)
        img.fill(255)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing, True)
        self._r.render(p, QRectF(ox, oy, self.w_mm * scale, self.h_mm * scale))
        p.end()
        buf = np.frombuffer(img.constBits(), np.uint8).reshape(height, img.bytesPerLine())
        return buf[:, :width].copy()


def _center_anchor(s_old: float, ox: float, oy: float, s_new: float, cw: int, ch: int) -> tuple[float, float]:
    """Origin (ox, oy) after rescaling s_old -> s_new while keeping the canvas centre fixed."""
    cxm, cym = (cw / 2 - ox) / s_old, (ch / 2 - oy) / s_old
    return cw / 2 - cxm * s_new, ch / 2 - cym * s_new


def _coarse_factor(scale: float) -> int:
    """Downsample factor so lines stay >= ~1.2 rendered px/mm (keeps features visible)."""
    return int(min(8, max(1, scale / 1.2)))


def register_canvas(
    canvas_gray: np.ndarray,
    ref: SheetReference,
    scale_hint: float | None = None,
    fixed_scale: float | None = None,
) -> ViewTransform | None:
    """Find the ViewTransform aligning KiCad's canvas image to the sheet reference.

    Coarse-to-fine, mostly at reduced resolution for speed: sweep scale (per-scale downsample),
    then refine scale/offset at 1/2 then full resolution, always rescaling about the canvas
    centre so the residual offset search stays small. ``scale_hint`` (px/mm) narrows the sweep
    to +-28 %; ``fixed_scale`` (pure pan) skips the scale search entirely.
    """
    ch, cw = canvas_gray.shape
    probe_full = ink_mask(canvas_gray)
    if probe_full.sum() < 50:  # nothing drawn (blank/zoomed past the sheet)
        return None

    if fixed_scale:
        scales = [fixed_scale]
    elif scale_hint:
        scales = [scale_hint * f for f in np.geomspace(0.78, 1.28, 11)]
    else:
        scales = list(np.geomspace(3.0, 30.0, 25))

    probes: dict[int, np.ndarray] = {1: probe_full}

    def probe_at(f: int) -> np.ndarray:
        if f not in probes:
            probes[f] = _downsample(probe_full, f)
        return probes[f]

    best: tuple[float, float, float, float] | None = None  # score, scale, ox, oy (full-res px)
    for s in scales:
        f = _coarse_factor(s)
        sc = s / f
        rw, rh = int(ref.w_mm * sc) + 2, int(ref.h_mm * sc) + 2
        if rw < 24 or rh < 24 or rw > 2600 or rh > 2600:
            continue
        r = ink_mask(ref.raster(sc, rw, rh, 0, 0), blur=0.6)
        score, dy, dx = _ncc_peak(r, probe_at(f))
        if best is None or score > best[0]:
            best = (score, s, -dx * f, -dy * f)
    if best is None:
        return None

    score, s, ox, oy = best
    stages = ((0.002, 1, 1),) if fixed_scale else ((0.025, 2, 2), (0.008, 2, 2), (0.0025, 1, 1))
    for step, span, f in stages:
        pr = probe_at(f)
        cand: list[tuple[float, float, float, float]] = []
        for k in range(-span, span + 1):
            s2 = s * (1 + k * step)
            ox2, oy2 = _center_anchor(s, ox, oy, s2, cw, ch)
            sc_score, dx2, dy2 = _refine_offset(ref, pr, s2 / f, ox2 / f, oy2 / f, search=12)
            cand.append((sc_score, s2, ox2 + dx2 * f, oy2 + dy2 * f))
        score, s, ox, oy = max(cand, key=lambda t: t[0])
    return ViewTransform(scale=s, ox=ox, oy=oy, score=score)


def _refine_offset(
    ref: SheetReference, probe: np.ndarray, s: float, ox: float, oy: float, search: int
) -> tuple[float, float, float]:
    """Render at (s, ox, oy) and find the small (dx, dy) that best aligns it with *probe*."""
    h, w = probe.shape
    r = ink_mask(ref.raster(s, w, h, ox, oy), blur=0.6)
    a = probe - probe.mean()
    b = r - r.mean()
    corr = signal.fftconvolve(b, a[::-1, ::-1], mode="same")
    cy, cx = h // 2, w // 2
    win = corr[cy - search : cy + search + 1, cx - search : cx + search + 1]
    iy, ix = np.unravel_index(int(np.argmax(win)), win.shape)
    dy, dx = iy - search, ix - search
    norm = float(np.sqrt((a * a).sum() * (b * b).sum())) + 1e-6
    # r was rendered with origin (ox,oy); shifting the reference by (dx,dy) matches probe
    return float(win[iy, ix] / norm), float(-dx), float(-dy)


# ── window discovery (X11 / AT-SPI) ─────────────────────────────────────────

@dataclass(frozen=True)
class KicadWindow:
    wid: int
    x: int
    y: int
    w: int
    h: int
    canvas: tuple[int, int, int, int]  # screen x, y, w, h of the drawing canvas
    exact: bool = True  # False when the canvas was guessed (AT-SPI probe failed) -> retry next poll


def _find_eeschema_window_id() -> int | None:
    try:
        out = subprocess.run(
            ["xdotool", "search", "--name", "Schematic Editor"],
            capture_output=True, text=True, timeout=2,
        ).stdout.split()
    except (OSError, subprocess.SubprocessError):
        return None
    for tok in out:
        try:
            wid = int(tok)
        except ValueError:
            continue
        g = subprocess.run(["xdotool", "getwindowgeometry", str(wid)], capture_output=True, text=True).stdout
        if re.search(r"Geometry:\s*(\d+)x(\d+)", g) and int(re.search(r"Geometry:\s*(\d+)x", g).group(1)) > 400:
            return wid
    return None


def find_kicad_window(prev: KicadWindow | None = None) -> KicadWindow | None:
    """Locate Eeschema's window and its canvas rectangle.

    The (slow) AT-SPI canvas probe only runs when the window id/geometry differs from *prev*;
    otherwise the previous canvas is reused, so polling stays cheap and the canvas never flaps.
    """
    wid = _find_eeschema_window_id()
    if wid is None:
        return None
    g = subprocess.run(["xdotool", "getwindowgeometry", str(wid)], capture_output=True, text=True).stdout
    pos = re.search(r"Position:\s*(-?\d+),(-?\d+)", g)
    geo = re.search(r"Geometry:\s*(\d+)x(\d+)", g)
    if not (pos and geo):
        return None
    x, y, w, h = int(pos.group(1)), int(pos.group(2)), int(geo.group(1)), int(geo.group(2))
    same = prev is not None and (prev.wid, prev.x, prev.y, prev.w, prev.h) == (wid, x, y, w, h)
    if same and prev.exact:
        return prev
    canvas = _canvas_rect_atspi()
    if canvas is not None:
        return KicadWindow(wid, x, y, w, h, canvas, exact=True)
    if same:  # probe failed again: keep what we had rather than flapping
        return prev
    guess = prev.canvas if prev is not None else (x + int(w * 0.18), y + int(h * 0.16), int(w * 0.79), int(h * 0.8))
    return KicadWindow(wid, x, y, w, h, guess, exact=False)


_ATSPI_PROBE = r"""
import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi
desk = Atspi.get_desktop(0)
app = next(desk.get_child_at_index(i) for i in range(desk.get_child_count())
           if desk.get_child_at_index(i).get_name() == "eeschema")
best = None
def walk(n, d=0):
    global best
    if d > 12:
        return
    try:
        c = n.get_child_count()
    except Exception:
        return
    if n.get_role_name() == "scroll pane":
        try:
            e = n.get_extents(Atspi.CoordType.SCREEN)
            if best is None or e.width * e.height > best[0]:
                best = (e.width * e.height, e.x, e.y, e.width, e.height)
        except Exception:
            pass
    for j in range(c):
        walk(n.get_child_at_index(j), d + 1)
walk(app)
print("%d %d %d %d" % best[1:] if best else "none")
"""


def _canvas_rect_atspi() -> tuple[int, int, int, int] | None:
    """Largest scroll-pane in the eeschema AT-SPI tree = the drawing canvas.

    Runs in a throw-away subprocess: libatspi has crashed the host process when queried from a
    worker thread next to Qt's own accessibility bridge, and a crash here must never kill the app.
    """
    import sys

    try:
        out = subprocess.run(
            [sys.executable, "-c", _ATSPI_PROBE], capture_output=True, text=True, timeout=5
        ).stdout.split()
        if len(out) == 4:
            x, y, w, h = (int(v) for v in out)
            return x, y, w, h
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


# ── ask KiCad to reload a file we just changed ──────────────────────────────

_REVERT_PROBE = r"""
import sys, time
import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi

pid, mode, fname = int(sys.argv[1]), sys.argv[2], sys.argv[3]
desk = Atspi.get_desktop(0)
app = None
for i in range(desk.get_child_count()):
    a = desk.get_child_at_index(i)
    try:
        if a.get_name() == "eeschema" and a.get_process_id() == pid:
            app = a
            break
    except Exception:
        continue
if app is None:
    print("none"); sys.exit(0)

def kids(n):
    try:
        return [n.get_child_at_index(j) for j in range(n.get_child_count())]
    except Exception:
        return []

def walk(n, d=0):
    if d > 14:
        return
    yield n
    for k in kids(n):
        yield from walk(k, d + 1)

def role(n):
    try:
        return n.get_role_name()
    except Exception:
        return ""

def name(n):
    try:
        return n.get_name() or ""
    except Exception:
        return ""

frames = [k for k in kids(app) if role(k) == "frame"]
dirty = any(name(f).startswith("*") for f in frames)
if mode == "check":
    print("dirty" if dirty else "clean"); sys.exit(0)

if dirty:  # never discard the user's unsaved edits
    print("dirty"); sys.exit(0)

rev = next((n for n in walk(app) if role(n) == "menu item" and name(n).split("\t")[0].strip() == "Revert"), None)
if rev is None:
    print("none"); sys.exit(0)
if not Atspi.Action.do_action(rev, 0):
    print("fail"); sys.exit(0)

# KiCad now asks "Revert '<file>' ... to last version saved?": confirm ONLY that prompt, for THIS file
deadline = time.time() + 8
while time.time() < deadline:
    for top in [n for n in walk(app) if role(n) in ("alert", "dialog")]:  # dialogs can be nested anywhere
        texts = " ".join(name(n) for n in walk(top))
        if "Revert" in texts and fname in texts:
            yes = next((n for n in walk(top) if role(n) == "push button" and name(n).strip().lower() == "yes"), None)
            if yes is not None and Atspi.Action.do_action(yes, 0):
                print("ok"); sys.exit(0)
    time.sleep(0.1)
print("prompt")  # reload requested but the prompt could not be confirmed: the user can click Yes
"""


def kicad_pid_for(path) -> int | None:
    """PID of the eeschema process that has *path* open (from its command line)."""
    from pathlib import Path

    import psutil

    target = str(Path(path).resolve())
    for proc in psutil.process_iter(["name", "cmdline"]):
        try:
            pname = (proc.info.get("name") or "").lower()
            if "eeschema" not in pname and "kicad" not in pname:
                continue
            for arg in proc.info.get("cmdline") or []:
                if arg.endswith(".kicad_sch") and str(Path(arg).resolve()) == target:
                    return proc.pid
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            continue
    return None


def _kicad_probe(path, mode: str, timeout: float) -> str:
    """Run the accessibility probe in a subprocess (a libatspi crash must never kill the app)."""
    import sys
    from pathlib import Path

    pid = kicad_pid_for(path)
    if pid is None:
        return "none"
    try:
        return subprocess.run(
            [sys.executable, "-c", _REVERT_PROBE, str(pid), mode, Path(path).name],
            capture_output=True, text=True, timeout=timeout,
        ).stdout.strip() or "fail"
    except (OSError, subprocess.SubprocessError):
        return "fail"


def kicad_has_unsaved(path) -> bool:
    """True if the KiCad window that has *path* open shows unsaved changes (title starts with ``*``)."""
    return _kicad_probe(path, "check", 8) == "dirty"


def request_kicad_revert(path) -> str:
    """Make KiCad reload *path* (File -> Revert) and confirm KiCad's prompt, so it feels seamless.

    Returns ``ok`` (reloaded), ``dirty`` (KiCad has unsaved edits: nothing was touched),
    ``prompt`` (reload requested, the user must click Yes), or ``none``/``fail``.
    """
    return _kicad_probe(path, "revert", 15)

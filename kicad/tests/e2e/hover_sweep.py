#!/usr/bin/env python3
"""Hover test for Pin-Pointer: drive the real pointer over an Eeschema canvas and check which pins are reported.

Eeschema must run with WXTRACE=KICAD_PIN_POINTER and its stderr in LOG; the controller traces
"hover <ref> <pin> at <x_mm>,<y_mm>" whenever the hovered pin changes.

  hover_sweep.py scan LOG X0 Y0 X1 Y1 STEP     raster the screen rectangle, print every pin hit
  hover_sweep.py verify LOG SHEET.kicad_sch X0 Y0 X1 Y1 STEP     (env FIT_RECT=x0,y0,x1,y1 limits the fitting scan)
        scan, fit the screen<->sheet mapping from the hits, then re-hover EVERY pin of the sheet that falls
        inside the rectangle and report identified / missed / wrong.
"""
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mutter_input import _Input  # noqa: E402

HIT = re.compile(r"hover (\S+) (\S+) at (-?[\d.]+),(-?[\d.]+)")
MOTION = re.compile(r"motion (-?[\d.]+),(-?[\d.]+)")


def read_hits(log, offset):
    text = Path(log).read_text(errors="replace")
    return [(m.group(1), m.group(2), float(m.group(3)), float(m.group(4))) for m in HIT.finditer(text[offset:])], len(text)


def hover(s, log, x, y, wait=0.06, park=None):
    if park:  # leave any previous pin first so a repeat visit is reported again
        s.call("NotifyPointerMotionAbsolute", "(sdd)", s.stream, float(park[0]), float(park[1]))
        time.sleep(0.05)
    off = len(Path(log).read_text(errors="replace"))
    s.call("NotifyPointerMotionAbsolute", "(sdd)", s.stream, float(x), float(y))
    time.sleep(wait)
    hits, _ = read_hits(log, off)
    return hits[-1] if hits else None


def sheet_at(s, log, x, y, wait=0.15):
    """Move the pointer to screen (x, y) and return the sheet position (mm) Eeschema reports for it."""
    off = len(Path(log).read_text(errors="replace"))
    s.call("NotifyPointerMotionAbsolute", "(sdd)", s.stream, float(x), float(y))
    time.sleep(wait)
    ms = list(MOTION.finditer(Path(log).read_text(errors="replace")[off:]))
    return (float(ms[-1].group(1)), float(ms[-1].group(2))) if ms else None


def exact_mapping(s, log, rect, out=print):
    """Screen = a*sheet + b per axis, read from the product's own `motion` trace at three pointer positions.

    No pin hits are needed, so a sparse sheet cannot spoil the fit.  The third point checks the first two."""
    x0, y0, x1, y1 = rect
    w, h = x1 - x0, y1 - y0
    pts = [(x0 + w // 5, y0 + h // 5), (x0 + 4 * w // 5, y0 + 4 * h // 5), (x0 + w // 2, y0 + h // 3)]
    got = [(p, sheet_at(s, log, *p)) for p in pts]
    if any(m is None for _, m in got):
        out("no motion trace (is KICAD_ENABLE_WXTRACE set and Pin-Pointer on?)")
        return None
    (p1, m1), (p2, m2), (p3, m3) = got
    if abs(m2[0] - m1[0]) < 1e-6 or abs(m2[1] - m1[1]) < 1e-6:
        return None
    ax, ay = (p2[0] - p1[0]) / (m2[0] - m1[0]), (p2[1] - p1[1]) / (m2[1] - m1[1])
    bx, by = p1[0] - ax * m1[0], p1[1] - ay * m1[1]
    err = max(abs(ax * m3[0] + bx - p3[0]), abs(ay * m3[1] + by - p3[1]))
    out(f"exact mapping ax={ax:.3f} ay={ay:.3f}, check point off by {err:.2f} px")
    return (ax, bx, ay, by) if err < 2.0 else None


def scan(s, log, x0, y0, x1, y1, step):
    found = []
    for y in range(y0, y1, step):
        for x in range(x0, x1, step):
            h = hover(s, log, x, y, wait=0.012)
            if h:
                found.append((x, y) + h)
    return found


def near(hit, pin, tol=0.02):
    """True when the hovered pin sits on the expected pin's position (stacked pins are indistinguishable)."""
    return abs(hit[2] - pin.x) < tol and abs(hit[3] - pin.y) < tol


def theil_sen(us, vs):
    """Robust line v = a*u + b: median of pairwise slopes, then median intercept."""
    import numpy as np
    us, vs = np.asarray(us, float), np.asarray(vs, float)
    slopes = []
    n = len(us)
    step = max(1, n // 60)
    for i in range(0, n, step):
        for j in range(i + 1, n, step):
            if abs(us[j] - us[i]) > 1e-6:
                slopes.append((vs[j] - vs[i]) / (us[j] - us[i]))
    a = float(np.median(slopes))
    return a, float(np.median(vs - a * us))


def fit(found):
    """Axis-aligned mapping screen = a*sheet + b per axis over hover hits (x, y, ref, pin, sheet_x, sheet_y)."""
    ax, bx = theil_sen([f[4] for f in found], [f[0] for f in found])
    ay, by = theil_sen([f[5] for f in found], [f[1] for f in found])
    return ax, bx, ay, by


def spread(found):
    """True when the hits are spread enough on both axes to fit a mapping that extrapolates well."""
    xs = {round(f[4], 1) for f in found}
    ys = {round(f[5], 1) for f in found}
    return len(xs) >= 5 and len(ys) >= 5 and (max(xs) - min(xs)) > 10 and (max(ys) - min(ys)) > 10


def calibrate(s, log, rect, out=print):
    """Scan for pins: first around the centre, then the whole canvas, until a usable mapping can be fitted."""
    x0, y0, x1, y1 = rect
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    found = []
    for r in ((cx - 200, cy - 200, cx + 200, cy + 200), rect):
        raw = scan(s, log, *r, 8)
        found = confirm(s, log, raw, rect)
        out(f"calibrate {r}: {len(raw)} raw hits, {len(found)} confirmed")
        if found and spread(found):
            return found
    return found


def confirm(s, log, found, rect, limit=90):
    """Keep only hits that hold up when revisited slowly (a fast scan can attribute a late hover to a later point)."""
    keep = []
    seen = set()
    for f in found:
        if (f[2], f[3]) in seen and len(seen) > 12:
            continue
        g = hover(s, log, f[0], f[1], wait=0.1, park=(rect[0] + 1, rect[1] + 1))
        if g and (g[0], g[1]) == (f[2], f[3]):
            keep.append(f)
            seen.add((f[2], f[3]))
        if len(keep) >= limit:
            break
    return keep


def verify(s, log, sheet, rect, out=print):
    """Hover every pin of SHEET that is on screen inside RECT; returns (identified, colocated, missed, wrong).

    The screen<->sheet mapping is read from the `motion` trace (test-side convenience, the product has no
    calibration)."""
    from pinpointer.parse.kicad_parser import parse_schematic
    x0, y0, x1, y1 = rect
    design = parse_schematic(Path(sheet).read_text(), file_name=Path(sheet).name)
    mapping = exact_mapping(s, log, rect, out)
    if not mapping:
        out("could not read the screen mapping")
        return None
    ax, bx, ay, by = mapping
    refs = {p.part_id: p.ref for p in design.parts}
    ok = missed = wrong = colocated = offcanvas = 0
    for pin in design.pins:
        px, py = ax * pin.x + bx, ay * pin.y + by
        if not (x0 + 3 <= px <= x1 - 3 and y0 + 3 <= py <= y1 - 3):
            continue
        h = hover(s, log, round(px), round(py), wait=0.08, park=(x0 + 1, y0 + 1))
        exp = (refs.get(pin.part_id, pin.part_id), pin.number)
        if h is None or not near(h, pin):
            for dy in range(-12, 13, 3):  # look around the prediction before giving up
                for dx in range(-12, 13, 3):
                    g = hover(s, log, round(px) + dx, round(py) + dy, wait=0.03)
                    if g and near(g, pin):
                        h = g
                        break
                if h and near(h, pin):
                    break
        if h is None and sheet_at(s, log, round(px), round(py)) is None \
                and sheet_at(s, log, round(px) + 1, round(py) + 1) is None:
            offcanvas += 1  # Eeschema never saw the pointer there: under a toolbar or dock, not a missed pin
            out("offcanvas", exp, "at screen", round(px), round(py))
            continue
        if h is None:
            missed += 1
            out("missed", exp, "type", pin.etype, "at screen", round(px), round(py), "sheet", pin.x, pin.y)
        elif not near(h, pin):
            wrong += 1
            out("wrong", exp, "->", h[:2])
        elif (h[0], h[1]) == exp:
            ok += 1
        else:
            colocated += 1
    out(f"off-canvas (not counted): {offcanvas}")
    return ok, colocated, missed, wrong


def main(argv):
    mode = argv[1]
    s = _Input()
    try:
        if mode == "scan":
            log, x0, y0, x1, y1, step = argv[2], *map(int, argv[3:7]), int(argv[7]) if len(argv) > 7 else 6
            for f in scan(s, log, x0, y0, x1, y1, step):
                print(f)
        elif mode == "verify":
            log, sheet = argv[2], argv[3]
            rect = tuple(map(int, argv[4:8]))
            res = verify(s, log, sheet, rect)
            if res:
                print("identified %d, co-located %d, missed %d, wrong %d" % res)
    finally:
        s.stop()


if __name__ == "__main__":
    main(sys.argv)

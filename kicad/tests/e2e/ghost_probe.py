#!/usr/bin/env python3
"""Ghost behaviour on a real sheet: how long the ghost takes, that it stays after the pointer leaves the pin, and that
Escape removes it.  Takes screenshots 1_hover, 2_left, 3_escape in the P6 work directory.

  ghost_probe.py SHEET CHIP_REF PIN_NUMBER
"""
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hover_matrix  # noqa: E402
import hover_sweep as hs  # noqa: E402
import mutter_input as mi  # noqa: E402
import place_probe as pp  # noqa: E402
from pinpointer.parse.kicad_parser import parse_schematic  # noqa: E402


def main(sheet, chip_ref, pin_number):
    work = pp.WORKDIR / "ghost"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    live = work / Path(sheet).name
    shutil.copy(sheet, live)
    for sub in set(re.findall(r'"Sheetfile" "([^"]+)"', Path(sheet).read_text())):
        if (Path(sheet).parent / sub).exists():
            shutil.copy(Path(sheet).parent / sub, work / sub)
    design = parse_schematic(live.read_text(), file_name=live.name)
    ids = {p.part_id for p in design.parts if p.ref == chip_ref}
    pin = next(p for p in design.pins if p.part_id in ids and p.number == pin_number)
    log = work / "run.log"
    import os
    subprocess.run(["pkill", "-x", "eeschema"])
    time.sleep(2)
    proc = subprocess.Popen([pp.LAUNCHER, str(live)], env=dict(os.environ, KICAD_ENABLE_WXTRACE="1"),
                            stdout=open(log, "w"), stderr=subprocess.STDOUT)
    s = None
    try:
        time.sleep(15)
        hover_matrix.activate()
        s = mi._Input()
        mi.move(s, *hover_matrix.CENTRE)
        mi.key(s, "Control_L+Home")
        time.sleep(1.5)
        ax, bx, ay, by = hs.exact_mapping(s, str(log), hover_matrix.CANVAS, out=lambda *a: None)
        x, y = round(ax * pin.x + bx), round(ay * pin.y + by)
        hs.hover(s, str(log), x, y, wait=0.6, park=(hover_matrix.CANVAS[0] + 1, hover_matrix.CANVAS[1] + 1))
        pp.screenshot(work / "1_hover.png")
        ghosts = re.findall(r"ghost (\d): (.*) \(([\d.]+) ms\)", log.read_text(errors="replace"))
        print("ghost at hover:", ghosts[-1] if ghosts else None)
        # leave the pin for empty canvas: the suggestion and its ghost must stay
        hs.hover(s, str(log), hover_matrix.CANVAS[0] + 40, hover_matrix.CANVAS[1] + 40, wait=0.6)
        pp.screenshot(work / "2_left.png")
        hover_matrix.activate()
        mi.key(s, "Escape")
        time.sleep(0.8)
        pp.screenshot(work / "3_escape.png")
        # warm latency of the ghost over many pins of the chip
        times = []
        for q in [p for p in design.pins if p.part_id in ids][:40]:
            px, py = round(ax * q.x + bx), round(ay * q.y + by)
            cv = hover_matrix.CANVAS
            if not (cv[0] + 3 <= px <= cv[2] - 3 and cv[1] + 3 <= py <= cv[3] - 3):
                continue
            off = len(log.read_text(errors="replace"))
            hs.hover(s, str(log), px, py, wait=0.25, park=(cv[0] + 1, cv[1] + 1))
            times += [float(m) for m in re.findall(r"ghost \d: .* \(([\d.]+) ms\)", log.read_text(errors="replace")[off:])]
        if times:
            times.sort()
            print(f"ghost ms over {len(times)} pins: median {times[len(times)//2]:.2f} p95 {times[int(0.95*(len(times)-1))]:.2f} max {times[-1]:.2f}")
    finally:
        if s:
            s.stop()
        proc.terminate()
    print("screenshots in", work)


if __name__ == "__main__":
    main(*sys.argv[1:])

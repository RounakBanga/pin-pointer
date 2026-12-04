#!/usr/bin/env python3
"""Gate for the Pin-Pointer hover hook: every pin of every demo sheet, at three zoom levels and after a pan.

Launches the built Eeschema on each sheet (scratch config, tracing on), zooms/pans with the real mouse wheel
through Mutter, and for each view hovers every visible pin with hover_sweep.verify().  The screen<->sheet
mapping is fitted per view from a scan, so the product itself needs no calibration.

  hover_matrix.py LAUNCHER SHEET_DIR LOG OUT [sheet-glob]
"""
import glob
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hover_sweep  # noqa: E402
import mutter_input  # noqa: E402

CANVAS = (330, 140, 1195, 1010)
CENTRE = (700, 500)
VIEWS = [("fit objects", []), ("zoom in", [("wheel", -2)]), ("panned", [("pan", 3)]),
         ("zoom out", [("home", 0), ("wheel", 2)])]


def activate():
    out = subprocess.run("xwininfo -root -tree", shell=True, capture_output=True, text=True).stdout
    for line in out.splitlines():
        if "mutter-x11-frames" in line and "Schematic" in line:
            subprocess.run(["xdotool", "windowactivate", line.split()[0]], capture_output=True)


def main(launcher, sheet_dir, log, out_path, pattern="*.kicad_sch"):
    results = []
    sheets = sorted(p for p in glob.glob(os.path.join(sheet_dir, pattern)) if "power" not in p)
    with open(out_path, "w") as out:
        def emit(*a):
            print(*a, file=out, flush=True)
        for sheet in sheets:
            subprocess.run(["pkill", "-x", "eeschema"])
            time.sleep(2)
            env = dict(os.environ, KICAD_ENABLE_WXTRACE="1")
            proc = subprocess.Popen([launcher, sheet], env=env, stdout=open(log, "w"), stderr=subprocess.STDOUT)
            time.sleep(15)
            activate()
            time.sleep(1)
            s = mutter_input._Input()
            try:
                mutter_input.move(s, *CENTRE)
                mutter_input.key(s, "Control_L+Home")  # zoom to objects: centres the content
                time.sleep(1.5)
                for name, actions in VIEWS:
                    activate()
                    for kind, n in actions:
                        mutter_input.move(s, *CENTRE)
                        if kind == "home":
                            mutter_input.key(s, "Control_L+Home")
                            time.sleep(1.5)
                        else:
                            mutter_input.wheel(s, n, "Control_L" if kind == "pan" else None)
                    time.sleep(1.5)
                    emit(f"== {Path(sheet).name} / {name}")
                    res = hover_sweep.verify(s, log, sheet, CANVAS, out=emit)
                    emit("RESULT", name, res)
                    results.append((Path(sheet).name, name, res))
            finally:
                s.stop()
                proc.terminate()
        emit("SUMMARY")
        for r in results:
            emit(r)


if __name__ == "__main__":
    main(*sys.argv[1:])

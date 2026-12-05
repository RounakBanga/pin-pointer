#!/usr/bin/env python3
"""Cost of Pin-Pointer when it is off and when it is on, measured on the real process.

  idle_probe.py SHEET OUT.json

Phases (CPU = utime+stime of the eeschema process over the phase, as a percentage of one core; RSS in MiB):
  off_idle      feature off, pointer still on the canvas
  off_motion    feature off, pointer sweeping over the canvas (the selection tool's hover hook runs, nothing else)
  on_idle       feature on, model not yet loaded, pointer still
  on_motion     feature on, pointer sweeping over the canvas of a sheet with an anchor chip (model loads, queries run)
  on_idle_after feature on, model loaded, pointer still
"""
import json
import os
import random
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hover_matrix  # noqa: E402
import hover_sweep as hs  # noqa: E402
import mutter_input as mi  # noqa: E402

from pinpointer.parse.kicad_parser import parse_schematic  # noqa: E402

EESCHEMA = "/home/rounak-banga/src/kicad-build/eeschema/eeschema"
CFG_TEMPLATE = Path("/home/rounak-banga/src/scratch/cfg")
WORK = Path("/home/rounak-banga/src/scratch/idle")
TICK = os.sysconf("SC_CLK_TCK")


def cpu_ticks(pid):
    f = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return int(f[11]) + int(f[12])


def rss_mib(pid):
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith("VmRSS"):
            return round(int(line.split()[1]) / 1024, 1)


def phase(pid, seconds, action=None):
    t0, c0 = time.time(), cpu_ticks(pid)
    if action:
        action(seconds)
    else:
        time.sleep(seconds)
    dt = time.time() - t0
    return {"seconds": round(dt, 1), "cpu_percent_of_one_core": round(100 * (cpu_ticks(pid) - c0) / TICK / dt, 2),
            "rss_mib_after": rss_mib(pid)}


def main(sheet, out_path):
    shutil.rmtree(WORK, ignore_errors=True)
    shutil.copytree(CFG_TEMPLATE, WORK / "cfg")
    cfgf = next((WORK / "cfg").rglob("eeschema.json"))
    d = json.loads(cfgf.read_text())
    d["pin_pointer"] = {"enabled": False}
    d.setdefault("aui", {})["pin_pointer_show"] = True      # panel visible, feature off
    cfgf.write_text(json.dumps(d))
    live = WORK / Path(sheet).name
    shutil.copy(sheet, live)
    subprocess.run(["pkill", "-x", "eeschema"])
    time.sleep(2)
    env = dict(os.environ, GDK_BACKEND="x11", KICAD_RUN_FROM_BUILD_DIR="1", KICAD_CONFIG_HOME=str(WORK / "cfg"),
               KICAD_SYMBOL_DIR="/usr/share/kicad/symbols", KICAD10_SYMBOL_DIR="/usr/share/kicad/symbols",
               KICAD11_SYMBOL_DIR="/usr/share/kicad/symbols", KICAD_FOOTPRINT_DIR="/usr/share/kicad/footprints",
               KICAD_PINPOINTER_MODEL="/home/rounak-banga/pin-pointer/models/v2/pinpointer-model-v2.json",
               KICAD_ENABLE_WXTRACE="1")
    log = WORK / "run.log"
    proc = subprocess.Popen([EESCHEMA, str(live)], env=env, stdout=open(log, "w"), stderr=subprocess.STDOUT)
    res = {"sheet": Path(sheet).name}
    s = None
    try:
        time.sleep(25)
        hover_matrix.activate()
        s = mi._Input()
        mi.move(s, *hover_matrix.CENTRE)
        mi.key(s, "Control_L+Home")
        time.sleep(3)
        res["startup_rss_mib"] = rss_mib(proc.pid)
        x0, y0, x1, y1 = hover_matrix.CANVAS
        rng = random.Random(5)

        def sweep(seconds):
            end = time.time() + seconds
            while time.time() < end:
                mi.move(s, rng.randint(x0 + 20, x1 - 20), rng.randint(y0 + 20, y1 - 20))
                time.sleep(0.02)

        def pins_from(mapping):
            ax, bx, ay, by = mapping
            design = parse_schematic(live.read_text(), file_name=live.name)
            out = []
            for p in design.pins:
                x, y = round(ax * p.x + bx), round(ay * p.y + by)
                if x0 + 3 <= x <= x1 - 3 and y0 + 3 <= y <= y1 - 3:
                    out.append((x, y))
            return out

        pins = []

        def hover_pins(seconds):
            end = time.time() + seconds
            i = 0
            while time.time() < end and pins:
                x, y = pins[i % len(pins)]
                hs.hover(s, str(log), x, y, wait=0.08, park=(x0 + 1, y0 + 1))
                i += 1

        res["off_idle"] = phase(proc.pid, 30)
        res["off_motion"] = phase(proc.pid, 30, sweep)
        hover_matrix.activate()
        mi.key(s, "Control_L+Shift_L+p")                     # feature on (the `motion` trace needs it for the mapping)
        time.sleep(2)
        mi.move(s, *hover_matrix.CENTRE)
        mapping = hs.exact_mapping(s, str(log), hover_matrix.CANVAS, out=lambda *a: None)
        if mapping:
            pins.extend(pins_from(mapping))
        res["pins_in_view"] = len(pins)
        res["on_idle"] = phase(proc.pid, 30)
        res["on_motion_random"] = phase(proc.pid, 30, sweep)
        res["on_pin_hover"] = phase(proc.pid, 30, hover_pins)
        res["on_idle_after"] = phase(proc.pid, 30)
        hover_matrix.activate()
        mi.key(s, "Control_L+Shift_L+p")                     # feature off again, model stays loaded
        time.sleep(2)
        res["off_pin_hover_after"] = phase(proc.pid, 30, hover_pins)
        res["off_idle_after"] = phase(proc.pid, 30)
        text = log.read_text(errors="replace")
        import re
        m = re.findall(r"model loaded from \S+ in (\d+) ms", text)
        res["model_load_ms"] = int(m[-1]) if m else None
        sug = [float(x) for x in re.findall(r"suggest \S+ \S+: \d+ results in ([\d.]+) ms", text)]
        if sug:
            sug.sort()
            res["suggest_ms"] = {"n": len(sug), "median": sug[len(sug) // 2], "p95": sug[int(0.95 * (len(sug) - 1))],
                                 "max": sug[-1]}
    finally:
        if s:
            s.stop()
        proc.terminate()
    print(json.dumps(res, indent=1))
    Path(out_path).write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:])

#!/usr/bin/env python3
"""place_probe.py over the demo sheets on a virtual display: placements checked against KiCad's own connectivity.

  virtual_matrix.py SHEET_DIR OUT.jsonl

A virtual X server must be running on PP_DISPLAY (for example Xephyr inside a headless compositor).  Only processes
started here are ever stopped.  Cases: per sheet two signal pins x ranks 1-3 and one undo, plus the chip's top and bottom
pins x ranks 1-3 (the placer leaves those vertically first).
"""
import glob
import json
import os
import subprocess as real_subprocess
import sys
import time
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "src"))

import virtual_input as vi  # noqa: E402

os.environ["DISPLAY"] = vi.DISPLAY
os.environ.pop("WAYLAND_DISPLAY", None)

import hover_matrix  # noqa: E402
import place_matrix  # noqa: E402
import place_probe  # noqa: E402

from pinpointer.normalize.anchors import AnchorRegistry  # noqa: E402
from pinpointer.parse.kicad_parser import parse_schematic  # noqa: E402
from pinpointer.service.engine import collect_chip_pin_attachments  # noqa: E402

WORK = Path(os.environ.get("PP_E2E_WORK", Path.home() / "src" / "scratch" / "virtual_matrix"))
KICAD_BUILD = Path(os.environ.get("KICAD_BUILD", Path.home() / "src" / "kicad-build"))


def launcher() -> Path:
    cfg = WORK / "cfg"
    if not cfg.exists():
        import shutil
        shutil.copytree(os.environ.get("PP_E2E_CONFIG", Path.home() / "src" / "scratch" / "demo_capture" / "kcfg"), cfg)
    sh = WORK / "eeschema.sh"
    libs = " ".join(f"{v}_SYMBOL_DIR=/usr/share/kicad/symbols" for v in ("KICAD", "KICAD10", "KICAD11"))
    sh.write_text(f"""#!/bin/sh
unset WAYLAND_DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS
export DISPLAY={vi.DISPLAY} GDK_BACKEND=x11 GDK_SCALE=2 KICAD_RUN_FROM_BUILD_DIR=1 KICAD_CONFIG_HOME={cfg}
export KICAD_ENABLE_WXTRACE=1 WXTRACE=KICAD_PIN_POINTER KICAD_FOOTPRINT_DIR=/usr/share/kicad/footprints {libs}
export KICAD_PINPOINTER_MODEL={ROOT}/models/v3/pinpointer-model-v3.json
exec {KICAD_BUILD}/eeschema/eeschema "$@"
""")
    sh.chmod(0o755)
    return sh


def fit_window():
    """Stands in for hover_matrix.activate: give the editor the whole virtual screen (no window manager there)."""
    ids = vi.xdo("search", "--onlyvisible", "--name", "Schematic Editor").split()
    if ids:
        vi.xdo("windowmove", ids[0], 0, 0, "windowsize", ids[0], 2560, 1440)
        time.sleep(0.5)


class Patient:
    """time for place_probe: its fixed wait after launching the editor becomes "until the sheet is open"."""

    def __init__(self, processes):
        self.processes = processes

    def sleep(self, seconds):
        if seconds >= 15:                                        # large sheets take longer than that to load
            title = f"{self.processes.sheet} — Schematic Editor"     # the bare title appears before the sheet is read
            for _ in range(120):
                if any(vi.xdo("getwindowname", w).lstrip("*").startswith(title)
                       for w in vi.xdo("search", "--onlyvisible", "--name", "Schematic Editor").split()):
                    break
                time.sleep(1)
            time.sleep(6)
        else:
            time.sleep(seconds)

    def __getattr__(self, name):
        return getattr(time, name)


class OwnProcesses:
    """subprocess for place_probe, with its machine-wide `pkill eeschema` replaced by ending what we started."""

    def __init__(self):
        self.started = []
        self.sheet = ""

    def Popen(self, cmd, *a, **k):
        self.sheet = Path(cmd[-1]).stem
        p = real_subprocess.Popen(cmd, *a, **k)
        self.started.append(p)
        return p

    def run(self, cmd, *a, **k):
        if isinstance(cmd, (list, tuple)) and cmd and cmd[0] == "pkill":
            for p in self.started:
                if p.poll() is None:
                    p.kill()
                    p.wait()
            self.started.clear()
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")
        return real_subprocess.run(cmd, *a, **k)

    def __getattr__(self, name):
        return getattr(real_subprocess, name)


def cases(sheet: Path):
    anchors = AnchorRegistry(ROOT / "configs" / "anchors.yaml")
    design = parse_schematic(sheet.read_text(), file_name=sheet.name)
    info = collect_chip_pin_attachments(design, anchors)
    ref, chip = next(iter(info.items()))
    _, pins = place_matrix.pick_pins(str(sheet))
    out = [(pn, r, False) for pn in pins for r in (1, 2, 3)] + [(pins[0], 1, True)]
    ys = [p["y"] for p in chip["pins"]]
    for edge in (min(ys), max(ys)):                              # one pin on the top row, one on the bottom row
        number = next(p["number"] for p in chip["pins"] if p["y"] == edge)
        if number not in pins:
            out += [(number, r, False) for r in (1, 2, 3)]
    return ref, out


def main(sheet_dir: str, out_path: str):
    WORK.mkdir(parents=True, exist_ok=True)
    proxy = OwnProcesses()
    place_probe.subprocess = proxy
    place_probe.time = Patient(proxy)
    place_probe.mi = vi
    place_probe.LAUNCHER = str(launcher())
    place_probe.WORKDIR = WORK / "p6"
    place_probe.LOG = place_probe.WORKDIR / "run.log"
    hover_matrix.activate = fit_window
    hover_matrix.CENTRE = (940, 720)
    hover_matrix.CANVAS = (90, 150, 1790, 1290)
    place_probe.hs._Input = vi._Input
    sheets = sorted(Path(p) for p in glob.glob(os.path.join(sheet_dir, "*.kicad_sch")) if "power" not in Path(p).name)
    done = set()
    if Path(out_path).exists():                                  # resumable: the machine this runs on can crash
        done = {(r["sheet"], r["pin"], r["rank"], "undo_restores_original" in r)
                for r in map(json.loads, Path(out_path).read_text().splitlines())}
    with open(out_path, "a") as out:
        for sheet in sheets:
            try:
                ref, todo = cases(sheet)
            except StopIteration:
                continue
            for pin, rank, undo in todo:
                if (sheet.name, pin, rank, undo) in done:
                    continue
                try:
                    res = place_probe.run(str(sheet), ref, pin, rank, undo=undo)
                except Exception as exc:                         # one bad case must not hide the others
                    res = {"sheet": sheet.name, "chip": ref, "pin": pin, "rank": rank, "undo": undo, "exception": repr(exc)}
                out.write(json.dumps(res, ensure_ascii=False) + "\n")
                out.flush()
                print(json.dumps({k: res.get(k) for k in ("sheet", "pin", "rank", "placed", "refused", "same_connectivity",
                                                          "kicad_keeps_connections", "undo_restores_original", "error",
                                                          "exception")}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])

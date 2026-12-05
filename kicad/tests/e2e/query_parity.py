#!/usr/bin/env python3
"""Parity of the live query builder against the offline Python graph code on the demo sheets.

For each sheet: hover one pin of the first anchor chip in a running-from-scratch Eeschema and read the
"query" trace line (the per-pin attachments and board size the native engine was given), then compare it with
collect_chip_pin_attachments() on the same file.  Needs KICAD_ENABLE_WXTRACE=1 (the launcher below sets it).

  query_parity.py LAUNCHER SHEET_DIR LOG [sheet-glob]
"""
import glob
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hover_matrix  # noqa: E402
import hover_sweep as hs  # noqa: E402
import mutter_input as mi  # noqa: E402

from pinpointer.normalize.anchors import AnchorRegistry  # noqa: E402
from pinpointer.parse.kicad_parser import parse_schematic  # noqa: E402
from pinpointer.service.engine import collect_chip_pin_attachments  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
QUERY = re.compile(r"query (\S+) (\S+) board=(\d+) top=(.*?) byPin=(.*)$")


def parse_by_pin(text):
    out = {}
    for item in text.split(";"):
        if "=" in item:
            pin, labels = item.split("=", 1)
            out[pin] = sorted(x for x in labels.split("|") if x)
    return out


def main(launcher, sheet_dir, log, pattern="*.kicad_sch"):
    anchors = AnchorRegistry(ROOT / "configs" / "anchors.yaml")
    sheets = sorted(p for p in glob.glob(os.path.join(sheet_dir, pattern)) if "power" not in p)
    total = same = 0
    for sheet in sheets:
        design = parse_schematic(Path(sheet).read_text(), file_name=Path(sheet).name)
        info = collect_chip_pin_attachments(design, anchors)
        if not info:
            print(Path(sheet).name, "no anchor chip")
            continue
        subprocess.run(["pkill", "-x", "eeschema"])
        time.sleep(2)
        proc = subprocess.Popen([launcher, sheet], env=dict(os.environ, KICAD_ENABLE_WXTRACE="1"),
                                stdout=open(log, "w"), stderr=subprocess.STDOUT)
        time.sleep(15)
        hover_matrix.activate()
        s = mi._Input()
        try:
            mi.move(s, 700, 500)
            mi.key(s, "Control_L+Home")
            time.sleep(1.5)
            rect = hover_matrix.CANVAS
            ax, bx, ay, by = hs.fit(hs.calibrate(s, log, rect, out=lambda *a: None))
            for ref, chip in info.items():
                part = next(p for p in design.parts if p.ref == ref)
                pins = [p for p in design.pins if p.part_id == part.part_id]
                for pin in pins:
                    x, y = round(ax * pin.x + bx), round(ay * pin.y + by)
                    if not (rect[0] + 3 <= x <= rect[2] - 3 and rect[1] + 3 <= y <= rect[3] - 3):
                        continue
                    hs.hover(s, log, x, y, wait=0.3, park=(rect[0] + 1, rect[1] + 1))
                    m = None
                    for line in Path(log).read_text(errors="replace").splitlines():
                        mm = QUERY.search(line)
                        if mm and mm.group(1) == ref:
                            m = mm
                    if m:
                        break
                if not m:
                    print(Path(sheet).name, ref, "no query line (chip not on screen?)")
                    continue
                live = parse_by_pin(m.group(5))
                ref_by_pin = {k: sorted(v) for k, v in chip["attachments_by_pin"].items()}
                pins_all = sorted(set(live) | set(ref_by_pin))
                diffs = [(k, live.get(k), ref_by_pin.get(k)) for k in pins_all if live.get(k) != ref_by_pin.get(k)]
                total += len(pins_all)
                same += len(pins_all) - len(diffs)
                print(f"{Path(sheet).name} {ref}: board live={m.group(3)} py={len(chip['board_parts'])}, "
                      f"pins with attachments {len(pins_all)}, identical {len(pins_all) - len(diffs)}")
                for d in diffs[:8]:
                    print("   diff", d)
        finally:
            s.stop()
            proc.terminate()
    print(f"TOTAL pins identical {same}/{total}")


if __name__ == "__main__":
    main(*sys.argv[1:])

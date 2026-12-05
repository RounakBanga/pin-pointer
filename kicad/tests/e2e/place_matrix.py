#!/usr/bin/env python3
"""Run place_probe over the demo sheets: two pins of the first anchor chip x ranks 1-3, plus one undo check per sheet.

  place_matrix.py SHEET_DIR OUT_JSONL [sheet-glob]
"""
import glob
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import place_probe  # noqa: E402

from pinpointer.normalize.anchors import AnchorRegistry  # noqa: E402
from pinpointer.parse.kicad_parser import parse_schematic  # noqa: E402
from pinpointer.service.engine import collect_chip_pin_attachments  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]


def pick_pins(sheet):
    anchors = AnchorRegistry(ROOT / "configs" / "anchors.yaml")
    design = parse_schematic(Path(sheet).read_text(), file_name=Path(sheet).name)
    info = collect_chip_pin_attachments(design, anchors)
    ref, chip = next(iter(info.items()))
    seen_at = {}
    for p in chip["pins"]:                       # one pin per position: stacked pins cannot be told apart by hovering
        seen_at.setdefault((p["x"], p["y"]), p)
    pins = [p for p in seen_at.values() if p["connected"] and p["etype"] in ("input", "bidirectional")]
    pins = [p for p in pins if p["number"].isdigit()] or pins
    want = int(os.environ.get("PP_MATRIX_PINS", "2"))
    if want > 2 and len(pins) > want:        # evenly spaced pins along the chip
        return ref, [pins[round(i * (len(pins) - 1) / (want - 1))]["number"] for i in range(want)]
    return ref, [pins[1]["number"], pins[len(pins) // 2]["number"]] if len(pins) > 2 else [p["number"] for p in pins[:2]]


def main(sheet_dir, out_path, pattern="*.kicad_sch"):
    sheets = sorted(p for p in glob.glob(os.path.join(sheet_dir, pattern)) if "power" not in p)
    with open(out_path, "w") as out:
        for sheet in sheets:
            ref, pins = pick_pins(sheet)
            cases = [(pn, r, False) for pn in pins for r in (1, 2, 3)]
            cases.append((pins[0], 1, True))
            cases.append((pins[-1], 2, True))
            for pin, rank, undo in cases:
                try:
                    res = place_probe.run(sheet, ref, pin, rank, undo=undo)
                except Exception as exc:   # keep going: one bad case must not hide the others
                    res = {"sheet": Path(sheet).name, "chip": ref, "pin": pin, "rank": rank, "undo": undo,
                           "exception": repr(exc)}
                out.write(json.dumps(res, ensure_ascii=False) + "\n")
                out.flush()


if __name__ == "__main__":
    main(*sys.argv[1:])

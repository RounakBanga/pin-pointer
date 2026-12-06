#!/usr/bin/env python3
"""P5 gate: the native top-3 equals the Python reference top-3 for every anchor-chip pin of the demo sheets.

For each sheet the built Eeschema is driven with the real pointer; every pin of every anchor chip is hovered and
the `query` trace line (labels the engine returned, plus the facts it was given) is read.  The same pin is then
asked of the Python reference engine (model v2, no hint features) from Python's own graph of the same file.

A pin counts as COMPARABLE when the live facts (attachments of that pin and board size) equal Python's; there the
two top-3 lists must be identical.  Pins whose facts differ (KiCad's connectivity is more complete than the Python
parser's) are reported separately, never mixed into the pass rate.  `suggest` latencies are summarised too.

  top3_parity.py LAUNCHER SHEET_DIR LOG [sheet-glob]       (needs the pointer; sets KICAD_ENABLE_WXTRACE)
"""
import glob
import os
import re
import statistics
import subprocess
import sys
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hover_matrix  # noqa: E402
import hover_sweep as hs  # noqa: E402
import mutter_input as mi  # noqa: E402

from pinpointer.normalize.anchors import AnchorRegistry  # noqa: E402
from pinpointer.normalize.values import detect_family, is_stoplist, normalize_part_key  # noqa: E402
from pinpointer.parse.kicad_parser import parse_schematic  # noqa: E402
from pinpointer.service.engine import PinPointerEngine, collect_chip_pin_attachments  # noqa: E402
from pinpointer.stage2.reranker import Stage2Reranker  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
QUERY = re.compile(r"query (\S+) (\S+) board=(\d+) flags=(\S*) top=(.*?) byPin=(.*)$")
SUGGEST = re.compile(r"suggest (\S+) (\S+): \d+ results in ([\d.]+) ms")


def parse_by_pin(text):
    out = {}
    for item in text.split(";"):
        if "=" in item:
            pin, labels = item.split("=", 1)
            out[pin] = sorted(x for x in labels.split("|") if x)
    return out


def reference_engine():
    """The Python reference of the model the editor ships: Stage 1 + the cross-pin context ranker (models/v3)."""
    import json
    import pickle

    import lightgbm as lgb
    eng = PinPointerEngine(ROOT)
    eng.stage1 = pickle.load(open(ROOT / "models" / "stage1.pkl", "rb"))
    s2 = Stage2Reranker()
    s2.model = lgb.Booster(model_file=str(ROOT / "models" / "v3-context-removal" / "ranker.txt"))
    eng.stage2 = s2
    eng.ctx_vocab = json.loads((ROOT / "models" / "v3-context-removal" / "vocab.json").read_text())
    eng.embedder = None
    eng.models_loaded = True
    return eng


def main(launcher, sheet_dir, log, pattern="*.kicad_sch"):
    anchors = AnchorRegistry(ROOT / "configs" / "anchors.yaml")
    eng = reference_engine()
    sheets = sorted(p for p in glob.glob(os.path.join(sheet_dir, pattern)) if "power" not in p)
    tot = comparable = equal = 0
    mismatches, latencies, firsts = [], [], []
    for sheet in sheets:
        design = parse_schematic(Path(sheet).read_text(), file_name=Path(sheet).name)
        info = collect_chip_pin_attachments(design, anchors)
        full_board = []
        for bp in design.parts:
            if bp.is_power:
                continue
            fam = detect_family(bp.ref, bp.lib_id, bp.value, bp.keywords)
            if is_stoplist(bp.ref, fam, bp.value, bp.keywords):
                continue
            full_board.append({"part_id": bp.part_id, "ref": bp.ref, "lib_id": bp.lib_id, "value": bp.value,
                               "family": fam, "part_key": normalize_part_key(bp.lib_id, bp.value)})
        for chip in info.values():  # the collector's board omits one part (it is a leave-one-out training event)
            chip["board_parts"] = full_board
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
        seen = {}
        first_done = False
        try:
            mi.move(s, *hover_matrix.CENTRE)
            mi.key(s, "Control_L+Home")
            time.sleep(1.5)
            rect = hover_matrix.CANVAS
            mapping = hs.exact_mapping(s, log, rect, out=lambda *a: None)
            if not mapping:
                print(Path(sheet).name, "no mapping")
                continue
            ax, bx, ay, by = mapping
            for ref in info:
                part = next(p for p in design.parts if p.ref == ref)
                for pin in [p for p in design.pins if p.part_id == part.part_id]:
                    x, y = round(ax * pin.x + bx), round(ay * pin.y + by)
                    if not (rect[0] + 3 <= x <= rect[2] - 3 and rect[1] + 3 <= y <= rect[3] - 3):
                        continue
                    off = len(Path(log).read_text(errors="replace"))
                    hs.hover(s, log, x, y, wait=0.12, park=(rect[0] + 1, rect[1] + 1))
                    time.sleep(0.05)
                    tail = Path(log).read_text(errors="replace")[off:]
                    for line in tail.splitlines():
                        m = QUERY.search(line)
                        if m:
                            seen[(m.group(1), m.group(2))] = m
                        m = SUGGEST.search(line)
                        if m:
                            (latencies if first_done else firsts).append(float(m.group(3)))
                            first_done = True
        finally:
            s.stop()
            proc.terminate()

        n = c = e = 0
        for (ref, pk), m in sorted(seen.items()):
            if ref not in info:
                continue
            chip = info[ref]
            n += 1
            live = parse_by_pin(m.group(6)).get(pk, [])
            ref_labels = sorted(chip["attachments_by_pin"].get(pk, []))
            if live != ref_labels or int(m.group(3)) != len(chip["board_parts"]):
                continue
            c += 1
            d = types.SimpleNamespace(design_uid="p5-" + Path(sheet).stem, file_name=Path(sheet).name, hints=chip["hints"])
            payload = eng.suggest_for_pin(d, {ref: chip}, ref, pk)
            want = [t["label"]["raw"] for t in payload["top3"]]
            got = m.group(5).split()
            want_flags = sorted(f"{f['pin']}:{f['expected']}" for f in payload["flags"])
            got_flags = sorted(x for x in m.group(4).split("|") if x)
            live_all = parse_by_pin(m.group(6))
            ref_all = {k: sorted(v) for k, v in chip["attachments_by_pin"].items()}
            if live_all != ref_all:  # flags look at every pin of the chip: only comparable when all facts agree
                want_flags = got_flags = []
            if want == got and want_flags == got_flags:
                e += 1
            else:
                mismatches.append((Path(sheet).name, ref, pk, got, want, got_flags, want_flags))
        tot += n
        comparable += c
        equal += e
        print(f"{Path(sheet).name}: pins hovered {n}, comparable {c}, top-3 + flags equal {e}", flush=True)

    print(f"TOTAL hovered {tot}, comparable {comparable}, equal {equal}")
    for mm in mismatches[:20]:
        print("   MISMATCH", mm)
    if latencies:
        lat = sorted(latencies)
        p95 = lat[int(0.95 * (len(lat) - 1))]
        print(f"latency ms: first-per-sheet {firsts}, warm n={len(lat)} median {statistics.median(lat):.2f} "
              f"p95 {p95:.2f} max {lat[-1]:.2f}")


if __name__ == "__main__":
    main(*sys.argv[1:])

#!/usr/bin/env python3
"""Scale test of the live pipeline over real schematics, no pointer needed.

For each sampled real schematic the built Eeschema is started with KICAD_PINPOINTER_DUMP set: it loads the sheet, asks
the live query builder (KiCad's own connectivity) for every anchor-chip pin, runs the native engine and writes one JSON
line per pin, then closes itself.  The same pins are then answered by the Python reference (own parser + same model).

Per pin the report separates
  * facts equal    : attachments of the pin (and of the chip) and the board size are identical in both worlds;
  * facts differ   : KiCad's connectivity found something else than our parser (the train/serve skew);
and for each group how often the top-3 and the omission flags are identical.  Facts-equal pins must agree 100 %
(that is the engine parity); facts-differ pins show what the skew costs.

  dump_sweep.py OUT_DIR [--n 300] [--parallel 3] [--seed 1] [--split val]
"""
import argparse
import json
import os
import pickle
import random
import re
import shutil
import subprocess
import sys
import tempfile
import types
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "src"))

from top3_parity import reference_engine  # noqa: E402

from pinpointer.normalize.anchors import AnchorRegistry  # noqa: E402
from pinpointer.normalize.values import detect_family, is_stoplist, normalize_part_key  # noqa: E402
from pinpointer.parse.kicad_parser import parse_schematic  # noqa: E402
from pinpointer.service.engine import collect_chip_pin_attachments  # noqa: E402

EESCHEMA = "/home/rounak-banga/src/kicad-build/eeschema/eeschema"
CFG_TEMPLATE = Path("/home/rounak-banga/src/scratch/cfg")
SUBSHEET = re.compile(r"\(sheet\s*\n?\s*\(at ")


def run_one(uid, work, out_dir, slot):
    sheet_dir = work / uid
    sheet_dir.mkdir(parents=True, exist_ok=True)
    sch = sheet_dir / f"{uid}.kicad_sch"
    shutil.copy(ROOT / "data" / "raw" / f"{uid}.kicad_sch", sch)
    cfg = work / f"cfg{slot}"
    if not cfg.exists():
        shutil.copytree(CFG_TEMPLATE, cfg)
    dump = out_dir / f"{uid}.ndjson"
    if dump.exists():
        dump.unlink()
    env = dict(os.environ, GDK_BACKEND="x11", KICAD_RUN_FROM_BUILD_DIR="1", KICAD_CONFIG_HOME=str(cfg),
               KICAD_SYMBOL_DIR="/usr/share/kicad/symbols", KICAD10_SYMBOL_DIR="/usr/share/kicad/symbols",
               KICAD11_SYMBOL_DIR="/usr/share/kicad/symbols", KICAD_FOOTPRINT_DIR="/usr/share/kicad/footprints",
               KICAD_PINPOINTER_MODEL=str(ROOT / "models" / "v3" / "pinpointer-model-v3.json"),
               KICAD_PINPOINTER_DUMP=str(dump))
    status = "ok"
    try:
        subprocess.run([EESCHEMA, str(sch)], env=env, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        status = "timeout"
        subprocess.run(["pkill", "-9", "-f", f"KICAD_CONFIG_HOME={cfg}"])
    shutil.rmtree(sheet_dir, ignore_errors=True)
    lines = []
    if dump.exists():
        lines = [json.loads(line) for line in dump.read_text().splitlines() if line.strip()]
    return uid, status, lines


def python_side(eng, anchors, uid):
    text = (ROOT / "data" / "raw" / f"{uid}.kicad_sch").read_text(errors="replace")
    design = parse_schematic(text, file_name=f"{uid}.kicad_sch")
    info = collect_chip_pin_attachments(design, anchors)
    full_board = []
    for bp in design.parts:
        if bp.is_power:
            continue
        fam = detect_family(bp.ref, bp.lib_id, bp.value, bp.keywords)
        if is_stoplist(bp.ref, fam, bp.value, bp.keywords):
            continue
        full_board.append({"part_id": bp.part_id, "ref": bp.ref, "lib_id": bp.lib_id, "value": bp.value, "family": fam,
                           "part_key": normalize_part_key(bp.lib_id, bp.value)})
    for chip in info.values():
        chip["board_parts"] = full_board
    out = {}
    for ref, chip in info.items():
        d = types.SimpleNamespace(design_uid="sweep-" + uid, file_name=f"{uid}.kicad_sch", hints=chip["hints"])
        seen = {}
        for pin in chip["pins"]:                      # symbols may reuse a pin number: key by (number, pin key)
            seen.setdefault((pin["number"], pin.get("pin_key")), pin)
        for (number, pk), pin in seen.items():
            if pk is None:
                continue
            payload = eng.suggest_for_pin(d, {ref: chip}, ref, pk)
            out[(ref, number, pk)] = {
                "pin_key": pk, "top": [t["label"]["raw"] for t in payload["top3"]],
                "flags": sorted(f"{f['pin']}:{f['expected']}" for f in payload["flags"]),
                "attach": {k: sorted(v) for k, v in chip["attachments_by_pin"].items()}, "board": len(full_board),
                "parts": sorted(({"label": p["label"], "pins": sorted(p["pins"])} for p in chip["context_parts"].values()),
                                key=lambda x: json.dumps(x, sort_keys=True))}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out_dir")
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--split", default="val")
    ap.add_argument("--reuse", action="store_true", help="compare existing OUT_DIR/*.ndjson, do not start Eeschema")
    a = ap.parse_args()
    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    events = pickle.load(open(ROOT / "data" / "processed" / f"events_{a.split}.pkl", "rb"))
    uids = sorted({e["design_uid"] for e in events})
    del events
    random.Random(a.seed).shuffle(uids)
    flat = []
    for u in uids:
        if not SUBSHEET.search((ROOT / "data" / "raw" / f"{u}.kicad_sch").read_text(errors="replace")):
            flat.append(u)
        if len(flat) >= a.n:
            break
    print(f"{len(uids)} anchor designs in {a.split}; sweeping {len(flat)} single-sheet ones", flush=True)

    work = Path(tempfile.mkdtemp(prefix="dump_sweep_", dir="/home/rounak-banga/src/scratch"))
    results = {}
    if a.reuse:
        for u in flat:
            f = out_dir / f"{u}.ndjson"
            lines = [json.loads(line) for line in f.read_text().splitlines() if line.strip()] if f.exists() else []
            results[u] = ("ok", lines)
        flat = []
    with ThreadPoolExecutor(a.parallel) as pool:
        futs = [pool.submit(run_one, u, work, out_dir, i % a.parallel) for i, u in enumerate(flat)]
        for i, f in enumerate(futs, 1):
            uid, status, lines = f.result()
            results[uid] = (status, lines)
            if i % 10 == 0:
                print(f"{i}/{len(flat)} (timeouts so far {sum(1 for s, _ in results.values() if s == 'timeout')})", flush=True)

    eng = reference_engine()
    anchors = AnchorRegistry(ROOT / "configs" / "anchors.yaml")
    tally = Counter()
    mism = []
    for uid, (status, lines) in results.items():
        tally[f"design_{status}" + ("" if lines else "_no_output")] += 1
        if not lines:
            continue
        ref_side = python_side(eng, anchors, uid)
        for ln in lines:
            key = (ln["chip_ref"], ln["pin_number"], ln["pin_key"])
            py = ref_side.get(key)
            if py is None:
                tally["native_pin_unknown_to_python"] += 1
                continue
            parts_equal = (sorted(ln.get("parts", []), key=lambda x: json.dumps(x, sort_keys=True))
                           == py["parts"])
            facts_equal = (ln["attach"] == py["attach"] and ln["board"] == py["board"] and parts_equal)
            own_equal = ln["attach"].get(ln["pin_key"], []) == py["attach"].get(ln["pin_key"], [])
            board_equal = ln["board"] == py["board"]
            if not facts_equal:
                tally["differ_own_pin"] += not own_equal
                tally["differ_board_size"] += not board_equal
                tally["differ_only_other_pins"] += own_equal and board_equal
                tally["differ_other_pins_flags_equal"] += sorted(ln["flags"]) == py["flags"]
                tally["own_pin_differs_top3_equal"] += (not own_equal) and ln["top"] == py["top"]
            grp = "facts_equal" if facts_equal else "facts_differ"
            tally[f"{grp}"] += 1
            same_top = ln["top"] == py["top"]
            same_flags = sorted(ln["flags"]) == py["flags"] if facts_equal else None
            tally[f"{grp}_top3_equal"] += same_top
            if facts_equal:
                tally["facts_equal_flags_equal"] += bool(same_flags)
            if not same_top and len(mism) < 40:
                mism.append({"uid": uid, "chip": key, "group": grp, "native": ln["top"], "python": py["top"]})
    summary = dict(tally)
    summary["designs"] = len(results)
    print(json.dumps(summary, indent=1))
    json.dump({"summary": summary, "mismatches": mism}, open(out_dir / "summary.json", "w"), indent=1)
    for m in mism[:15]:
        print("  MISMATCH", m)
    shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()

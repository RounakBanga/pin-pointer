#!/usr/bin/env python3
"""
Train/serve skew, measured.  The models were trained on nets found by our own parser (src/pinpointer/parse); the native
integration serves from KiCad's connectivity engine.  How different are the two?

For a random sample of real schematics (one sheet each, as in the dataset) this compares, with `kicad-cli sch export
netlist` as ground truth:
  * net level  - fraction of KiCad's multi-pin nets that the parser reproduces exactly;
  * chip-pin level - for every pin of every anchor chip: is the set of OTHER parts' pins on its net identical?
Mismatches are classified (parser net is a subset / superset of KiCad's / other).

  sweep_parser_vs_kicad.py OUT.json [--n 3000] [--workers 5] [--seed 1]
"""
from __future__ import annotations

import argparse
import glob
import json
import random
import subprocess
import sys
import tempfile
from collections import Counter
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from validate_parser import kicad_cli_nets  # noqa: E402

from pinpointer.normalize.anchors import AnchorRegistry  # noqa: E402
from pinpointer.parse.kicad_parser import parse_schematic  # noqa: E402
from pinpointer.service.engine import collect_chip_pin_attachments  # noqa: E402

ANCHORS = None


def init():
    global ANCHORS
    ANCHORS = AnchorRegistry(ROOT / "configs" / "anchors.yaml")


def classify(mine: set, theirs: set) -> str:
    if mine == theirs:
        return "equal"
    if mine < theirs:
        return "parser_subset"
    if mine > theirs:
        return "parser_superset"
    return "other"


def one(path):
    out = {"file": Path(path).name, "ok": False}
    try:
        text = Path(path).read_text(errors="replace")
        d = parse_schematic(text, file_name=Path(path).name)
        # kicad-cli on a copy in its own directory (it writes lock files next to the sheet)
        with tempfile.TemporaryDirectory() as tmp:
            sch = Path(tmp) / "s.kicad_sch"
            sch.write_text(text)
            try:
                nets_k = kicad_cli_nets(sch)
            except subprocess.TimeoutExpired:
                out["error"] = "kicad-cli timeout"
                return out
        if nets_k is None:
            out["error"] = "kicad-cli failed"
            return out
        part_by_id = {p.part_id: p for p in d.parts}
        groups = {}
        pin_group = {}
        for pin in d.pins:
            p = part_by_id.get(pin.part_id)
            if not p or p.is_power or p.ref.startswith("#"):
                continue
            nid = d.pin_net.get(pin.pin_id)
            if nid:
                groups.setdefault(nid, set()).add((p.ref, pin.number))
                pin_group[(p.ref, pin.number)] = nid
        mine = [g for g in groups.values() if len(g) >= 2]
        out["nets_kicad"] = len(nets_k)
        out["nets_equal"] = sum(1 for n in nets_k.values() if n in mine)
        # chip-pin level
        kicad_net_of = {}
        for nodes in nets_k.values():
            for node in nodes:
                kicad_net_of[node] = nodes
        info = collect_chip_pin_attachments(d, ANCHORS)
        cls = Counter()
        for ref, chip in info.items():
            for pin in chip["pins"]:
                key = (ref, pin["number"])
                theirs = {n for n in kicad_net_of.get(key, {key}) if n != key and n[0] != ref}
                gid = pin_group.get(key)
                mine_set = {n for n in groups.get(gid, {key}) if n != key and n[0] != ref} if gid else set()
                cls[classify(mine_set, theirs)] += 1
        out["chip_pins"] = dict(cls)
        out["has_anchor"] = bool(info)
        out["ok"] = True
    except Exception as exc:   # one bad file must not stop the sweep
        out["error"] = repr(exc)[:200]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--n", type=int, default=3000)
    ap.add_argument("--workers", type=int, default=5)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    files = sorted(glob.glob(str(ROOT / "data" / "raw" / "*.kicad_sch")))
    random.Random(a.seed).shuffle(files)
    files = files[:a.n]
    res = []
    with Pool(a.workers, initializer=init) as pool:
        for i, r in enumerate(pool.imap_unordered(one, files, chunksize=4), 1):
            res.append(r)
            if i % 200 == 0:
                print(f"{i}/{len(files)}", flush=True)
    ok = [r for r in res if r["ok"]]
    nk = sum(r["nets_kicad"] for r in ok)
    ne = sum(r["nets_equal"] for r in ok)
    cp = Counter()
    for r in ok:
        cp.update(r["chip_pins"])
    anchors = [r for r in ok if r["has_anchor"]]
    summary = {
        "files": len(files), "compared": len(ok), "errors": Counter(r.get("error", "")[:40] for r in res if not r["ok"]),
        "nets_kicad": nk, "nets_equal": ne, "net_exact_rate": ne / max(1, nk),
        "anchor_designs": len(anchors), "anchor_pin_classes": dict(cp),
        "anchor_pin_equal_rate": cp["equal"] / max(1, sum(cp.values())),
    }
    print(json.dumps(summary, indent=1, default=dict))
    json.dump({"summary": summary, "rows": res}, open(a.out, "w"), default=dict)


if __name__ == "__main__":
    main()

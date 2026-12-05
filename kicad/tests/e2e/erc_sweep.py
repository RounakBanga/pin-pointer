#!/usr/bin/env python3
"""ERC before/after for every placement kept by place_probe (p6_saved/), with the kicad-cli built from the same tree.

A placement must not make the schematic worse: for each violation type, the count after must not exceed the count
before.  Reports the types that got worse.

  erc_sweep.py SAVED_DIR PROJ_DIR OUT.json
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

CLI = "/home/rounak-banga/src/kicad-build/kicad/kicad-cli"
ENV = dict(os.environ, KICAD_RUN_FROM_BUILD_DIR="1", KICAD_CONFIG_HOME="/home/rounak-banga/src/scratch/cfg", KICAD_SYMBOL_DIR="/usr/share/kicad/symbols",
           KICAD10_SYMBOL_DIR="/usr/share/kicad/symbols", KICAD11_SYMBOL_DIR="/usr/share/kicad/symbols",
           KICAD_FOOTPRINT_DIR="/usr/share/kicad/footprints")


def counts(proj, stem, text):
    with tempfile.TemporaryDirectory() as tmp:
        for f in Path(proj).glob("*.kicad_sch"):
            shutil.copy(f, tmp)
        main = Path(tmp) / f"{stem}.kicad_sch"
        main.write_text(text)
        out = Path(tmp) / "o.json"
        r = subprocess.run([CLI, "sch", "erc", "--format", "json", "--severity-all", "-o", str(out), str(main)],
                           capture_output=True, text=True, env=ENV, timeout=180)
        if not out.exists():
            raise RuntimeError(f"erc failed: {r.stderr[-200:]}")
        c = {}
        for sh in json.loads(out.read_text()).get("sheets", []):
            for v in sh.get("violations", []):
                c[v["type"]] = c.get(v["type"], 0) + 1
        return c


def main(saved_dir, proj_dir, out_path):
    saved = Path(saved_dir)
    base_cache, rows = {}, []
    for f in sorted(saved.glob("*__*_r?.kicad_sch")):
        stem = f.name.split("__")[0]
        if stem not in base_cache:
            base_cache[stem] = counts(proj_dir, stem, (saved / f"{stem}__base.kicad_sch").read_text())
        try:
            after = counts(proj_dir, stem, f.read_text())
        except Exception as exc:
            rows.append({"file": f.name, "error": repr(exc)[:120]})
            continue
        before = base_cache[stem]
        worse = {k: after[k] - before.get(k, 0) for k in after if after[k] > before.get(k, 0)}
        rows.append({"file": f.name, "worse": worse, "total_before": sum(before.values()), "total_after": sum(after.values())})
        print(rows[-1], flush=True)
    bad = [r for r in rows if r.get("worse")]
    print(f"{len(rows)} placements checked, {len(bad)} with a worse ERC type, {sum(1 for r in rows if 'error' in r)} errors")
    Path(out_path).write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:])

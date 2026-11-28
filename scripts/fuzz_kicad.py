#!/usr/bin/env python3
"""
Fuzz Pin-Pointer's writer + SVG pipeline against real KiCad 10 CLI across
50 diverse real schematics and multiple component families (resistor, capacitor,
led, diode, switch, crystal, transistor).
"""
from __future__ import annotations

import glob
import random
import subprocess
import tempfile
from pathlib import Path

from pinpointer.kicad.writer import apply_suggestion, restore_backup
from pinpointer.normalize.anchors import AnchorRegistry
from pinpointer.parse import parse_schematic
from pinpointer.service.engine import export_kicad_svg

ROOT = Path(__file__).resolve().parents[1]
LABELS = [
    "resistor:pullup:4.7k-10k",
    "capacitor:bypass_to_gnd:100nF-1µF",
    "led:indicator",
    "diode:esd_protection",
    "switch:user_button",
    "crystal:clock_source",
    "transistor:switch",
]


def main():
    anchors = AnchorRegistry(ROOT / "configs" / "anchors.yaml")
    files = sorted(glob.glob(str(ROOT / "demo" / "*.kicad_sch"))) + sorted(
        glob.glob(str(ROOT / "data" / "raw" / "*.kicad_sch"))
    )[:800]

    rng = random.Random(42)
    tested = 0
    passed = 0
    failures = []

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        for f in files:
            if tested >= 50:
                break
            p = Path(f)
            text = p.read_text(errors="replace")
            design = parse_schematic(text, file_name=p.name)
            if design.parse_errors:
                continue

            anchor_part = next(
                (pt for pt in design.parts if not pt.is_power and anchors.resolve_chip(pt.lib_id, pt.value, pt.ref)),
                None,
            )
            if not anchor_part:
                continue
            pins = [pn for pn in design.pins if pn.part_id == anchor_part.part_id]
            if not pins:
                continue

            work = tmp_dir / f"fuzz_{tested}.kicad_sch"
            work.write_text(text, encoding="utf-8")

            # Baseline kicad-cli netlist check
            net0 = tmp_dir / f"net0_{tested}.net"
            r0 = subprocess.run(
                ["kicad-cli", "sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(net0), str(work)],
                capture_output=True, text=True, timeout=15,
            )
            if r0.returncode != 0:
                continue

            tested += 1
            pin = rng.choice(pins)
            label = LABELS[tested % len(LABELS)]
            orig_bytes = work.read_bytes()

            try:
                res = apply_suggestion(work, anchor_part.ref, pin.name or pin.number, label)
                assert res.applied, res.message

                net1 = tmp_dir / f"net1_{tested}.net"
                r1 = subprocess.run(
                    ["kicad-cli", "sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(net1), str(work)],
                    capture_output=True, text=True, timeout=15,
                )
                assert r1.returncode == 0, f"kicad-cli netlist failed: {r1.stderr}"

                svg = export_kicad_svg(work.read_text(errors="replace"))
                assert svg and "<svg" in svg, "SVG export failed"

                restore_backup(work, Path(res.backup_path))
                assert work.read_bytes() == orig_bytes, "Undo not byte-identical"
                passed += 1
            except Exception as e:
                failures.append((p.name, label, str(e)))

    print(f"Fuzz result: {passed}/{tested} passed")
    for fn, lbl, err in failures[:10]:
        print(f"  FAIL {fn} ({lbl}): {err}")
    assert passed == tested and tested >= 50


if __name__ == "__main__":
    main()

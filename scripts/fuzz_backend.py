#!/usr/bin/env python3
"""
Comprehensive backend fuzzer across 200 real schematics from data/raw/:
- Parser & graph extraction
- PinPointerEngine.suggest_for_pin (latency p50/p95/max, schema, rules, 0<=p_seen<=1)
- Omission detector
- 50-file KiCad 10 CLI write-back + netlist + SVG + byte-identical undo
"""
from __future__ import annotations

import glob
import random
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

from pinpointer.kicad.writer import apply_suggestion, restore_backup
from pinpointer.omission.detector import detect_omissions
from pinpointer.parse import parse_schematic
from pinpointer.service.engine import (
    PinPointerEngine,
    collect_chip_pin_attachments,
    export_kicad_svg,
)

ROOT = Path(__file__).resolve().parents[1]
WRITE_LABELS = [
    "resistor:pullup:4.7k-10k",
    "capacitor:bypass_to_gnd:100nF-1µF",
    "led:indicator",
    "diode:esd_protection",
    "switch:user_button",
    "crystal:clock_source",
    "transistor:switch",
    "connector:header_breakout",
]


def main():
    engine = PinPointerEngine(ROOT)
    engine.load_models()
    assert engine.models_loaded

    files = sorted(glob.glob(str(ROOT / "demo" / "*.kicad_sch"))) + sorted(
        glob.glob(str(ROOT / "data" / "raw" / "*.kicad_sch"))
    )[:2500]

    rng = random.Random(42)
    designs_fuzzed = 0
    suggest_calls = 0
    suggest_latencies: list[float] = []
    omission_checks = 0
    write_tested = 0
    write_passed = 0
    failures: list[str] = []

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        for f in files:
            if designs_fuzzed >= 200:
                break
            p = Path(f)
            text = p.read_text(errors="replace")
            design = parse_schematic(text, file_name=p.name)
            if design.parse_errors or not design.parts:
                continue

            chips = collect_chip_pin_attachments(design, engine.anchors)
            if not chips:
                continue

            designs_fuzzed += 1
            for cref, cinfo in list(chips.items())[:2]:
                # Fuzz omission detector
                flags = detect_omissions(
                    chip_key=cinfo["chip_key"],
                    chip_ref=cref,
                    pin_attachments=cinfo["attachments_by_pin"],
                    rules_engine=engine.rules,
                    stage1_model=engine.stage1,
                )
                assert isinstance(flags, list)
                omission_checks += 1

                # Fuzz up to 4 pins per chip
                pins = cinfo.get("pins", [])
                for pin in rng.sample(pins, min(4, len(pins))):
                    t0 = time.perf_counter()
                    res = engine.suggest_for_pin(design, chips, cref, pin["pin_key"])
                    suggest_latencies.append((time.perf_counter() - t0) * 1000)
                    suggest_calls += 1
                    for item in res["top3"]:
                        frac = item["seen_in"]["fraction"]
                        assert 0.0 <= frac <= 1.0, f"Invalid fraction {frac}"

            # 50-file KiCad 10 write-back fuzzing
            if write_tested < 50:
                first_ref, first_chip = next(iter(chips.items()))
                if first_chip["pins"]:
                    work = tmp_dir / f"w_{write_tested}.kicad_sch"
                    work.write_text(text, encoding="utf-8")
                    net0 = tmp_dir / f"n0_{write_tested}.net"
                    r0 = subprocess.run(
                        ["kicad-cli", "sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(net0), str(work)],
                        capture_output=True, text=True, timeout=15,
                    )
                    if r0.returncode == 0:
                        write_tested += 1
                        pin = rng.choice(first_chip["pins"])
                        label = WRITE_LABELS[write_tested % len(WRITE_LABELS)]
                        orig = work.read_bytes()
                        try:
                            ares = apply_suggestion(work, first_ref, pin["name"] or pin["number"], label)
                            assert ares.applied, ares.message
                            net1 = tmp_dir / f"n1_{write_tested}.net"
                            r1 = subprocess.run(
                                ["kicad-cli", "sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(net1), str(work)],
                                capture_output=True, text=True, timeout=15,
                            )
                            assert r1.returncode == 0, r1.stderr
                            svg = export_kicad_svg(work.read_text(errors="replace"))
                            assert svg and "<svg" in svg
                            restore_backup(work, Path(ares.backup_path))
                            assert work.read_bytes() == orig
                            write_passed += 1
                        except Exception as e:
                            failures.append(f"{p.name} ({label}): {e}")

    suggest_latencies.sort()
    p50 = statistics.median(suggest_latencies)
    p95 = suggest_latencies[int(0.95 * len(suggest_latencies))]
    p99 = suggest_latencies[int(0.99 * len(suggest_latencies))]
    print(f"Fuzzed {designs_fuzzed} real schematics | {suggest_calls} suggest calls | {omission_checks} omission checks")
    print(f"Suggest latency: p50={p50:.1f}ms, p95={p95:.1f}ms, p99={p99:.1f}ms, max={max(suggest_latencies):.1f}ms")
    print(f"Write-back + KiCad 10 CLI: {write_passed}/{write_tested} passed")
    for fl in failures[:10]:
        print("  FAIL:", fl)
    assert designs_fuzzed >= 200
    assert write_passed == write_tested and write_tested >= 50


if __name__ == "__main__":
    main()

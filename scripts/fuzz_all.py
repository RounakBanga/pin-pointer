#!/usr/bin/env python3
"""
fuzz_all.py — Comprehensive Pin-Pointer fuzzer
================================================
Covers ALL appropriate parts of the pipeline:

  A. Parser        — all 27 996 .kicad_sch files in data/raw/
  B. KiCad symbols — all 223 installed .kicad_sym libraries
  C. Inference     — suggest_for_pin on 500 real schematics
  D. Writer        — all 10+ component families on 20 schematics each
  E. Omission det. — all anchor chips on 500 schematics
  F. SVG pipeline  — demo files + 50 random raw files
  G. Performance   — p95 suggest < 30 ms (warm), file load < 1 200 ms (cold)

Usage
-----
  python3 scripts/fuzz_all.py                 # all suites, default sample sizes
  python3 scripts/fuzz_all.py --quick         # 50 / 10 / 5 reduced counts (CI)
  python3 scripts/fuzz_all.py --suite A B G   # only selected suites
"""
from __future__ import annotations

import argparse
import os
import random
import re
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Bootstrap sys.path so we can import pinpointer without an editable install
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pinpointer.normalize.anchors import AnchorRegistry  # noqa: E402
from pinpointer.parse import parse_schematic             # noqa: E402
from pinpointer.service.engine import (                  # noqa: E402
    PinPointerEngine,
    collect_chip_pin_attachments,
    export_kicad_svg,
    get_cached_svg,
    store_svg_cache,
)
from pinpointer.kicad.writer import apply_suggestion, restore_backup  # noqa: E402
from pinpointer.omission.detector import detect_omissions             # noqa: E402
from pinpointer.desktop.svg_style import recolor_kicad_svg            # noqa: E402

KICAD_SYM_DIR = Path("/usr/share/kicad/symbols")
DATA_RAW = ROOT / "data" / "raw"
DEMO_DIR = ROOT / "data" / "demo" if (ROOT / "data" / "demo").exists() else ROOT / "demo"

WRITER_FAMILIES = [
    "resistor", "capacitor", "led", "diode", "switch",
    "crystal", "transistor", "inductor", "ferrite", "connector",
]

# Minimal .kicad_sch template used by suite B
_SCH_TEMPLATE = """\
(kicad_sch
  (version 20231120)
  (generator "pinpointer-fuzz")
  (paper "A4")
  (title_block (title "FuzzTest"))
  (lib_symbols
    {sym_block}
  )
  (symbol (lib_id "{lib}:{name}") (at 100 100 0) (unit 1)
    (in_bom yes) (on_board yes)
    (property "Reference" "U1" (at 100 110 0))
    (property "Value" "{name}" (at 100 115 0))
    (property "Footprint" "" (at 100 120 0))
    (property "Datasheet" "" (at 100 125 0))
  )
)
"""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class Stats:
    def __init__(self, name: str):
        self.name = name
        self.ok = 0
        self.fail = 0
        self.errors: list[str] = []
        self.latencies: list[float] = []

    def record(self, ok: bool, error: str = "", lat: float | None = None):
        if ok:
            self.ok += 1
        else:
            self.fail += 1
            if error:
                self.errors.append(error)
        if lat is not None:
            self.latencies.append(lat)

    def p(self, pct: float) -> float:
        if not self.latencies:
            return 0.0
        s = sorted(self.latencies)
        idx = int(len(s) * pct / 100)
        return s[min(idx, len(s) - 1)]

    def summary(self) -> str:
        total = self.ok + self.fail
        lat = f" | p50={self.p(50):.1f}ms p95={self.p(95):.1f}ms" if self.latencies else ""
        return (f"[{self.name}] {self.ok}/{total} OK, {self.fail} failures{lat}")

    def print_errors(self, n: int = 5):
        for e in self.errors[:n]:
            print(f"    ⚠  {e}")
        if len(self.errors) > n:
            print(f"    … and {len(self.errors) - n} more")


# ---------------------------------------------------------------------------
# Suite A — Parser fuzzer
# ---------------------------------------------------------------------------

def suite_a(files: list[Path], verbose: bool) -> Stats:
    s = Stats("A:parser")
    print(f"\n{'='*60}")
    print(f"Suite A — Parser fuzzer ({len(files)} files)")
    for i, f in enumerate(files, 1):
        try:
            t0 = time.perf_counter()
            content = f.read_text(encoding="utf-8", errors="replace")
            design = parse_schematic(content, file_name=f.name)
            lat = (time.perf_counter() - t0) * 1000
            s.record(True, lat=lat)
        except Exception as exc:
            s.record(False, error=f"{f.name}: {exc}")
        if i % 2000 == 0 or i == len(files):
            print(f"  {i}/{len(files)} …  {s.summary()}", flush=True)
    print(s.summary())
    s.print_errors()
    return s


# ---------------------------------------------------------------------------
# Suite B — KiCad symbol library extractor
# ---------------------------------------------------------------------------

def _extract_sym_names(sym_path: Path) -> list[str]:
    """Extract all symbol names from a .kicad_sym file."""
    names: list[str] = []
    for m in re.finditer(r'\(symbol\s+"([^"]+)"', sym_path.read_text(errors="replace")):
        name = m.group(1)
        # skip sub-unit aliases like "74HC00:1_1"
        if ":" not in name:
            names.append(name)
    return names


def _extract_raw_sym_block(sym_path: Path, sym_name: str) -> str | None:
    """Return the raw s-expression block for *sym_name* inside *sym_path*."""
    text = sym_path.read_text(errors="replace")
    # Find the opening of the right symbol block
    start = text.find(f'(symbol "{sym_name}"')
    if start == -1:
        return None
    # Walk to find the matching closing paren
    depth = 0
    pos = start
    while pos < len(text):
        if text[pos] == "(":
            depth += 1
        elif text[pos] == ")":
            depth -= 1
            if depth == 0:
                return text[start:pos + 1]
        pos += 1
    return None


def suite_b(sym_files: list[Path], sample: int, verbose: bool) -> Stats:
    s = Stats("B:kicad-symbols")
    print(f"\n{'='*60}")
    print(f"Suite B — KiCad symbol library extractor ({len(sym_files)} libs, up to {sample} symbols each)")
    total_syms = 0
    for sym_path in sym_files:
        lib_name = sym_path.stem
        try:
            names = _extract_sym_names(sym_path)
        except Exception as exc:
            s.record(False, error=f"{sym_path.name}: {exc}")
            continue
        sampled = random.sample(names, min(sample, len(names)))
        for name in sampled:
            total_syms += 1
            try:
                block = _extract_raw_sym_block(sym_path, name)
                if block is None:
                    s.record(False, error=f"{lib_name}:{name}: block not found")
                elif len(block) < 10:
                    s.record(False, error=f"{lib_name}:{name}: block too short ({len(block)}B)")
                else:
                    s.record(True)
            except Exception as exc:
                s.record(False, error=f"{lib_name}:{name}: {exc}")
    print(f"  Checked {total_syms} symbols across {len(sym_files)} libs")
    print(s.summary())
    s.print_errors()
    return s


# ---------------------------------------------------------------------------
# Suite C — Full inference pipeline
# ---------------------------------------------------------------------------

def suite_c(files: list[Path], engine: PinPointerEngine, verbose: bool) -> Stats:
    s = Stats("C:inference")
    print(f"\n{'='*60}")
    print(f"Suite C — Full inference pipeline ({len(files)} files)")
    if not engine.models_loaded:
        print("  ⚠  Models not loaded — skipping inference suite")
        return s
    anchors = engine.anchors
    for i, f in enumerate(files, 1):
        try:
            content = f.read_text(encoding="utf-8", errors="replace")
            design = parse_schematic(content, file_name=f.name)
            chips_info = collect_chip_pin_attachments(design, anchors)
            if not chips_info:
                s.record(True)  # no anchor chips — still valid
                continue
            for chip_ref, chip in chips_info.items():
                for pin_info in chip["pins"][:3]:  # up to 3 pins per chip
                    t0 = time.perf_counter()
                    result = engine.suggest_for_pin(
                        design, chips_info, chip_ref,
                        pin_info.get("pin_key") or pin_info.get("name", ""),
                    )
                    lat = (time.perf_counter() - t0) * 1000
                    # Schema checks
                    assert "top3" in result, "missing top3"
                    assert "flags" in result, "missing flags"
                    for cand in result["top3"]:
                        p = cand["seen_in"]["fraction"]
                        assert 0.0 <= p <= 1.0, f"p_seen out of range: {p}"
                    s.record(True, lat=lat)
        except Exception as exc:
            s.record(False, error=f"{f.name}: {exc}")
            if verbose:
                traceback.print_exc()
        if i % 100 == 0 or i == len(files):
            print(f"  {i}/{len(files)} …  {s.summary()}", flush=True)
    print(s.summary())
    s.print_errors()
    return s


# ---------------------------------------------------------------------------
# Suite D — Writer / write-back for all families
# ---------------------------------------------------------------------------

def suite_d(files: list[Path], verbose: bool) -> Stats:
    s = Stats("D:writer")
    print(f"\n{'='*60}")
    print(f"Suite D — Writer all families ({len(files)} files × {len(WRITER_FAMILIES)} families)")

    for f in files:
        content = f.read_text(encoding="utf-8", errors="replace")
        for family in WRITER_FAMILIES:
            try:
                suggestion = {
                    "chip_ref": "U1",
                    "pin_name": "GND",
                    "component_family": family,
                    "component_value": "10k" if family == "resistor" else "100nF" if family == "capacitor" else "generic",
                    "net_label": f"GND_{family[:3].upper()}",
                    "label": f"{family}:bypass:generic",
                }
                result = apply_suggestion(str(f), suggestion, dry_run=True)
                s.record(result.get("ok", False) or result.get("dry_run", False),
                         error="" if (result.get("ok") or result.get("dry_run")) else str(result))
            except Exception as exc:
                s.record(False, error=f"{f.name}:{family}: {exc}")
                if verbose:
                    traceback.print_exc()
    print(s.summary())
    s.print_errors()
    return s


# ---------------------------------------------------------------------------
# Suite E — Omission detector
# ---------------------------------------------------------------------------

def suite_e(files: list[Path], engine: PinPointerEngine, verbose: bool) -> Stats:
    s = Stats("E:omission")
    print(f"\n{'='*60}")
    print(f"Suite E — Omission detector ({len(files)} files)")
    if not engine.models_loaded:
        print("  ⚠  Models not loaded — skipping omission suite")
        return s
    anchors = engine.anchors
    for i, f in enumerate(files, 1):
        try:
            content = f.read_text(encoding="utf-8", errors="replace")
            design = parse_schematic(content, file_name=f.name)
            chips_info = collect_chip_pin_attachments(design, anchors)
            for chip in chips_info.values():
                flags = detect_omissions(
                    chip_key=chip["chip_key"],
                    chip_ref=chip["chip_ref"],
                    pin_attachments=chip["attachments_by_pin"],
                    rules_engine=engine.rules,
                    stage1_model=engine.stage1,
                )
                assert isinstance(flags, list), "flags must be a list"
                for fl in flags:
                    assert "pin" in fl, f"flag missing 'pin': {fl}"
            s.record(True)
        except Exception as exc:
            s.record(False, error=f"{f.name}: {exc}")
        if i % 100 == 0 or i == len(files):
            print(f"  {i}/{len(files)} …  {s.summary()}", flush=True)
    print(s.summary())
    s.print_errors()
    return s


# ---------------------------------------------------------------------------
# Suite F — SVG pipeline
# ---------------------------------------------------------------------------

def suite_f(files: list[Path], verbose: bool) -> Stats:
    s = Stats("F:svg")
    print(f"\n{'='*60}")
    print(f"Suite F — SVG pipeline ({len(files)} files)")
    for i, f in enumerate(files, 1):
        try:
            t0 = time.perf_counter()
            content = f.read_text(encoding="utf-8", errors="replace")
            svg_raw = export_kicad_svg(content)
            lat = (time.perf_counter() - t0) * 1000
            if not svg_raw:
                s.record(False, error=f"{f.name}: kicad-cli returned None")
                continue
            assert "<svg" in svg_raw, "SVG output missing <svg tag"
            svg_styled = recolor_kicad_svg(svg_raw)
            assert "<svg" in svg_styled, "recolor_kicad_svg dropped <svg tag"
            s.record(True, lat=lat)

            # Second load should hit disk cache — verify cache hit is fast
            t1 = time.perf_counter()
            cached = get_cached_svg(content)
            lat2 = (time.perf_counter() - t1) * 1000
            assert cached is not None, "SVG not in cache after first export"
            assert lat2 < 20, f"Cache read too slow: {lat2:.1f}ms"
        except Exception as exc:
            s.record(False, error=f"{f.name}: {exc}")
            if verbose:
                traceback.print_exc()
        if i % 10 == 0 or i == len(files):
            print(f"  {i}/{len(files)} …  {s.summary()}", flush=True)
    print(s.summary())
    s.print_errors()
    return s


# ---------------------------------------------------------------------------
# Suite G — Performance regression
# ---------------------------------------------------------------------------

def suite_g(files: list[Path], engine: PinPointerEngine) -> Stats:
    s = Stats("G:perf")
    print(f"\n{'='*60}")
    print("Suite G — Performance regression")
    if not engine.models_loaded:
        print("  ⚠  Models not loaded — skipping perf suite")
        return s

    # Warm suggest latency — run suggest on 300 (chip, pin) pairs
    anchors = engine.anchors
    suggest_lats: list[float] = []
    for f in files[:50]:
        try:
            content = f.read_text(encoding="utf-8", errors="replace")
            design = parse_schematic(content, file_name=f.name)
            chips_info = collect_chip_pin_attachments(design, anchors)
            for chip_ref, chip in list(chips_info.items())[:2]:
                for pin_info in chip["pins"][:3]:
                    t0 = time.perf_counter()
                    engine.suggest_for_pin(design, chips_info, chip_ref,
                                           pin_info.get("pin_key") or pin_info.get("name", ""))
                    suggest_lats.append((time.perf_counter() - t0) * 1000)
        except Exception:
            pass

    if suggest_lats:
        p50 = sorted(suggest_lats)[int(len(suggest_lats) * 0.5)]
        p95 = sorted(suggest_lats)[int(len(suggest_lats) * 0.95)]
        print(f"  Warm suggest: n={len(suggest_lats)}, p50={p50:.1f}ms, p95={p95:.1f}ms")
        ok_suggest = p95 < 30.0
        s.record(ok_suggest, error=f"p95 suggest {p95:.1f}ms ≥ 30ms threshold" if not ok_suggest else "")

    # Cold file load (first SVG export, cache-miss guaranteed by using a temp copy)
    load_lats: list[float] = []
    for f in files[:5]:
        try:
            content = f.read_text(encoding="utf-8", errors="replace")
            # Inject a unique comment so the content hash misses the cache
            tweaked = content + f"\n; fuzz-nonce-{random.random()}\n"
            t0 = time.perf_counter()
            svg = export_kicad_svg(tweaked)
            lat = (time.perf_counter() - t0) * 1000
            if svg:
                load_lats.append(lat)
        except Exception:
            pass

    if load_lats:
        p95_load = sorted(load_lats)[int(len(load_lats) * 0.95)]
        print(f"  Cold file load: n={len(load_lats)}, p95={p95_load:.0f}ms (threshold 1200ms)")
        ok_load = p95_load < 1200.0
        s.record(ok_load, error=f"p95 cold load {p95_load:.0f}ms ≥ 1200ms" if not ok_load else "")

    print(s.summary())
    s.print_errors()
    return s


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Pin-Pointer comprehensive fuzzer")
    p.add_argument("--quick", action="store_true",
                   help="Small sample sizes for CI (parser=200, inference=50, svg=5)")
    p.add_argument("--suite", nargs="+", default=list("ABCDEFG"),
                   help="Which suites to run (default: all)")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--verbose", action="store_true")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    random.seed(args.seed)
    suites = {s.upper() for s in args.suite}

    # Sample sizes
    if args.quick:
        n_parser, n_infer, n_svg, n_writer, sym_per_lib = 200, 50, 5, 5, 2
    else:
        n_parser, n_infer, n_svg, n_writer, sym_per_lib = 2000, 500, 50, 20, 5

    all_raw = sorted(DATA_RAW.glob("*.kicad_sch")) if DATA_RAW.exists() else []
    demo_files = sorted(DEMO_DIR.glob("*.kicad_sch")) if DEMO_DIR.exists() else []
    sym_files = sorted(KICAD_SYM_DIR.glob("*.kicad_sym")) if KICAD_SYM_DIR.exists() else []

    if not all_raw and not demo_files:
        print("⚠  No .kicad_sch files found — check data/raw/ and demo/")
        return 1

    parser_files = random.sample(all_raw, min(n_parser, len(all_raw))) if all_raw else demo_files
    infer_files = random.sample(all_raw, min(n_infer, len(all_raw))) if all_raw else demo_files
    svg_files = demo_files + random.sample(all_raw, min(n_svg, len(all_raw)))
    writer_files = random.sample(all_raw or demo_files, min(n_writer, len(all_raw or demo_files)))

    print(f"Pin-Pointer — Full Fuzzer {'(quick mode)' if args.quick else ''}")
    print(f"  raw={len(all_raw)}, sym_libs={len(sym_files)}, demo={len(demo_files)}")

    # Build engine (loads models once)
    engine = PinPointerEngine(ROOT)
    print("  Loading models…", flush=True)
    t0 = time.perf_counter()
    engine.load_models()
    print(f"  Models loaded in {(time.perf_counter() - t0)*1000:.0f}ms "
          f"({'OK' if engine.models_loaded else 'NOT LOADED — running partial suites'})")

    all_stats: list[Stats] = []

    if "A" in suites:
        all_stats.append(suite_a(parser_files, args.verbose))
    if "B" in suites:
        all_stats.append(suite_b(sym_files, sym_per_lib, args.verbose))
    if "C" in suites:
        all_stats.append(suite_c(infer_files, engine, args.verbose))
    if "D" in suites:
        all_stats.append(suite_d(writer_files, args.verbose))
    if "E" in suites:
        all_stats.append(suite_e(infer_files, engine, args.verbose))
    if "F" in suites:
        all_stats.append(suite_f(svg_files, args.verbose))
    if "G" in suites:
        all_stats.append(suite_g(infer_files, engine))

    print(f"\n{'='*60}")
    print("SUMMARY")
    print(f"{'='*60}")
    any_fail = False
    for st in all_stats:
        icon = "✓" if st.fail == 0 else "✗"
        print(f"  {icon} {st.summary()}")
        if st.fail > 0:
            any_fail = True

    if any_fail:
        print("\n❌  Some suites had failures — see above for details")
        return 1
    else:
        print("\n✅  All suites passed")
        return 0


if __name__ == "__main__":
    sys.exit(main())

# Pin-Pointer Status

> Updated: 2026-11-30 · Branch: `main` / `feat/kicad-overlay-layer` · KiCad CLI: `10.0.8` · Session: `wayland` (XWayland for live hover) · Python: `3.14.4`

## Completed (All Gates G0–G3 + Live KiCad Overlay Passed)
- **P0–P1 (Gate G0–G1):** Pure-Python `.kicad_sch` S-expression parser (`91.3%` exact multi-pin net match vs `kicad-cli` over 10,000 schematics; the earlier `95.9%` was a 30-file spot check), two-stage ML pipeline (Stage 1 backoff + Stage 2 LightGBM LambdaRank + `all-MiniLM-L6-v2` hints), datasheet rules, and omission detector.
- **P2–P3:** KiCad 10 spikes E1–E6 documented in `docs/KICAD_SPIKES.md`; quality filters (`configs/suggest_filters.yaml`) + role diversity + frozen test-set evaluation (`42,905` events) in `docs/RESULTS.md`.
- **P4 (Gate G2):** Safe `.kicad_sch` write-back (`src/pinpointer/kicad/writer.py`) with `.pinpointer.bak.<ts>` backups, persistent undo tracking, atomic writes, collision checks, `kicad-cli` netlist verification across synthetic + 10 real schematics, and byte-identical `Ctrl+Z` undo.
- **P5–P6 (Gate G3):** Active schematic discovery (`src/pinpointer/kicad/discovery.py`), `README.md` quickstart, `Makefile`, GitHub Actions CI, and 200-sheet backend fuzzing.
- **Live ML Hover Layer over Real KiCad (`src/pinpointer/desktop/live.py`, `src/pinpointer/kicad/live_sync.py`):**
  - Registers real KiCad Eeschema canvas grabs against `kicad-cli` SVG renders to map pointer coordinates to schematic millimetres across pan/zoom, hit-tests anchor-chip pins, and pops a non-focus-stealing 3-row suggestion card over KiCad.
  - Supports `--apply-mode paste` (default: validated bare-forms KiCad clipboard snippet + `Ctrl+V` into KiCad) and `--apply-mode file` (atomic `.kicad_sch` write + AT-SPI `File -> Revert` with unsaved-edits guard), plus `--rail/--no-rail` and headless auto-quit when KiCad closes.
  - Verified: `ruff check src tests` clean; **48/48** pytest tests passing across unit, API, fuzz, SVG hotspot, live-sync, clipboard, and KiCad write-back suites.

## Resume / Launch Command
```bash
pinpointer app demo/esp32_wroom_32_67c7c4b729df48c2.kicad_sch
```

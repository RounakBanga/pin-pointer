# Pin-Pointer Status

> Updated: 2026-12-23 · Branch: `feat/kicad-overlay-layer` · Native build: KiCad master `699262b` (`kicad/PINNED_KICAD_SHA`) · Distro KiCad CLI: `10.0.8` · Python: `3.14.4`

## Native Eeschema integration (current product)
Pin-Pointer lives inside Eeschema (`kicad/`, patch in `kicad/patches/`): dockable panel with an on/off switch, hover
suggestions from KiCad's own connectivity, ghost preview (pin hover and panel-row hover), one-key or one-click placement
as a single undoable commit, direct wiring from top and bottom pins, net-label fallback on crowded pins. The C++ engine in
`kicad/engine/` reproduces the Python reference. Measurements: `docs/RESULTS.md`; usage: `docs/USER_GUIDE.md`; build:
`scripts/build_kicad.sh`.

What the editor ranks with: Stage 1 counts and datasheet rules; the cross-pin context ranker once the chip carries six or
more parts; no second pull resistor first; unplaceable parts last. On the external set with KiCad's nets: design Top-3
42.8 % (frequency table 40.7 %), event Top-3 52.5 % (45.7 %).

**Open items**
- Right about half the time, and a frequency table gets most of the way. No user study yet (`docs/USABILITY_STUDY.md`), no outside reviewer.
- Parser-versus-KiCad connectivity differences cost part of the context model's gain; retraining on KiCad nets did not help, nor did retraining with sparse contexts (missed the bar by 0.05 point).
- The editor's quality filters are OFF by the pre-registered rule; whether users prefer filtered variety is untested.
- The Python parser reads the symbol's `Reference` property, KiCad the instance reference; three sampled designs disagree (documented in RESULTS.md, not changed because it would change the training data).
- ESP32: the flash-pin rule covers the names on KiCad's stock symbols; a third-party symbol naming those pins differently would not be caught.
- KiCad master can open a file with a stale connection index (worked around in the editor, see RESULTS.md); probably worth reporting upstream after reproducing it without the patch.
- The repository has no licence file.
- Not upstream: needs an assigned KiCad issue first (`docs/UPSTREAM_PROPOSAL.md` is a draft).
- The machine this was built on has failing memory: random crashes there are not necessarily bugs.

## Legacy overlay (still works, now the fallback for stock KiCad)
Earlier milestones (gates G0–G3 and the overlay):
- **P0–P1 (Gate G0–G1):** Pure-Python `.kicad_sch` S-expression parser (`91.3%` exact multi-pin net match vs `kicad-cli` over 10,000 schematics; the earlier `95.9%` was a 30-file spot check), two-stage ML pipeline (Stage 1 backoff + Stage 2 LightGBM LambdaRank + `all-MiniLM-L6-v2` hints), datasheet rules, and omission detector.
- **P2–P3:** KiCad 10 spikes E1–E6 documented in `docs/KICAD_SPIKES.md`; quality filters (`configs/suggest_filters.yaml`) + role diversity + frozen test-set evaluation (`42,905` events) in `docs/RESULTS.md`.
- **P4 (Gate G2):** Safe `.kicad_sch` write-back (`src/pinpointer/kicad/writer.py`) with `.pinpointer.bak.<ts>` backups, persistent undo tracking, atomic writes, collision checks, `kicad-cli` netlist verification across synthetic + 10 real schematics, and byte-identical `Ctrl+Z` undo.
- **P5–P6 (Gate G3):** Active schematic discovery (`src/pinpointer/kicad/discovery.py`), `README.md` quickstart, `Makefile`, GitHub Actions CI, and 200-sheet backend fuzzing.
- **Live ML Hover Layer over Real KiCad (`src/pinpointer/desktop/live.py`, `src/pinpointer/kicad/live_sync.py`):**
  - Registers real KiCad Eeschema canvas grabs against `kicad-cli` SVG renders to map pointer coordinates to schematic millimetres across pan/zoom, hit-tests anchor-chip pins, and pops a non-focus-stealing 3-row suggestion card over KiCad.
  - Supports `--apply-mode paste` (default: validated bare-forms KiCad clipboard snippet + `Ctrl+V` into KiCad) and `--apply-mode file` (atomic `.kicad_sch` write + AT-SPI `File -> Revert` with unsaved-edits guard), plus `--rail/--no-rail` and headless auto-quit when KiCad closes.
  - Verified: `ruff check src tests` clean; **59** pytest tests (was 48) passing across unit, API, fuzz, SVG hotspot, live-sync, clipboard, and KiCad write-back suites.

## Resume / Launch Command
```bash
pinpointer app demo/esp32_wroom_32_67c7c4b729df48c2.kicad_sch
```

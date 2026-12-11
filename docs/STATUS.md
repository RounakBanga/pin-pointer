# Pin-Pointer Status

> Updated: 2026-12-05 · Branch: `main` / `feat/kicad-overlay-layer` · Native build: KiCad master `699262b` (`kicad/PINNED_KICAD_SHA`) · Distro KiCad CLI: `10.0.8` · Python: `3.14.4`

## Native Eeschema integration (current product)
Pin-Pointer now lives inside Eeschema (`kicad/`, patch in `kicad/patches/`): dockable panel with an on/off switch,
hover suggestions from KiCad's own connectivity (median 1.5 ms), ghost preview, one-key placement (`1`/`2`/`3`) as a single
undoable commit, net-label fallback on crowded pins, light/dark toolbar icon. C++ engine in `kicad/engine/` reproduces the
Python reference on all 265,188 train and validation queries. Details and every measurement: `docs/RESULTS.md`;
usage: `docs/USER_GUIDE.md`; build: `scripts/build_kicad.sh`.

**Open items**
- The editor loads the cross-pin context model (`models/v3`). Parser-versus-KiCad connectivity differences cost part of its gain on validation (design-level +1.0 pt, not significant); retraining on KiCad nets did not help.
- Warm hover latency with the context model: median 3.6 ms, p95 4.9 ms (target p95 < 5 ms, met narrowly).
- The editor's quality filters are OFF by the pre-registered rule (they cost 10-11 points of exact-label Top-3 against a bare frequency table); whether users prefer filtered variety is untested.
- Candidate C (retrained on KiCad nets) was not adopted (+0.3 pt, threshold +1.0).
- Independence is partial: external data, KiCad as oracle, `scripts/verify_claims.py` to re-check; no outside reviewer and no user study yet (`docs/USABILITY_STUDY.md`).
- Panel row click is implemented but not covered by the UI tests (the pointer driver cannot send clicks).
- Label mode invents a net name even when the pin's net already has one (ERC warning `multiple_net_names`).
- The Python parser reads the symbol's `Reference` property, KiCad the instance reference; three sampled designs disagree (documented in RESULTS.md, not changed because it would change the training data).
- Frozen-test accuracy is 48.0 % Top-3; no retraining variant beat it by more than 0.5 point.
- Not upstream: needs an assigned KiCad issue first (`docs/UPSTREAM_PROPOSAL.md` is a draft).
- The machine this was built on has a failing RAM cell: random crashes there are not necessarily bugs.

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

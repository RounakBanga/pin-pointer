# Pin-Pointer Status

> Updated: 2026-11-28 · Branch: `kicad-app` · KiCad CLI: `10.0.8` · Session: `wayland` · Python: `3.14.4`

## Completed (Baseline + P0)
- **Data & Models (from initial build):** 27,996 schematics ingested (`bshada/open-schematics`), 27,993 parsed, Gate G0 passed (`AMS1117`: 820, `RP2040`: 613, `ESP32-WROOM-32`: 431, `STM32F103`: 267, `ATmega328P`: 251). Stage 1 + Stage 2 + HintEmbedder trained.
- **P0 Audit:** `pytest` 8/8 passing; `kicad-cli 10.0.8`; `XDG_SESSION_TYPE=wayland`; `docs/design/mockup.jpg` saved; `git` initialized on `kicad-app`.

## Current Phase
- **P1: Native PySide6 Desktop UI** — installing PySide6, refactoring inference engine into `pinpointer.service.engine` (shared in-process by Qt and FastAPI), implementing SVG export/recolour/crop + `QGraphicsView` canvas + floating 3-row card + ghost preview + omission markers.

## Next
- Complete P1 and pass **Gate G1** (visual verification checklist + ≥20-sheet hotspot accuracy test + hover latency ≤ 100 ms).
- Run P2 KiCad spikes E1–E6 (`docs/KICAD_SPIKES.md`).
- Run P3 suggestion quality pass + eval sanity (`docs/RESULTS.md`).
- Run P4 write-back (`src/pinpointer/kicad/writer.py`) + undo + `kicad-cli` verification (**Gate G2**).
- Run P5–P6 KiCad hooks + polish (**Gate G3**).

## Blockers
- None.

# Pin-Pointer Status

> Updated: 2026-11-28 · Branch: `kicad-app` · KiCad CLI: `10.0.8` · Session: `wayland` · Python: `3.14.4`

## Completed (All Gates G1, G2, G3 Passed)
- **P0:** Audit complete, `docs/design/mockup.jpg` saved, `git` branch `kicad-app` created.
- **P1 (Gate G1):** Native PySide6 desktop app (`pinpointer app`) with `#F7F3E8` 20px grid paper, recoloured & tightly-cropped KiCad SVG, 1:1 mm pin hotspots, 3-row floating card, translucent ghost preview, hollow maroon omission rings, and `QFileSystemWatcher` sync. Verified visually in `docs/screens/*.png` and numerically across 20 sheets (`test_svg_hotspots.py`).
- **P2:** KiCad 10 spikes E1–E6 documented in `docs/KICAD_SPIKES.md`. Primary apply mode: `file`.
- **P3:** Quality filters (`configs/suggest_filters.yaml`) + role diversity + frozen test-set evaluation (`42,905` events) in `docs/RESULTS.md`.
- **P4 (Gate G2):** Safe `.kicad_sch` write-back (`src/pinpointer/kicad/writer.py`) with `.pinpointer.bak.<ts>` backups, atomic writes, collision checks, `kicad-cli` netlist verification on synthetic + 10 real schematics, and byte-identical `Ctrl+Z` undo.
- **P5–P6 (Gate G3):** Active schematic discovery (`src/pinpointer/kicad/discovery.py`), `README.md` quickstart, `Makefile` (`make app`), `pytest` **11/11 passing**.

## Resume / Launch Command
```bash
pinpointer app demo/esp32_wroom_32_67c7c4b729df48c2.kicad_sch
```

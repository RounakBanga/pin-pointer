# Pin-Pointer

> **Native KiCad Companion App** — autocomplete for KiCad circuits. Sits beside KiCad, tracks your open `.kicad_sch`, shows pin-level component suggestions learned from ~28,000 open-source KiCad schematics, previews placements, and writes accepted components directly into `.kicad_sch` with backup and `Ctrl+Z` undo.

## Quickstart

### 1. Launch the Native Desktop App
```bash
# Auto-discover active KiCad schematic, or pass a path directly:
pinpointer app demo/esp32_wroom_32_67c7c4b729df48c2.kicad_sch
```
- **Hover any pin** on an anchor chip (`ESP32-WROOM-32`, `ATmega328P`, `STM32F103`, `RP2040`, `AMS1117`) to see the 3-row suggestion card.
- **Hover a row** to see a translucent ghost preview on the schematic.
- **Click a row** (or press `1` / `2` / `3`) to place the component + wire into the `.kicad_sch` file (automatic `.pinpointer.bak.<ts>` backup created; `Ctrl+Z` to undo).
- **Shortcuts:** `F` or double-click = Fit · `i` = toggle support counts · `Esc` = dismiss · `Ctrl+O` = open file · `Ctrl+Z` = undo.

### 2. CLI Suggestions
```bash
pinpointer suggest demo/esp32_wroom_32_67c7c4b729df48c2.kicad_sch --ref U5 --pin EN
```

### 3. Tests
```bash
pytest -v
```

*(Note: `pinpointer serve` and `viewer/` are deprecated in favor of `pinpointer app`, kept only for headless API tests.)*

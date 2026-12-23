# The desktop overlay (earlier approach)

Before Pin-Pointer was built into Eeschema it ran as a separate Python program drawn over KiCad 10. It still works from a
source checkout, but it is no longer the main way to use the project and it uses the older v2 ranking. For the native
integration see [USER_GUIDE.md](USER_GUIDE.md).

## What it does

- **Live ML Hover Overlay over Real KiCad (`pinpointer app`):** Runs alongside real KiCad 10 (`eeschema`). Registers KiCad's live canvas against a `kicad-cli` SVG render to map pointer coordinates to schematic millimetres, hit-tests anchor-chip pins across pan/zoom, and pops a non-focus-stealing 3-row suggestion card directly over the pin.
- **Inline 3-Row Autocomplete & Ghost Preview:** Hovering any anchor pin displays the top-3 ranked attachments with `seen in X%` statistics and datasheet notes; hovering a row renders a translucent ghost preview at the pin.
- **Two Apply Modes (`paste` & `file`) + Persistent Undo:**
  - `paste` (default): Builds a validated bare-forms KiCad S-expression clipboard snippet and sends `Ctrl+V` into KiCad so the component attaches directly to KiCad's cursor with native KiCad undo and zero file prompts.
  - `file`: Embeds missing KiCad library symbols, avoids collisions, creates a timestamped `.pinpointer.bak.<ts>` backup, writes `.kicad_sch` atomically, triggers KiCad's `File -> Revert` via AT-SPI (blocking if KiCad has unsaved edits), and supports byte-identical `Ctrl+Z` undo. Supports resistors, capacitors, inductors, LEDs, diodes, switches, crystals, transistors, connectors, and installed IC symbols.
## Running it

### 1. Install
```bash
pip install -e ".[dev]"
```

### 2. Ingest, Build Dataset & Train Models
```bash
python3 scripts/ingest.py --workers 12      # Column-pruned Parquet stream from bshada/open-schematics
python3 scripts/build_dataset.py            # Parse (100.0% rate), dedup, repo-group split, hide events
python3 scripts/train_models.py             # Train Stage 1, HintEmbedder, and Stage 2 LightGBM
```

### 3. Launch the Live Overlay over KiCad
```bash
pinpointer app demo/esp32_wroom_32_67c7c4b729df48c2.kicad_sch
# or: make app

# Optional flags:
pinpointer app --apply-mode file    # Write .kicad_sch directly and trigger KiCad Revert
pinpointer app --rail               # Show the 360px side rail alongside KiCad
```
> **Linux live-hover requirements:** XWayland/X11 session, `kicad`/`eeschema` + `kicad-cli` 10.x, `xdotool`, and AT-SPI (`python3-gi`).

### 4. CLI & Tests
```bash
pinpointer suggest demo/esp32_wroom_32_67c7c4b729df48c2.kicad_sch --ref U5 --pin EN
pytest -v
```

---

## Keyboard Shortcuts

| Key | Action |
|---|---|
| `1` / `2` / `3` | Apply top-1 / top-2 / top-3 suggestion |
| `Ctrl+Z` | Undo last schematic write-back (byte-identical restore) |
| `Ctrl+O` | Open `.kicad_sch` file |
| `F` or Double-click | Zoom to fit schematic |
| `i` | Toggle support counts (`n / denominator`) on card |
| `Esc` | Dismiss suggestion card |

## Screens

| Companion window | Hover card |
|---|---|
| ![KiCad UI](screens/04-real-esp32.png) | ![Hover card](screens/02-hover-card.png) |

# Pin-Pointer

**Pin-level component autocomplete for KiCad** — hover any pin on an anchor microcontroller or regulator (`ESP32-WROOM-32`, `ATmega328P`, `STM32F103`, `RP2040`, `AMS1117`) to see the top-3 components most likely to be connected there next, learned from **27,996** real open-source KiCad schematics, with real-world frequency counts, datasheet constraints, omission flags, ghost previews, and one-click placement into `.kicad_sch`.

![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![KiCad 10](https://img.shields.io/badge/KiCad-10.0.8-2B5C8A)
![PySide6](https://img.shields.io/badge/UI-PySide6-41CD52)
![Tests](https://img.shields.io/badge/tests-48%20passed-246A3B)

---

## Preview

| KiCad 10 Companion UI (Light Mode) | Inline Pin Hover Card |
|---|---|
| ![KiCad UI](docs/screens/04-real-esp32.png) | ![Hover Card](docs/screens/02-hover-card.png) |

---

## Key Features

- **Live ML Hover Overlay over Real KiCad (`pinpointer app`):** Runs alongside real KiCad 10 (`eeschema`). Registers KiCad's live canvas against a `kicad-cli` SVG render to map pointer coordinates to schematic millimetres, hit-tests anchor-chip pins across pan/zoom, and pops a non-focus-stealing 3-row suggestion card directly over the pin.
- **Inline 3-Row Autocomplete & Ghost Preview:** Hovering any anchor pin displays the top-3 ranked attachments with `seen in X%` statistics and datasheet notes; hovering a row renders a translucent ghost preview at the pin.
- **Two Apply Modes (`paste` & `file`) + Persistent Undo:**
  - `paste` (default): Builds a validated bare-forms KiCad S-expression clipboard snippet and sends `Ctrl+V` into KiCad so the component attaches directly to KiCad's cursor with native KiCad undo and zero file prompts.
  - `file`: Embeds missing KiCad library symbols, avoids collisions, creates a timestamped `.pinpointer.bak.<ts>` backup, writes `.kicad_sch` atomically, triggers KiCad's `File -> Revert` via AT-SPI (blocking if KiCad has unsaved edits), and supports byte-identical `Ctrl+Z` undo. Supports resistors, capacitors, inductors, LEDs, diodes, switches, crystals, transistors, connectors, and installed IC symbols.
- **Omission Detection:** Flags missing expected components (e.g., ESP32 `EN` missing `10 kΩ` pull-up) on pins with subtle hollow maroon markers.
- **Statistics + Datasheet Rules (honest status, see `docs/RESULTS.md`):** the shipped LightGBM re-ranker does not beat a plain frequency table; a context-aware re-ranker that does (external set, +2.7 to +3.1 points design-deduplicated Top-3) is what the editor now loads.
- **Two-Stage ML + Datasheet Rules:**
  - **Stage 1:** Design-level co-occurrence counts with 4-level backoff (`chip+pin` → `chip+function` → `family+function` → `function`).
  - **Stage 2:** LightGBM `lambdarank` reranker combining pin functions, Stage 1 stats, local/board context, and `all-MiniLM-L6-v2` hint embeddings.
  - **Rules Layer:** Datasheet constraints (`input_only`, `flash_reserved`, `strapping`) filter invalid suggestions and annotate warnings.

---

## Quickstart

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

---

## Frozen Test-Set Evaluation

Evaluated once on **42,905** frozen test hide-events across unseen repository groups (95% group-bootstrap CIs; see [docs/RESULTS.md](docs/RESULTS.md)):

| System | Description | Top-1 (95% CI) | Top-3 (95% CI) |
|---|---|---|---|
| **B0** | Global pin function class baseline | 25.6% (23.1%–27.9%) | 47.4% (44.3%–50.2%) |
| **B1** | `(chip_key, pin_key)` baseline | 28.2% (25.9%–30.4%) | 48.4% (45.3%–51.0%) |
| **S1** | Stage 1 statistical shortlist + rules | 24.6% (22.7%–26.5%) | 47.6% (44.7%–50.4%) |
| **S1+S2** | Stage 1 + Stage 2 LightGBM + rules | 27.4% (25.1%–29.6%) | 48.0% (45.0%–50.7%) |

- **Stage 1 Shortlist Recall@20:** `80.2%`
- **Parser Cross-Validation:** `91.3%` of KiCad's multi-pin nets (and `93.6%` of anchor-chip pins' neighbour sets) are reproduced exactly by the pure-Python parser, measured against `kicad-cli sch export netlist` over 10,000 real schematics (see `docs/RESULTS.md`). The native Eeschema integration uses KiCad's own connectivity instead.

---

## Repository Layout

```
pin-pointer/
├── configs/              # anchors.yaml, normalize.yaml, split.yaml, stage1/2, footprints, filters
├── knowledge/chips/      # Datasheet rules & expected attachments (ESP32, ATmega328P, STM32F1, RP2040, AMS1117)
├── src/pinpointer/
│   ├── desktop/          # PySide6 live overlay controller, floating card, canvas, KiCad icons & fonts
│   ├── kicad/            # Active schematic discovery, canvas registration/AT-SPI sync, safe writer/undo
│   ├── parse/            # Pure-Python S-expression parser & connectivity resolver
│   ├── normalize/        # SI value, package, family, and anchor pin canonicalisation
│   ├── dedup/ & split/   # Exact + MinHash LSH deduplication and repo-group splitting
│   ├── examples/         # Hide-and-predict event builder with leakage guards
│   ├── features/         # Feature builder, role inference, all-MiniLM-L6-v2 hint embedder
│   ├── stage1/ & stage2/ # Statistical backoff shortlist & LightGBM LambdaRank reranker
│   ├── rules/ & omission/# Datasheet constraint engine & omission detector
│   ├── service/          # Shared PinPointerEngine + FastAPI service (headless/API)
│   └── cli.py            # `pinpointer app`, `pinpointer suggest`, `pinpointer lint`
├── scripts/              # ingest.py, build_dataset.py, train_models.py, eval_sanity.py, fuzz_kicad.py
├── demo/                 # Unseen test-set schematics + synthetic audio demo
├── docs/                 # STATUS.md, KICAD_SPIKES.md, RESULTS.md, design/, screens/
└── tests/                # 48 unit, live-sync, GUI, API, fuzz, SVG hotspot, and KiCad write-back tests
```

---

## Attribution & Notes

- Training data derived from [`bshada/open-schematics`](https://huggingface.co/datasets/bshada/open-schematics) (CC-BY-4.0); raw schematics and model binaries are excluded from version control.
- Toolbar and tool-strip icons are sourced from [KiCad](https://gitlab.com/kicad/code/kicad) (`resources/bitmaps_png/sources/light/`).
- `pinpointer serve` and `viewer/` are deprecated in favor of `pinpointer app`.

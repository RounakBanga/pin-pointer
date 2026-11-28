# Pin-Pointer — Performance, Freeze Fix & Backend Fuzzing Plan

## Goal Description
1. **Eliminate the GNOME "Force Quit / Wait" freeze** and make startup + hover feel instant.
2. **Expand backend fuzzing** across 200 real schematics covering the full inference, rules, omission, and KiCad write-back pipeline.

### Root Cause Found by Profiling
| Step | Measured Time | Where It Ran |
|---|---|---|
| `load_models` (Stage 1 + Stage 2) | `1,608 ms` | Background `QThread` |
| `parse_schematic` + `export_kicad_svg` + `collect_chip_pin_attachments` | `864 ms` | **Main GUI thread** (blocks UI) |
| **1st `suggest_for_pin` (`torch` + `all-MiniLM-L6-v2` lazy load + HF HEAD check)** | **`7,191 ms`** | **Main GUI thread on first hover → triggers GNOME "Force Quit"!** |
| 2nd `suggest_for_pin` (warm) | **`7 ms`** | Main GUI thread |

---

## Proposed Changes

### 1. Non-Blocking Startup & Instant Hover (`src/pinpointer/`)

#### [MODIFY] [hints.py](file:///home/rounak-banga/pin-pointer/src/pinpointer/features/hints.py)
- Add `warmup()` method that loads `SentenceTransformer(..., local_files_only=True)` (falling back to network only if not cached locally) so startup doesn't stall on HuggingFace HTTP checks.

#### [MODIFY] [engine.py](file:///home/rounak-banga/pin-pointer/src/pinpointer/service/engine.py)
- Call `self.embedder.warmup()` inside `load_models()` (which runs in `ModelLoaderThread`).
- Add an in-memory per-design suggestion cache `(design_uid, chip_ref, pin_key) -> payload` so repeat hovers take `< 1 ms`.

#### [MODIFY] [main_window.py](file:///home/rounak-banga/pin-pointer/src/pinpointer/desktop/main_window.py)
- Add `FileLoaderThread(QThread)` to run `parse_schematic`, `export_kicad_svg`, `recolor_kicad_svg`, `compute_circuit_bbox_mm`, and `collect_chip_pin_attachments` off the main thread.
- If a user hovers a pin before `ModelLoaderThread` finishes warming up, show a crisp `"Warming up ML model…"` status in the card instead of blocking the GUI thread.

---

### 2. Expanded Backend Fuzzer (`scripts/fuzz_backend.py`)

#### [NEW] [fuzz_backend.py](file:///home/rounak-banga/pin-pointer/scripts/fuzz_backend.py)
- Fuzz **200 real schematics** from `data/raw/` across all 5 anchor chips (`ESP32-WROOM-32`, `ATmega328P`, `STM32F103`, `RP2040`, `AMS1117`):
  - **Parser & Graph:** 0 unhandled exceptions.
  - **Inference Engine (`suggest_for_pin`):** test up to 5 pins per chip, assert valid schema, `0 <= p_seen <= 1`, no `flash_reserved` / `input_only` violations, measure p50/p95/max latency.
  - **Omission Detector:** assert valid flag schema.
  - **Write-Back & Undo (50-file subset):** `apply_suggestion` → `kicad-cli sch export netlist` → `kicad-cli sch export svg` → `restore_backup` byte-identical.

---

## Verification Plan
- Run `python3 scripts/fuzz_backend.py` (target: 200/200 inference pass, 50/50 write-back pass, warm p95 `< 25 ms`).
- Launch `pinpointer app` headlessly & interactively and verify **0 main-thread blocks > 100 ms** (no "Force Quit" dialog).
- Run `ruff check src tests` and `pytest -v`.

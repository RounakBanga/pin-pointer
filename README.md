# Pin-Pointer

> **Autocomplete for KiCad circuits** — select any pin on an anchor chip (ESP32, ATmega328P, STM32F103, RP2040, AMS1117) and get the top-3 most likely connected components learned from open-source KiCad schematics, with support counts, wiring notes, datasheet constraint checks, and omission flags.

## Quickstart

### 1. Run tests
```bash
pytest -v
```

### 2. Ingest, build dataset, and train models
```bash
python3 scripts/ingest.py --workers 12
python3 scripts/build_dataset.py
python3 scripts/train_models.py
```

### 3. Launch the web viewer
```bash
pinpointer serve demo/sample.kicad_sch
```
Then open `http://127.0.0.1:8000` in your browser.

### 4. CLI suggestions
```bash
pinpointer suggest demo/sample.kicad_sch --ref U1 --pin GPIO25
```

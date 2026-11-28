# Reproducing Pin-Pointer Results

All reported dataset counts, trained models, and frozen test-set metrics in `docs/RESULTS.md` are reproduced by running these 4 scripts from the repository root:

```bash
# 1. Ingest Open Schematics (column-pruned Parquet stream, skips images/PCBs)
python3 scripts/ingest.py --workers 12

# 2. Parse, normalise, deduplicate, group-split, and build hide-events
python3 scripts/build_dataset.py

# 3. Train Stage 1 shortlist, HintEmbedder (all-MiniLM-L6-v2), and Stage 2 LightGBM
python3 scripts/train_models.py

# 4. Run one-shot frozen test-set evaluation (writes docs/RESULTS.md)
python3 scripts/eval_sanity.py
```

## Verification Suites
```bash
# All unit, API, GUI click-to-apply, 20-sheet SVG hotspot, and KiCad 10 write-back tests
pytest -v

# 50-schematic KiCad 10 CLI fuzzer across 7 component families
python3 scripts/fuzz_kicad.py
```

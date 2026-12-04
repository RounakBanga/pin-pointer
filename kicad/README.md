# Pin-Pointer inside KiCad (native Eeschema integration)

Status: **engine done and verified; KiCad build in progress.** See the plan in the repository history and
`docs/` for the phases (P0 to P8).

| Path | What |
|---|---|
| `engine/` | Pure C++20 suggestion engine (no wx, no Python): normalisation, anchors, roles, Stage 1 backoff counts, a LightGBM text-model evaluator, datasheet rules, omission detector, filters. Builds standalone with CMake. |
| `engine/tests/test_parity.cpp` | Parity tests against the Python reference using golden vectors. |
| `engine/tests/golden/` | Golden vectors written by `scripts/make_golden.py` (validation split only). |
| `../models/v2/pinpointer-model-v2.json` | Portable model bundle (format `pinpointer-model`, version 2) written by `scripts/train_models_v2.py`. |

## Verify the engine

```bash
python3 scripts/train_models_v2.py          # Stage 2 without hint features + export (validation only)
python3 scripts/make_golden.py              # golden vectors from the Python reference
cmake -S kicad/engine -B build/pp -DCMAKE_BUILD_TYPE=Release \
      -DPP_NLOHMANN_INCLUDE=$HOME/src/kicad/thirdparty/nlohmann_json
cmake --build build/pp -j
build/pp/pp_test_parity models/v2/pinpointer-model-v2.json kicad/engine/tests/golden
```

Expected: `OK: 153350 checks, 0 failures` (normalisation, anchors, hashed hints, tree evaluator,
Stage 1, 888 feature vectors, 300 full suggestion payloads).

## Why hint features were dropped from model v2

The validation ablation (`scripts/ablate_hints.py`, `models/ablation_hints_val.json`, first 5,000 validation
events) found no measurable benefit: Top-3 54.3 % with MiniLM, 54.3 % with no hints, 53.9 % with deterministic
hashed n-grams. MiniLM cannot ship inside KiCad, so v2 simply omits those features.

# Pin-Pointer inside KiCad (native Eeschema integration)

Status: **working integration** in Eeschema (KiCad master, pinned commit in `PINNED_KICAD_SHA`): docked panel with an
on/off switch, live hover suggestions from KiCad's own connectivity, ghost preview, one-key placement as a single undoable
commit. Not upstream: it is a patch (`patches/`) plus a build script. See `../docs/USER_GUIDE.md`.

| Path | What |
|---|---|
| `engine/` | Pure C++20 suggestion engine (no wx, no Python): normalisation, anchors, roles, Stage 1 backoff counts, a LightGBM text-model evaluator, datasheet rules, omission detector, filters. Builds standalone with CMake. |
| `engine/tests/test_parity.cpp` | Parity tests against the Python reference using golden vectors. |
| `engine/tests/golden/` | Golden vectors written by `scripts/make_golden.py` (validation split only). |
| `kicad-src/` | The Eeschema sources (controller, query builder, placer, panel) copied into a KiCad tree by `apply_pin_pointer.py`. |
| `apply_pin_pointer.py` | Applies the integration to a KiCad clone (idempotent). |
| `patches/0001-pin-pointer-eeschema.patch` | The same change as one reviewable patch against `PINNED_KICAD_SHA` (`make_patches.sh` regenerates it). |
| `tests/e2e/` | End-to-end drivers: real pointer and keys through Mutter RemoteDesktop, traces from the built Eeschema. |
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

## Build

```bash
scripts/build_kicad.sh            # clone, pin, patch, build, install to ~/.local/kicad-pp (about an hour)
```

Build dependencies (Ubuntu 26.04 names): `ninja-build libwxgtk3.2-dev libwxgtk-media3.2-dev libboost-all-dev
libocct-*-dev libngspice0-dev libprotobuf-dev protobuf-compiler libnng-dev libcairo2-dev libpixman-1-dev libglew-dev
libglm-dev libgit2-dev libspnav-dev libsecret-1-dev libfreetype-dev libharfbuzz-dev libfontconfig-dev libgtk-3-dev
libglu1-mesa-dev libxkbcommon-dev gettext libatspi2.0-dev libxcb-xinput-dev`. The full list used for this build is in the
plan in the repository history.

## Environment variables

| Variable | Effect |
|---|---|
| `KICAD_PINPOINTER_MODEL` | Path of the model bundle (otherwise `<data dir>/pinpointer/pinpointer-model-v3.json`, then `-v2.json`). |
| `KICAD_ENABLE_WXTRACE=1` | Print Pin-Pointer's trace lines (`motion`, `hover`, `suggest`, `query`, `ghost`, `placed`, `refused`). |
| `KICAD_PINPOINTER_DUMP=<file>` | Diagnostics: write the facts and suggestions for every anchor-chip pin of the loaded sheet to `<file>` as JSON lines, then close the editor. Used by `tests/e2e/dump_sweep.py`. |

## Tests and sweeps (what each one proves)

| Check | Command | Result of the last run |
|---|---|---|
| Golden parity (300 payloads, 888 feature vectors ...) | `ctest` in the engine build, or `pp_test_parity` | 0 failures (2026-12-23) |
| Whole-corpus parity (every train and validation event) | `scripts/make_corpus_sweep.py` (v2) / `make_corpus_sweep_v3.py` (context model), then `pp_corpus_sweep` | v2 265,188 and v3 264,700 queries, 0 differences (2026-12-06); v3 validation sweep after the new rules, 45,760 queries, 0 differences |
| Mutation fuzzing | `pp_fuzz_queries` (ASan / UBSan builds) | 360,000+ mutated queries, no crash or non-finite score; 14,704 more after the new rules (ASan + UBSan) |
| Placement in the real editor | `tests/e2e/place_matrix.py`, `erc_sweep.py` | 96 of 120 placed, 10 deliberate refusals, undo 12/12 |
| The one-click essentials, on a virtual display | `tests/e2e/essentials_check.py` (display: `tests/e2e/headless/`) | five bare chips (2026-12-26): 32 essentials placed, netlist matches the list, one Undo restores the bare sheet |
| Placement on a virtual display (no real pointer) | `tests/e2e/virtual_matrix.py`, then `verify_netlists.py` | 91 cases on 7 sheets (2026-12-23): 78 saved placements, netlist intact in all (no net split or merged), 7/7 undo restored, no second net name |
| Live facts versus the Python reference | `tests/e2e/dump_sweep.py` | 9,910 pins on 327 real designs: top-3 identical on all |
| Top-3 parity on the demo sheets, latency | `tests/e2e/top3_parity.py` | 163 of 163 comparable pins equal; warm median 1.5 ms |
| Idle CPU and memory | `tests/e2e/idle_probe.py` | 0.0 % idle off and on; +10 MiB, 35 ms model load |

## Toolbar icon
`kicad-src/resources/bitmaps_png/sources/{light,dark}/pin_pointer.svg` are the sources (CC-BY-SA, drawn for this project);
the PNGs in `png/` were rendered like KiCad's `MAINTAIN_PNGS` step does it:
`inkscape --export-area-snap --export-type=png X.svg --export-filename tmp.png -w N -h N`, then `pngcrush -rem alla`,
for N = 16, 24, 32, 48, 64 and both themes. `apply_pin_pointer.py` copies them, registers `pin_pointer` in the bitmap list,
the `BITMAPS` enum and `common/bitmap_info.cpp`.

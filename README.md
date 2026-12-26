# Pin-Pointer

**Part suggestions on every chip pin, inside KiCad.** Hover a pin, see what other designs connect there, press `1`: the
part is placed, wired and given its power symbol, as one undoable step.

![Pin-Pointer in Eeschema: hovering a pin, placing a pull-up with one key, clicking a decoupling capacitor](docs/demo.gif)

It works for five chips: **ESP32-WROOM-32, STM32F103, RP2040, ATmega328P and AMS1117**. The suggestions are counts from
2,511 public KiCad designs that use them (found among 27,996 scanned schematics). They are statistics, not design advice:
check them against the datasheet.

> **Status:** an experimental patch for KiCad's development branch, not part of KiCad. You build it from source.

## What you get

* **Hover a pin** and the panel lists three parts with their evidence: *"Pull-up resistor, 4.7k-10k. Seen in 166 of 243
  designs"*. The first one is drawn on the sheet as a ghost.
* **Press `1`, `2` or `3`** (or click the row). The part gets a reference, a value and a footprint, and is wired by KiCad
  itself. `Ctrl+Z` removes all of it.
* **One click for the essentials.** *"Wire the 6 essentials"* adds the supply capacitors, reset and boot parts, power and
  ground from the maker's own reference circuit. One `Ctrl+Z` takes them back. Crystals and memory chips are not included.
* **Warnings** for what a chip usually has and yours does not: no pull-up on `EN`, no decoupling capacitor on the supply.
* **Datasheet limits** where they matter: input-only pins are marked, and nothing is offered on the ESP32's flash pins.
* **Local.** A C++ engine inside the editor; no network, no second program. A suggestion takes a few milliseconds.

The full tour is in the [user guide](docs/USER_GUIDE.md).

## How good is it?

Measured on 467 designs from 441 GitHub repositories that were not in the training data, using KiCad's own connectivity.
"Top-3" means the part the author really used is one of the three shown, matched exactly (kind, role and value range).

| | Top-3, each design counted once | Top-3, every placement |
|---|---|---|
| Plain frequency table (chip and pin) | 40.7 % | 45.7 % |
| **Pin-Pointer as shipped** | **42.8 %** | **52.5 %** |

So it is right about half the time, and a lookup table gets most of the way there. The extra comes from looking at what is
already on your sheet. The evaluation rules were written down before the experiments
([protocol](docs/EVAL_PROTOCOL.md), tag `eval-protocol-frozen`). `make verify` rebuilds the outside test set from the listed
repositories and checks its hash; `make verify-rescore` also scores it again (needs the training data, see
[REPRODUCE.md](REPRODUCE.md)). Details, intervals and everything that did not work: [results](docs/RESULTS.md).

## Try it

Linux, about an hour for the first build and 15 GB of disk:

```bash
git clone https://github.com/RounakBanga/pin-pointer
cd pin-pointer
JOBS=4 scripts/build_kicad.sh   # pinned KiCad commit + patch, installed to ~/.local/kicad-pp
```

It installs next to your normal KiCad and does not touch it. Build packages and options: [kicad/README.md](kicad/README.md).
Then open a sheet with one of the five chips in `~/.local/kicad-pp/bin/eeschema` and press `Ctrl+Shift+P`.

## How it works

1. **Counts.** For each chip pin, how often each kind of part appears there, falling back to pins with the same function
   when a pin is rare.
2. **Context.** Once the chip carries six or more parts, a small LightGBM model reorders the list using what the other
   pins already have. Below that, plain frequency order is used, because it was better on nearly empty sheets.
3. **Rules.** Datasheet constraints, no second pull-up on a pin that has one, and parts that cannot be placed go last.

The model is trained in Python and re-implemented in C++; both give identical results on 45,760 test queries.

## Repository

| Path | What |
|---|---|
| `kicad/engine/` | The C++ engine and its parity and fuzz tests |
| `kicad/kicad-src/`, `kicad/patches/` | The Eeschema panel, controller and placer, and the reviewable patch |
| `src/pinpointer/` | Python: parser, dataset builder, training, evaluation, the reference engine |
| `knowledge/chips/` | Datasheet rules per chip |
| `docs/` | Protocol, results, model card, user guide |

The earlier desktop overlay that ran beside KiCad is described in [docs/OVERLAY.md](docs/OVERLAY.md).

## Development

```bash
pip install -e ".[dev]"
pytest -q
ruff check src tests scripts
cmake -S kicad/engine -B build/pp -DPP_CONTEXT_MODEL_FILE=$PWD/models/v3/pinpointer-model-v3.json
cmake --build build/pp -j4 && ctest --test-dir build/pp
```

## Data

Training data comes from [`bshada/open-schematics`](https://huggingface.co/datasets/bshada/open-schematics) (CC-BY-4.0).
Raw schematics are not redistributed here; the outside test set is listed by repository and commit in
`data/external/MANIFEST.json`.

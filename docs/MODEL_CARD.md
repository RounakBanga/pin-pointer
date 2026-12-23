# Model card — Pin-Pointer suggestion models

## What it does
Given a pin of one of five anchor chips (ESP32-WROOM-32, ATmega328P, STM32F103, RP2040, AMS1117) and what is already
wired on the design, it ranks the parts that other designers connected to that pin ("pull-up resistor 4.7k–10k",
"100 nF bypass to ground", "user push-button") and lists omissions (a pin that usually has a part but has none).

## Components
1. **Stage 1** — design-level co-occurrence counts with four-level back-off (chip+pin → chip+function →
   family+function → function), a shortlist of 20 labels with "seen in N of M designs" evidence.
2. **Stage 2** — LightGBM LambdaRank re-ranker over 50 features (pin function, Stage 1 statistics, local and board
   context, constraint status). v2 uses **no name-hint features**: the validation ablation
   (`models/ablation_hints_val.json`) showed no benefit from MiniLM or hashed n-gram hints.
3. **Rules** — datasheet constraints per chip (`knowledge/chips/*.yaml`): input-only, strapping and flash-reserved
   pins filter or annotate suggestions.
4. **Filters** — low-information labels removed, role diversity enforced in the top three.

The C++ port in `kicad/engine/` reproduces the Python reference exactly: 265,188 queries (all train and validation
events) give identical labels, scores (within 6e-5), evidence, reasons and flags, with no NaN and no exception.

## Data
`bshada/open-schematics` (Hugging Face, **CC-BY-4.0**): 27,996 real open-source KiCad schematics
(27,010 unique designs after de-duplication, 2,511 with an anchor chip). Split by repository group so near-duplicates
never straddle splits: train 219,357, validation 45,831, frozen test 42,905 "hide events" (one attached part is hidden
and has to be predicted). Credit: the dataset's authors and the authors of the original schematics, whose licences
vary; the trained statistics contain counts, not schematics. Raw schematics and pickles are not redistributed.

## Status of the learning (2026-12-06)
The shipped v2 model does **not** beat a frequency table (external set, design-deduplicated Top-3: 41.1 % vs 41.3 %).
A re-ranker with cross-pin context (what the chip's other pins already carry) does, on an independent external set:
+3.1 points design-deduplicated Top-3 (2.1 to 4.2), +7.5 points event-weighted Top-3, +6.4 points Top-1; frozen in
`models/v3-context-removal/` and now the model the editor loads (`models/v3/pinpointer-model-v3.json`); with KiCad's own
connectivity the confirmed external gain is +2.7 points design-deduplicated Top-3 and +7.5 event-weighted, but on validation
only +1.0 (not significant) design-level. Details, protocol and caveats: `docs/RESULTS.md`, `docs/EVAL_PROTOCOL.md`.
The editor's quality filters (suppress low-information labels, one suggestion per family and role) reduce full-label Top-3 by
about 10 points in exchange for variety.

## What the editor runs (2026-12-23)

1. Stage 1 counts, datasheet rules.
2. If the chip already carries **6 or more** parts: the cross-pin context ranker (LightGBM, 56 trees, 98 features).
   Below that, frequency order: the ranker was trained on complete designs and was worse than counting on sparse ones.
3. A second pull-up or pull-down goes last on a signal pin that has one; parts that cannot be placed go last.

On the external set with KiCad's nets this is 42.8 % design-deduplicated and 52.5 % event-weighted Top-3 (frequency table:
40.7 % and 45.7 %). See `docs/RESULTS.md`, round of 2026-12-23. The table below is the older v2 model.

## Accuracy (frozen test split, evaluated once, 95 % group-bootstrap intervals)
| System | Top-1 | Top-3 |
|---|---|---|
| most common label for the pin function class | 25.6 % | 47.4 % |
| most common label for (chip, pin) | 28.2 % | 48.4 % |
| Stage 1 + rules | 24.6 % | 47.6 % |
| **Stage 1 + Stage 2 + rules (shipped)** | **27.4 %** (25.1–29.6) | **48.0 %** (45.0–50.7) |

Read this honestly: the learned re-ranker is statistically indistinguishable from the simple "most common label"
baselines on Top-3. The value of the product is the evidence, the datasheet notes, the omission list and the one-key
placement, not a large accuracy gain.

## Known limitations
* Five chips only; unseen chips get no suggestions.
* Open-source hobby and teaching designs are over-represented; industrial practice differs.
* Statistics are not design advice; strapping and supply rules are only encoded for the five chips.
* Train/serve skew: the model was trained on nets found by this project's own parser; serving uses KiCad's
  connectivity. See `docs/RESULTS.md` (section "Parser versus KiCad") for the measured difference.

## Intended use
An editing aid for people drawing schematics who check the result against datasheets. Not for safety-critical design
sign-off.

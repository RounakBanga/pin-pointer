# Pin-Pointer — Results

> **Read this first (2026-12-06 review round).** The earlier headline, "Top-3 48.0 % on the frozen test split", holds, but it
> is *not* evidence that machine learning helps: a plain frequency table (most common label for the chip pin) scores the same.
> This round re-measured everything with a fixed protocol (`docs/EVAL_PROTOCOL.md`, committed before the experiments), on a new
> external test set the models never saw (467 designs from 441 public GitHub repositories, none in the training data). Findings:
>
> 1. **The shipped re-ranker does not beat the baseline.** External Top-3, design-deduplicated: frequency table B1 41.3 %,
>    Stage 1 + rules 40.2 %, shipped Stage 1 + Stage 2 41.1 %.
> 2. **The metric was dominated by easy cases.** 45,831 validation events are only 16,743 distinct (design, chip, pin, label)
>    tuples; bypass capacitors on power pins and header connectors alone are 37 % of events, so a frequency table wins them by
>    construction. Power pins are a tie for every system; signal pins are where models can differ.
> 3. **What the shipped model lacked was context.** A re-ranker given what the chip's OTHER pins already carry ("cross-pin
>    context") gains +7.5 points event-weighted Top-3 (5.9 to 9.2) and +3.1 points design-deduplicated Top-3 (2.1 to 4.2) over
>    the best simple baseline on the external set, and +6.4 points Top-1 (4.7 to 8.1). The same LightGBM re-ranker WITHOUT the
>    context features gains nothing (+0.2, -0.3 to 0.7, on validation), so the gain comes from the context, not from more model.
> 4. **No leak.** With the hidden part physically removed from every input ("hide by removal"), the gain is unchanged
>    (difference between the two settings 0.2 points, -0.3 to 0.8 on validation; 0.0 on the external set).
> 5. **The editor's quality filters cost 10 points of full-label Top-3** (S1+rules 49.1 % to 38.7 % event-weighted on
>    validation; 46.4 % to 35.9 % external): the earlier headline was measured without them, the editor shows filtered results.
>
> **Now in the editor:** the confirmed context ranker (`models/v3-context-removal/`) is exported as
> `models/v3/pinpointer-model-v3.json` and runs in the native engine; the editor looks for it first. See "The context model in
> the editor" below, including what changes when KiCad's connectivity replaces the parser's. Honest status of every claim: see
> "What is and is not established" below.

## Round of 2026-12-23: a sheet that is still being drawn (protocol Amendment 5)

Using the editor on a bare ESP32 showed faults no earlier measurement could: every evaluation event came from a COMPLETE
design with one part removed. A second EN pull-up was offered first, rarely used parts led some pins, the supply warning
never cleared and the flash pins were not refused.

**Sparse condition** (validation, 45,831 events; only 0, 2 or 5 other parts of the chip kept; design-deduplicated):

| System | complete Top-3 | sparse Top-3 | sparse Top-1 | sparse weak-first |
|---|---|---|---|---|
| frequency order (no context model) | 37.2 | 37.2 | 19.4 | 0.0 % |
| context ranker (previous product) | 38.9 | 36.0 | 18.3 | 7.5 % |
| **frequency order below 6 parts, ranker above (adopted)** | 38.9 | 37.2 | 19.4 | 0.0 % |
| ranker retrained with sparse contexts (rejected) | 38.8 | 37.3 | 19.4 | 3.7 % |

The context ranker was worse than plain counting on a nearly empty sheet. The retrained ranker missed the pre-registered
bar on complete designs by 0.05 point (event Top-3) and stays out (`models/v3-context-sparse/`). "Weak-first" is the share
of events whose first suggestion has under a third of the share of the commonest one. All rows: `results/sparse_val.md`.

**Two rules.** Moving a second pull-up (pull-down) to the end on signal pins that already have one: design Top-3 +0.2.
Moving parts the editor cannot place ("other", unnamed) to the end: -0.4 (the measured price of not showing them first).

**The shipped product on the external set.** A re-measurement, not a confirmation: that set was already used to decide on
the context ranker.

| KiCad's nets, Top-3 | each design counted once | every placement | Top-1, designs once |
|---|---|---|---|
| frequency table B1 | 40.7 (38.6 to 42.8) | 45.7 (43.0 to 48.3) | 22.5 |
| shipped | 42.8 (40.6 to 44.9) | 52.5 (50.1 to 54.9) | 24.9 |
| difference | +2.2 (+1.1 to +3.2) | +6.8 (+5.0 to +8.6) | +2.4 (+1.4 to +3.4) |

Both nets and intervals: `results/shipped_external.md`.

**Data faults fixed** (not model changes): the supply-pin warning now accepts either name of the pin (`VDD` on KiCad's
symbol, `3V3` elsewhere); the ESP32 flash rule now matches the names on KiCad's symbol (`SCK/CLK`, `SD0` ...), so those
pins get a "leave it unconnected" message instead of suggestions.

**Stale connections after opening a file.** On an older-format design with a sub-sheet, KiCad (this development build)
opened with a connection index that did not know the pins on screen: every pin looked unconnected until the first edit, so
suggestions ignored what was wired and warnings claimed parts were missing. The editor now notices a pin with no entry and
rebuilds the index once (connectivity only; the schematic is not modified). The 2026-12-05 live comparison saw this on 42
of 10,031 pins (one design), so its figures stand. Whether stock KiCad shows the same was not checked.

**Measurement note.** The laptop's memory returned single flipped bits on reads of the 0.5 GB event files until a reboot.
The numbers in this section were computed after it, with each input read twice and compared by hash.

## What is and is not established
| Claim | Evidence | Independent? | Caveat |
|---|---|---|---|
| The ML re-ranker in the editor beats a frequency table | **No** (tie on validation, test and external) | external set: yes | stated plainly in the model card |
| Cross-pin context ranker beats the baseline | external +3.1 pt design-dedup / +7.5 pt event Top-3, intervals above 0; with KiCad's own nets (what the editor feeds it) +2.7 / +7.5 | external set: yes, frozen before scoring; validation alone failed the design criterion (parser nets by 0.03 pt, KiCad nets +1.0 pt, not significant) | hobby/teaching designs; 467 designs; one confirmation |
| Native C++ engine equals the Python reference | v2: 265,188 queries, 0 differences; context model v3: 264,700 queries, 0 differences, also under UBSan + debug containers (45,760) | same author, same model | equality of two implementations, not correctness |
| KiCad's own connectivity is the source in the editor | 9,910 pins on 327 designs: identical top-3 | oracle is KiCad itself | single-sheet designs only |
| Placement is electrically right | KiCad netlist before/after, undo, ERC delta; re-run 2026-12-23 on 91 cases: netlist intact in all 78 saved placements, undo 7/7 | KiCad is the oracle | 7 sheets; new open pins and off-grid wires from off-grid chip pins still raise ERC items |
| On a nearly empty sheet the order is no worse than plain counting | validation, sparse condition, rule written first | no: same author, validation only | simulated by dropping parts at random |
| Users find it useful | **not measured** | - | a usability study needs participants (`docs/EVAL_PROTOCOL.md`, section 6 of the plan) |

## One-click essentials (2026-12-26)
Each chip's support parts were transcribed into `knowledge/chips/*.yaml` (`essentials:`) from the maker's own documents,
named in each file. Reading them showed two of the older rules were wrong for the ESP32 module (100 nF on `EN` where the
reference circuit has 1 uF, and one supply capacitor where it has two).

`kicad/tests/e2e/essentials_check.py` opens a bare sheet for each chip, clicks the button, saves, and checks KiCad's netlist:

| Chip | Essentials placed | Netlist matches the list | One Undo restores the bare netlist |
|---|---|---|---|
| ESP32-WROOM-32 | 6 of 6 | yes | yes |
| STM32F103 | 11 of 11 | yes | yes |
| ATmega328P | 5 of 5 | yes | yes |
| RP2040 | 7 of 7 | yes | yes |
| AMS1117 | 3 of 3 | yes | yes |

**What this does not show.** The netlist check proves the parts are connected as the list says, not that the list is right:
one person transcribed it and nobody has reviewed it. It runs on bare sheets only (on a partly wired ESP32 sheet the
count on the button fell as parts were placed by hand, but no netlist was checked there). Crystals, the RP2040's flash and
USB parts are left out. No board has been built from the result.

## Round of 2026-12-06: the protocol, the external set and the candidates

**External set** (`data/external/MANIFEST.json`, sha256 of the event file committed): 467 designs, 441 repositories, 40,145
events; designs per chip AMS1117 151, RP2040 113, ESP32-WROOM-32 113, ATmega328P 67, STM32F103 65. Excluded: repositories and
files already in the dataset, 76 near-duplicates of dataset designs, duplicates among themselves. 282 files carry no licence
in GitHub's metadata: analysed locally, not redistributed.

**External results, Top-3 / Top-1 (95 % group-bootstrap intervals), full label**

| System | event-weighted Top-1 | event-weighted Top-3 | design-dedup Top-3 | design-dedup, signal pins |
|---|---|---|---|---|
| B0 pin-function majority | 23.9 % | 45.7 % | 38.1 % | 43.0 % |
| **B1 chip-pin majority** | 26.5 % (24.3-28.5) | 47.5 % (44.8-50.0) | **41.3 %** (39.1-43.3) | 49.1 % |
| Stage 1 + rules | 24.2 % | 46.4 % | 40.2 % | 46.9 % |
| shipped Stage 1 + Stage 2 + rules | 27.3 % | 47.3 % | 41.1 % | 48.9 % |
| shipped stack with the editor's filters | 23.8 % | 38.1 % | 27.5 % | 30.1 % |
| cross-pin context, roles with hidden part (not deployable) | 33.3 % | 54.9 % | 45.1 % | 54.5 % |
| **cross-pin context, hidden part removed (candidate B)** | **32.8 %** (30.7-34.9) | **54.9 %** (52.5-57.2) | **44.4 %** (42.3-46.6) | **53.7 %** |

Paired gain of candidate B over B1: event Top-3 +7.5 (5.9 to 9.2), design Top-3 +3.1 (2.1 to 4.2), event Top-1 +6.4 (4.7 to 8.1);
all three confirmation criteria of Amendment 2 hold (`results/decision.json`). The gain is positive for all five chips
(design Top-3: AMS1117 32.7 to 34.9, ATmega328P 42.7 to 48.5, ESP32 33.1 to 37.6, RP2040 46.6 to 49.2, STM32F103 44.7 to 45.9,
the last within noise). Power pins: 32.5 % to 34.0 %, i.e. essentially a tie, as expected.

**Validation (development) results** are in `results/eval_val.md`, `results/candidates_val_all.md`,
`results/candidate_b_val.json`: B vs Stage 1 + rules +5.7 points event Top-3 (4.1 to 7.5) and +1.7 design Top-3 (0.9 to 2.6),
formally BELOW the +2.0 design threshold of the frozen rule, which is why the decision was moved to the untouched external set
(Amendment 1). Other candidates: design-similarity retrieval at most +0.6 / +1.0, more training data of the same kind about one
point between 50 % and 100 % of the data (learning curve), hierarchical or larger models not pursued after these results.
The family-only robustness check (roles of other parts dropped) keeps +2.1 / +0.8 points; the removal setting explains why
(the role information is real, not a leak).

**Not done:** the old frozen test split was NOT re-used for this round (no second look was needed). The usability study has not been run.

## The context model in the editor (2026-12-06)

**Port.** The native engine reads an optional `context` vocabulary from the model bundle and, for models that carry one, builds
the 8 cross-pin features and the 40-entry family:role bag from the parts already attached to the chip
(`PP_QUERY::chipParts`, assembled by `PIN_POINTER_QUERY_BUILDER` from KiCad's connectivity). 98 features, 56 trees,
`models/v3/pinpointer-model-v3.json` (1.5 MB; the 50 base features are unchanged, so the v2 bundle still loads).

**Native equals Python.** `scripts/make_corpus_sweep_v3.py` writes the Python reference payload (hide-by-removal inputs) for
every train and validation event with context (264,700); `pp_corpus_sweep` replays them: **0 differences, 0 exceptions**
(mean 1.9 ms per query single-threaded). Under UBSan with libstdc++ debug containers: 45,760 queries replayed with 0 findings and
36,500 mutated queries (now also mutating the chip context) with no crash or non-finite score. CTest `pp_context_parity` replays
200 committed payloads (`kicad/engine/tests/golden_v3/`) and runs in CI.

**Live editor versus the Python reference** (`dump_sweep.py`, 327 real designs, 9,910 pins; "facts" now include the chip
context): where KiCad and the parser see the same facts (2,483 pins) the top-3 and the omission flags are identical on all
2,483. Where they differ (7,427 pins: KiCad's connectivity differs from the parser's) the top-3 is identical on 3,943 (53 %).
The context model reads more of the connectivity than the old one, so a connectivity difference now changes suggestions.

**What that difference costs (deployment condition, `scripts/build_kicad_world.py`, `eval_kicad_world.py`).** Events rebuilt
with nets from `kicad-cli` and with the hidden part removed, scored by the same frozen model (not retrained):

| set | best simple | event Top-3 gain | design Top-3 gain | Top-1 gain |
|---|---|---|---|---|
| validation, KiCad nets | B1 | +5.7 pt (3.9 to 7.6) | **+1.0 pt (-0.1 to 2.2)** | +2.3 pt (1.1 to 3.7) |
| external, KiCad nets | B1 | +7.5 pt (5.7 to 9.3) | +2.7 pt (1.7 to 3.7) | +5.8 pt (4.2 to 7.5) |

On the external set all confirmation criteria still hold in the deployment condition. On validation the design-level gain is not
distinguishable from zero (the parser-world gain was +1.7), and the Top-1 gain is smaller than with parser nets (+6.1 there).
So: the model helps in the editor, but the parser-versus-KiCad mismatch costs part of the gain; retraining on KiCad-derived
events (candidate C) would be the next experiment and has NOT been done.

**Latency (demo sheets, real pointer, `top3_parity.py`).** Model load 61 ms; first hover of a sheet 3-22 ms. First measurement of
the context model: warm pointer-to-panel median 4.2 ms, p95 5.8 ms (target p95 < 5 ms missed). After computing the query-only
features once per hover (see below): median 3.6 ms, p95 4.9 ms, max 8.8 ms (173 hovers), target met by a small margin; the
old model was 1.5 ms. Ghost preview alone median 1.4 ms.

**On screen.** With the filters off (see above), on the demo ESP32 sheet the EN pin lists "Bypass capacitor" before "Pull-up resistor": that pin already
carries a pull-up, and the ranker knows what is already on the chip. The percentage shown is how often designs do it ("seen
in"), not the rank score, so the order is not always descending.

## The product as the user sees it: model plus quality filters (2026-12-06, Amendment 3)

Everything above scored the ranking WITHOUT the editor's quality filters. Scored WITH them (KiCad nets, hidden part removed,
design-deduplicated full-label Top-3, 95 % group-bootstrap intervals), the shipped product lost to a bare frequency table:

| | validation | external |
|---|---|---|
| B1 frequency table, no filters | 37.0 % (35.1-38.9) | 40.7 % (38.6-42.8) |
| B1 with the old filters | 26.7 % | 27.9 % |
| context model with the old filters (what shipped until now) | **26.9 %** (25.6-28.3) | **29.5 %** (28.0-30.9) |
| context model with `max2` (two per family:role, same suppress list) | 30.3 % | not scored |
| context model with the suppress list only | 30.6 % | not scored |
| **context model, no filters (now shipped)** | **38.1 %** (36.5-39.8) | **43.4 %** (41.3-45.5) |

So until this commit the editor showed suggestions that scored 10-11 points BELOW a plain frequency table; the earlier
"ML helps" result was true of the ranking, not of what the user saw. The filters suppress `connector:header_breakout` (15 % of
validation events, a real and very common attachment), `other:other` and two "unknown value" labels, and allow one suggestion per
family:role. The pre-registered rule accepted a loss of at most 2.0 points against no filter; every filtered policy lost 7 to 11,
so the rule selects `none` and the product now ships without filters (`configs/suggest_filters.yaml`, exported into the bundle).
Confirmation on the external set (scored once, KiCad nets, paired against the unfiltered frequency table): the old shipped
product was 11.2 points BELOW it on design-deduplicated Top-3 (-13.1 to -9.4) and 2.6 below on event-weighted Top-3; the
context model without filters is 2.7 points ABOVE it (1.7 to 3.7) design-level and 7.5 above (5.7 to 9.3) event-weighted
(`results/filters_external.*`). With the old filters applied to both, the context model still led by 1.5 points (0.6 to 2.5):
the ranking was always better, the filters threw the advantage away.

**Honest caveat.** The metric counts a pin header or an unnamed part as a correct answer, which is what designers do, but a user may
find "pin header" or "~ peripheral" suggestions on every GPIO less useful than a capacitor. The metric cannot value variety or
usefulness; only a user study can (not run). The old behaviour is one config edit away (see the header of that file).

## Retraining on KiCad's own nets (candidate C, Amendment 4): not adopted
Same recipe as candidate B, trained on events and hide-by-removal context built from `kicad-cli` nets (223,761 events from 1,757
designs; 1,384 fully from KiCad, the rest fell back to the parser's nets). Development, validation with KiCad nets: C minus B
+0.5 pt design Top-3 (0.1 to 0.9), +0.7 pt event Top-3 (0.1 to 1.3). Scored once on the external set with KiCad nets: C minus B
+0.3 pt design Top-3 (0.1 to 0.5), -0.0 pt event Top-3 (-0.6 to 0.5): below the pre-registered +1.0 point threshold, so **B stays**
(`results/candidate_c_external.json`, `models/v3-context-kicad/` kept for the record). The parser-versus-KiCad mismatch is therefore
not what limits the design-level gain on validation; the model's information is the limit.

**Engine speed.** Query-only features (pin functions, board summary, net) are now computed once per hover instead of once per
candidate: `Suggest()` mean 0.77 ms on the golden set (1.35 ms before), same outputs (153,350 golden checks, 0 failures).

---

# Frozen test set evaluation (v1 model, 2026-11-30)

> Evaluated once on **42,905** frozen test hide-events across unseen repository groups. 95% CIs computed via 500-sample group bootstrap.

| System | Description | Top-1 (95% CI) | Top-3 (95% CI) |
|---|---|---|---|
| **B0** | Most common label for pin function class | 25.6% (23.1%–27.9%) | 47.4% (44.3%–50.2%) |
| **B1** | Most common label for `(chip_key, pin_key)` | 28.2% (25.9%–30.4%) | 48.4% (45.3%–51.0%) |
| **S1** | Stage 1 statistical shortlist + rules | 24.6% (22.7%–26.5%) | 47.6% (44.7%–50.4%) |
| **S1+S2** | Stage 1 + Stage 2 LightGBM reranker + rules | 27.4% (25.1%–29.6%) | 48.0% (45.0%–50.7%) |

- **Stage 1 Shortlist Recall@20:** `80.2%`
- **Model decision:** Stage 2 (`48.0%`) matches/beats Stage 1 (`47.6%`) on Top-3 and improves Top-1 (`27.4%` vs `24.6%`); shipping Stage 1 + Stage 2 + rules.

---

# Overnight sweeps, 2026-12-05 (validation split and train only; the frozen test split was not read)

## Native C++ engine versus the Python reference — whole corpus
`scripts/make_corpus_sweep.py` writes the Python reference payload for **every** train and validation event
(219,357 + 45,831 = 265,188 queries); `kicad/engine/tests/corpus_sweep.cpp` replays them.

| | |
|---|---|
| queries replayed | 265,188 |
| payloads differing from the Python reference (labels, scores within 6e-5, evidence counts, backoff, reasons, wiring, constraints, flags) | **0** |
| exceptions / NaN / empty labels | **0** |
| `Suggest()` per query (mean / p50 / p99) | 0.83 ms / 0.80 ms / 1.64 ms (single thread, under load from other jobs) |

## Parser versus KiCad (train/serve skew)
`scripts/sweep_parser_vs_kicad.py`, 10,000 random real schematics (9,971 compared; 29 where `kicad-cli` itself
failed), ground truth = `kicad-cli sch export netlist`.

| | |
|---|---|
| KiCad multi-pin nets reproduced *exactly* by this project's parser | **91.3 %** (216,541 of 237,232) |
| anchor-chip pins (924 designs, 30,313 pins) whose neighbour set is identical | **93.6 %** |
| ... parser finds fewer neighbours than KiCad | 3.9 % |
| ... parser finds more neighbours than KiCad | 1.2 % |
| ... different sets | 1.3 % |
| anchor designs with at least one differing pin | 328 of 924 (35 %); the 20 worst hold 31 % of all differing pins |

(The earlier claim "95.9 % exact net match" came from a 30-file spot check and is superseded by this measurement.)

## Does a better Stage 2 help? (`scripts/train_models_v3.py`, full validation split, 45,831 events)
Stage 2 of v1/v2 was trained on the first 50,000 train events with a Stage 1 that had already counted those events.
v3 tests training on all 219,357 train events and with out-of-fold Stage 1 (5 folds by design group).
95 % intervals resample near-duplicate groups; "vs A" is a paired difference.

| Variant | Top-1 | Top-3 | Top-3 vs A |
|---|---|---|---|
| A  v2 recipe (shipped) | 27.8 % (25.6–30.0) | 49.5 % (47.2–51.8) | — |
| B  all train, in-sample Stage 1 | 27.7 % | 49.9 % | +0.4 pt (0.1 to 0.8) |
| C  all train, out-of-fold Stage 1 | 24.1 % | 49.6 % | +0.1 pt (-0.3 to 0.5) |
| D  C with 63 leaves, depth 8 | 25.8 % | 50.0 % | +0.5 pt (0.1 to 0.9) |
| E  C, slow learning rate | 24.1 % | 49.4 % | -0.1 pt |
| F  C, small trees | 24.8 % | 49.6 % | +0.1 pt |

Conclusion: **no variant is worth shipping.** The best Top-3 gain is half a point and out-of-fold training costs
2–3.6 points of Top-1. Early stopping picks 2–10 trees in every variant: the re-ranker adds very little beyond Stage 1.
Note the full-validation Top-3 (49.5 %) is lower than the 54.3 % reported earlier for the first 5,000 validation events,
which are an easier slice; the frozen-test figure (48.0 %) is the one to quote.

## Does the parser skew cost accuracy? (`scripts/build_dataset_kicad.py`, `scripts/train_models_v4.py`)
Events were rebuilt for all train and validation designs (2,132) taking nets from `kicad-cli` instead of the parser
(1,677 designs fully from KiCad; 455 fell back to the parser's nets because of duplicate/unannotated references (368),
unmapped pins (84) or a failed netlist export (3)). Train 223,761 and validation 46,415 events; all variants scored on the
same KiCad-derived validation events (Stage-2 level, group-bootstrap 95 % intervals, paired against M0):

| Model | Top-1 | Top-3 | Top-3 vs M0 |
|---|---|---|---|
| M0 shipped v2 (trained on parser nets) | 27.0 % (24.9–29.2) | 47.6 % (45.2–50.0) | — |
| M1 Stage 1 retrained on KiCad nets, v2 recipe | 27.4 % | 47.2 % | −0.5 pt (−1.0 to 0.0) |
| M2 retrained, out-of-fold Stage 1, all train | 25.7 % | 48.1 % | +0.4 pt (−0.2 to 1.1) |
| M3 M2 with deeper trees | 25.5 % | 48.2 % | +0.5 pt (−0.1 to 1.2) |
| M4 retrained, in-sample Stage 1, all train | 27.5 % | 48.1 % | +0.4 pt (0.0 to 1.0) |

Conclusion: **serving the shipped model on KiCad's own connectivity loses nothing measurable**; retraining on KiCad nets
moves Top-3 by at most half a point with intervals that include zero. No new model is shipped. (Event sets differ from
the parser-world validation split, so these absolute numbers are not comparable with the table above.)

## Live pipeline versus the Python reference, on 327 real schematics (`kicad/tests/e2e/dump_sweep.py`)
Each real single-sheet validation design with an anchor chip (330 designs; 327 produced output) was opened in the built
Eeschema with `KICAD_PINPOINTER_DUMP` set: KiCad's own connectivity feeds the native query builder and engine for every
anchor-chip pin, then the editor closes. The same pins were answered by the Python reference (own parser, same model).
No pointer is involved, so this scales to many designs.

| | pins |
|---|---|
| compared | 9,910 |
| facts identical (attachments of every pin of the chip, board size) | 3,525 — top-3 identical 3,525 (100 %), omission flags identical 3,525 (100 %) |
| facts differ (KiCad's connectivity differs from the parser's) | 6,385 — top-3 identical on **all 6,385** |
| ... of which the hovered pin's own attachments differ | 1,226 — top-3 still identical on all |
| ... of which only other pins of the chip differ | 5,159 — omission flags identical on 5,117 (99.2 %); the rest differ because flags read the other pins |

So connectivity differences between KiCad and the parser change the omission flags occasionally but did not change a
single top-3 list in this sample (the shipped re-ranker uses 5 trees, so the top-3 is dominated by Stage 1 statistics
of the pin). 121 native pin lines had no Python counterpart and are left out of the table. 114 are chips whose reference the
Python parser never sees: it reads the symbol's `Reference` property, KiCad reads the reference in the symbol's
`(instances ...)` block, and in 3 designs the two disagree (111 of the pins; e.g. property `U16`, instance `U15`).
The other 7 share a pin number with another pin of the chip but have a different pin key (symbols that reuse numbers).
The parser quirk also affected the training data; fixing it would change the dataset and need a retrain, so it is documented, not changed.
(A first version of the comparison keyed pins by number only and reported 6 false mismatches on one FireBeetle symbol
that reuses pin numbers; the key is now number plus pin key.)

## Native integration in the real editor (built Eeschema, real pointer and keys; 2026-12-05)

**Placement matrix** (`kicad/tests/e2e/place_matrix.py`, 6 demo sheets, 6 pins each x suggestions 1-3, plus undo checks; 120 cases):

| | |
|---|---|
| placed | 96 (19 of them joined to the pin with a net label because no clean wired route existed) |
| deliberately refused | 10: 9 suggestions with the unnamed label `~` (no library symbol can be chosen), 1 IC with no free room |
| harness failures | 2 (editor did not save in time; screen mapping not read) — not product failures, not re-run |
| KiCad's own connectivity kept every existing connection | all 96; 3 rows flagged "lost" are a role label changing (divider leg -> series) on a net that gained a resistor, checked against the before/after pin lists |
| new parts equal to what the Python reference writer adds (library symbol, value, reference) | 96 of 96 |
| Ctrl+Z restores the original sheet (connectivity-identical after save) | 12 of 12 |

Before this night 15 of 36 attempts had been refused for lack of room; the net-label fallback and a Fuse family
(`Device:Fuse`) fixed every refusal that was about room or a missing family.

**ERC before/after** (`erc_sweep.py`, kicad-cli built from the same tree, 25 placements chosen because they used labels
or had been flagged): 12 introduce no new violation type. The others add: `pin_not_connected` in 10 (a part's second pin is
left for the user for roles with no rail, such as clamp diodes, and unwired ICs), `multiple_net_names` in 5 (the net label
we invent sits on a net that already has a name: a warning, the existing name wins; reusing the existing name is a to-do),
`power_pin_not_driven` in 4 and `pin_not_driven` in 2 (new power symbol / unwired IC pins), `endpoint_off_grid` in 3
(a chip pin that is itself off the grid). The distribution's kicad-cli 10.x cannot read files saved by KiCad master, hence the
matching build.

**Hover identification** (`hover_matrix.py`, 6 sheets x 4 views): 2,882 pins identified, 335 co-located (stacked pins that
cannot be told apart), 12 missed, 4 "wrong". The 16 are power-symbol pins (`#PWR`, `#SUPPLY`, `#FLG`) and one hidden
power-in pin; the "wrong" ones are the deliberate rule that a chip pin beats a power symbol sitting on it. The stm32 zoom-in
view again landed on empty space, so that view remains unproven.

**Native top-3 versus the Python reference on the demo sheets** (`top3_parity.py`): 173 pins hovered, 163 comparable
(live facts equal Python's), top-3 and omission flags identical on all 163; the 10 others are stm32 and one rp2040 pin where
KiCad's connectivity is more complete than the parser's. Latency from pointer to panel: warm median 1.52 ms,
p95 2.20 ms, max 6.20 ms (178 hovers); first hover of a sheet 1.4-14.4 ms (model load included). Ghost preview alone:
median 1.2-1.3 ms, p95 1.7 ms.

**Idle cost** (`idle_probe.py`, 177 pins in view of the esp32 sheet, one editor process; CPU is a share of one core):

| phase | CPU | RSS |
|---|---|---|
| feature off, pointer still | 0.03 % | 1,617 MiB (whole editor at start-up) |
| feature off, pointer sweeping over empty canvas | 2.7 % | 1,618 MiB |
| feature on, pointer still (model not loaded) | 0.0 % | 1,628 MiB |
| feature on, sweeping | 4.0 % | 1,628 MiB |
| feature on, hovering real pins about 10 per second (model loads, queries run, ghost drawn) | 14.5 % | 1,628 MiB |
| feature on again idle after that | 0.0 % | 1,628 MiB |
| feature off again, hovering the same pins (KiCad's own rollover work) | 6.0 % | 1,628 MiB |

Turning the feature on and loading the model grew the process by about 10 MiB; the model loaded in 35 ms; 45 suggestions
took a median 1.5 ms (p95 1.8 ms, max 12.8 ms). Idle is free when off and when on; while the pointer is moving over pins
the feature costs roughly 8 points of one core on top of KiCad's own hover handling.
(The sweep numbers include the test driver's own pointer events.)

**stm32 zoom-in view** (zoomed on the chip with the wheel): 130 pins identified, 2 co-located, 0 missed, 0 wrong. The
earlier run had landed on empty canvas; this closes that gap. The two placement cases that failed in the harness
(ams1117 U1 pin 13 rank 2 and pin 36 rank 1) both place correctly when repeated (connections kept, parts equal to the
reference), so those were test-driver flakes.

## Sanitizer and fuzz runs of the native engine
* Golden parity, 153,350 checks: 0 failures, also under AddressSanitizer + UBSan and under UBSan with libstdc++ debug mode.
* Mutation fuzzing (missing data, unknown chips and pins, odd bytes, 2,000-element lists, 5,000-byte strings):
  203,220 + 114,990 mutated queries on the UBSan + debug-mode build and 48,000 + 57,288 under ASan: no crash, no
  exception, no non-finite score, never more than three suggestions.
* Corpus replay under ASan + UBSan: 155,000 of the 265,188 queries before the machine crashed, 0 differences, 0 findings.
* Two ASan runs and one UBSan run aborted inside the sanitizer runtime or on a null-pointer report in a vector
  destructor; none reproduced (the same shard replayed three times clean). A user-space RAM test found a failing bit
  (bit 40 of a word, two cells ~4 KB apart, recurring over passes) on this laptop, so these aborts are attributed to
  hardware, not shown to be engine bugs. Run memtest86+ and consider replacing the memory module.

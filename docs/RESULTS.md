# Pin-Pointer — Frozen Test Set Evaluation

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

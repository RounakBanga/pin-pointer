# Evaluation protocol (frozen before the new experiments)

Written 2026-12-06, before any candidate model of this round was trained or scored, and committed on its own. It answers
the review point "the ML does not beat the baseline and the benchmarks are self-reported".

## What is being decided
Whether any learned pipeline is worth shipping instead of the simple statistical stack
(Stage 1 backoff counts + datasheet rules + diversity filter, "S1+rules"), and whether the claims survive on data the
project never touched.

## Data roles
| Split | Use | Seen before? |
|---|---|---|
| train (219,357 events) | fitting | yes |
| validation (45,831 events, 375 designs, 307 groups) | all development and the decision | yes |
| old frozen test (42,905 events) | ONE more look at the very end, reported as "second look" | once, for model v1 |
| **external** (fetched from GitHub, see below) | evaluated once per finished model, never used for fitting or tuning | no |

Nothing is tuned on the old test split or on the external set.

## Metrics (every number carries a 95 % interval from a group bootstrap, 1,000 resamples over near-duplicate groups; every
comparison is paired: the interval is on the per-event difference)
1. **Event-weighted Top-1 / Top-3**: the number reported so far (each hidden part is one event).
2. **Design-deduplicated Top-1 / Top-3**: one count per distinct (design, chip, pin, label), first event of the tuple. This
   is the "seen in N designs" meaning and removes the weight of repeated bypass capacitors.
3. **Slices** of both: power pins (`pin_etype` in {power_in, power_out} or a power function) vs signal pins; pins whose net
   already has another attachment vs bare pins; each anchor chip.
4. **Label levels**: full label (`family:role:value`), `family:role`, `family`. Predictions are mapped to the level and
   de-duplicated in rank order before taking the top k.
5. **Macro average** over (chip, pin): each pin counts once.

## Systems compared
B0 (pin-function majority), B1 (chip-pin majority by events), B1-dedup (chip-pin majority by designs), S1 (Stage 1),
S1+rules, S1+S2 (shipped model v2), and every candidate listed in the plan (cross-pin context ranker, design-similarity
retrieval, hierarchical family:role first, learning-curve variants).

## Decision rule (applied once, on validation, then confirmed on external)
Let BEST_SIMPLE be the baseline or S1+rules system with the highest validation event-weighted Top-3.
A candidate replaces the shipped model only if ALL hold:
1. paired Top-3 gain over BEST_SIMPLE >= +2.0 points on validation, event-weighted, with the 95 % interval above 0;
2. the same on the design-deduplicated metric;
3. on the external set its Top-3 is not below BEST_SIMPLE's (point estimate), reported with its interval;
4. it does not lose more than 1.0 point Top-1 on validation.

If no candidate passes, the shipped system becomes S1+rules, the LightGBM stage and the hint code leave the shipped path,
and the documentation says that the learned re-ranker did not beat the frequency table.

## External set rules
* Source: public GitHub repositories containing `.kicad_sch` files that use one of the five anchor chips (ESP32-WROOM-32,
  STM32F103, ATmega328P, RP2040, AMS1117). Queries, dates and the fetch tool's version are logged in the manifest.
* One schematic per design; for each: repository, path, commit SHA, licence as reported by GitHub, size, sha256.
  Raw files stay in `data/external/raw/` (git-ignored, not redistributed); the manifest and the hash of the event file are
  committed.
* Downloaded files are untrusted data: read only by this project's parser (never executed, never opened as a project).
* Excluded: any repository present in the training dataset, any file with the same sha256, any near-duplicate of a dataset
  design (MinHash Jaccard >= 0.90 on part-key features, same code as the dataset build), forks of the same repository
  (kept once), files with no anchor chip or no attachment events.
* The event file (`data/external/events_external.pkl`) and its sha256 are committed before any new model is scored on it.
* If fewer than 40 external designs survive, results are labelled "small sample" and the decision rule's third condition is
  evaluated but not treated as conclusive.

## Reporting rules
* The headline in README, RESULTS and the model card is the design-deduplicated Top-3 on external data next to the
  baseline, not the best-looking number.
* Failed candidates are listed with their numbers.
* Anything run after seeing results (extra variants, changed thresholds) is labelled post-hoc.

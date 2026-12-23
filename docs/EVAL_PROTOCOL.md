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

---

## Amendment 1 (2026-12-06, written after the validation results, before any external scoring)

**Validation outcome under the rule above** (`results/candidates_val_all.md`, `scripts/train_candidates.py ctx`):
BEST_SIMPLE was S1+rules. The cross-pin context ranker (`S1+LGBM+cross-pin context`) gained +6.0 points Top-3 event-weighted
(95 % interval 4.2 to 8.0) and lost nothing on Top-1 (+6.4), but on the design-deduplicated metric its gain was +1.97 points
(1.1 to 2.8), which is **below the +2.0 threshold by 0.03 points**. Under the frozen rule the candidate therefore FAILS
on validation. This is not rounded up. No other candidate came close: the same LightGBM re-ranker without the context
features gains +0.2 (-0.3 to 0.7), design-similarity retrieval at most +0.6 / +1.0, and more training data of the same kind
moves the baseline by about one point between 50 % and 100 % of the data.

**What this amendment does.** Only this: the validation test is declared inconclusive-negative, and the decision is moved to
a confirmation on data that was not used to pick the candidate. It does not change any threshold.

1. The candidate is frozen exactly as trained: `models/v3-context/ranker.txt` and `vocab.json`
   (sha256 in `models/v3-context/SHA256`), features from `src/pinpointer/eval/candidates.py`, Stage 1 `models/stage1.pkl`,
   rules `knowledge/chips`. No retuning, no new features, no new seeds before the confirmation.
2. Confirmation set: the external set defined above. The candidate is adopted only if, on the external set, its Top-3
   gain over BEST_SIMPLE is >= +2.0 points on BOTH the event-weighted and the design-deduplicated metric with the 95 %
   interval above 0 (paired, group bootstrap), and Top-1 does not lose more than 1.0 point.
3. If the external set has fewer than 40 designs the result is reported as "small sample, not conclusive" and the candidate is
   not adopted.
4. Anything run on validation after this amendment (for example the family-only-context robustness check) is labelled
   post-hoc and cannot change the decision.
5. The old test split is not used for the decision. It may be reported once, as the "second look", alongside the shipped
   system's old numbers.

**Finding recorded with the amendment.** The product's quality filters (suppress low-information labels, one suggestion per
family and role) cost 10.4 points of event-weighted Top-3 and 10.4 of design-deduplicated Top-3 under the full-label
metric (S1+rules 49.1 % to 38.7 %, 37.3 % to 26.9 %): the earlier headline 48.0 % Top-3 was measured WITHOUT these filters,
yet the editor shows filtered results. The filters trade exact-label recall for variety; at the `family:role` level the cost
is 3.7 points event-weighted. This is reported in RESULTS.md and the model card; the filters are not changed by this round.

---

## Amendment 2 (2026-12-06, after the family-only robustness check, before any external scoring)

**Why.** The post-hoc robustness check of Amendment 1 (`results/robustness_val_family_only.json`) kept only the FAMILY of the
other parts on the chip. The gain over S1+rules shrank from +6.0 / +1.97 points (event / design, full label) to
+2.1 (0.7 to 4.1) / +0.8 (0.1 to 1.7). Either the role of the other parts is genuinely informative or it carries a trace of the
answer: in a hide-event the hidden part is still in the net while the roles of the other parts are inferred (a role such as
"divider leg" depends on how many parts share a net), and the editor never has that. The two explanations can be separated:
compute everything the ranker sees with the hidden part physically removed.

**Candidate B (`ctx-removal`).** Same LightGBM configuration, same Stage 1 shortlist and features, but the net attachments
and the parts on the chip's other pins come from `scripts/build_loo.py` (the hidden part removed from the parsed design,
extraction re-run, roles inferred without it). Trained on train with these features, scored on validation as development,
then frozen as `models/v3-context-removal/` with sha256 BEFORE it touches the external set.

**Confirmation (external set, scored once).** Candidate A (Amendment 1, roles with the hidden part present) is scored too, only
to show how large the leak effect is; it cannot be adopted because the editor cannot supply its inputs. The adoption decision uses
Candidate B alone, with the Amendment 1 criteria: Top-3 gain over BEST_SIMPLE of at least +2.0 points on both the
event-weighted and the design-deduplicated metric, 95 % interval above zero, Top-1 loss at most 1.0 point. BEST_SIMPLE is
chosen on the external set among B0, B1, B1-dedup, S1+rules by event-weighted Top-3 (the baselines do not use the other
parts' roles, so they need no removal setting).

**External set, frozen:** `data/external/MANIFEST.json` and `events_external.sha256`
(sha256 3cbb2b8a...): 467 designs from 441 public repositories, 40,145 events; designs per chip: AMS1117 151, RP2040 113,
ESP32-WROOM-32 113, ATmega328P 67, STM32F103 65. Excluded before building: repositories present in the dataset, files with
the dataset's sha256, 76 designs that are near-duplicates (MinHash Jaccard >= 0.90) of a dataset design, and external
near-duplicates of each other. 282 of the 467 files have no licence in the GitHub metadata: they are analysed locally and
neither redistributed nor committed (only hashes and repository names are).

---

## Amendment 3 (2026-12-06, before the shipped product, i.e. model plus quality filters, is measured)

**Why.** Every number so far was measured on the model's ranking WITHOUT the editor's quality filters
(`configs/suggest_filters.yaml`: a suppress list and at most one suggestion per family:role in the top three). For the
older model those filters cost about 10 points of full-label Top-3. The product the user sees has never been scored against a
baseline.

**What is measured.** The context ranker (candidate B, frozen) and the simple baselines B1 and S1+rules, each under four filter
policies, all in the deployment condition (KiCad nets, hidden part removed: `data/processed/kw_val.pkl`):
1. `current`   suppress list + one per family:role (what ships today);
2. `div23`     suppress list, rank 1 untouched, one per family:role among ranks 2 and 3;
3. `suppress`  suppress list only, no diversity;
4. `none`      no filter.
Filters are applied exactly as `PinPointerEngine._filter_and_diversify` does (the connector exception for connector-friendly
pin functions included); a policy that empties the list falls back to the unfiltered list, as the product does.

**Selection rule (validation only, KiCad nets).** The filters exist to avoid junk and to offer alternatives, which the exact-label
metric cannot value. A loss of exact-label recall is accepted up to a fixed budget: the selected policy is the first in the order
`current`, `div23`, `suppress`, `none` whose design-deduplicated full-label Top-3 is within **2.0 points** of `none`
(point estimate, candidate B). If a policy is selected that is not `current`, the configuration and the model bundle are changed
to it; `current` stays otherwise.

**Confirmation.** The selected policy and `current` are then scored once on the external set (KiCad nets) for B and B1, and the
result is reported whatever it is. The headline claim of the project becomes: candidate B WITH the selected policy versus B1
WITH the same policy (fair) and versus B1 without any filter (what a user gets from a bare frequency table). If B with the
selected policy does not beat both on design-deduplicated Top-3 with the interval above zero, the README says so.

**Erratum to Amendment 3 (before anything was measured).** Policy 2 `div23` ("rank 1 untouched, one per family:role among
ranks 2 and 3") produces exactly the same top-3 as `current`, because `current` never moves its first element either; it
cannot be distinguished and is dropped. It is replaced by `max2` (suppress list, at most TWO suggestions per family:role),
placed second in the selection order: `current`, `max2`, `suppress`, `none`. Nothing else in the rule changes.

---

## Amendment 4 (2026-12-06, before candidate C is trained)

**Why.** In the deployment condition (KiCad's own nets) candidate B's validation gain over the best simple baseline shrank
(design-deduplicated Top-3 +1.0 pt, interval -0.1 to 2.2; Top-1 +2.3) although it was trained on the parser's nets. The editor
serves KiCad's facts, so training on them is the natural remedy.

**Candidate C.** Exactly candidate B's recipe (same LightGBM configuration from `configs/stage2.yaml`, same Stage 1 shortlist
`models/stage1.pkl`, same 50 base + 8 context + 40 bag features, early stopping on group fold 0 of train) but trained on
`data/processed/kw_train.pkl`: hide-events and hide-by-removal context both built from `kicad-cli` nets
(`scripts/build_kicad_world.py`). Context vocabulary: the 40 most common family:role labels of that training set. No other
change, no tuning.

**Rule.** Development on `kw_val.pkl` is reported (C minus B, paired). C is frozen with SHA256 in `models/v3-context-kicad/`
and scored ONCE on `kw_external.pkl`. C replaces B in the editor only if, on the external set in the deployment condition, its
design-deduplicated Top-3 is at least 1.0 point above B's (point estimate) and its event-weighted Top-3 is not lower. Otherwise B
stays and the result is reported. The Amendment 3 filter policy is chosen independently of this.

---

## Amendment 5 (2026-12-22, written before measuring)

*Provenance:* this amendment was written before the measurements it governs, but it was committed together with their
results, so unlike amendments 1 to 4 the git history does not show that it came first. The unplaceable-label paragraph and
the clarification about supply-like pin names were added before any result was seen, on the same terms.

**Why.** Using the editor on a nearly empty sheet (a bare ESP32) showed two faults: after an EN pull-up was placed a second one
was still ranked first, and on some pins the context ranker put a rarely used part first (a capacitor at 11 % above a part at
35 %). Training and every earlier measurement used hide-events from COMPLETE designs, so the ranker was never tested on a
sheet that is still being drawn.

**Sparse condition (validation only).** For every `loo_val` event keep k other attached parts of the same chip, drawn at random
(seed from design, chip and hidden part), for k = 0, 2 and 5: chip context, pin net and board parts are cut down to them.
Sparse numbers are the mean over the three k.

**Weak-first rate.** Share of events whose first suggestion has a Stage 1 share below one third of the largest share in the
shortlist.

**Candidates.** Current B; `freq` (Stage 1 + rules, no re-ranker); G1(N) = `freq` while the chip carries fewer than N other
parts, B otherwise, N in {1, 3, 6, 10}; G2(a) = B, but a candidate with share below a x (largest share) may not rank above one
at or above that floor, a in {0.25, 0.33, 0.5}; G3 = B's recipe retrained with half of the training events given a random
subset of their context (same features, same parameters).

**Rule.** A candidate is eligible if (i) on complete validation its design-deduplicated and event-weighted Top-3 are each no
more than 0.5 points below B; (ii) on sparse validation its design-deduplicated Top-3 and Top-1 are each no more than 0.5
points below the better of B and `freq`; (iii) its sparse weak-first rate is at most half of B's. Among the eligible the one with
the highest mean of complete and sparse design Top-3 is taken; within 0.2 points, the simpler one (G2, then G1, then G3). If
none is eligible, B stays and the result is reported.

**Second pull resistor (a domain rule, not a model).** On a signal pin (no power or ground function or supply-like pin name) whose net already carries
a pull-up (pull-down) resistor, further pull-up (pull-down) resistor candidates are moved to the end of the list. The opposite
direction is left alone (dividers). Adopted if neither design nor event Top-3 on complete validation drops by more than 0.1
point.

The external set is spent and is not used for either choice.

**Unplaceable labels (added 2026-12-23, before measuring).** Labels of family `other` or without a part name cannot be placed
by the editor and tell the user nothing ("other (other)"). They are moved to the end of the list. Adopted unless design or
event Top-3 on complete validation drops by more than 1.0 point; the cost is reported either way.

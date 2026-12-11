# Usability study kit (not run yet: it needs people)

Nothing in this repository shows that people find Pin-Pointer useful. Accuracy numbers measure a model, not a person at a
schematic. This is the protocol and the analysis code; the data must come from participants.

## Design
Within-subject, two conditions, counterbalanced order: **A** the stock editor of the same build with Pin-Pointer off (toggle
`Ctrl+Shift+P`), **B** with it on. 6 to 10 participants of mixed experience (at least two who have never used an ESP32 or
RP2040). Each does two tasks per condition on fresh sheets (task sets T1/T2 and T3/T4 swapped between conditions, order
randomised):

| Task | Chip | Goal |
|---|---|---|
| T1 | ESP32-WROOM-32 | give EN and IO0 their usual support circuitry (pull-up, reset capacitor, boot/reset buttons) |
| T2 | ESP32-WROOM-32 | decouple the 3V3 pin and add a UART header on TX0/RX0 |
| T3 | RP2040 | crystal with load capacitors, a QSPI flash chip is already placed: add its decoupling, add a USB series-resistor pair |
| T4 | RP2040 | decouple all IOVDD pins, add a BOOTSEL button on QSPI_SS |

Each task ends when the participant says "done" or after 10 minutes. The participant may use any KiCad feature; in condition A
they may use the standard symbol chooser. Datasheets are allowed in both.

## What is recorded
* **Time** to "done" (stopwatch, started at the first instruction).
* **Electrical result**: run ERC (`kicad-cli sch erc`, same build) on the final sheet and on the empty start sheet; the number of
  violations added is the outcome. Also a netlist check of the task's mandatory connections (a short checklist per task, filled
  in by the experimenter, same for both conditions).
* **Pin-Pointer trace** (condition B): start the editor with `KICAD_ENABLE_WXTRACE=1` and keep the console output; the
  lines `hover`, `suggest`, `ghost`, `placed`, `refused` give how often suggestions were shown, accepted and refused.
* **SUS** (10-item System Usability Scale) after each condition, and three free-text questions: what was useful, what was
  wrong, what was missing.

## Files (all under `data/usability/`, not committed with personal data)
* `sessions.csv`: `participant,condition,task,seconds,erc_added,checklist_done,checklist_total`
* `sus.csv`: `participant,condition,q1,...,q10` (answers 1 to 5)
* `traces/<participant>_<task>.log`: console output of condition B

## Analysis
`scripts/analyze_usability.py data/usability` writes `data/usability/summary.md`: per-condition medians, paired differences per
participant with a permutation-test p-value and a bootstrap interval, SUS scores, and trace counts (suggestions shown, placed,
refused, acceptance rate). With fewer than 8 participants the summary says "pilot, not conclusive".

## Pilot first
Run the kit once on yourself (and ideally one other person) to fix task wording and instrumentation before recruiting. Pilot data
are never pooled with the study.

## What a positive result would and would not show
Faster or more complete circuits with fewer ERC violations in condition B supports "useful for this kind of task". It would not
show usefulness on large or unusual designs, and 6 to 10 people give wide intervals.

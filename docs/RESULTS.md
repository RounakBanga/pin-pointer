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

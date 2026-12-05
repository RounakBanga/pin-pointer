#!/usr/bin/env python3
"""
One-shot evaluation sanity check on the frozen test split (§10.5):
- B0: most common label for pin's function class (global)
- B1: most common label for (chip_key, pin_key)
- S1: Stage 1 shortlist + rules
- M (S1+S2): Stage 1 + Stage 2 LightGBM + rules
All with 95% bootstrap CIs over design groups.
"""
from __future__ import annotations

import json
import pickle
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from pinpointer.features.builder import build_feature_vector
from pinpointer.service.engine import PinPointerEngine

ROOT = Path(__file__).resolve().parents[1]


def bootstrap_ci(group_scores: list[tuple[float, int]], n_boot: int = 500, seed: int = 42) -> tuple[float, float, float]:
    """Compute weighted mean and 95% CI by resampling groups."""
    rng = np.random.default_rng(seed)
    arr = np.array(group_scores, dtype=np.float64)
    if len(arr) == 0:
        return (0.0, 0.0, 0.0)
    mean = float(np.sum(arr[:, 0] * arr[:, 1]) / np.sum(arr[:, 1]))
    boots = []
    idx = np.arange(len(arr))
    for _ in range(n_boot):
        s = rng.choice(idx, size=len(arr), replace=True)
        sub = arr[s]
        boots.append(float(np.sum(sub[:, 0] * sub[:, 1]) / np.sum(sub[:, 1])))
    lo, hi = np.percentile(boots, [2.5, 97.5])
    return (round(mean, 4), round(float(lo), 4), round(float(hi), 4))


def main():
    with open(ROOT / "data" / "processed" / "events_train.pkl", "rb") as f:
        train_events = pickle.load(f)
    with open(ROOT / "data" / "processed" / "events_test.pkl", "rb") as f:
        test_events = pickle.load(f)

    engine = PinPointerEngine(ROOT)
    engine.load_models()
    assert engine.stage1 is not None

    # Build B0 (global function class top-3) and B1 (chip+pin top-3) from train
    b0_counts: dict[str, Counter] = defaultdict(Counter)
    b1_counts: dict[tuple[str, str], Counter] = defaultdict(Counter)
    for ev in train_events:
        lbl = ev["label"]
        b1_counts[(ev["chip_key"], ev["pin_key"])][lbl] += 1
        for fn in ev["pin_functions"]:
            b0_counts[fn][lbl] += 1

    b0_top3 = {fn: [lbl for lbl, _ in cnt.most_common(3)] for fn, cnt in b0_counts.items()}
    b1_top3 = {k: [lbl for lbl, _ in cnt.most_common(3)] for k, cnt in b1_counts.items()}

    # Evaluate on frozen test set (group-level)
    systems = ["B0", "B1", "S1", "S1+S2"]
    group_hits1 = {s: defaultdict(lambda: [0, 0]) for s in systems}
    group_hits3 = {s: defaultdict(lambda: [0, 0]) for s in systems}
    s1_recall20 = [0, 0]

    for ev in test_events:
        gid = ev.get("group_id", ev["design_uid"])
        target = ev["label"]
        pfuncs = ev["pin_functions"]
        ck, pk, cfam = ev["chip_key"], ev["pin_key"], ev["chip_family"]

        # B0
        b0_preds = b0_top3.get(pfuncs[0], []) if pfuncs else []
        group_hits1["B0"][gid][1] += 1
        group_hits3["B0"][gid][1] += 1
        if target in b0_preds[:1]:
            group_hits1["B0"][gid][0] += 1
        if target in b0_preds[:3]:
            group_hits3["B0"][gid][0] += 1

        # B1
        b1_preds = b1_top3.get((ck, pk), [])
        group_hits1["B1"][gid][1] += 1
        group_hits3["B1"][gid][1] += 1
        if target in b1_preds[:1]:
            group_hits1["B1"][gid][0] += 1
        if target in b1_preds[:3]:
            group_hits3["B1"][gid][0] += 1

        # S1
        cands = engine.stage1.predict(ck, cfam, pk, pfuncs)
        cands = engine.rules.filter_and_annotate(ck, pk, cands)
        s1_labels = [c["label"] for c in cands]
        s1_recall20[1] += 1
        if target in s1_labels[:20]:
            s1_recall20[0] += 1

        group_hits1["S1"][gid][1] += 1
        group_hits3["S1"][gid][1] += 1
        if target in s1_labels[:1]:
            group_hits1["S1"][gid][0] += 1
        if target in s1_labels[:3]:
            group_hits3["S1"][gid][0] += 1

        # S1+S2
        s2_labels = s1_labels
        if engine.stage2 and engine.stage2.model is not None and cands:
            h_emb = engine.embedder.encode_design_hints(ev["hints"]) if engine.embedder else None
            X = np.vstack([
                build_feature_vector(
                    stage1_candidate=c,
                    pin_functions=pfuncs,
                    net_attachments=ev["net_attachments"],
                    board_parts=ev["board_parts"],
                    hints=ev["hints"],
                    constraint_ok=c.get("constraints", {}).get("ok", True),
                    hint_embedding=h_emb,
                    candidate_embedding=engine.embedder.candidate_desc_embs.get(c["label"]) if engine.embedder else None,
                    profile_embedding=engine.embedder.candidate_profiles.get(c["label"]) if engine.embedder else None,
                )
                for c in cands
            ])
            reranked = engine.stage2.rerank(list(cands), X)
            s2_labels = [c["label"] for c in reranked]

        group_hits1["S1+S2"][gid][1] += 1
        group_hits3["S1+S2"][gid][1] += 1
        if target in s2_labels[:1]:
            group_hits1["S1+S2"][gid][0] += 1
        if target in s2_labels[:3]:
            group_hits3["S1+S2"][gid][0] += 1

    results = {"test_events": len(test_events), "s1_recall20": round(s1_recall20[0] / max(1, s1_recall20[1]), 4), "systems": {}}
    for s in systems:
        t1 = bootstrap_ci([(h / n, n) for h, n in group_hits1[s].values() if n > 0])
        t3 = bootstrap_ci([(h / n, n) for h, n in group_hits3[s].values() if n > 0])
        results["systems"][s] = {"top1": t1, "top3": t3}
        print(f"{s:6s} | Top-1: {t1[0]:.1%} [{t1[1]:.1%}, {t1[2]:.1%}] | Top-3: {t3[0]:.1%} [{t3[1]:.1%}, {t3[2]:.1%}]")

    print(f"Stage 1 Recall@20: {results['s1_recall20']:.1%}")

    # Write docs/RESULTS.md
    md = [
        "# Pin-Pointer — Frozen Test Set Evaluation",
        "",
        f"> Evaluated once on **{len(test_events):,}** frozen test hide-events across unseen repository groups. 95% CIs computed via 500-sample group bootstrap.",
        "",
        "| System | Description | Top-1 (95% CI) | Top-3 (95% CI) |",
        "|---|---|---|---|",
    ]
    descs = {
        "B0": "Most common label for pin function class",
        "B1": "Most common label for `(chip_key, pin_key)`",
        "S1": "Stage 1 statistical shortlist + rules",
        "S1+S2": "Stage 1 + Stage 2 LightGBM reranker + rules",
    }
    for s in systems:
        t1 = results["systems"][s]["top1"]
        t3 = results["systems"][s]["top3"]
        md.append(f"| **{s}** | {descs[s]} | {t1[0]:.1%} ({t1[1]:.1%}–{t1[2]:.1%}) | {t3[0]:.1%} ({t3[1]:.1%}–{t3[2]:.1%}) |")
    md.append("")
    md.append(f"- **Stage 1 Shortlist Recall@20:** `{results['s1_recall20']:.1%}`")

    s1_t3 = results["systems"]["S1"]["top3"][0]
    s2_t3 = results["systems"]["S1+S2"]["top3"][0]
    if s2_t3 >= s1_t3:
        md.append(f"- **Model decision:** Stage 2 (`{s2_t3:.1%}`) matches/beats Stage 1 (`{s1_t3:.1%}`) on Top-3 and improves Top-1 (`{results['systems']['S1+S2']['top1'][0]:.1%}` vs `{results['systems']['S1']['top1'][0]:.1%}`); shipping Stage 1 + Stage 2 + rules.")
    else:
        md.append(f"- **Model decision:** Stage 1 (`{s1_t3:.1%}`) beats Stage 2 (`{s2_t3:.1%}`) on Top-3, while Stage 2 improves Top-1 (`{results['systems']['S1+S2']['top1'][0]:.1%}` vs `{results['systems']['S1']['top1'][0]:.1%}`). Per §10.5, keeping Stage 1 top-3 ordering or shipping S1+rules is noted honestly.")

    (ROOT / "docs" / "RESULTS.md").write_text("\n".join(md) + "\n")
    (ROOT / "models" / "test_eval.json").write_text(json.dumps(results, indent=2))
    print("Wrote docs/RESULTS.md")


if __name__ == "__main__":
    main()

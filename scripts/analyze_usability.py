#!/usr/bin/env python3
"""
Summarise a usability study run with docs/USABILITY_STUDY.md.

  analyze_usability.py DATA_DIR      DATA_DIR holds sessions.csv, sus.csv and (optionally) traces/*.log

No data are invented here: the script only reads what the study produced.  It writes DATA_DIR/summary.md.
"""
from __future__ import annotations

import csv
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np


def read_csv(path: Path) -> list[dict]:
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def sus_score(row: dict) -> float:
    """Standard SUS: odd items score (answer - 1), even items (5 - answer); sum x 2.5."""
    total = 0
    for i in range(1, 11):
        a = int(row[f"q{i}"])
        total += (a - 1) if i % 2 == 1 else (5 - a)
    return total * 2.5


def per_participant(rows: list[dict], field: str) -> dict[str, dict[str, float]]:
    """participant -> condition -> mean of *field* over their tasks."""
    acc: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        acc[r["participant"]][r["condition"]].append(float(r[field]))
    return {p: {c: statistics.fmean(v) for c, v in conds.items()} for p, conds in acc.items()}


def paired(values: dict[str, dict[str, float]], a: str = "B", b: str = "A", n_perm: int = 20000, seed: int = 3) -> dict:
    """Paired difference a - b over participants who have both: mean, sign-flip permutation p, bootstrap 95 % interval."""
    d = np.array([v[a] - v[b] for v in values.values() if a in v and b in v], dtype=float)
    if len(d) == 0:
        return {"n": 0}
    rng = np.random.default_rng(seed)
    flips = rng.choice([-1.0, 1.0], size=(n_perm, len(d)))
    perm = np.abs((flips * d).mean(axis=1))
    p = float((np.sum(perm >= abs(d.mean()) - 1e-12) + 1) / (n_perm + 1))
    boots = rng.choice(d, size=(5000, len(d)), replace=True).mean(axis=1)
    return {"n": len(d), "mean_diff": float(d.mean()), "median_diff": float(np.median(d)), "p_permutation": p,
            "ci95": (float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5)))}


TRACE = re.compile(r"\(KICAD_PIN_POINTER\) (hover|suggest|ghost|placed|refused)\b")


def trace_counts(trace_dir: Path) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for log in sorted(trace_dir.glob("*.log")):
        for line in log.read_text(errors="replace").splitlines():
            m = TRACE.search(line)
            if m:
                counts[m.group(1)] += 1
    return dict(counts)


def fmt(d: dict, unit: str = "") -> str:
    if not d.get("n"):
        return "no participant with both conditions"
    lo, hi = d["ci95"]
    return (f"B minus A: mean {d['mean_diff']:+.2f}{unit} (95 % bootstrap {lo:+.2f} to {hi:+.2f}), median {d['median_diff']:+.2f}{unit}, "
            f"permutation p = {d['p_permutation']:.3f}, n = {d['n']}")


def main(data_dir: str):
    root = Path(data_dir)
    sessions = read_csv(root / "sessions.csv")
    out = ["# Usability summary", ""]
    n = len({r["participant"] for r in sessions})
    out.append(f"{n} participants, {len(sessions)} task sessions." + ("  **Pilot, not conclusive (fewer than 8 participants).**" if n < 8 else ""))
    out.append("")
    for field, unit, title in (("seconds", " s", "Time to done"), ("erc_added", "", "ERC violations added")):
        out += [f"## {title}", "", fmt(paired(per_participant(sessions, field)), unit), ""]
    done = [{**r, "frac": int(r["checklist_done"]) / max(1, int(r["checklist_total"]))} for r in sessions]
    out += ["## Checklist completion (fraction of mandatory connections made)", "", fmt(paired(per_participant(done, "frac"))), ""]
    sus_path = root / "sus.csv"
    if sus_path.exists():
        sus = defaultdict(dict)
        for r in read_csv(sus_path):
            sus[r["participant"]][r["condition"]] = sus_score(r)
        out += ["## SUS (0-100)", "", fmt(paired(sus)), ""]
        for c in ("A", "B"):
            vals = [v[c] for v in sus.values() if c in v]
            if vals:
                out.append(f"* condition {c}: median {statistics.median(vals):.1f} over {len(vals)} participants")
        out.append("")
    traces = root / "traces"
    if traces.is_dir():
        c = trace_counts(traces)
        shown, placed = c.get("suggest", 0), c.get("placed", 0)
        out += ["## Pin-Pointer use (condition B traces)", "", f"{c}", ""]
        if shown:
            out.append(f"Suggestions shown {shown}, placed {placed} ({100 * placed / shown:.1f} % of shown), refused {c.get('refused', 0)}.")
    (root / "summary.md").write_text("\n".join(out) + "\n")
    print("\n".join(out))


if __name__ == "__main__":
    main(sys.argv[1])

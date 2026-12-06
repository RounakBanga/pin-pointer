"""The systems compared in docs/EVAL_PROTOCOL.md, each as ``predict(event) -> ranked labels``."""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np

System = Callable[[dict], list[str]]


def majority_tables(train: Sequence[dict]) -> dict[str, dict]:
    """Label counts for the frequency-table baselines, counted two ways: per event and per design."""
    b0, b1 = defaultdict(Counter), defaultdict(Counter)
    b0d, b1d = defaultdict(Counter), defaultdict(Counter)
    seen: set[tuple] = set()
    for ev in train:
        lbl = ev["label"]
        b1[(ev["chip_key"], ev["pin_key"])][lbl] += 1
        for fn in ev["pin_functions"]:
            b0[fn][lbl] += 1
        key = (ev["design_uid"], ev["chip_ref"], ev["pin_key"], lbl)
        if key not in seen:
            seen.add(key)
            b1d[(ev["chip_key"], ev["pin_key"])][lbl] += 1
            for fn in ev["pin_functions"]:
                b0d[fn][lbl] += 1
    return {"b0": b0, "b1": b1, "b0d": b0d, "b1d": b1d}


def baseline_systems(train: Sequence[dict]) -> dict[str, System]:
    t = majority_tables(train)

    def top(counter: Counter, n: int = 20) -> list[str]:
        return [lbl for lbl, _ in counter.most_common(n)]

    def b0(ev):
        fns = ev["pin_functions"]
        return top(t["b0"].get(fns[0], Counter())) if fns else []

    def b1(ev):
        return top(t["b1"].get((ev["chip_key"], ev["pin_key"]), Counter()))

    def b1d(ev):
        return top(t["b1d"].get((ev["chip_key"], ev["pin_key"]), Counter()))

    return {"B0": b0, "B1": b1, "B1-dedup": b1d}


def stage1_systems(root: Path, stage1_path: Path | None = None, stage2_path: Path | None = None,
                   with_stage2: bool = True) -> dict[str, System]:
    """S1, S1+rules, S1+rules+product filters, and (optionally) the same with the shipped Stage 2 re-ranker."""
    from ..features.builder import build_feature_vector
    from ..rules.engine import RulesEngine
    from ..service.engine import PinPointerEngine
    from ..stage1.shortlist import Stage1Model
    from ..stage2.reranker import Stage2Reranker

    s1 = Stage1Model.load(stage1_path or root / "models" / "stage1.pkl")
    rules = RulesEngine(root / "knowledge" / "chips")
    product = PinPointerEngine(root)            # only its quality-filter step is used

    def raw(ev):
        return s1.predict(ev["chip_key"], ev["chip_family"], ev["pin_key"], ev["pin_functions"])

    def ruled(ev):
        return rules.filter_and_annotate(ev["chip_key"], ev["pin_key"], raw(ev))

    def labels(cands):
        return [c["label"] for c in cands]

    systems: dict[str, System] = {
        "S1": lambda ev: labels(raw(ev)),
        "S1+rules": lambda ev: labels(ruled(ev)),
        "S1+rules+filters": lambda ev: labels(product._filter_and_diversify(ruled(ev), ev["pin_functions"])),
    }
    if with_stage2:
        s2 = Stage2Reranker.load(stage2_path or root / "models" / "v2" / "stage2.pkl")

        def reranked(ev):
            cands = ruled(ev)
            if not cands:
                return []
            x = np.vstack([build_feature_vector(
                stage1_candidate=c, pin_functions=ev["pin_functions"], net_attachments=ev["net_attachments"],
                board_parts=ev["board_parts"], hints=ev["hints"], constraint_ok=c.get("constraints", {}).get("ok", True))
                for c in cands])
            return s2.rerank(list(cands), x)

        systems["S1+S2+rules"] = lambda ev: labels(reranked(ev))
        systems["S1+S2+rules+filters"] = lambda ev: labels(product._filter_and_diversify(reranked(ev), ev["pin_functions"]))
    return systems


POLICIES = ("current", "max2", "suppress", "none")


def filter_labels(ranked: Sequence[str], pin_functions: Sequence[str], policy: str, cfg: dict) -> list[str]:
    """The editor's quality filters on a ranked label list, as PinPointerEngine._filter_and_diversify does them
    (docs/EVAL_PROTOCOL.md, Amendment 3).  *cfg* is configs/suggest_filters.yaml."""
    ranked = list(ranked)
    if policy == "none":
        return ranked
    suppress = set(cfg.get("suppress_labels", []))
    friendly = set(cfg.get("connector_friendly_functions", []))
    max_per = int(cfg.get("max_per_family_role", 1))
    allow_conn = bool(set(pin_functions) & friendly)
    cleaned = [lbl for lbl in ranked if not (lbl in suppress and not (lbl.startswith("connector:") and allow_conn))]
    pool = cleaned if cleaned else ranked           # the product falls back when filtering empties the list
    if policy == "suppress":
        return pool

    def fam_role(lbl: str) -> tuple[str, str]:
        p = lbl.split(":")
        return p[0], p[1] if len(p) > 1 else ""

    def diversify(items: Sequence[str], counts: dict, limit: int = max_per) -> list[str]:
        diverse, overflow = [], []
        for lbl in items:
            fr = fam_role(lbl)
            if counts.get(fr, 0) < limit:
                diverse.append(lbl)
                counts[fr] = counts.get(fr, 0) + 1
            else:
                overflow.append(lbl)
        return diverse + overflow

    if policy == "current":
        return diversify(pool, {})
    if policy == "max2":                            # looser diversity: up to two per family:role
        return diversify(pool, {}, 2)
    raise ValueError(f"unknown policy {policy!r}")

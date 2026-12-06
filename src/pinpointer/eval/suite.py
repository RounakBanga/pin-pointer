"""
Evaluation suite for the suggestion models (see docs/EVAL_PROTOCOL.md).

A *system* is any callable ``predict(event) -> list[str]`` returning ranked labels.  The suite scores systems on a list of
hide-events with

* event-weighted and design-deduplicated Top-1 / Top-3,
* slices (power / signal pins, bare / loaded nets, each anchor chip),
* three label levels (full ``family:role:value``, ``family:role``, ``family``),
* a macro average over (chip, pin),

and attaches 95 % group-bootstrap intervals (resampling near-duplicate groups, never single events) to every number and
to every paired difference between two systems.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import numpy as np

LEVELS = ("full", "family_role", "family")
KS = (1, 3)
N_BOOT = 1000


def label_at_level(label: str, level: str) -> str:
    """Coarsen ``family:role:value`` to the requested level."""
    if level == "full":
        return label
    parts = label.split(":")
    if level == "family_role":
        return ":".join(parts[:2])
    if level == "family":
        return parts[0]
    raise ValueError(f"unknown level {level!r}")


def topk_hit(ranked: Sequence[str], target: str, k: int, level: str) -> bool:
    """Is *target* among the first *k* distinct labels of *ranked*, compared at *level*?"""
    want = label_at_level(target, level)
    seen: list[str] = []
    for lbl in ranked:
        c = label_at_level(lbl, level)
        if c not in seen:
            seen.append(c)
            if len(seen) == k:
                break
    return want in seen


def is_power_pin(ev: dict) -> bool:
    return str(ev.get("pin_etype", "")).startswith("power")


def dedup_mask(events: Sequence[dict]) -> np.ndarray:
    """1 for the first event of every distinct (design, chip ref, pin, label), else 0."""
    seen: set[tuple] = set()
    out = np.zeros(len(events), dtype=np.float64)
    for i, ev in enumerate(events):
        key = (ev["design_uid"], ev.get("chip_ref", ""), ev["pin_key"], ev["label"])
        if key not in seen:
            seen.add(key)
            out[i] = 1.0
    return out


@dataclass
class EventTable:
    """Per-event facts the metrics need, computed once."""

    events: Sequence[dict]
    cluster: np.ndarray = field(init=False)          # group index per event
    dedup: np.ndarray = field(init=False)
    power: np.ndarray = field(init=False)
    loaded: np.ndarray = field(init=False)           # the pin's net already has another attachment
    chip: np.ndarray = field(init=False)
    pin_index: np.ndarray = field(init=False)        # (chip, pin) index for the macro average

    def __post_init__(self):
        ev = self.events
        groups = [e.get("group_id", e["design_uid"]) for e in ev]
        _, self.cluster = np.unique(groups, return_inverse=True)
        self.dedup = dedup_mask(ev)
        self.power = np.array([is_power_pin(e) for e in ev], dtype=bool)
        self.loaded = np.array([len(e.get("net_attachments", [])) > 0 for e in ev], dtype=bool)
        self.chip = np.array([e["chip_key"] for e in ev])
        _, self.pin_index = np.unique([f"{e['chip_key']}|{e['pin_key']}" for e in ev], return_inverse=True)

    @property
    def n_clusters(self) -> int:
        return int(self.cluster.max()) + 1 if len(self.cluster) else 0


def hits(system: Callable[[dict], list[str]], table: EventTable, depth: int = 20) -> dict[tuple[str, int], np.ndarray]:
    """Per-event 0/1 arrays for every (level, k)."""
    out = {(lv, k): np.zeros(len(table.events)) for lv in LEVELS for k in KS}
    for i, ev in enumerate(table.events):
        ranked = list(system(ev))[:depth]
        for lv in LEVELS:
            for k in KS:
                out[(lv, k)][i] = topk_hit(ranked, ev["label"], k, lv)
    return out


class Bootstrap:
    """Cluster bootstrap with shared resamples, so differences between systems are paired."""

    def __init__(self, table: EventTable, n_boot: int = N_BOOT, seed: int = 7):
        self.table = table
        n = table.n_clusters
        rng = np.random.default_rng(seed)
        self.counts = rng.multinomial(n, np.full(n, 1.0 / n), size=n_boot).astype(np.float64) if n else np.zeros((n_boot, 0))

    def _cluster_sums(self, x: np.ndarray) -> np.ndarray:
        return np.bincount(self.table.cluster, weights=x, minlength=self.table.n_clusters)

    def ratio(self, num: np.ndarray, den: np.ndarray) -> tuple[float, float, float]:
        d = den.sum()
        if d == 0:
            return (float("nan"),) * 3
        point = float(num.sum() / d)
        bn = self.counts @ self._cluster_sums(num)
        bd = self.counts @ self._cluster_sums(den)
        ok = bd > 0
        boot = bn[ok] / bd[ok]
        return point, float(np.percentile(boot, 2.5)), float(np.percentile(boot, 97.5))

    def diff(self, num_a: np.ndarray, num_b: np.ndarray, den: np.ndarray) -> tuple[float, float, float]:
        return self.ratio(num_a - num_b, den)

    def macro(self, h: np.ndarray, den: np.ndarray) -> tuple[float, float, float]:
        """Mean over (chip, pin) of the per-pin hit rate (pins without weight are skipped)."""
        t = self.table
        n_pin = int(t.pin_index.max()) + 1
        n_cl = t.n_clusters
        num = np.zeros((n_cl, n_pin))
        dn = np.zeros((n_cl, n_pin))
        np.add.at(num, (t.cluster, t.pin_index), h * den)
        np.add.at(dn, (t.cluster, t.pin_index), den)
        tot_n, tot_d = num.sum(0), dn.sum(0)
        keep = tot_d > 0
        point = float(np.mean(tot_n[keep] / tot_d[keep])) if keep.any() else float("nan")
        bn, bd = self.counts @ num, self.counts @ dn
        with np.errstate(invalid="ignore", divide="ignore"):
            rate = np.where(bd > 0, bn / bd, np.nan)
        boot = np.nanmean(rate, axis=1)
        return point, float(np.nanpercentile(boot, 2.5)), float(np.nanpercentile(boot, 97.5))


def slices(table: EventTable) -> dict[str, np.ndarray]:
    out = {
        "all": np.ones(len(table.events), dtype=bool),
        "power_pins": table.power,
        "signal_pins": ~table.power,
        "net_loaded": table.loaded,
        "net_bare": ~table.loaded,
    }
    for chip in sorted(set(table.chip)):
        out[f"chip:{chip}"] = table.chip == chip
    return out


def evaluate(systems: dict[str, Callable[[dict], list[str]]], events: Sequence[dict], n_boot: int = N_BOOT,
             precomputed: dict[str, dict] | None = None) -> dict:
    """Score every system.  Returns a nested dict (see docs/EVAL_PROTOCOL.md for the meaning of each entry).

    result["systems"][name][weighting][slice][level][k]   -> (point, lo, hi)
    result["macro"][name][level][k]                       -> (point, lo, hi)   (design-deduplicated weights)
    result["_hits"][name]                                 -> per-event hit arrays (for paired differences)
    """
    table = EventTable(events)
    boot = Bootstrap(table, n_boot)
    sl = slices(table)
    weightings = {"event": np.ones(len(events)), "design": table.dedup}
    result: dict = {"n_events": len(events), "n_clusters": table.n_clusters, "n_designs": len({e["design_uid"] for e in events}),
                    "n_dedup": int(table.dedup.sum()), "systems": {}, "macro": {}, "_hits": {}, "_table": table, "_boot": boot}
    for name, system in systems.items():
        h = precomputed[name] if precomputed and name in precomputed else hits(system, table)
        result["_hits"][name] = h
        per = {}
        for wname, w in weightings.items():
            per[wname] = {}
            for sname, mask in sl.items():
                den = w * mask
                per[wname][sname] = {lv: {k: boot.ratio(h[(lv, k)] * den, den) for k in KS} for lv in LEVELS}
        result["systems"][name] = per
        result["macro"][name] = {lv: {k: boot.macro(h[(lv, k)], table.dedup) for k in KS} for lv in LEVELS}
    return result


def paired_difference(result: dict, a: str, b: str, weighting: str = "event", slice_name: str = "all",
                      level: str = "full", k: int = 3) -> tuple[float, float, float]:
    """Top-k gain of system *a* over system *b* with a paired 95 % interval."""
    table: EventTable = result["_table"]
    w = np.ones(len(table.events)) if weighting == "event" else table.dedup
    den = w * slices(table)[slice_name]
    ha, hb = result["_hits"][a][(level, k)], result["_hits"][b][(level, k)]
    return result["_boot"].diff(ha * den, hb * den, den)


def decide(val: dict, candidate: str, baselines: Sequence[str], external: dict | None = None,
           ext_candidate: str | None = None) -> dict:
    """Apply the decision rule of docs/EVAL_PROTOCOL.md.  *baselines* are the simple systems; BEST_SIMPLE is the one with the
    highest validation event-weighted full-label Top-3."""
    best = max(baselines, key=lambda s: val["systems"][s]["event"]["all"]["full"][3][0])
    ev3 = paired_difference(val, candidate, best, "event", "all", "full", 3)
    de3 = paired_difference(val, candidate, best, "design", "all", "full", 3)
    ev1 = paired_difference(val, candidate, best, "event", "all", "full", 1)
    checks = {
        "event_top3_gain>=2pt_and_ci_above_0": bool(ev3[0] >= 0.02 and ev3[1] > 0),
        "design_top3_gain>=2pt_and_ci_above_0": bool(de3[0] >= 0.02 and de3[1] > 0),
        "top1_loss<=1pt": bool(ev1[0] >= -0.01),
    }
    ext_ok = None
    if external is not None:
        ec = ext_candidate or candidate
        ext_best = external["systems"][best]["event"]["all"]["full"][3][0]
        ext_cand = external["systems"][ec]["event"]["all"]["full"][3][0]
        ext_ok = bool(ext_cand >= ext_best)
        checks["external_top3_not_below_best_simple"] = ext_ok
    return {"best_simple": best, "candidate": candidate, "event_top3_gain": ev3, "design_top3_gain": de3,
            "event_top1_gain": ev1, "checks": checks, "pass": all(checks.values()),
            "external_checked": external is not None}


def table_rows(result: dict, weighting: str = "event", slice_name: str = "all", level: str = "full") -> list[list[str]]:
    """Rows [system, top1, top3] formatted with intervals, for markdown tables."""
    def f(t):
        return f"{100 * t[0]:.1f}% ({100 * t[1]:.1f}-{100 * t[2]:.1f})"
    rows = []
    for name in result["systems"]:
        r = result["systems"][name][weighting][slice_name][level]
        rows.append([name, f(r[1]), f(r[3])])
    return rows

"""
Candidate pipelines of the round documented in docs/EVAL_PROTOCOL.md.

* ``ContextIndex`` / ``context_features``: what else the chip already has (other pins of the same chip in the same design),
  excluding the hidden part, which is exactly the information the editor has when the user hovers a pin.
* ``ContextRanker``: Stage 1 shortlist re-ranked by LightGBM on the 50 original features plus the context features.
* ``KnnBlend``: Stage 1 statistics blended with votes from the most similar training designs (same chip, Jaccard similarity
  of the board's part keys).
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence

import numpy as np

TOP_FR = 40       # size of the bag of family:role counts
# Below this many other parts on the chip the sheet is still being drawn and plain frequency order is used instead
# (docs/EVAL_PROTOCOL.md, Amendment 5: the context ranker was trained on complete designs only).
CONTEXT_MIN_PARTS = 6


def family_role(label: str) -> str:
    return ":".join(label.split(":")[:2])


class ContextIndex:
    """Events of one split grouped by (design, chip reference)."""

    def __init__(self, events: Sequence[dict]):
        self.by_chip: dict[tuple[str, str], list[dict]] = defaultdict(list)
        for ev in events:
            self.by_chip[(ev["design_uid"], ev.get("chip_ref", ""))].append(ev)

    def others(self, ev: dict) -> dict[str, dict]:
        """Parts attached to the same chip, except the hidden one: attached_ref -> {label, pins, funcs}."""
        parts: dict[str, dict] = {}
        for x in self.by_chip[(ev["design_uid"], ev.get("chip_ref", ""))]:
            if x["attached_ref"] == ev["attached_ref"]:
                continue
            p = parts.setdefault(x["attached_ref"], {"label": x["label"], "pins": set(), "funcs": set()})
            p["pins"].add(x["pin_key"])
            p["funcs"].update(x["pin_functions"][:1])
        return parts


CONTEXT_NAMES = ["ctx_n_exact", "ctx_n_family_role", "ctx_same_func_pins_with_label", "ctx_same_func_pins_any",
                 "ctx_same_func_frac", "ctx_chip_parts", "ctx_chip_pins_loaded", "ctx_label_share"]


def context_features(ev: dict, parts: dict[str, dict], cand_label: str, vocab: Sequence[str]) -> list[float]:
    """Context features of candidate *cand_label* for event *ev*; the bag of family:role counts is appended last."""
    cand_fr = family_role(cand_label)
    func = ev["pin_functions"][0] if ev["pin_functions"] else ""
    n_exact = sum(1 for p in parts.values() if p["label"] == cand_label)
    n_fr = sum(1 for p in parts.values() if family_role(p["label"]) == cand_fr)
    same_func_pins: set[str] = set()
    with_label: set[str] = set()
    all_pins: set[str] = set()
    for p in parts.values():
        all_pins.update(p["pins"])
        if func and func in p["funcs"]:
            same_func_pins.update(p["pins"])
            if p["label"] == cand_label:
                with_label.update(p["pins"])
    same_func_pins.discard(ev["pin_key"])
    with_label.discard(ev["pin_key"])
    n_parts = len(parts)
    row = [float(n_exact), float(n_fr), float(len(with_label)), float(len(same_func_pins)),
           len(with_label) / len(same_func_pins) if same_func_pins else -1.0, float(n_parts), float(len(all_pins)),
           n_exact / n_parts if n_parts else -1.0]
    bag = Counter(family_role(p["label"]) for p in parts.values())
    return row + [float(bag.get(v, 0)) for v in vocab]


def build_vocab(train: Sequence[dict], size: int = TOP_FR) -> list[str]:
    c = Counter(family_role(e["label"]) for e in train)
    return [fr for fr, _ in c.most_common(size)]


class ContextRanker:
    """Stage 1 + rules shortlist, re-ranked by a LightGBM model on original + context features."""

    def __init__(self, stage1, rules, model, vocab: Sequence[str], index: ContextIndex, shortlist: int = 20):
        self.s1, self.rules, self.model, self.vocab, self.index, self.shortlist = stage1, rules, model, list(vocab), index, shortlist

    def candidates(self, ev: dict) -> list[dict]:
        cands = self.s1.predict(ev["chip_key"], ev["chip_family"], ev["pin_key"], ev["pin_functions"])
        return self.rules.filter_and_annotate(ev["chip_key"], ev["pin_key"], cands) if cands else []

    def rows(self, ev: dict, cands: list[dict]) -> np.ndarray:
        from ..features.builder import build_feature_vector
        parts = self.index.others(ev)
        return np.array([list(build_feature_vector(
            stage1_candidate=c, pin_functions=ev["pin_functions"], net_attachments=ev["net_attachments"],
            board_parts=ev["board_parts"], hints=ev["hints"], constraint_ok=c.get("constraints", {}).get("ok", True)))
            + context_features(ev, parts, c["label"], self.vocab) for c in cands], dtype=np.float32)

    def __call__(self, ev: dict) -> list[str]:
        cands = self.candidates(ev)
        if not cands:
            return []
        scores = self.model.predict(self.rows(ev, cands))
        order = np.argsort(-scores, kind="stable")
        return [cands[i]["label"] for i in order]


class KnnBlend:
    """Stage 1 + rules scores blended with votes from the K most similar training designs of the same chip."""

    def __init__(self, stage1, rules, train: Sequence[dict], k: int = 20, weight: float = 1.0):
        self.s1, self.rules, self.k, self.weight = stage1, rules, k, weight
        self.designs: dict[str, list[tuple[str, frozenset, dict]]] = defaultdict(list)    # chip -> [(uid, parts, pin->Counter)]
        by: dict[tuple[str, str], dict] = {}
        seen: set[tuple] = set()
        for ev in train:
            key = (ev["design_uid"], ev["chip_key"])
            rec = by.setdefault(key, {"parts": set(), "pins": defaultdict(Counter)})
            for bp in ev["board_parts"]:
                rec["parts"].add(bp["part_key"])
            t = (ev["design_uid"], ev.get("chip_ref", ""), ev["pin_key"], ev["label"])
            if t not in seen:
                seen.add(t)
                rec["pins"][ev["pin_key"]][ev["label"]] += 1
        for (uid, chip), rec in by.items():
            self.designs[chip].append((uid, frozenset(rec["parts"]), rec["pins"]))

    def neighbours(self, ev: dict) -> list[tuple[float, dict]]:
        board = {bp["part_key"] for bp in ev["board_parts"]}
        scored = []
        for uid, parts, pins in self.designs.get(ev["chip_key"], []):
            if uid == ev["design_uid"]:
                continue
            inter = len(board & parts)
            sim = inter / (len(board) + len(parts) - inter) if (board or parts) else 0.0
            scored.append((sim, pins))
        scored.sort(key=lambda t: -t[0])
        return scored[:self.k]

    def __call__(self, ev: dict) -> list[str]:
        cands = self.s1.predict(ev["chip_key"], ev["chip_family"], ev["pin_key"], ev["pin_functions"])
        cands = self.rules.filter_and_annotate(ev["chip_key"], ev["pin_key"], cands) if cands else []
        score: Counter = Counter()
        for c in cands:
            score[c["label"]] += c["p_seen"]
        votes: Counter = Counter()
        total = 0.0
        for sim, pins in self.neighbours(ev):
            counter = pins.get(ev["pin_key"])
            if counter:
                n = sum(counter.values())
                for lbl, cnt in counter.items():
                    votes[lbl] += sim * cnt / n
                total += sim
        if total > 0:
            for lbl, v in votes.items():
                score[lbl] += self.weight * v / total
        ranked = [lbl for lbl, _ in score.most_common(40)]
        ranked = [lbl for lbl in ranked if not self.rules.check_pin_constraints(ev["chip_key"], ev["pin_key"], lbl)["filter_out"]]
        return ranked[:20]

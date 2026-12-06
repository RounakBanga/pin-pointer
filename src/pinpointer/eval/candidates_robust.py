"""Post-hoc robustness variants of the frozen context ranker (docs/EVAL_PROTOCOL.md, Amendment 1, item 4).

``FamilyOnlyContext`` uses only the family of the other parts on the chip (resistor, capacitor, ...), never their inferred
role or value bucket.  Roles are inferred from the net a part sits on, and in a hide-event the net still contains the hidden
part, so role-bearing context could carry a faint trace of the answer that the editor never has.  If the gain survives with
family-only context, the role path cannot be what produces it.
"""
from __future__ import annotations

from collections import Counter

import numpy as np

from .candidates import ContextRanker, context_features


class FamilyOnlyContext(ContextRanker):
    def rows(self, ev: dict, cands: list[dict]) -> np.ndarray:
        from ..features.builder import build_feature_vector
        parts = {k: {**v, "label": v["label"].split(":")[0]} for k, v in self.index.others(ev).items()}
        return np.array([list(build_feature_vector(
            stage1_candidate=c, pin_functions=ev["pin_functions"], net_attachments=ev["net_attachments"],
            board_parts=ev["board_parts"], hints=ev["hints"], constraint_ok=c.get("constraints", {}).get("ok", True)))
            + context_features(ev, parts, c["label"].split(":")[0], self.vocab) for c in cands], dtype=np.float32)


def family_vocab(train, size: int = 20) -> list[str]:
    return [f for f, _ in Counter(e["label"].split(":")[0] for e in train).most_common(size)]


class LooIndex:
    """Context computed with the hidden part physically removed (see scripts/build_loo.py)."""

    def __init__(self, loo: dict):
        self.loo = loo

    def others(self, ev: dict) -> dict[str, dict]:
        rec = self.loo.get((ev["design_uid"], ev.get("chip_ref", ""), ev["attached_ref"]))
        return rec["parts"] if rec else {}

    def net(self, ev: dict) -> list[dict]:
        rec = self.loo.get((ev["design_uid"], ev.get("chip_ref", ""), ev["attached_ref"]))
        return rec["net"].get(ev["pin_key"], []) if rec else []


class LooRanker(ContextRanker):
    """The frozen ranker's features, computed in the removal setting (net attachments and chip context both)."""

    def rows(self, ev: dict, cands: list[dict]) -> np.ndarray:
        from ..features.builder import build_feature_vector
        parts = self.index.others(ev)
        net = self.index.net(ev)
        return np.array([list(build_feature_vector(
            stage1_candidate=c, pin_functions=ev["pin_functions"], net_attachments=net,
            board_parts=ev["board_parts"], hints=ev["hints"], constraint_ok=c.get("constraints", {}).get("ok", True)))
            + context_features(ev, parts, c["label"], self.vocab) for c in cands], dtype=np.float32)

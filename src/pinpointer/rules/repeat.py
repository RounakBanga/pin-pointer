"""Two ranking rules applied after the re-ranker (docs/EVAL_PROTOCOL.md, Amendment 5).

* A net is pulled once: do not lead with a second pull-up (pull-down) resistor.
* Do not lead with a part the editor cannot place ("other", or a part without a name).

The C++ engine carries the same rules (``PP_ENGINE::Demote``); keep the two identical.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

POWER_FUNCTIONS = frozenset({"power_in", "power_out", "ground"})
POWER_NAME = re.compile(r"VDD|VCC|VSS|GND|VBAT|VIN|VOUT|3V3|5V")
PULLS = ("resistor:pullup", "resistor:pulldown")
UNPLACEABLE = frozenset({"", "~", "other"})


def is_power_pin(pin_functions: Sequence[str], pin_key: str) -> bool:
    return bool(POWER_FUNCTIONS.intersection(pin_functions)) or bool(POWER_NAME.search(pin_key.upper()))


def _pull_kind(label: str) -> str:
    family_role = ":".join(label.split(":")[:2])
    return family_role if family_role in PULLS else ""


def demote_repeated_pulls(candidates: list[dict], pin_functions: Sequence[str], net_labels: Iterable[str],
                          pin_key: str = "") -> list[dict]:
    """Move pull-up (pull-down) resistor candidates to the end when the pin's net already has a pull-up (pull-down).

    Order is otherwise unchanged.  Power and ground pins are left alone: a rail legitimately carries many such resistors.
    """
    if is_power_pin(pin_functions, pin_key):
        return candidates
    present = {_pull_kind(label) for label in net_labels} - {""}
    if not present:
        return candidates
    return ([c for c in candidates if _pull_kind(c["label"]) not in present]
            + [c for c in candidates if _pull_kind(c["label"]) in present])


def demote_unplaceable(candidates: list[dict]) -> list[dict]:
    """Move suggestions the placer cannot realise to the end; order is otherwise unchanged."""
    def bad(c: dict) -> bool:
        return c["label"].split(":")[0] in UNPLACEABLE

    return [c for c in candidates if not bad(c)] + [c for c in candidates if bad(c)]

"""
Omission detector — flags missing expected components on anchor chips.

Two sources:
1. Datasheet-rule omissions from knowledge/chips/*.yaml
2. Data-driven omissions from Stage 1 prevalence >= tau (0.80) with n >= N_min (50)
"""
from __future__ import annotations

from typing import Any

from ..rules.engine import RulesEngine, rule_pins
from ..stage1.shortlist import Stage1Model


def detect_omissions(
    chip_key: str,
    chip_ref: str,
    pin_attachments: dict[str, list[str]],  # pin_key -> list of existing labels on that pin
    no_connect_pins: set[str] | None = None,
    rules_engine: RulesEngine | None = None,
    stage1_model: Stage1Model | None = None,
    tau: float = 0.80,
    n_min: int = 50,
) -> list[dict[str, Any]]:
    """Detect missing expected attachments for a single anchor chip instance."""
    nc_pins = no_connect_pins or set()
    flags: list[dict[str, Any]] = []
    seen_flag_keys: set[tuple[str, str]] = set()

    # 1. Datasheet rules
    if rules_engine:
        for exp in rules_engine.get_expected_attachments(chip_key):
            pin = exp.get("pin", "")
            expected = exp.get("attachment", "")
            if not pin or not expected or pin in nc_pins:
                continue

            existing = [lbl for name in rule_pins(exp) for lbl in pin_attachments.get(name, [])]
            if _is_satisfied(expected, existing):
                continue

            seen_flag_keys.add((pin, expected))
            flags.append({
                "type": "omission",
                "chip_ref": chip_ref,
                "chip_key": chip_key,
                "pin": pin,
                "expected": expected,
                "description": exp.get("description", f"Expected {expected} on {pin}"),
                "prevalence": exp.get("prevalence_expected"),
                "n": None,
                "severity": exp.get("severity", "warning"),
                "source": "datasheet",
            })

    # 2. Data-driven omissions
    if stage1_model:
        for (c_key, p_key), counts in stage1_model.counts_chip_pin.items():
            if c_key != chip_key or p_key in nc_pins:
                continue
            denom = stage1_model.denom_chip_pin.get((c_key, p_key), 0)
            if denom < n_min:
                continue
            existing = pin_attachments.get(p_key, [])
            for label, count in counts.most_common(5):
                prev = count / denom
                if prev < tau or count < n_min:
                    continue
                if _is_satisfied(label, existing):
                    continue
                if (p_key, label) in seen_flag_keys:
                    # Enrich datasheet flag with measured prevalence
                    for fl in flags:
                        if fl["pin"] == p_key and fl["expected"] == label:
                            fl["prevalence"] = round(prev, 3)
                            fl["n"] = count
                            fl["source"] = "data+datasheet"
                    continue
                seen_flag_keys.add((p_key, label))
                flags.append({
                    "type": "omission",
                    "chip_ref": chip_ref,
                    "chip_key": chip_key,
                    "pin": p_key,
                    "expected": label,
                    "description": f"{label} seen in {round(prev * 100)}% of designs (n={count})",
                    "prevalence": round(prev, 3),
                    "n": count,
                    "severity": "info",
                    "source": "data",
                })

    return flags


def _is_satisfied(expected: str, existing_labels: list[str]) -> bool:
    """Check if an expected attachment is satisfied (allowing value-bucket equivalence)."""
    if expected in existing_labels:
        return True
    exp_parts = expected.split(":")
    if len(exp_parts) >= 2:
        exp_prefix = ":".join(exp_parts[:2])  # family:role
        for ex in existing_labels:
            ex_parts = ex.split(":")
            if len(ex_parts) >= 2 and ":".join(ex_parts[:2]) == exp_prefix:
                return True
    return False

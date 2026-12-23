"""
Rules layer — datasheet constraints and expected attachments per chip.

Loads YAML knowledge files from knowledge/chips/*.yaml.
Rules never invent suggestions; they filter, down-weight, annotate, or flag.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)

def rule_pins(rule: dict[str, Any]) -> list[str]:
    """Every name a rule's pin goes by (symbol libraries disagree)."""
    return [rule.get("pin", ""), *rule.get("pin_aliases", [])]


# Roles that drive a pin (outputs/drivers) — invalid on input-only pins
DRIVING_ROLES = {"pullup", "pulldown", "indicator", "clock_source"}


class RulesEngine:
    """Evaluates datasheet constraints and expected attachments."""

    def __init__(self, knowledge_dir: Path | None = None):
        self.chips: dict[str, dict[str, Any]] = {}
        if knowledge_dir and Path(knowledge_dir).exists():
            self.load_dir(Path(knowledge_dir))

    def load_dir(self, knowledge_dir: Path) -> None:
        """Load all *.yaml chip knowledge files."""
        for yaml_path in sorted(knowledge_dir.glob("*.yaml")):
            try:
                with open(yaml_path) as f:
                    data = yaml.safe_load(f)
                if data and "chip_key" in data:
                    self.chips[data["chip_key"]] = data
                    logger.info(f"Loaded rules for {data['chip_key']} from {yaml_path.name}")
            except Exception as e:
                logger.warning(f"Failed to load {yaml_path}: {e}")

    def check_pin_constraints(
        self,
        chip_key: str,
        pin_key: str,
        candidate_label: str,
    ) -> dict[str, Any]:
        """
        Check whether a candidate attachment violates any pin constraints.

        Returns {"ok": bool, "notes": list[str], "filter_out": bool}.
        """
        chip_data = self.chips.get(chip_key)
        if not chip_data:
            return {"ok": True, "notes": [], "filter_out": False}

        notes: list[str] = []
        ok = True
        filter_out = False

        role = candidate_label.split(":")[1] if ":" in candidate_label else ""

        for rule in chip_data.get("constraints", []):
            if pin_key not in rule_pins(rule):
                continue

            rtype = rule.get("type", "")
            desc = rule.get("description", rtype)

            if rtype == "input_only":
                notes.append(f"datasheet: {desc}")
                # Filter out driving/output loads on input-only pins
                if role in {"indicator", "clock_source"} or "output" in candidate_label.lower():
                    ok = False
                    filter_out = True
            elif rtype == "flash_reserved":
                notes.append(f"WARNING: {desc}")
                ok = False
                filter_out = True
            elif rtype == "strapping":
                notes.append(f"strapping pin: {desc}")
            elif rtype == "swd_reserved":
                notes.append(f"SWD debug pin: {desc}")

        return {"ok": ok, "notes": notes, "filter_out": filter_out}

    def pin_warnings(self, chip_key: str, pin_key: str) -> list[str]:
        """Why nothing at all should be connected to this pin, if that is so (independent of any candidate)."""
        return [rule.get("description", rule.get("type", ""))
                for rule in self.chips.get(chip_key, {}).get("constraints", [])
                if rule.get("type") == "flash_reserved" and pin_key in rule_pins(rule)]

    def get_expected_attachments(self, chip_key: str) -> list[dict[str, Any]]:
        """Return datasheet-expected attachments for a chip."""
        chip_data = self.chips.get(chip_key)
        if not chip_data:
            return []
        return chip_data.get("expected_attachments", [])

    def filter_and_annotate(
        self,
        chip_key: str,
        pin_key: str,
        candidates: list[dict],
    ) -> list[dict]:
        """Filter invalid candidates and attach constraint notes."""
        kept = []
        for cand in candidates:
            res = self.check_pin_constraints(chip_key, pin_key, cand.get("label", ""))
            if res["filter_out"]:
                continue
            cand_copy = dict(cand)
            cand_copy["constraints"] = {"ok": res["ok"], "notes": res["notes"]}
            kept.append(cand_copy)
        return kept

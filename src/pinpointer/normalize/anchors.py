"""
Anchor chip resolution and pin canonicalisation.
Loads configs/anchors.yaml and maps raw symbol lib_ids/values and pin names
to canonical chip_key, chip_family, pin_key, and function classes.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml


class AnchorRegistry:
    """Maps raw KiCad symbols and pins to canonical anchor chips."""

    def __init__(self, anchors_yaml: Path):
        with open(anchors_yaml) as f:
            data = yaml.safe_load(f) or {}
        self.chips: dict[str, dict[str, Any]] = data.get("chips", {})
        self._alias_lookup: dict[str, str] = {}
        for chip_key, cfg in self.chips.items():
            self._alias_lookup[chip_key.lower()] = chip_key
            for alias in cfg.get("aliases", []):
                self._alias_lookup[alias.lower()] = chip_key
                if ":" in alias:
                    self._alias_lookup[alias.split(":", 1)[1].lower()] = chip_key

    def resolve_chip(self, lib_id: str, value: str, ref: str = "") -> str | None:
        """Resolve a placed part to a canonical chip_key, or None if not an anchor."""
        # Never match passives/connectors/test-points as anchor ICs
        if ref:
            ref_u = ref.upper()
            for skip_prefix in ("R", "C", "L", "D", "J", "P", "SW", "TP", "MH", "FID", "Y", "F", "LED", "Q"):
                if ref_u.startswith(skip_prefix) and not ref_u.startswith("RP"):
                    return None
        candidates = [lib_id, value]
        if ":" in lib_id:
            candidates.append(lib_id.split(":", 1)[1])
        for cand in candidates:
            if not cand:
                continue
            key = self._alias_lookup.get(cand.strip().lower())
            if key:
                return key
        # Substring fallback for variants like ESP32-WROOM-32D-N4
        combined = f"{lib_id} {value}".lower()
        for alias_lower, chip_key in self._alias_lookup.items():
            if len(alias_lower) >= 6 and alias_lower in combined:
                return chip_key
        return None

    def get_family(self, chip_key: str) -> str:
        return self.chips.get(chip_key, {}).get("family", chip_key)

    def canonicalize_pin(self, chip_key: str, pin_name: str, pin_number: str = "") -> str:
        """Map raw pin name/number to canonical pin_key."""
        cfg = self.chips.get(chip_key, {})
        pin_map = cfg.get("pin_map", {})
        raw = pin_name.strip()
        if raw in pin_map:
            return str(pin_map[raw])
        # Strip KiCad overbar ~{...}
        clean = raw.replace("~{", "").replace("}", "")
        if clean in pin_map:
            return str(pin_map[clean])
        # Handle slash-separated pin names like "IO25/DAC1" or "GPIO25/ADC2_CH8"
        if "/" in clean:
            for seg in clean.split("/"):
                seg = seg.strip()
                if seg in pin_map:
                    return str(pin_map[seg])
                if seg in cfg.get("pin_functions", {}):
                    return seg
        if clean in cfg.get("pin_functions", {}):
            return clean
        return clean or pin_number

    def get_pin_functions(self, chip_key: str, pin_key: str) -> list[str]:
        cfg = self.chips.get(chip_key, {})
        funcs = cfg.get("pin_functions", {}).get(pin_key)
        if funcs:
            return list(funcs)
        # Fallback heuristics
        pk_upper = pin_key.upper()
        if pk_upper.startswith("GND") or pk_upper == "VSS":
            return ["ground"]
        if pk_upper in {"3V3", "VCC", "VDD", "AVCC", "VOUT"}:
            return ["power_out"]
        if pk_upper.startswith("GPIO") or pk_upper.startswith("GP"):
            return ["gpio"]
        return ["unspecified"]

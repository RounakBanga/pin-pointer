"""
Role inference — determines the functional role of a component attached to a pin.

Roles: pullup, pulldown, series, bypass_to_gnd, crystal_load, esd_protection,
       indicator, clock_source, user_button, reset_button, peripheral:<function>, etc.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional


@dataclass
class AttachmentSignature:
    """Describes how a component is attached to a pin."""
    part_key: str  # Canonical part identifier
    family: str  # resistor, capacitor, ic, etc.
    value: str  # Original value
    value_bucket: str  # Normalized value range
    role: str  # Inferred role
    c_pin_name: str  # Which pin of the component connects here
    c_pin_function: str  # Function of that pin
    connection_note: str  # Brief wiring description
    
    @property
    def label_l1(self) -> str:
        """Level 1 label: family + role."""
        return f"{self.family}:{self.role}"
    
    @property
    def label_l2(self) -> str:
        """Level 2 label: family + role + value_bucket."""
        if self.value_bucket and self.value_bucket != "unknown":
            return f"{self.family}:{self.role}:{self.value_bucket}"
        return self.label_l1
    
    @property
    def label_full(self) -> str:
        """Full label: L3 for ICs, L2 for passives."""
        if self.family in ('ic', 'sensor', 'module'):
            return f"{self.part_key}:{self.role}"
        return self.label_l2


# Power rail patterns
_POSITIVE_RAIL_PATTERNS = [
    r'^\+?3\.?3V', r'^3V3', r'^\+3V3',
    r'^\+?5V', r'^5V',
    r'^VCC', r'^VDD', r'^VBUS', r'^VBAT',
    r'^\+12V', r'^\+9V',
    r'^V_', r'^\+',
]

_GND_PATTERNS = [
    r'^GND', r'^DGND', r'^AGND', r'^VSS', r'^GNDA',
]


def _is_positive_rail(net_name: str) -> bool:
    """Check if a net name is a positive power rail."""
    for pattern in _POSITIVE_RAIL_PATTERNS:
        if re.match(pattern, net_name, re.IGNORECASE):
            return True
    return False


def _is_ground(net_name: str) -> bool:
    """Check if a net name is a ground rail."""
    for pattern in _GND_PATTERNS:
        if re.match(pattern, net_name, re.IGNORECASE):
            return True
    return False


def infer_role(
    component_family: str,
    component_ref: str,
    component_value: str,
    target_net_name: str,
    other_nets: list[dict],  # list of {name, is_power_rail, rail_kind} for other pins
    target_net_members: int,  # number of pins on the target net
) -> str:
    """
    Infer the functional role of a component on a net.
    
    other_nets: the nets connected to the component's OTHER pins (not the target pin).
    """
    
    # Determine what the other end connects to
    other_on_positive = any(_is_positive_rail(n.get('name', '')) for n in other_nets)
    other_on_gnd = any(_is_ground(n.get('name', '')) for n in other_nets)
    other_on_signal = any(
        not n.get('is_power_rail', False) and not n.get('name_is_auto', False)
        for n in other_nets
    )
    
    if component_family == 'resistor':
        if other_on_positive and not other_on_gnd:
            return 'pullup'
        elif other_on_gnd and not other_on_positive:
            return 'pulldown'
        elif other_on_signal:
            return 'series'
        elif target_net_members >= 3:
            return 'divider_leg'
        else:
            return 'series'
    
    elif component_family == 'capacitor':
        if other_on_gnd:
            return 'bypass_to_gnd'
        elif other_on_signal:
            return 'series_ac'
        else:
            return 'bypass_to_gnd'  # Default for caps
    
    elif component_family in ('inductor', 'ferrite'):
        if any(n.get('is_power_rail', False) for n in other_nets):
            return 'rail_filter'
        return 'series'
    
    elif component_family in ('diode', 'tvs_esd'):
        if other_on_gnd or other_on_positive:
            return 'esd_protection'
        return 'clamp'
    
    elif component_family == 'led':
        return 'indicator'
    
    elif component_family == 'crystal':
        return 'clock_source'
    
    elif component_family == 'switch':
        ref_lower = component_ref.lower()
        value_lower = component_value.lower()
        combined = ref_lower + " " + value_lower
        if 'reset' in combined or 'rst' in combined:
            return 'reset_button'
        elif 'boot' in combined:
            return 'boot_select'
        return 'user_button'
    
    elif component_family == 'connector':
        return 'header_breakout'
    
    elif component_family in ('ic', 'sensor', 'module'):
        # Try to infer peripheral function from the component
        return 'peripheral'
    
    elif component_family == 'transistor':
        return 'switch'
    
    return 'other'

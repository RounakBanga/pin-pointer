"""
Normalisation — component values, packages, part families, part keys.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Optional


# Multiplier patterns for resistors
_MULTIPLIER_MAP = {
    'R': 1, 'r': 1,
    'K': 1e3, 'k': 1e3,
    'M': 1e6, 'm': 1e-3,  # lowercase m = milli in capacitors
    'G': 1e9,
}

# SI prefix map
_SI_PREFIX = {
    'p': 1e-12, 'n': 1e-9, 'u': 1e-6, 'µ': 1e-6, 'μ': 1e-6,
    'm': 1e-3, 'k': 1e3, 'K': 1e3, 'M': 1e6, 'G': 1e9,
}

# Unicode normalization
_UNICODE_MAP = {
    'µ': 'u', 'μ': 'u',  # micro signs
    'Ω': 'ohm', 'Ω': 'ohm',  # ohm signs
}

# Part family detection from reference prefix
_REF_PREFIX_FAMILY = {
    'R': 'resistor', 'C': 'capacitor', 'L': 'inductor',
    'FB': 'ferrite', 'D': 'diode', 'LED': 'led',
    'Q': 'transistor', 'U': 'ic', 'J': 'connector',
    'P': 'connector', 'SW': 'switch', 'BT': 'battery',
    'Y': 'crystal', 'F': 'fuse', 'FL': 'filter',
    'TP': 'test_point', 'MH': 'mounting_hole',
    'FID': 'fiducial', 'H': 'mounting_hole',
    'K': 'relay', 'T': 'transformer',
}

# Lib ID prefix to family
_LIB_PREFIX_FAMILY = {
    'Device:R': 'resistor', 'Device:C': 'capacitor',
    'Device:L': 'inductor', 'Device:D': 'diode',
    'Device:LED': 'led', 'Device:Q_': 'transistor',
    'Device:Crystal': 'crystal', 'Device:Fuse': 'fuse',
    'Device:Ferrite': 'ferrite',
    'Connector': 'connector', 'Switch': 'switch',
    'Regulator_Linear': 'ic', 'Regulator_Switching': 'ic',
    'MCU_': 'ic', 'RF_Module': 'ic',
    'Sensor_': 'sensor', 'Amplifier_': 'ic',
    'Interface_': 'ic', 'Timer_': 'ic',
    'Memory_': 'ic', 'Logic_': 'ic',
}

# Stoplist — never suggestable
STOPLIST_FAMILIES = {'test_point', 'mounting_hole', 'fiducial'}
STOPLIST_KEYWORDS = {'net-tie', 'logo', 'graphic', 'power_flag', 'PWR_FLAG'}


def normalize_unicode(text: str) -> str:
    """Normalize unicode characters in component values."""
    for src, dst in _UNICODE_MAP.items():
        text = text.replace(src, dst)
    return text


def parse_resistor_value(value_str: str) -> Optional[float]:
    """
    Parse resistor value string to ohms.
    
    Handles: 10k, 10K, 10kΩ, 10000, 4k7, 4R7, R47, 100R
    """
    s = normalize_unicode(value_str.strip())
    s = re.sub(r'[Ωohm\s]', '', s, flags=re.IGNORECASE)
    
    # Remove trailing tolerance/wattage info
    s = re.split(r'[%W/±]', s)[0].strip()
    
    if not s:
        return None
    
    # Pattern: 4k7, 4R7, 4M7
    m = re.match(r'^(\d+)([RKkMG])(\d+)$', s)
    if m:
        whole, mult_char, frac = m.groups()
        mult = _MULTIPLIER_MAP.get(mult_char, 1)
        return (int(whole) + int(frac) / (10 ** len(frac))) * mult
    
    # Pattern: R47, R100
    m = re.match(r'^[Rr](\d+)$', s)
    if m:
        return int(m.group(1)) / (10 ** len(m.group(1)))
    
    # Pattern: 10k, 100K, 1M, 10R
    m = re.match(r'^(\d+\.?\d*)([RKkMGp]?)$', s)
    if m:
        num = float(m.group(1))
        suffix = m.group(2)
        if suffix:
            mult = _MULTIPLIER_MAP.get(suffix, 1)
            return num * mult
        return num
    
    # Try plain number
    try:
        return float(s)
    except ValueError:
        return None


def parse_capacitor_value(value_str: str) -> Optional[float]:
    """
    Parse capacitor value string to farads.
    
    Handles: 100nF, 0.1uF, 100n, 10u, 22p, 22pF, 1µF
    """
    s = normalize_unicode(value_str.strip())
    s = s.replace('F', '').replace('f', '')
    
    # Remove trailing voltage/dielectric info (e.g., "100n 16V X7R")
    s = s.split()[0] if s else ""
    s = re.sub(r'[Ωohm\s]', '', s, flags=re.IGNORECASE)
    
    if not s:
        return None
    
    # Pattern: 100n, 10u, 22p, 1m
    m = re.match(r'^(\d+\.?\d*)([pnuµμmkKMG]?)$', s)
    if m:
        num = float(m.group(1))
        prefix = m.group(2)
        if prefix:
            mult = _SI_PREFIX.get(prefix, 1)
            return num * mult
        # Assume farads if no prefix (unusual)
        return num
    
    # Try plain number
    try:
        return float(s)
    except ValueError:
        return None


def normalize_value(value_str: str, family: str) -> str:
    """
    Normalize a component value to a canonical string.
    
    Returns human-readable normalized form like "10 kΩ" or "100 nF".
    """
    if not value_str:
        return value_str
    
    if family == 'resistor':
        ohms = parse_resistor_value(value_str)
        if ohms is not None:
            return _format_resistance(ohms)
    elif family == 'capacitor':
        farads = parse_capacitor_value(value_str)
        if farads is not None:
            return _format_capacitance(farads)
    
    # For other families, return cleaned-up original
    return value_str.strip()


def _format_resistance(ohms: float) -> str:
    """Format resistance in human-readable form."""
    if ohms >= 1e6:
        v = ohms / 1e6
        return f"{v:g} MΩ"
    elif ohms >= 1e3:
        v = ohms / 1e3
        return f"{v:g} kΩ"
    else:
        return f"{ohms:g} Ω"


def _format_capacitance(farads: float) -> str:
    """Format capacitance in human-readable form."""
    if farads >= 1e-3:
        return f"{farads * 1e3:g} mF"
    elif farads >= 1e-6:
        return f"{farads * 1e6:g} µF"
    elif farads >= 1e-9:
        return f"{farads * 1e9:g} nF"
    elif farads >= 1e-12:
        return f"{farads * 1e12:g} pF"
    else:
        return f"{farads:g} F"


def get_value_bucket(value_str: str, family: str) -> str:
    """Get a value bucket for a component."""
    if family == 'resistor':
        ohms = parse_resistor_value(value_str)
        if ohms is not None:
            if ohms < 100:
                return "<100"
            elif ohms < 1000:
                return "100-1k"
            elif ohms < 5000:
                return "1k-4.7k"
            elif ohms < 15000:
                return "4.7k-10k"
            elif ohms < 100000:
                return "10k-100k"
            elif ohms < 1000000:
                return "100k-1M"
            else:
                return ">1M"
    elif family == 'capacitor':
        farads = parse_capacitor_value(value_str)
        if farads is not None:
            if farads < 100e-12:
                return "<100pF"
            elif farads < 1e-9:
                return "100pF-1nF"
            elif farads < 100e-9:
                return "1nF-100nF"
            elif farads < 1e-6:
                return "100nF-1µF"
            elif farads < 10e-6:
                return "1µF-10µF"
            elif farads < 100e-6:
                return "10µF-100µF"
            else:
                return ">100µF"
    
    return "unknown"


def detect_family(ref: str, lib_id: str, value: str = "", keywords: str = "") -> str:
    """
    Detect part family from reference, lib_id, value and keywords.
    
    Priority: ref prefix > lib_id prefix > keywords
    """
    # From reference prefix (most reliable)
    for prefix in sorted(_REF_PREFIX_FAMILY.keys(), key=len, reverse=True):
        if ref.upper().startswith(prefix):
            return _REF_PREFIX_FAMILY[prefix]
    
    # From lib_id prefix
    for prefix, family in _LIB_PREFIX_FAMILY.items():
        if lib_id.startswith(prefix):
            return family
    
    # From keywords
    kw_lower = (keywords or "").lower()
    for kw, fam in [
        ('resistor', 'resistor'), ('capacitor', 'capacitor'),
        ('inductor', 'inductor'), ('ferrite', 'ferrite'),
        ('diode', 'diode'), ('led', 'led'), ('tvs', 'tvs_esd'),
        ('esd', 'tvs_esd'), ('transistor', 'transistor'),
        ('mosfet', 'transistor'), ('crystal', 'crystal'),
        ('oscillator', 'crystal'), ('switch', 'switch'),
        ('button', 'switch'), ('connector', 'connector'),
        ('header', 'connector'), ('sensor', 'sensor'),
    ]:
        if kw in kw_lower:
            return fam
    
    return "other"


def is_stoplist(ref: str, family: str, value: str = "", keywords: str = "") -> bool:
    """Check if a component is on the stoplist (never suggestable)."""
    if family in STOPLIST_FAMILIES:
        return True
    for prefix in ['TP', 'MH', 'FID', 'H']:
        if ref.upper().startswith(prefix) and not ref.upper().startswith('HE'):
            return True
    for kw in STOPLIST_KEYWORDS:
        if kw.lower() in (value + " " + keywords).lower():
            return True
    return False


def normalize_part_key(lib_id: str, value: str) -> str:
    """
    Generate a canonical part key for ICs/modules.
    
    Strips packaging codes, case normalizes, removes separators.
    """
    # For passives, don't use this — use family+value_bucket
    # For ICs, normalize the value/lib_id
    
    key = value.strip()
    
    # Remove common packaging suffixes
    for suffix in ['-TR', '-TD', 'T&R', '-ND', '-CT']:
        key = key.replace(suffix, '')
    
    # Remove trailing package codes like /TSSOP, (QFN) 
    key = re.sub(r'\s*[\(/].*$', '', key)
    
    # Normalize separators
    key = re.sub(r'[-_\s]+', '-', key)
    
    # Uppercase
    key = key.upper()
    
    if not key:
        # Fall back to lib_id
        key = lib_id.split(':')[-1].upper() if ':' in lib_id else lib_id.upper()
    
    return key

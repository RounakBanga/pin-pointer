"""
SVG XML recolouring and bounding-box calculation for Pin-Pointer's
engineering-paper visual style (matching docs/design/mockup.jpg).
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Iterable

from ..parse import ParsedDesign

# KiCad default SVG palette -> Pin-Pointer mockup palette
COLOR_MAP = {
    "#ffffc2": "#FFFDF6",  # chip body fill
    "#840000": "#841F27",  # symbol outline / pins
    "#a90000": "#841F27",  # pin lines / circles
    "#008400": "#246A3B",  # wires & junctions
    "#009600": "#246A3B",  # wires (alt)
    "#006400": "#246A3B",  # wires / junctions
    "#006464": "#221F1B",  # pin names & ref/value text -> crisp ink
    "#008484": "#2B5C8A",  # net labels -> blue
    "#000084": "#2B5C8A",  # global/hier labels -> blue
    "#0000c2": "#2B5C8A",
    "#0f0f0f": "#221F1B",
    "#000000": "#221F1B",
}

_HEX_RE = re.compile(r"#[0-9a-fA-F]{6}")
_DIM_MM_RE = re.compile(r'(width|height)="([0-9.]+)mm"')


def recolor_kicad_svg(svg_text: str, keep_kicad_colors: bool = True) -> str:
    """Normalize KiCad-exported SVG root width/height from mm to user units (1:1 mm).
    When keep_kicad_colors=True, preserves KiCad's authentic Eeschema palette."""
    result = svg_text
    if not keep_kicad_colors:
        def _replace_hex(m: re.Match) -> str:
            raw = m.group(0).lower()
            return COLOR_MAP.get(raw, m.group(0))
        result = _HEX_RE.sub(_replace_hex, result)
    result = _DIM_MM_RE.sub(r'\1="\2"', result, count=2)
    return result


def compute_circuit_bbox_mm(
    design: ParsedDesign,
    pad_mm: float = 15.0,
) -> tuple[float, float, float, float]:
    """
    Compute tight bounding box (x, y, w, h) in mm from parsed pins & parts,
    padded by `pad_mm` so the circuit fills the canvas cleanly without A4 margins.
    """
    xs: list[float] = []
    ys: list[float] = []

    for pin in design.pins:
        xs.append(pin.x)
        ys.append(pin.y)
    for part in design.parts:
        xs.append(part.x)
        ys.append(part.y)

    if not xs or not ys:
        return (0.0, 0.0, 297.0, 210.0)

    min_x = min(xs) - pad_mm
    max_x = max(xs) + pad_mm
    min_y = min(ys) - pad_mm
    max_y = max(ys) + pad_mm

    w = max(40.0, max_x - min_x)
    h = max(30.0, max_y - min_y)
    return (min_x, min_y, w, h)

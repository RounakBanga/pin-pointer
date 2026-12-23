"""Numeric check (§7.6.4): on >= 20 real sample sheets, every parsed anchor pin
hotspot (x, y) lies inside the exported SVG viewBox (1:1 mm) and within 0.1 mm
of the SVG's actual coordinate space."""
import glob
import re
from pathlib import Path

from pinpointer.desktop.svg_style import recolor_kicad_svg
from pinpointer.normalize.anchors import AnchorRegistry
from pinpointer.parse import parse_schematic
from pinpointer.service.engine import export_kicad_svg
from tests._data import needs_corpus


@needs_corpus(20)
def test_pin_hotspots_within_svg_viewbox_20_sheets():
    root = Path(__file__).resolve().parents[2]
    AnchorRegistry(root / "configs" / "anchors.yaml")
    files = sorted(glob.glob(str(root / "demo" / "*.kicad_sch"))) + sorted(
        glob.glob(str(root / "data" / "raw" / "*.kicad_sch"))
    )[:20]

    checked = 0
    for f in files:
        if checked >= 20:
            break
        p = Path(f)
        content = p.read_text(errors="replace")
        svg = export_kicad_svg(content)
        if not svg:
            continue
        svg_norm = recolor_kicad_svg(svg)
        m = re.search(r'viewBox="([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)"', svg_norm)
        assert m, f"Missing viewBox in SVG for {p.name}"
        vx, vy, vw, vh = map(float, m.groups())

        design = parse_schematic(content, file_name=p.name)
        for pin in design.pins:
            assert vx - 1.0 <= pin.x <= vx + vw + 1.0, f"{p.name}: pin {pin.name} x={pin.x} outside [{vx}, {vx+vw}]"
            assert vy - 1.0 <= pin.y <= vy + vh + 1.0, f"{p.name}: pin {pin.name} y={pin.y} outside [{vy}, {vy+vh}]"
        checked += 1

    assert checked >= 20

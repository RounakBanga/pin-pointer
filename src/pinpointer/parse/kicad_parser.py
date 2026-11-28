"""
KiCad .kicad_sch parser — extracts parts, pins, nets, and connectivity.

Handles:
- Embedded lib_symbols with pin definitions
- Placed symbols with position, rotation, mirror
- Wires, junctions, no_connect markers
- Local labels, global_labels, hierarchical_labels
- Power symbols (net name = Value)
- Bus entries (basic)
- Property fields: Reference, Value, Footprint, etc.

Output: ParsedDesign with parts, pins, nets, pin_net mappings, hints
"""
from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from .sexpr import find_all, find_one, get_property, parse_sexpr


@dataclass
class LibPin:
    """Pin from a library symbol definition."""
    name: str
    number: str
    etype: str  # electrical type
    x: float
    y: float
    angle: float  # degrees
    length: float = 2.54


@dataclass
class LibSymbol:
    """A symbol from the embedded lib_symbols section."""
    lib_id: str
    description: str = ""
    keywords: str = ""
    is_power: bool = False
    units: dict[int, list[LibPin]] = field(default_factory=dict)
    # unit 0 = common pins shared across all units


@dataclass
class PlacedPart:
    """A placed symbol instance on the schematic."""
    part_id: str  # unique within design
    lib_id: str
    ref: str  # Reference (U1, R1, etc.)
    value: str
    footprint: str = ""
    description: str = ""
    keywords: str = ""
    x: float = 0
    y: float = 0
    angle: float = 0  # rotation in degrees
    mirror_x: bool = False
    mirror_y: bool = False
    unit: int = 1
    is_power: bool = False
    in_bom: bool = True


@dataclass
class Pin:
    """A resolved pin on a placed part."""
    pin_id: str
    part_id: str
    name: str
    number: str
    etype: str
    x: float  # schematic coordinates
    y: float


@dataclass
class Net:
    """A net connecting pins."""
    net_id: str
    name: str
    name_is_auto: bool = False
    is_power_rail: bool = False
    rail_kind: str = ""  # e.g. "+3V3", "GND"


@dataclass
class WireSegment:
    """A wire segment in the schematic."""
    x1: float
    y1: float
    x2: float
    y2: float


@dataclass
class Label:
    """A label (local, global, hierarchical) in the schematic."""
    name: str
    x: float
    y: float
    kind: str  # "local", "global", "hierarchical"


@dataclass
class ParsedDesign:
    """Complete parsed schematic."""
    design_uid: str
    file_name: str = ""
    kicad_version: str = ""
    title: str = ""
    parts: list[PlacedPart] = field(default_factory=list)
    pins: list[Pin] = field(default_factory=list)
    nets: list[Net] = field(default_factory=list)
    pin_net: dict[str, str] = field(default_factory=dict)  # pin_id -> net_id
    hints: list[dict] = field(default_factory=list)
    parse_errors: list[str] = field(default_factory=list)


# Tolerance for geometric matching (KiCad units are mm, typical grid = 1.27mm)
WIRE_MATCH_TOL = 0.05  # mm tolerance for point matching


def _points_match(x1: float, y1: float, x2: float, y2: float, tol: float = WIRE_MATCH_TOL) -> bool:
    """Check if two points are within tolerance."""
    return abs(x1 - x2) < tol and abs(y1 - y2) < tol


def _transform_pin(pin: LibPin, part: PlacedPart) -> tuple[float, float]:
    """Transform a library pin position to schematic coordinates.
    
    Library coordinates: y-up
    Schematic coordinates: y-down
    
    Steps:
    1. Apply symbol rotation
    2. Apply mirror
    3. Translate to part position
    4. Flip y (library y-up -> schematic y-down)
    """
    px, py = pin.x, pin.y
    
    # Calculate pin endpoint (pin position + length in pin direction)
    pin_angle_rad = math.radians(pin.angle)
    # Pin endpoint in library space
    end_x = px + pin.length * math.cos(pin_angle_rad)
    end_y = py + pin.length * math.sin(pin_angle_rad)
    
    # We want the connection point, which is the pin end (opposite of the body)
    # In KiCad, pin.x/y is at the body end, the connection point is at the tip
    # Actually, pin (at) is the pin's position which IS the connection endpoint
    # The length extends toward the body
    conn_x, conn_y = px, py

    # Apply symbol rotation FIRST (degrees, counter-clockwise in library space)
    angle_rad = math.radians(part.angle)
    cos_a = math.cos(angle_rad)
    sin_a = math.sin(angle_rad)

    rx = conn_x * cos_a - conn_y * sin_a
    ry = conn_x * sin_a + conn_y * cos_a

    # Apply mirror AFTER rotation:
    # (mirror x) mirrors across the X-axis -> flips Y
    # (mirror y) mirrors across the Y-axis -> flips X
    if part.mirror_x:
        ry = -ry
    if part.mirror_y:
        rx = -rx

    # Translate to part position; flip y (library y-up -> schematic y-down)
    sx = part.x + rx
    sy = part.y - ry

    return sx, sy


def _parse_lib_symbols(sexpr: list) -> dict[str, LibSymbol]:
    """Parse the lib_symbols section."""
    lib_symbols = {}
    
    lib_sym_section = None
    for item in sexpr:
        if isinstance(item, list) and len(item) > 0 and item[0] == 'lib_symbols':
            lib_sym_section = item
            break
    
    if not lib_sym_section:
        return lib_symbols
    
    for sym_expr in lib_sym_section[1:]:
        if not isinstance(sym_expr, list) or not sym_expr or sym_expr[0] != 'symbol':
            continue
        
        lib_id = str(sym_expr[1]) if len(sym_expr) > 1 else ""
        
        sym = LibSymbol(lib_id=lib_id)
        
        # Check if power symbol — in KiCad, (power) is a 1-element list
        for item in sym_expr:
            if isinstance(item, list) and len(item) >= 1 and item[0] == 'power':
                sym.is_power = True
        
        # Get properties
        desc = get_property(sym_expr, 'ki_description')
        if desc:
            sym.description = desc
        kw = get_property(sym_expr, 'ki_keywords')
        if kw:
            sym.keywords = kw
        
        # Check for power flag in properties
        for item in sym_expr:
            if isinstance(item, list) and len(item) >= 2 and item[0] == 'power':
                sym.is_power = True
        
        # Parse sub-units (symbols within symbols)
        for sub in sym_expr[2:]:
            if isinstance(sub, list) and len(sub) > 1 and sub[0] == 'symbol':
                sub_name = str(sub[1])
                # Extract unit number from name like "Device:R_1_1"
                parts = sub_name.rsplit('_', 2)
                try:
                    unit_num = int(parts[-2]) if len(parts) >= 3 else 0
                except (ValueError, IndexError):
                    unit_num = 0
                
                pins = []
                for pin_expr in sub:
                    if isinstance(pin_expr, list) and len(pin_expr) > 2 and pin_expr[0] == 'pin':
                        etype = str(pin_expr[1]) if len(pin_expr) > 1 else "unspecified"
                        # style is pin_expr[2]
                        
                        at = find_one(pin_expr, 'at')
                        px, py, pa = 0.0, 0.0, 0.0
                        if at and len(at) >= 3:
                            px = float(at[1])
                            py = float(at[2])
                            if len(at) >= 4:
                                pa = float(at[3])
                        
                        length_expr = find_one(pin_expr, 'length')
                        pin_len = 2.54
                        if length_expr and len(length_expr) >= 2:
                            pin_len = float(length_expr[1])
                        
                        name_expr = find_one(pin_expr, 'name')
                        pin_name = ""
                        if name_expr and len(name_expr) >= 2:
                            pin_name = str(name_expr[1])
                        
                        num_expr = find_one(pin_expr, 'number')
                        pin_num = ""
                        if num_expr and len(num_expr) >= 2:
                            pin_num = str(num_expr[1])
                        
                        pins.append(LibPin(
                            name=pin_name,
                            number=pin_num,
                            etype=etype,
                            x=px, y=py,
                            angle=pa,
                            length=pin_len
                        ))
                
                if unit_num not in sym.units:
                    sym.units[unit_num] = []
                sym.units[unit_num].extend(pins)
        
        lib_symbols[lib_id] = sym
    
    return lib_symbols


def _parse_placed_symbols(sexpr: list, lib_symbols: dict[str, LibSymbol]) -> tuple[list[PlacedPart], list[Pin]]:
    """Parse placed symbol instances and resolve their pins."""
    parts = []
    all_pins = []
    part_counter = 0
    
    for item in sexpr:
        if not isinstance(item, list) or not item or item[0] != 'symbol':
            continue
        
        # Placed symbols have (lib_id ...) as a child, whereas lib_symbols entries have a string name
        if len(item) > 1 and isinstance(item[1], str):
            continue
        
        sym_expr = item
        part_counter += 1
        
        # Get lib_id (and optional lib_name override in KiCad 7/8+)
        lib_id_expr = find_one(sym_expr, 'lib_id')
        if not lib_id_expr or len(lib_id_expr) < 2:
            continue
        lib_id = str(lib_id_expr[1])
        lib_name_expr = find_one(sym_expr, 'lib_name')
        lib_lookup_key = str(lib_name_expr[1]) if (lib_name_expr and len(lib_name_expr) >= 2) else lib_id
        
        # Get position
        at_expr = find_one(sym_expr, 'at')
        x, y, angle = 0.0, 0.0, 0.0
        if at_expr and len(at_expr) >= 3:
            x = float(at_expr[1])
            y = float(at_expr[2])
            if len(at_expr) >= 4:
                angle = float(at_expr[3])
        
        # Check mirror
        mirror_expr = find_one(sym_expr, 'mirror')
        mirror_x = False
        mirror_y = False
        if mirror_expr and len(mirror_expr) >= 2:
            m = str(mirror_expr[1])
            mirror_x = 'x' in m
            mirror_y = 'y' in m
        
        # Get unit
        unit_expr = find_one(sym_expr, 'unit')
        unit = 1
        if unit_expr and len(unit_expr) >= 2:
            try:
                unit = int(unit_expr[1])
            except (ValueError, TypeError):
                unit = 1
        
        # Get properties
        ref = get_property(sym_expr, 'Reference') or f"#{part_counter}"
        value = get_property(sym_expr, 'Value') or ""
        footprint = get_property(sym_expr, 'Footprint') or ""
        
        # Check if power symbol
        lib_sym = lib_symbols.get(lib_lookup_key) or lib_symbols.get(lib_id)
        is_power = lib_sym.is_power if lib_sym else False
        
        # Get in_bom
        in_bom_expr = find_one(sym_expr, 'in_bom')
        in_bom = True
        if in_bom_expr and len(in_bom_expr) >= 2:
            in_bom = str(in_bom_expr[1]).lower() not in ('no', 'false', '0')
        
        part_id = f"p_{part_counter}"
        
        # Get description from lib symbol
        desc = ""
        keywords = ""
        if lib_sym:
            desc = lib_sym.description
            keywords = lib_sym.keywords
        
        part = PlacedPart(
            part_id=part_id,
            lib_id=lib_id,
            ref=ref,
            value=value,
            footprint=footprint,
            description=desc,
            keywords=keywords,
            x=x, y=y,
            angle=angle,
            mirror_x=mirror_x,
            mirror_y=mirror_y,
            unit=unit,
            is_power=is_power,
            in_bom=in_bom,
        )
        parts.append(part)
        
        # Resolve pins from library symbol
        if lib_sym:
            # Collect pins for this unit: common pins (unit 0) + unit-specific pins
            unit_pins = list(lib_sym.units.get(0, []))
            if unit in lib_sym.units:
                unit_pins.extend(lib_sym.units[unit])
            
            for idx, lp in enumerate(unit_pins):
                sx, sy = _transform_pin(lp, part)
                pin_id = f"{part_id}_pin_{idx}"
                pin = Pin(
                    pin_id=pin_id,
                    part_id=part_id,
                    name=lp.name,
                    number=lp.number,
                    etype=lp.etype,
                    x=sx,
                    y=sy,
                )
                all_pins.append(pin)
    
    return parts, all_pins


def _parse_wires(sexpr: list) -> list[WireSegment]:
    """Parse wire segments."""
    wires = []
    for item in sexpr:
        if isinstance(item, list) and len(item) > 0 and item[0] == 'wire':
            pts = find_one(item, 'pts')
            if pts and len(pts) >= 3:
                xy1 = pts[1]
                xy2 = pts[2]
                if (isinstance(xy1, list) and len(xy1) >= 3 and xy1[0] == 'xy' and
                    isinstance(xy2, list) and len(xy2) >= 3 and xy2[0] == 'xy'):
                    wires.append(WireSegment(
                        x1=float(xy1[1]), y1=float(xy1[2]),
                        x2=float(xy2[1]), y2=float(xy2[2]),
                    ))
    return wires


def _parse_junctions(sexpr: list) -> list[tuple[float, float]]:
    """Parse junction points."""
    junctions = []
    for item in sexpr:
        if isinstance(item, list) and len(item) > 0 and item[0] == 'junction':
            at = find_one(item, 'at')
            if at and len(at) >= 3:
                junctions.append((float(at[1]), float(at[2])))
    return junctions


def _parse_no_connects(sexpr: list) -> list[tuple[float, float]]:
    """Parse no_connect markers."""
    ncs = []
    for item in sexpr:
        if isinstance(item, list) and len(item) > 0 and item[0] == 'no_connect':
            at = find_one(item, 'at')
            if at and len(at) >= 3:
                ncs.append((float(at[1]), float(at[2])))
    return ncs


def _parse_labels(sexpr: list) -> list[Label]:
    """Parse all label types."""
    labels = []
    for tag, kind in [('label', 'local'), ('global_label', 'global'), ('hierarchical_label', 'hierarchical')]:
        for item in sexpr:
            if isinstance(item, list) and len(item) > 0 and item[0] == tag:
                name = str(item[1]) if len(item) > 1 else ""
                at = find_one(item, 'at')
                x, y = 0.0, 0.0
                if at and len(at) >= 3:
                    x = float(at[1])
                    y = float(at[2])
                labels.append(Label(name=name, x=x, y=y, kind=kind))
    return labels


def _parse_title_block(sexpr: list) -> dict:
    """Parse title block for hints."""
    info = {}
    tb = find_one(sexpr, 'title_block')
    if tb:
        for item in tb:
            if isinstance(item, list) and len(item) >= 2:
                if item[0] == 'title':
                    info['title'] = str(item[1])
                elif item[0] == 'comment':
                    if len(item) >= 3:
                        info[f'comment_{item[1]}'] = str(item[2])
    return info


def _resolve_connectivity(
    pins: list[Pin],
    parts: list[PlacedPart],
    wires: list[WireSegment],
    junctions: list[tuple[float, float]],
    labels: list[Label],
    no_connects: list[tuple[float, float]],
) -> tuple[list[Net], dict[str, str]]:
    """
    Resolve connectivity: which pins are on the same net.
    
    Algorithm:
    1. Build a graph of connected points from wires
    2. Use union-find to group connected endpoints
    3. Assign pins to groups based on geometric proximity
    4. Merge groups that share a label name
    5. Create nets from groups
    """
    
    # Union-Find
    parent: dict[tuple[float, float], tuple[float, float]] = {}
    
    def _snap(x: float, y: float) -> tuple[float, float]:
        """Snap coordinates to grid to handle floating point issues."""
        return (round(x, 2), round(y, 2))
    
    def _find(p: tuple[float, float]) -> tuple[float, float]:
        if p not in parent:
            parent[p] = p
        while parent[p] != p:
            parent[p] = parent[parent[p]]
            p = parent[p]
        return p
    
    def _union(a: tuple[float, float], b: tuple[float, float]):
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[ra] = rb
    
    # Register all wire endpoints and connect them
    for w in wires:
        p1 = _snap(w.x1, w.y1)
        p2 = _snap(w.x2, w.y2)
        if p1 not in parent:
            parent[p1] = p1
        if p2 not in parent:
            parent[p2] = p2
        _union(p1, p2)
    
    # Connect wire midpoints at junctions
    for jx, jy in junctions:
        jp = _snap(jx, jy)
        if jp not in parent:
            parent[jp] = jp
        # Find wires that pass through this junction point
        for w in wires:
            p1 = _snap(w.x1, w.y1)
            p2 = _snap(w.x2, w.y2)
            # Check if junction is on this wire segment (at endpoints or in between)
            if _points_match(jx, jy, w.x1, w.y1) or _points_match(jx, jy, w.x2, w.y2):
                _union(jp, p1)
            elif _point_on_segment(jx, jy, w.x1, w.y1, w.x2, w.y2):
                _union(jp, p1)
    
    # Connect wire endpoints that touch (T-junctions, wire-to-wire)
    all_endpoints = []
    for w in wires:
        all_endpoints.append((_snap(w.x1, w.y1), w))
        all_endpoints.append((_snap(w.x2, w.y2), w))
    
    # Group endpoints by snapped position
    endpoint_groups: dict[tuple[float, float], list] = {}
    for pt, w in all_endpoints:
        if pt not in endpoint_groups:
            endpoint_groups[pt] = []
        endpoint_groups[pt].append(w)
    
    # Wire endpoints at the same position are connected
    for pt, wire_list in endpoint_groups.items():
        if len(wire_list) > 1:
            for w in wire_list[1:]:
                _union(pt, _snap(wire_list[0].x1, wire_list[0].y1))
    
    # Register all pin positions
    pin_points: dict[str, tuple[float, float]] = {}
    for pin in pins:
        pp = _snap(pin.x, pin.y)
        pin_points[pin.pin_id] = pp
        if pp not in parent:
            parent[pp] = pp
        # Connect pin to any wire endpoint at the same position
        if pp in endpoint_groups:
            wire_pt = _snap(endpoint_groups[pp][0].x1, endpoint_groups[pp][0].y1)
            _union(pp, wire_pt)
        # Also check if pin touches any wire endpoint
        for ept in endpoint_groups:
            if _points_match(pp[0], pp[1], ept[0], ept[1], tol=WIRE_MATCH_TOL):
                _union(pp, ept)
    
    # Register label positions and connect to wires
    label_points: dict[str, list[tuple[float, float]]] = {}
    for lbl in labels:
        lp = _snap(lbl.x, lbl.y)
        if lp not in parent:
            parent[lp] = lp
        # Connect label to wire/pin at same position
        for ept in endpoint_groups:
            if _points_match(lp[0], lp[1], ept[0], ept[1], tol=WIRE_MATCH_TOL):
                _union(lp, ept)
        for pid, pp in pin_points.items():
            if _points_match(lp[0], lp[1], pp[0], pp[1], tol=WIRE_MATCH_TOL):
                _union(lp, pp)
        
        if lbl.name not in label_points:
            label_points[lbl.name] = []
        label_points[lbl.name].append(lp)
    
    # Merge all labels with the same name (they define the same net)
    for name, pts in label_points.items():
        for i in range(1, len(pts)):
            _union(pts[0], pts[i])
    
    # Handle power symbols: they define a net with their Value as the name
    # Exclude PWR_FLAG — it is an ERC marker, not a shared net!
    part_map = {p.part_id: p for p in parts}
    power_pin_groups: dict[str, list[tuple[float, float]]] = {}
    for pin in pins:
        part = part_map.get(pin.part_id)
        if part and part.is_power:
            net_name = part.value.strip()
            if not net_name or net_name.upper() == "PWR_FLAG" or "PWR_FLAG" in part.lib_id.upper():
                continue
            pp = pin_points[pin.pin_id]
            if net_name not in power_pin_groups:
                power_pin_groups[net_name] = []
            power_pin_groups[net_name].append(pp)
    
    # Merge all power pins with the same value
    for name, pts in power_pin_groups.items():
        for i in range(1, len(pts)):
            _union(pts[0], pts[i])
    
    # Also merge power pins with matching labels
    for name, pts in power_pin_groups.items():
        if name in label_points and label_points[name]:
            _union(pts[0], label_points[name][0])
    
    # Build nets from groups
    group_to_net: dict[tuple[float, float], str] = {}
    net_counter = 0
    
    # First pass: determine net names from labels and power symbols
    group_names: dict[tuple[float, float], str] = {}
    
    for name, pts in label_points.items():
        root = _find(pts[0])
        group_names[root] = name
    
    for name, pts in power_pin_groups.items():
        root = _find(pts[0])
        group_names[root] = name
    
    # Build pin -> net mapping
    nets: list[Net] = []
    pin_net: dict[str, str] = {}
    root_to_net_id: dict[tuple[float, float], str] = {}
    
    for pin in pins:
        pp = pin_points[pin.pin_id]
        root = _find(pp)
        
        if root not in root_to_net_id:
            net_counter += 1
            net_name = group_names.get(root, "")
            is_auto = False
            if not net_name:
                net_name = f"Net-({pin.part_id}-{pin.number})"
                is_auto = True
            
            # Detect power rails
            is_power = root in power_pin_groups or any(
                root == _find(pts[0]) for pts in power_pin_groups.values()
            )
            power_patterns = [
                (r'^\+?3\.?3V?$|^3V3$|^\+3V3$', '+3V3'),
                (r'^\+?5V?$|^5V$|^\+5V$', '+5V'),
                (r'^GND$|^DGND$|^AGND$|^VSS$', 'GND'),
                (r'^\+?12V$', '+12V'),
                (r'^VBAT$|^V_BAT$', 'VBAT'),
                (r'^VCC$|^VDD$', 'VCC'),
                (r'^VBUS$', 'VBUS'),
            ]
            rail_kind = ""
            for pattern, kind in power_patterns:
                if re.match(pattern, net_name, re.IGNORECASE):
                    is_power = True
                    rail_kind = kind
                    break
            
            net_id = f"n_{net_counter}"
            net = Net(
                net_id=net_id,
                name=net_name,
                name_is_auto=is_auto,
                is_power_rail=is_power,
                rail_kind=rail_kind,
            )
            nets.append(net)
            root_to_net_id[root] = net_id
        
        pin_net[pin.pin_id] = root_to_net_id[root]
    
    # Mark no-connect pins
    for nc_x, nc_y in no_connects:
        nc_p = _snap(nc_x, nc_y)
        for pid, pp in pin_points.items():
            if _points_match(nc_p[0], nc_p[1], pp[0], pp[1], tol=WIRE_MATCH_TOL):
                # Pin is explicitly marked as no-connect
                # We could mark this in the net or remove the mapping
                pass
    
    return nets, pin_net


def _point_on_segment(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> bool:
    """Check if point (px,py) lies on segment (x1,y1)-(x2,y2)."""
    # Check if point is within bounding box
    min_x = min(x1, x2) - WIRE_MATCH_TOL
    max_x = max(x1, x2) + WIRE_MATCH_TOL
    min_y = min(y1, y2) - WIRE_MATCH_TOL
    max_y = max(y1, y2) + WIRE_MATCH_TOL
    
    if px < min_x or px > max_x or py < min_y or py > max_y:
        return False
    
    # Check collinearity using cross product
    dx = x2 - x1
    dy = y2 - y1
    cross = abs((px - x1) * dy - (py - y1) * dx)
    length = math.sqrt(dx * dx + dy * dy)
    
    if length < 1e-6:
        return _points_match(px, py, x1, y1)
    
    return cross / length < WIRE_MATCH_TOL


def parse_schematic(content: str, design_uid: str = "", file_name: str = "") -> ParsedDesign:
    """Parse a KiCad .kicad_sch file content into a ParsedDesign."""
    
    if not design_uid:
        design_uid = hashlib.sha256(content.encode()).hexdigest()[:16]
    
    design = ParsedDesign(design_uid=design_uid, file_name=file_name)
    
    try:
        sexpr = parse_sexpr(content)
    except Exception as e:
        design.parse_errors.append(f"S-expression parse error: {e}")
        return design
    
    if not isinstance(sexpr, list) or not sexpr:
        design.parse_errors.append("Empty or invalid S-expression")
        return design
    
    # Get version
    ver = find_one(sexpr, 'version')
    if ver and len(ver) >= 2:
        design.kicad_version = str(ver[1])
    
    # Parse title block for hints
    title_info = _parse_title_block(sexpr)
    if 'title' in title_info:
        design.title = title_info['title']
        design.hints.append({'kind': 'title', 'text': title_info['title']})
    for key, val in title_info.items():
        if key.startswith('comment_'):
            design.hints.append({'kind': 'comment', 'text': val})
    
    # Add filename hint
    if file_name:
        design.hints.append({'kind': 'filename', 'text': file_name})
    
    # Parse library symbols
    lib_symbols = _parse_lib_symbols(sexpr)
    
    # Parse placed symbols
    parts, pins = _parse_placed_symbols(sexpr, lib_symbols)
    design.parts = parts
    design.pins = pins
    
    # Parse wires, junctions, labels, no-connects
    wires = _parse_wires(sexpr)
    junctions = _parse_junctions(sexpr)
    labels = _parse_labels(sexpr)
    no_connects = _parse_no_connects(sexpr)
    
    # Add label hints
    for lbl in labels:
        if lbl.kind in ('global', 'local'):
            design.hints.append({'kind': 'net_label', 'text': lbl.name})
    
    # Resolve connectivity
    try:
        nets, pin_net = _resolve_connectivity(pins, parts, wires, junctions, labels, no_connects)
        design.nets = nets
        design.pin_net = pin_net
    except Exception as e:
        design.parse_errors.append(f"Connectivity resolution error: {e}")
    
    return design

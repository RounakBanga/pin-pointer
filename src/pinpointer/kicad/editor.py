"""
Interactive KiCad 10 .kicad_sch editing primitives.
Reuses atomic write, backup, lib_symbols embedding, and grid snapping from writer.py
so every user edit (wires, symbols, power ports, labels, junctions, no-connects,
text, and deletion) is undoable via Ctrl+Z and valid for kicad-cli.
"""
from __future__ import annotations

import difflib
import re
import uuid
from pathlib import Path

from .writer import (
    KICAD_SYM_DIR,
    ApplyResult,
    _atomic_write,
    _create_backup,
    _ensure_lib_symbols,
    _next_free_ref,
    _snap_grid,
)

_SYMBOL_INDEX_CACHE: list[tuple[str, str, Path]] | None = None
_SYM_NAME_RE = re.compile(r'^\s*\(symbol\s+"([^"]+)"', re.MULTILINE)


def create_blank_schematic(target_path: Path) -> Path:
    """Create a minimal valid KiCad 10 .kicad_sch file."""
    target_path = Path(target_path).resolve()
    content = (
        '(kicad_sch\n'
        '  (version 20231120)\n'
        '  (generator "pinpointer")\n'
        f'  (uuid "{uuid.uuid4()}")\n'
        '  (paper "A4")\n'
        '  (lib_symbols\n'
        '  )\n'
        ')\n'
    )
    _atomic_write(target_path, content)
    return target_path


def search_installed_symbols(query: str, limit: int = 80) -> list[tuple[str, str, Path]]:
    """Search all installed KiCad .kicad_sym libraries (cached after first scan)."""
    global _SYMBOL_INDEX_CACHE
    if _SYMBOL_INDEX_CACHE is None:
        index: list[tuple[str, str, Path]] = []
        if KICAD_SYM_DIR.exists():
            for sym_file in sorted(KICAD_SYM_DIR.glob("*.kicad_sym")):
                lib_name = sym_file.stem
                text = sym_file.read_text(encoding="utf-8", errors="ignore")
                for m in _SYM_NAME_RE.finditer(text):
                    sym_name = m.group(1)
                    if ":" not in sym_name and not sym_name.endswith("_0_1") and not sym_name.endswith("_1_1"):
                        index.append((lib_name, sym_name, sym_file))
        _SYMBOL_INDEX_CACHE = index

    q = query.strip().lower()
    if not q:
        # Return common quick-access parts first
        common = [
            ("Device", "R"),
            ("Device", "C"),
            ("Device", "L"),
            ("Device", "LED"),
            ("Device", "D"),
            ("Device", "Crystal"),
            ("Device", "Q_NPN_BEC"),
            ("Switch", "SW_Push"),
            ("Connector_Generic", "Conn_01x02"),
            ("Connector_Generic", "Conn_01x04"),
            ("Regulator_Linear", "AMS1117-3.3"),
        ]
        out: list[tuple[str, str, Path]] = []
        for lib, sym in common:
            p = KICAD_SYM_DIR / f"{lib}.kicad_sym"
            if p.exists():
                out.append((lib, sym, p))
        return out[:limit]

    exact: list[tuple[str, str, Path]] = []
    partial: list[tuple[str, str, Path]] = []
    for item in _SYMBOL_INDEX_CACHE:
        lib, sym, _ = item
        full = f"{lib}:{sym}".lower()
        if sym.lower() == q or full == q:
            exact.append(item)
        elif q in full:
            partial.append(item)
        if len(exact) + len(partial) >= limit * 2:
            break
    return (exact + partial)[:limit]


def _commit_edit(
    design_path: Path,
    orig_text: str,
    new_text: str,
    message: str,
    new_refs: list[str] | None = None,
) -> ApplyResult:
    diff = "".join(
        difflib.unified_diff(
            orig_text.splitlines(keepends=True),
            new_text.splitlines(keepends=True),
            fromfile=f"a/{design_path.name}",
            tofile=f"b/{design_path.name}",
        )
    )
    bak = _create_backup(design_path)
    _atomic_write(design_path, new_text)
    return ApplyResult(
        applied=True,
        new_refs=new_refs or [],
        backup_path=str(bak),
        diff_text=diff,
        message=message,
    )


def _append_snippets(
    design_path: Path,
    snippets: list[str],
    message: str,
    needed_libs: list[tuple[str, str, Path]] | None = None,
    new_refs: list[str] | None = None,
) -> ApplyResult:
    design_path = Path(design_path).resolve()
    orig_text = design_path.read_text(encoding="utf-8", errors="replace")
    new_text = _ensure_lib_symbols(orig_text, needed_libs or [])
    close_idx = new_text.rfind(")")
    if close_idx == -1:
        raise ValueError(f"Malformed .kicad_sch: {design_path.name}")
    new_text = new_text[:close_idx] + "\n" + "\n".join(snippets) + "\n)\n"
    return _commit_edit(design_path, orig_text, new_text, message, new_refs=new_refs)


def add_wire(
    design_path: Path,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    orthogonal: bool = True,
) -> ApplyResult:
    """Add wire segment(s) between snapped (x1, y1) and (x2, y2)."""
    sx1, sy1 = _snap_grid(x1), _snap_grid(y1)
    sx2, sy2 = _snap_grid(x2), _snap_grid(y2)
    if abs(sx1 - sx2) < 0.01 and abs(sy1 - sy2) < 0.01:
        return ApplyResult(False, [], None, "", "Wire start and end are identical")

    snippets: list[str] = []
    if orthogonal and abs(sx1 - sx2) > 0.01 and abs(sy1 - sy2) > 0.01:
        snippets.append(f'  (wire (pts (xy {sx1} {sy1}) (xy {sx2} {sy1})) (uuid "{uuid.uuid4()}"))')
        snippets.append(f'  (wire (pts (xy {sx2} {sy1}) (xy {sx2} {sy2})) (uuid "{uuid.uuid4()}"))')
    else:
        snippets.append(f'  (wire (pts (xy {sx1} {sy1}) (xy {sx2} {sy2})) (uuid "{uuid.uuid4()}"))')
    return _append_snippets(design_path, snippets, f"Added wire ({sx1}, {sy1}) -> ({sx2}, {sy2})")


def add_junction(design_path: Path, x: float, y: float) -> ApplyResult:
    sx, sy = _snap_grid(x), _snap_grid(y)
    snippet = f'  (junction (at {sx} {sy}) (diameter 0) (color 0 0 0 0) (uuid "{uuid.uuid4()}"))'
    return _append_snippets(design_path, [snippet], f"Added junction at ({sx}, {sy})")


def add_no_connect(design_path: Path, x: float, y: float) -> ApplyResult:
    sx, sy = _snap_grid(x), _snap_grid(y)
    snippet = f'  (no_connect (at {sx} {sy}) (uuid "{uuid.uuid4()}"))'
    return _append_snippets(design_path, [snippet], f"Added no-connect at ({sx}, {sy})")


def add_label(design_path: Path, x: float, y: float, text: str, global_label: bool = True) -> ApplyResult:
    sx, sy = _snap_grid(x), _snap_grid(y)
    clean = text.replace('"', '\\"').strip() or "NET"
    tag = "global_label" if global_label else "label"
    extra = ' (shape bidirectional)' if global_label else ""
    snippet = (
        f'  ({tag} "{clean}"{extra} (at {sx} {sy} 0)\n'
        f'    (effects (font (size 1.27 1.27)) (justify left))\n'
        f'    (uuid "{uuid.uuid4()}")\n'
        f'  )'
    )
    return _append_snippets(design_path, [snippet], f"Added {tag} '{clean}' at ({sx}, {sy})")


def add_text(design_path: Path, x: float, y: float, text: str) -> ApplyResult:
    sx, sy = _snap_grid(x), _snap_grid(y)
    clean = text.replace('"', '\\"').strip() or "Note"
    snippet = (
        f'  (text "{clean}" (at {sx} {sy} 0)\n'
        f'    (effects (font (size 1.27 1.27)) (justify left))\n'
        f'    (uuid "{uuid.uuid4()}")\n'
        f'  )'
    )
    return _append_snippets(design_path, [snippet], f"Added text '{clean}'")


def add_power_port(design_path: Path, x: float, y: float, rail: str = "GND") -> ApplyResult:
    design_path = Path(design_path).resolve()
    sx, sy = _snap_grid(x), _snap_grid(y)
    pwr_ref = _next_free_ref(design_path.parent, "#PWR")
    pwr_sym = KICAD_SYM_DIR / "power.kicad_sym"
    y_val = sy + 2.54 if rail == "GND" else sy - 2.54
    snippet = (
        f'  (symbol (lib_id "power:{rail}") (at {sx} {sy} 0) (unit 1)\n'
        f'    (in_bom yes) (on_board yes) (dnp no)\n'
        f'    (uuid "{uuid.uuid4()}")\n'
        f'    (property "Reference" "{pwr_ref}" (at {sx} {sy} 0) (effects (font (size 1.27 1.27)) hide))\n'
        f'    (property "Value" "{rail}" (at {sx} {y_val} 0) (effects (font (size 1.27 1.27))))\n'
        f'    (pin "1" (uuid "{uuid.uuid4()}"))\n'
        f'  )'
    )
    return _append_snippets(
        design_path,
        [snippet],
        f"Added power port {rail} ({pwr_ref})",
        needed_libs=[("power", rail, pwr_sym)],
        new_refs=[pwr_ref],
    )


def _guess_ref_prefix(lib_name: str, sym_name: str) -> str:
    s = sym_name.upper()
    if lib_name == "Device":
        if s == "R" or s.startswith("R_"):
            return "R"
        if s == "C" or s.startswith("C_"):
            return "C"
        if s == "L" or s.startswith("L_"):
            return "L"
        if s.startswith("LED") or s == "D" or s.startswith("D_"):
            return "D"
        if s.startswith("CRYSTAL"):
            return "Y"
        if s.startswith("Q_"):
            return "Q"
    if lib_name.startswith("Switch"):
        return "SW"
    if lib_name.startswith("Connector"):
        return "J"
    return "U"


def place_symbol(
    design_path: Path,
    x: float,
    y: float,
    lib_name: str,
    sym_name: str,
    sym_path: Path,
    value: str | None = None,
) -> ApplyResult:
    """Embed lib_symbols block if needed and place a KiCad symbol at snapped (x, y)."""
    design_path = Path(design_path).resolve()
    sx, sy = _snap_grid(x), _snap_grid(y)
    prefix = _guess_ref_prefix(lib_name, sym_name)
    new_ref = _next_free_ref(design_path.parent, prefix)
    val = (value or sym_name).replace('"', '\\"')
    snippet = (
        f'  (symbol (lib_id "{lib_name}:{sym_name}") (at {sx} {sy} 0) (unit 1)\n'
        f'    (in_bom yes) (on_board yes) (dnp no)\n'
        f'    (uuid "{uuid.uuid4()}")\n'
        f'    (property "Reference" "{new_ref}" (at {sx + 2.54} {sy - 1.27} 0) (effects (font (size 1.27 1.27)) (justify left)))\n'
        f'    (property "Value" "{val}" (at {sx + 2.54} {sy + 1.27} 0) (effects (font (size 1.27 1.27)) (justify left)))\n'
        f'    (property "Footprint" "" (at {sx} {sy} 0) (effects (font (size 1.27 1.27)) hide))\n'
        f'  )'
    )
    return _append_snippets(
        design_path,
        [snippet],
        f"Placed {new_ref} ({lib_name}:{sym_name})",
        needed_libs=[(lib_name, sym_name, sym_path)],
        new_refs=[new_ref],
    )


def _find_balanced_span(text: str, start: int) -> int:
    depth = 0
    in_str = False
    escape = False
    for i in range(start, len(text)):
        ch = text[i]
        if escape:
            escape = False
            continue
        if ch == "\\" and in_str:
            escape = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if in_str:
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i + 1
    return -1


def _point_to_seg_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    if dx == 0 and dy == 0:
        return ((px - x1) ** 2 + (py - y1) ** 2) ** 0.5
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
    nx, ny = x1 + t * dx, y1 + t * dy
    return ((px - nx) ** 2 + (py - ny) ** 2) ** 0.5


_TOP_ITEM_RE = re.compile(
    r"^\s*\((wire|junction|no_connect|global_label|label|text|symbol)\b",
    re.MULTILINE,
)
_AT_RE = re.compile(r"\(at\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)")
_PTS_RE = re.compile(r"\(xy\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\)\s*\(xy\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\)")


def delete_item_near(design_path: Path, x: float, y: float, tol_mm: float = 4.0) -> ApplyResult:
    """Delete the nearest top-level schematic item within tol_mm of (x, y)."""
    design_path = Path(design_path).resolve()
    orig_text = design_path.read_text(encoding="utf-8", errors="replace")

    best: tuple[float, int, int, str] | None = None
    for m in _TOP_ITEM_RE.finditer(orig_text):
        kind = m.group(1)
        start = m.start()
        # Skip symbol definitions inside (lib_symbols ...)
        if kind == "symbol":
            prefix = orig_text[:start]
            if prefix.rfind("(lib_symbols") > prefix.rfind("(sheet_instances") and "(at " not in orig_text[start:start + 160]:
                continue
        end = _find_balanced_span(orig_text, start)
        if end == -1:
            continue
        block = orig_text[start:end]
        if kind == "wire":
            pm = _PTS_RE.search(block)
            if not pm:
                continue
            d = _point_to_seg_dist(
                x, y,
                float(pm.group(1)), float(pm.group(2)),
                float(pm.group(3)), float(pm.group(4)),
            )
        else:
            am = _AT_RE.search(block)
            if not am:
                continue
            ix, iy = float(am.group(1)), float(am.group(2))
            d = ((x - ix) ** 2 + (y - iy) ** 2) ** 0.5
        if d <= tol_mm and (best is None or d < best[0]):
            best = (d, start, end, kind)

    if best is None:
        return ApplyResult(False, [], None, "", f"No item within {tol_mm}mm of ({x:.1f}, {y:.1f})")

    _, s_idx, e_idx, kind = best
    # Trim trailing newline if present
    if e_idx < len(orig_text) and orig_text[e_idx] == "\n":
        e_idx += 1
    new_text = orig_text[:s_idx] + orig_text[e_idx:]
    return _commit_edit(design_path, orig_text, new_text, f"Deleted {kind}")

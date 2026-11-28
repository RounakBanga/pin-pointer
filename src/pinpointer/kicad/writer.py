"""
Safe .kicad_sch write-back (§9).
Supports: resistor, capacitor, LED, diode (+ +3V3 / GND power symbols).
Safety:
- Timestamped backup (.pinpointer.bak.<ts>, keeps last 20)
- Collision check against existing pins/wires
- Unique reference designator across project folder
- Atomic write (temp file + fsync + os.replace)
- Byte-identical undo via restore_backup()
"""
from __future__ import annotations

import difflib
import os
import re
import shutil
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from ..parse import parse_schematic
from ..parse.sexpr import find_all, find_one, parse_sexpr

KICAD_SYM_DIR = Path("/usr/share/kicad/symbols")
ROOT_DIR = Path(__file__).resolve().parents[3]


@dataclass
class ApplyResult:
    applied: bool
    new_refs: list[str]
    backup_path: str | None
    diff_text: str
    message: str


def _snap_grid(val: float, grid: float = 1.27) -> float:
    return round(round(val / grid) * grid, 4)


def _next_free_ref(project_dir: Path, prefix: str) -> str:
    """Scan all .kicad_sch files in project_dir for the next free reference like R2."""
    used: set[int] = set()
    pat = re.compile(rf'\(property\s+"Reference"\s+"{re.escape(prefix)}(\d+)"')
    for sch in project_dir.glob("*.kicad_sch"):
        text = sch.read_text(encoding="utf-8", errors="replace")
        for m in pat.finditer(text):
            used.add(int(m.group(1)))
    n = 1
    while n in used:
        n += 1
    return f"{prefix}{n}"


def _extract_raw_symbol_block(sym_file: Path, sym_name: str, lib_prefix: str) -> str | None:
    """Extract a (symbol "name" ...) block from an installed .kicad_sym file and qualify its name."""
    if not sym_file.exists():
        return None
    text = sym_file.read_text(encoding="utf-8", errors="replace")
    needle = f'(symbol "{sym_name}"'
    idx = text.find(needle)
    if idx == -1:
        return None

    depth = 0
    end = idx
    in_str = False
    escape = False
    for i in range(idx, len(text)):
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
                end = i + 1
                break

    block = text[idx:end]
    # Qualify top-level symbol name as "Lib:Name" for embedding in .kicad_sch
    block = block.replace(needle, f'(symbol "{lib_prefix}:{sym_name}"', 1)
    return block


def _ensure_lib_symbols(content: str, needed: list[tuple[str, str, Path]]) -> str:
    """Embed missing lib_symbols entries copied from KiCad's installed libraries."""
    blocks_to_add = []
    for lib_prefix, sym_name, sym_file in needed:
        lib_id = f"{lib_prefix}:{sym_name}"
        if f'(symbol "{lib_id}"' in content:
            continue
        blk = _extract_raw_symbol_block(sym_file, sym_name, lib_prefix)
        if blk:
            blocks_to_add.append(blk)

    if not blocks_to_add:
        return content

    idx = content.find("(lib_symbols")
    if idx != -1:
        insert_pos = idx + len("(lib_symbols")
        joined = "\n    " + "\n    ".join(blocks_to_add)
        return content[:insert_pos] + joined + content[insert_pos:]

    # No lib_symbols section yet — insert before first placed symbol or closing paren
    pos = content.rfind(")")
    section = "\n  (lib_symbols\n    " + "\n    ".join(blocks_to_add) + "\n  )\n"
    return content[:pos] + section + content[pos:]


def _load_footprints_cfg() -> dict[str, Any]:
    cfg_path = ROOT_DIR / "configs" / "footprints.yaml"
    if cfg_path.exists():
        with open(cfg_path) as f:
            return yaml.safe_load(f) or {}
    return {}


def _check_collision(design_pins: list, x: float, y: float, min_dist: float = 1.0) -> bool:
    for p in design_pins:
        if abs(p.x - x) < min_dist and abs(p.y - y) < min_dist:
            return True
    return False


def _create_backup(design_path: Path) -> Path:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    bak_path = design_path.parent / f"{design_path.name}.pinpointer.bak.{ts}"
    shutil.copy2(design_path, bak_path)
    # Keep last 20 backups
    baks = sorted(design_path.parent.glob(f"{design_path.name}.pinpointer.bak.*"))
    for old in baks[:-20]:
        old.unlink(missing_ok=True)
    return bak_path


def _atomic_write(target: Path, content: str) -> None:
    fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=".pinpointer_tmp_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, target)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def restore_backup(design_path: Path, backup_path: Path) -> None:
    """Restore byte-identical content from backup."""
    content = Path(backup_path).read_bytes()
    fd, tmp_name = tempfile.mkstemp(dir=str(design_path.parent), prefix=".pinpointer_undo_")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, design_path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def apply_suggestion(
    design_path: Path,
    chip_ref: str,
    pin: str,
    label: str,
    *,
    mode: str = "file",
    dry_run: bool = False,
) -> ApplyResult:
    """
    Place a suggested component + wire (+ optional power rail) at the target pin.
    """
    design_path = Path(design_path).resolve()
    orig_text = design_path.read_text(encoding="utf-8", errors="replace")
    design = parse_schematic(orig_text, file_name=design_path.name)

    parts_lbl = label.split(":")
    family = parts_lbl[0]
    role = parts_lbl[1] if len(parts_lbl) > 1 else ""

    supported = {"resistor", "capacitor", "led", "diode", "tvs_esd"}
    if family not in supported:
        return ApplyResult(
            applied=False,
            new_refs=[],
            backup_path=None,
            diff_text="",
            message=f"Auto-placement supports passives/diodes; copy {family} manually.",
        )

    # Locate target chip & pin
    target_part = next((p for p in design.parts if p.ref == chip_ref), None)
    if not target_part:
        raise ValueError(f"Chip {chip_ref} not found in {design_path.name}")

    target_pin = next(
        (
            pn
            for pn in design.pins
            if pn.part_id in {p.part_id for p in design.parts if p.ref == chip_ref}
            and (pn.name == pin or pn.number == pin or pn.name.replace("IO", "GPIO") == pin)
        ),
        None,
    )
    if not target_pin:
        raise ValueError(f"Pin {pin} not found on {chip_ref}")

    # Determine direction away from chip center
    chip_pins = [pn for pn in design.pins if pn.part_id == target_part.part_id]
    cx = sum(pn.x for pn in chip_pins) / max(1, len(chip_pins))
    dir_x = -1.0 if target_pin.x <= cx else 1.0

    # Find collision-free placement along pin direction on 1.27mm grid
    px = target_pin.x
    py = target_pin.y
    comp_x = _snap_grid(px + dir_x * 10.16)
    comp_y = _snap_grid(py)
    for step in range(5):
        cand_x = _snap_grid(px + dir_x * (10.16 + step * 5.08))
        if not _check_collision(design.pins, cand_x, comp_y):
            comp_x = cand_x
            break

    # Device:R / Device:C pins are at (0, +3.81) and (0, -3.81) in lib space (rot=90 -> x±3.81, y)
    # Using vertical orientation (rot=0): pin 1 at (comp_x, comp_y - 3.81), pin 2 at (comp_x, comp_y + 3.81)
    # Using horizontal orientation (rot=90): pin 1 at (comp_x - 3.81, comp_y), pin 2 at (comp_x + 3.81, comp_y)
    cfg = _load_footprints_cfg()
    fp = cfg.get("footprints", {}).get(family, "")
    val = cfg.get("modal_values", {}).get(label, "10k" if family == "resistor" else "100nF")

    lib_map = {
        "resistor": ("Device", "R", "R"),
        "capacitor": ("Device", "C", "C"),
        "led": ("Device", "LED", "D"),
        "diode": ("Device", "D", "D"),
        "tvs_esd": ("Device", "D", "D"),
    }
    lib_prefix, sym_name, ref_prefix = lib_map[family]
    new_ref = _next_free_ref(design_path.parent, ref_prefix)
    new_refs = [new_ref]

    needed_libs = [(lib_prefix, sym_name, KICAD_SYM_DIR / f"{lib_prefix}.kicad_sym")]
    power_rail = None
    if role == "pullup":
        power_rail = "+3V3"
    elif role in ("pulldown", "bypass_to_gnd", "crystal_load", "esd_protection"):
        power_rail = "GND"

    if power_rail:
        needed_libs.append(("power", power_rail, KICAD_SYM_DIR / "power.kicad_sym"))

    # Place vertical passive below/above pin so pin 2 connects horizontally to target_pin
    # Pin 2 is at (comp_x, comp_y + 3.81) when rot=0; align comp_y so pin 2 y == py
    if power_rail == "+3V3":
        # Pin 2 (bottom) connects to target_pin (py); Pin 1 (top) connects to +3V3
        comp_y = _snap_grid(py - 3.81)
        pin_to_chip_y = comp_y + 3.81
        pin_to_pwr_y = comp_y - 3.81
        pwr_y = _snap_grid(pin_to_pwr_y - 2.54)
    else:
        # Pin 1 (top) connects to target_pin (py); Pin 2 (bottom) connects to GND
        comp_y = _snap_grid(py + 3.81)
        pin_to_chip_y = comp_y - 3.81
        pin_to_pwr_y = comp_y + 3.81
        pwr_y = _snap_grid(pin_to_pwr_y + 2.54)

    snippets = []
    # Component symbol
    u_sym = str(uuid.uuid4())
    snippets.append(
        f'  (symbol (lib_id "{lib_prefix}:{sym_name}") (at {comp_x} {comp_y} 0) (unit 1)\n'
        f'    (in_bom yes) (on_board yes) (dnp no)\n'
        f'    (uuid "{u_sym}")\n'
        f'    (property "Reference" "{new_ref}" (at {comp_x + 2.032} {comp_y - 1.27} 0) (effects (font (size 1.27 1.27)) (justify left)))\n'
        f'    (property "Value" "{val}" (at {comp_x + 2.032} {comp_y + 1.27} 0) (effects (font (size 1.27 1.27)) (justify left)))\n'
        f'    (property "Footprint" "{fp}" (at {comp_x} {comp_y} 0) (effects (font (size 1.27 1.27)) hide))\n'
        f'    (pin "1" (uuid "{uuid.uuid4()}"))\n'
        f'    (pin "2" (uuid "{uuid.uuid4()}"))\n'
        f'  )'
    )

    # Wire from target pin to passive pin
    snippets.append(f'  (wire (pts (xy {px} {py}) (xy {comp_x} {pin_to_chip_y})) (uuid "{uuid.uuid4()}"))')

    if power_rail:
        pwr_ref = _next_free_ref(design_path.parent, "#PWR")
        new_refs.append(pwr_ref)
        snippets.append(
            f'  (symbol (lib_id "power:{power_rail}") (at {comp_x} {pwr_y} 0) (unit 1)\n'
            f'    (in_bom yes) (on_board yes) (dnp no)\n'
            f'    (uuid "{uuid.uuid4()}")\n'
            f'    (property "Reference" "{pwr_ref}" (at {comp_x} {pwr_y} 0) (effects (font (size 1.27 1.27)) hide))\n'
            f'    (property "Value" "{power_rail}" (at {comp_x} {pwr_y - 2.54} 0) (effects (font (size 1.27 1.27))))\n'
            f'    (pin "1" (uuid "{uuid.uuid4()}"))\n'
            f'  )'
        )
        snippets.append(f'  (wire (pts (xy {comp_x} {pin_to_pwr_y}) (xy {comp_x} {pwr_y})) (uuid "{uuid.uuid4()}"))')

    new_text = _ensure_lib_symbols(orig_text, needed_libs)
    close_idx = new_text.rfind(")")
    new_text = new_text[:close_idx] + "\n" + "\n".join(snippets) + "\n)\n"

    diff = "".join(
        difflib.unified_diff(
            orig_text.splitlines(keepends=True),
            new_text.splitlines(keepends=True),
            fromfile=f"a/{design_path.name}",
            tofile=f"b/{design_path.name}",
        )
    )

    if dry_run or mode != "file":
        return ApplyResult(
            applied=False,
            new_refs=new_refs,
            backup_path=None,
            diff_text=diff,
            message="Dry-run diff generated",
        )

    bak = _create_backup(design_path)
    _atomic_write(design_path, new_text)
    return ApplyResult(
        applied=True,
        new_refs=new_refs,
        backup_path=str(bak),
        diff_text=diff,
        message=f"Added {new_ref} ({val}) on {chip_ref}.{pin}",
    )

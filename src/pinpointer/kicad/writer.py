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

KICAD_SYM_DIR = Path("/usr/share/kicad/symbols")
ROOT_DIR = Path(__file__).resolve().parents[3]


@dataclass
class ApplyResult:
    applied: bool
    new_refs: list[str]
    backup_path: str | None
    diff_text: str
    message: str
    clipboard_text: str | None = None  # complete KiCad paste payload (mode="clipboard")


_FORBIDDEN_CLIPBOARD_TOKENS = (
    "kicad_sch", "version", "generator", "generator_version", "paper", "page", "title_block", "bus_alias",
)


def validate_clipboard_payload(text: str) -> tuple[bool, str]:
    """Check a payload against what KiCad's Paste accepts (SCH_IO_KICAD_SEXPR::LoadContent, copyable-only).

    Anything KiCad can't parse is pasted as one giant Text object, so we refuse to copy it at all.
    """
    body = (text or "").strip()
    if not body:
        return False, "empty"
    if not (body.startswith("(lib_symbols") or body.startswith("(symbol")):
        return False, "must start with (lib_symbols or (symbol (bare forms, no file header)"
    depth, in_str, esc, bad = 0, False, False, None
    for i, ch in enumerate(body):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "(":
            depth += 1
            m = re.match(r"\(\s*([A-Za-z_]+)", body[i:])
            if m and depth == 1 and m.group(1) in _FORBIDDEN_CLIPBOARD_TOKENS:
                bad = m.group(1)
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return False, "unbalanced parentheses"
        if bad:
            return False, f"({bad} ...) is not allowed in a KiCad paste"
    if in_str or depth != 0:
        return False, "unbalanced parentheses"
    for m in re.finditer(r'\(lib_id "([^"]+)"\)', body):
        if f'(symbol "{m.group(1)}"' not in body:
            return False, f"library symbol {m.group(1)} is not embedded"
    return True, ""


def _snap_grid(val: float, grid: float = 1.27) -> float:
    return round(round(val / grid) * grid, 4)


def _next_free_ref(project_dir: Path, prefix: str) -> str:
    """Scan all .kicad_sch files in project_dir for the next free reference like R2."""
    used: set[int] = set()
    # KiCad 7+ keeps the real reference in the symbol's (instances ...) block; the Reference property can be stale
    # ("R?"), so both are read.
    pats = [re.compile(rf'\(property\s+"Reference"\s+"{re.escape(prefix)}(\d+)"'),
            re.compile(rf'\(reference\s+"{re.escape(prefix)}(\d+)"')]
    for sch in project_dir.glob("*.kicad_sch"):
        text = sch.read_text(encoding="utf-8", errors="replace")
        for pat in pats:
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


def _check_collision(design, x: float, y: float, min_part_dist: float = 7.62, min_pin_dist: float = 2.54) -> bool:
    for p in design.pins:
        if abs(p.x - x) < min_pin_dist and abs(p.y - y) < min_pin_dist:
            return True
    for pt in design.parts:
        if abs(pt.x - x) < min_part_dist and abs(pt.y - y) < min_part_dist:
            return True
    return False


def list_backups(design_path: Path) -> list[Path]:
    """Pin-Pointer backups of *design_path* that are still undoable, newest first."""
    design_path = Path(design_path)
    baks = design_path.parent.glob(f"{design_path.name}.pinpointer.bak.*")
    return sorted((b for b in baks if not b.name.endswith(".undone")), reverse=True)


def undo_latest(design_path: Path) -> Path | None:
    """Restore the newest backup (the state before Pin-Pointer's last write).

    Works across restarts because it reads the backups on disk. The used backup is set aside
    (``.undone``) so the next call steps back one more change.
    """
    design_path = Path(design_path)
    baks = list_backups(design_path)
    if not baks:
        return None
    bak = baks[0]
    restore_backup(design_path, bak)
    mark_backup_used(bak)
    return bak


def mark_backup_used(backup_path: Path) -> None:
    backup_path = Path(backup_path)
    if backup_path.exists():
        backup_path.rename(backup_path.with_name(backup_path.name + ".undone"))


def _create_backup(design_path: Path) -> Path:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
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

    supported = {
        "resistor", "capacitor", "inductor", "ferrite",
        "led", "diode", "tvs_esd", "switch", "crystal", "transistor", "connector", "fuse",
    }
    installed_ic = None
    if family not in supported:
        # Check if part_or_family exists in user's installed KiCad symbol libraries
        for sym_file in sorted(KICAD_SYM_DIR.glob("*.kicad_sym")):
            needle = f'(symbol "{family}"'
            if needle in sym_file.read_text(encoding="utf-8", errors="ignore"):
                installed_ic = (sym_file.stem, family, sym_file)
                break
        if not installed_ic:
            return ApplyResult(
                applied=False,
                new_refs=[],
                backup_path=None,
                diff_text="",
                message=f"'{family}' not in installed KiCad libraries; copy name manually.",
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

    cfg = _load_footprints_cfg()
    fp = cfg.get("footprints", {}).get(family, "")
    val = cfg.get("modal_values", {}).get(label)
    if not val:
        val = {
            "resistor": "10k",
            "capacitor": "100nF",
            "inductor": "10uH",
            "ferrite": "FB",
            "fuse": "Fuse",
            "led": "LED",
            "diode": "1N4148",
            "tvs_esd": "PESD5V0",
            "switch": "SW_Push",
            "crystal": "16MHz",
            "transistor": "2N3904",
        }.get(family, family)

    lib_map = {
        "resistor": ("Device", "R", "R"),
        "capacitor": ("Device", "C", "C"),
        "inductor": ("Device", "L", "L"),
        "ferrite": ("Device", "L", "FB"),
        "fuse": ("Device", "Fuse", "F"),
        "led": ("Device", "LED", "D"),
        "diode": ("Device", "D", "D"),
        "tvs_esd": ("Device", "D", "D"),
        "switch": ("Switch", "SW_Push", "SW"),
        "crystal": ("Device", "Crystal", "Y"),
        "transistor": ("Device", "Q_NPN", "Q"),
        "connector": ("Connector_Generic", "Conn_01x02", "J"),
    }
    if installed_ic:
        lib_prefix, sym_name, sym_path = installed_ic
        ref_prefix = "U"
        needed_libs = [(lib_prefix, sym_name, sym_path)]
    else:
        lib_prefix, sym_name, ref_prefix = lib_map[family]
        needed_libs = [(lib_prefix, sym_name, KICAD_SYM_DIR / f"{lib_prefix}.kicad_sym")]
    new_ref = _next_free_ref(design_path.parent, ref_prefix)
    new_refs = [new_ref]
    power_rail = None
    if role == "pullup":
        power_rail = "+3V3"
    elif role in ("pulldown", "bypass_to_gnd", "crystal_load", "esd_protection", "user_button", "reset_button", "boot_select"):
        power_rail = "GND"

    if power_rail:
        needed_libs.append(("power", power_rail, KICAD_SYM_DIR / "power.kicad_sym"))

    px = target_pin.x
    py = target_pin.y

    # Find collision-free (comp_x, comp_y)
    comp_x = _snap_grid(px + dir_x * 12.7)
    base_y = _snap_grid(py - 3.81) if power_rail == "+3V3" else _snap_grid(py + 3.81)
    # Device:D, LED and friends are drawn lengthways (pins left and right), like switches and crystals.
    horizontal = ("switch", "crystal", "led", "diode", "tvs_esd")
    if family in horizontal or family == "transistor":
        base_y = _snap_grid(py)
    comp_y = base_y
    for dx_mult in (12.7, 17.78, 22.86, 27.94):
        found = False
        for dy_off in (0.0, 7.62, -7.62, 12.7, -12.7):
            cx_cand = _snap_grid(px + dir_x * dx_mult)
            cy_cand = _snap_grid(base_y + dy_off)
            if not _check_collision(design, cx_cand, cy_cand):
                comp_x, comp_y = cx_cand, cy_cand
                found = True
                break
        if found:
            break

    snippets = []
    u_sym = str(uuid.uuid4())

    if installed_ic:
        snippets.append(
            f'  (symbol (lib_id "{lib_prefix}:{sym_name}") (at {comp_x} {comp_y} 0) (unit 1)\n'
            f'    (in_bom yes) (on_board yes) (dnp no)\n'
            f'    (uuid "{u_sym}")\n'
            f'    (property "Reference" "{new_ref}" (at {comp_x} {comp_y - 5.08} 0) (effects (font (size 1.27 1.27))))\n'
            f'    (property "Value" "{sym_name}" (at {comp_x} {comp_y + 5.08} 0) (effects (font (size 1.27 1.27))))\n'
            f'    (property "Footprint" "" (at {comp_x} {comp_y} 0) (effects (font (size 1.27 1.27)) hide))\n'
            f'  )'
        )
    elif family == "connector":
        # Conn_01x02 has Pin 1 at (comp_x - 5.08, comp_y), Pin 2 at (comp_x - 5.08, comp_y + 2.54)
        p1_x, p1_y = comp_x - 5.08, comp_y
        snippets.append(
            f'  (symbol (lib_id "{lib_prefix}:{sym_name}") (at {comp_x} {comp_y} 0) (unit 1)\n'
            f'    (in_bom yes) (on_board yes) (dnp no)\n'
            f'    (uuid "{u_sym}")\n'
            f'    (property "Reference" "{new_ref}" (at {comp_x} {comp_y - 3.81} 0) (effects (font (size 1.27 1.27))))\n'
            f'    (property "Value" "Conn_01x02" (at {comp_x} {comp_y + 5.08} 0) (effects (font (size 1.27 1.27))))\n'
            f'    (property "Footprint" "" (at {comp_x} {comp_y} 0) (effects (font (size 1.27 1.27)) hide))\n'
            f'    (pin "1" (uuid "{uuid.uuid4()}"))\n'
            f'    (pin "2" (uuid "{uuid.uuid4()}"))\n'
            f'  )'
        )
        if abs(py - p1_y) > 0.01:
            snippets.append(f'  (wire (pts (xy {px} {py}) (xy {p1_x} {py})) (uuid "{uuid.uuid4()}"))')
            snippets.append(f'  (wire (pts (xy {p1_x} {py}) (xy {p1_x} {p1_y})) (uuid "{uuid.uuid4()}"))')
        else:
            snippets.append(f'  (wire (pts (xy {px} {py}) (xy {p1_x} {p1_y})) (uuid "{uuid.uuid4()}"))')
    elif family == "transistor":
        # Device:Q_NPN has B=(-5.08, 0), C=(2.54, 5.08), E=(2.54, -5.08) in lib space (y-up)
        # In schematic y-down (rot=0): B=(comp_x - 5.08, comp_y), C=(comp_x + 2.54, comp_y - 5.08), E=(comp_x + 2.54, comp_y + 5.08)
        b_x, b_y = comp_x - 5.08, comp_y
        e_x, e_y = comp_x + 2.54, comp_y + 5.08
        snippets.append(
            f'  (symbol (lib_id "{lib_prefix}:{sym_name}") (at {comp_x} {comp_y} 0) (unit 1)\n'
            f'    (in_bom yes) (on_board yes) (dnp no)\n'
            f'    (uuid "{u_sym}")\n'
            f'    (property "Reference" "{new_ref}" (at {comp_x + 5.08} {comp_y - 1.27} 0) (effects (font (size 1.27 1.27)) (justify left)))\n'
            f'    (property "Value" "{val}" (at {comp_x + 5.08} {comp_y + 1.27} 0) (effects (font (size 1.27 1.27)) (justify left)))\n'
            f'    (property "Footprint" "{fp}" (at {comp_x} {comp_y} 0) (effects (font (size 1.27 1.27)) hide))\n'
            f'    (pin "B" (uuid "{uuid.uuid4()}"))\n'
            f'    (pin "C" (uuid "{uuid.uuid4()}"))\n'
            f'    (pin "E" (uuid "{uuid.uuid4()}"))\n'
            f'  )'
        )
        # Route orthogonal L-wire from target pin to Base (b_x, b_y)
        if abs(py - b_y) > 0.01:
            snippets.append(f'  (wire (pts (xy {px} {py}) (xy {b_x} {py})) (uuid "{uuid.uuid4()}"))')
            snippets.append(f'  (wire (pts (xy {b_x} {py}) (xy {b_x} {b_y})) (uuid "{uuid.uuid4()}"))')
        else:
            snippets.append(f'  (wire (pts (xy {px} {py}) (xy {b_x} {b_y})) (uuid "{uuid.uuid4()}"))')
        # Tie Emitter to GND
        needed_libs.append(("power", "GND", KICAD_SYM_DIR / "power.kicad_sym"))
        pwr_ref = _next_free_ref(design_path.parent, "#PWR")
        new_refs.append(pwr_ref)
        pwr_y = _snap_grid(e_y + 2.54)
        snippets.append(
            f'  (symbol (lib_id "power:GND") (at {e_x} {pwr_y} 0) (unit 1)\n'
            f'    (in_bom yes) (on_board yes) (dnp no)\n'
            f'    (uuid "{uuid.uuid4()}")\n'
            f'    (property "Reference" "{pwr_ref}" (at {e_x} {pwr_y} 0) (effects (font (size 1.27 1.27)) hide))\n'
            f'    (property "Value" "GND" (at {e_x} {pwr_y + 2.54} 0) (effects (font (size 1.27 1.27))))\n'
            f'    (pin "1" (uuid "{uuid.uuid4()}"))\n'
            f'  )'
        )
        snippets.append(f'  (wire (pts (xy {e_x} {e_y}) (xy {e_x} {pwr_y})) (uuid "{uuid.uuid4()}"))')
    elif family in horizontal:
        offset_x = 5.08 if family == "switch" else 3.81
        p1_x, p1_y = comp_x - offset_x, comp_y
        p2_x, _p2_y = comp_x + offset_x, comp_y
        near_x, far_x = (p2_x, p1_x) if dir_x < 0 else (p1_x, p2_x)
        snippets.append(
            f'  (symbol (lib_id "{lib_prefix}:{sym_name}") (at {comp_x} {comp_y} 0) (unit 1)\n'
            f'    (in_bom yes) (on_board yes) (dnp no)\n'
            f'    (uuid "{u_sym}")\n'
            f'    (property "Reference" "{new_ref}" (at {comp_x} {comp_y - 3.81} 0) (effects (font (size 1.27 1.27))))\n'
            f'    (property "Value" "{val}" (at {comp_x} {comp_y + 3.81} 0) (effects (font (size 1.27 1.27))))\n'
            f'    (property "Footprint" "{fp}" (at {comp_x} {comp_y} 0) (effects (font (size 1.27 1.27)) hide))\n'
            f'    (pin "1" (uuid "{uuid.uuid4()}"))\n'
            f'    (pin "2" (uuid "{uuid.uuid4()}"))\n'
            f'  )'
        )
        if abs(py - comp_y) > 0.01:
            snippets.append(f'  (wire (pts (xy {px} {py}) (xy {near_x} {py})) (uuid "{uuid.uuid4()}"))')
            snippets.append(f'  (wire (pts (xy {near_x} {py}) (xy {near_x} {comp_y})) (uuid "{uuid.uuid4()}"))')
        else:
            snippets.append(f'  (wire (pts (xy {px} {py}) (xy {near_x} {comp_y})) (uuid "{uuid.uuid4()}"))')
        if power_rail:
            pwr_ref = _next_free_ref(design_path.parent, "#PWR")
            new_refs.append(pwr_ref)
            pwr_y = _snap_grid(comp_y + 3.81)
            snippets.append(
                f'  (symbol (lib_id "power:{power_rail}") (at {far_x} {pwr_y} 0) (unit 1)\n'
                f'    (in_bom yes) (on_board yes) (dnp no)\n'
                f'    (uuid "{uuid.uuid4()}")\n'
                f'    (property "Reference" "{pwr_ref}" (at {far_x} {pwr_y} 0) (effects (font (size 1.27 1.27)) hide))\n'
                f'    (property "Value" "{power_rail}" (at {far_x} {pwr_y + 2.54} 0) (effects (font (size 1.27 1.27))))\n'
                f'    (pin "1" (uuid "{uuid.uuid4()}"))\n'
                f'  )'
            )
            snippets.append(f'  (wire (pts (xy {far_x} {comp_y}) (xy {far_x} {pwr_y})) (uuid "{uuid.uuid4()}"))')
    else:
        # 2-pin vertical passive/diode (pins at comp_y - 3.81 and comp_y + 3.81)
        if power_rail == "+3V3":
            pin_to_chip_y = comp_y + 3.81
            pin_to_pwr_y = comp_y - 3.81
            pwr_y = _snap_grid(pin_to_pwr_y - 2.54)
        else:
            pin_to_chip_y = comp_y - 3.81
            pin_to_pwr_y = comp_y + 3.81
            pwr_y = _snap_grid(pin_to_pwr_y + 2.54)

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
        if abs(py - pin_to_chip_y) > 0.01:
            snippets.append(f'  (wire (pts (xy {px} {py}) (xy {comp_x} {py})) (uuid "{uuid.uuid4()}"))')
            snippets.append(f'  (wire (pts (xy {comp_x} {py}) (xy {comp_x} {pin_to_chip_y})) (uuid "{uuid.uuid4()}"))')
        else:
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

    if mode == "clipboard":
        # KiCad's Paste parses the clipboard in "copyable only" mode: bare forms, exactly what KiCad's
        # own Copy writes: (lib_symbols ...) then the items. A (kicad_sch ...) wrapper or (paper ...) is a
        # parse error and KiCad then pastes the whole text as a Text object.
        doc = _ensure_lib_symbols("(lib_symbols)\n", needed_libs) + "\n".join(snippets) + "\n"
        ok, why = validate_clipboard_payload(doc)
        return ApplyResult(
            applied=False,
            new_refs=new_refs,
            backup_path=None,
            diff_text=diff,
            message=(
                f"{new_ref} ({val}) ready to paste at {chip_ref}.{pin}" if ok
                else f"Can't build a valid KiCad paste for {label}: {why}"
            ),
            clipboard_text=doc if ok else None,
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


def build_kicad_clipboard_snippet(label: str) -> str:
    """Build a bare-forms KiCad clipboard payload for one part (no position/wires), pasteable with Ctrl+V."""
    parts_lbl = label.split(":")
    family = parts_lbl[0]
    cfg = _load_footprints_cfg()
    fp = cfg.get("footprints", {}).get(family, "")
    val = cfg.get("modal_values", {}).get(label) or {
        "resistor": "10k",
        "capacitor": "100nF",
        "inductor": "10uH",
        "ferrite": "FB",
        "led": "LED",
        "diode": "1N4148",
        "tvs_esd": "PESD5V0",
        "switch": "SW_Push",
        "crystal": "16MHz",
        "transistor": "2N3904",
        "connector": "Conn_01x02",
    }.get(family, family)
    lib_map = {
        "resistor": ("Device", "R", "R?"),
        "capacitor": ("Device", "C", "C?"),
        "inductor": ("Device", "L", "L?"),
        "ferrite": ("Device", "L", "FB?"),
        "led": ("Device", "LED", "D?"),
        "diode": ("Device", "D", "D?"),
        "tvs_esd": ("Device", "D", "D?"),
        "switch": ("Switch", "SW_Push", "SW?"),
        "crystal": ("Device", "Crystal", "Y?"),
        "transistor": ("Device", "Q_NPN", "Q?"),
        "connector": ("Connector_Generic", "Conn_01x02", "J?"),
    }
    lib_prefix, sym_name, ref_tpl = lib_map.get(family, ("Device", family, "U?"))
    if family not in lib_map and KICAD_SYM_DIR.exists():
        needle = f'(symbol "{family}"'
        for sym_file in sorted(KICAD_SYM_DIR.glob("*.kicad_sym")):
            if needle in sym_file.read_text(encoding="utf-8", errors="ignore"):
                lib_prefix, sym_name, ref_tpl = sym_file.stem, family, "U?"
                break

    symbol = (
        f'(symbol (lib_id "{lib_prefix}:{sym_name}") (at 0 0 0) (unit 1)\n'
        "  (in_bom yes) (on_board yes) (dnp no)\n"
        f'  (uuid "{uuid.uuid4()}")\n'
        f'  (property "Reference" "{ref_tpl}" (at 2.54 -1.27 0) (effects (font (size 1.27 1.27)) (justify left)))\n'
        f'  (property "Value" "{val}" (at 2.54 1.27 0) (effects (font (size 1.27 1.27)) (justify left)))\n'
        f'  (property "Footprint" "{fp}" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))\n'
        ")\n"
    )
    lib_file = KICAD_SYM_DIR / f"{lib_prefix}.kicad_sym"
    # bare forms (lib_symbols + symbol), like KiCad's own Copy: no (kicad_sch ...) wrapper
    return _ensure_lib_symbols("(lib_symbols)\n", [(lib_prefix, sym_name, lib_file)]) + symbol

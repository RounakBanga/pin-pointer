#!/usr/bin/env python3
"""A sheet holding one bare anchor chip, from KiCad's own symbol libraries.

usage: make_sheet.py OUT.kicad_sch [ESP32|STM32|ATMEGA|RP2040|AMS1117]
"""
import re
import sys
import uuid
from pathlib import Path

CHIPS = {"ESP32": ("RF_Module", "ESP32-WROOM-32", "A4"), "STM32": ("MCU_ST_STM32F1", "STM32F103C8Tx", "A3"),
         "ATMEGA": ("MCU_Microchip_ATmega", "ATmega328P-P", "A3"), "RP2040": ("MCU_RaspberryPi", "RP2040", "A3"),
         "AMS1117": ("Regulator_Linear", "AMS1117-3.3", "A4")}
CENTRE = {"A4": (147.32, 104.14), "A3": (210.82, 147.32)}


def block(text: str, start: int) -> str:
    depth, i, quoted = 0, start, False
    while i < len(text):
        c = text[i]
        if quoted:
            if c == "\\":
                i += 1
            elif c == '"':
                quoted = False
        elif c == '"':
            quoted = True
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
        i += 1
    raise ValueError("unbalanced")


def symbol(library: str, name: str) -> str:
    """The library symbol, flattened when it only extends another one (as KiCad embeds it in a sheet)."""
    base = Path("/usr/share/kicad/symbols") / f"{library}.kicad_sym"
    if base.exists():
        lib = base.read_text()
    else:                                                        # KiCad 10 also ships libraries as directories
        lib = "".join(p.read_text() for p in (base.parent / f"{library}.kicad_symdir").glob("*.kicad_sym"))
    sym = block(lib, lib.index(f'(symbol "{name}"\n'))
    parent = re.search(r'\(extends "([^"]+)"\)', sym)
    if parent:
        sym = block(lib, lib.index(f'(symbol "{parent[1]}"\n')).replace(f'"{parent[1]}', f'"{name}')
    return sym.replace(f'(symbol "{name}"', f'(symbol "{library}:{name}"', 1)


def main(out: str, chip: str = "ESP32"):
    library, name, paper = CHIPS[chip]
    sym = symbol(library, name)
    root, part = str(uuid.uuid4()), str(uuid.uuid4())
    x, y = CENTRE[paper]
    numbers = dict.fromkeys(re.findall(r'\(number "(\w+)"', sym))
    pins = " ".join(f'(pin "{p}" (uuid "{uuid.uuid4()}"))' for p in numbers)
    ys = [float(v) for v in re.findall(r"\(at -?[\d.]+ (-?[\d.]+) \d+\)\s*\(length", sym)]
    top = y - max(ys, default=25.4)
    Path(out).write_text(f'''(kicad_sch
 (version 20250114)
 (generator "eeschema")
 (generator_version "9.0")
 (uuid "{root}")
 (paper "{paper}")
 (lib_symbols {sym})
 (symbol (lib_id "{library}:{name}") (at {x} {y} 0) (unit 1) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)
  (uuid "{part}")
  (property "Reference" "U1" (at {x - 12.7} {top - 3.81} 0) (effects (font (size 1.27 1.27)) (justify left)))
  (property "Value" "{name}" (at {x + 2.54} {top - 3.81} 0) (effects (font (size 1.27 1.27)) (justify left)))
  (property "Footprint" "" (at {x} {y} 0) (effects (font (size 1.27 1.27)) (hide yes)))
  {pins}
  (instances (project "demo" (path "/{root}" (reference "U1") (unit 1)))))
 (sheet_instances (path "/" (page "1")))
)
''')


if __name__ == "__main__":
    main(*sys.argv[1:])

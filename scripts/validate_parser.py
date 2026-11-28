#!/usr/bin/env python3
"""
Spot-check our pure-Python parser (Route B) against kicad-cli netlist export (Route A)
on a sample of real .kicad_sch files.
"""
from __future__ import annotations

import glob
import subprocess
import tempfile
from pathlib import Path

from pinpointer.parse import parse_schematic
from pinpointer.parse.sexpr import find_all, parse_sexpr


def kicad_cli_nets(sch_path: Path) -> dict[str, set[tuple[str, str]]] | None:
    """Run kicad-cli sch export netlist and extract net -> {(ref, pin_num)}."""
    with tempfile.TemporaryDirectory() as tmp:
        out_net = Path(tmp) / "out.net"
        res = subprocess.run(
            ["kicad-cli", "sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(out_net), str(sch_path)],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if res.returncode != 0 or not out_net.exists():
            return None
        sexpr = parse_sexpr(out_net.read_text(errors="replace"))
        nets: dict[str, set[tuple[str, str]]] = {}
        for net_expr in find_all(sexpr, "net"):
            name = ""
            nodes: set[tuple[str, str]] = set()
            for item in net_expr:
                if isinstance(item, list) and len(item) >= 2:
                    if item[0] == "name":
                        name = str(item[1])
                    elif item[0] == "node":
                        ref, pin = "", ""
                        for sub in item:
                            if isinstance(sub, list) and len(sub) >= 2:
                                if sub[0] == "ref":
                                    ref = str(sub[1])
                                elif sub[0] == "pin":
                                    pin = str(sub[1])
                        if ref and pin and not ref.startswith("#"):
                            nodes.add((ref, pin))
            if len(nodes) >= 2:
                nets[name] = nodes
        return nets


def route_b_nets(sch_path: Path) -> list[set[tuple[str, str]]]:
    d = parse_schematic(sch_path.read_text(errors="replace"), file_name=sch_path.name)
    part_by_id = {p.part_id: p for p in d.parts}
    net_groups: dict[str, set[tuple[str, str]]] = {}
    for pin in d.pins:
        p = part_by_id.get(pin.part_id)
        if not p or p.is_power or p.ref.startswith("#"):
            continue
        nid = d.pin_net.get(pin.pin_id)
        if nid:
            net_groups.setdefault(nid, set()).add((p.ref, pin.number))
    return [g for g in net_groups.values() if len(g) >= 2]


def main():
    files = sorted(glob.glob("data/raw/*.kicad_sch"))[:30]
    checked = 0
    total_nets_a = 0
    matched_nets = 0

    for f in files:
        p = Path(f)
        nets_a = kicad_cli_nets(p)
        if not nets_a:
            continue
        checked += 1
        sets_b = route_b_nets(p)
        for na_nodes in nets_a.values():
            total_nets_a += 1
            if na_nodes in sets_b:
                matched_nets += 1

    rate = matched_nets / max(1, total_nets_a)
    print(f"Validated {checked} files: {matched_nets}/{total_nets_a} multi-pin nets exact-matched ({rate:.1%})")


if __name__ == "__main__":
    main()

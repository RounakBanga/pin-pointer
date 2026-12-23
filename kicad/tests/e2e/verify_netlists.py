#!/usr/bin/env python3
"""Check every saved placement of virtual_matrix.py against KiCad's own netlist.

  verify_netlists.py SAVED_DIR          (the p6_saved/ directory of a matrix run)

For each placed sheet, compared with the same sheet before placing:
  * no existing net was split or lost a pin,
  * no two existing nets were merged,
  * the new part sits on the net of the pin it was placed for.
"""
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

KICAD_BUILD = Path(os.environ.get("KICAD_BUILD", Path.home() / "src" / "kicad-build"))
NAME = re.compile(r"(?P<sheet>.+)__(?P<ref>[^_]+)_(?P<pin>.+)_r(?P<rank>\d)\.kicad_sch")


def netlist(sheet: Path) -> list[frozenset]:
    """Nets as sets of (reference, pin number); power symbols and flags do not appear as nodes."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "n.net"
        env = dict(os.environ, KICAD_RUN_FROM_BUILD_DIR="1", KICAD_CONFIG_HOME=str(Path(tmp) / "cfg"))
        env.pop("DISPLAY", None)
        cmd = [str(KICAD_BUILD / "kicad" / "kicad-cli"), "sch", "export", "netlist", "-o", str(out), str(sheet)]
        for attempt in (1, 2, 3):                                 # retried: this has crashed once on a sound file
            try:
                subprocess.run(cmd, check=True, capture_output=True, env=env, timeout=180)
                break
            except subprocess.CalledProcessError:
                if attempt == 3:
                    raise
        text = out.read_text()
    nets = []
    for block in re.split(r"\n\s*\(net\b", text)[1:]:
        nodes = re.findall(r'\(node\s*\(ref "([^"]+)"\)\s*\(pin "([^"]+)"', block)
        nets.append(frozenset(nodes))
    return nets


def check(before: list[frozenset], after: list[frozenset], ref: str, pin: str) -> list[str]:
    problems = []
    old_refs = {r for net in before for r, _ in net}
    where = {node: i for i, net in enumerate(after) for node in net}
    used: dict[int, frozenset] = {}
    for net in before:
        if len(net) < 2:                                          # a lone pin may gain the new part
            continue
        hit = {where.get(node) for node in net}
        if len(hit) != 1 or None in hit:
            problems.append(f"net split: {sorted(net)[:4]}")
            continue
        i = hit.pop()
        if i in used:
            problems.append(f"nets merged: {sorted(net)[:3]} with {sorted(used[i])[:3]}")
        used[i] = net
    target = where.get((ref, pin))
    if target is None:
        problems.append("the target pin is on no net")
    else:
        for net in before:
            if (ref, pin) not in net and net and len(net) >= 2 and where.get(next(iter(net))) == target:
                problems.append(f"target joined a foreign net: {sorted(net)[:4]}")
        if not any(r not in old_refs for r, _ in after[target]):
            problems.append("no new part on the target pin's net")
    return problems


def main(saved: str) -> int:
    base: dict[str, list[frozenset]] = {}
    bad = total = 0
    for placed in sorted(Path(saved).glob("*.kicad_sch")):
        m = NAME.fullmatch(placed.name)
        if not m:
            continue
        sheet = m["sheet"]
        if sheet not in base:
            base[sheet] = netlist(placed.with_name(f"{sheet}__base.kicad_sch"))
        total += 1
        problems = check(base[sheet], netlist(placed), m["ref"], m["pin"])
        if problems:
            bad += 1
            print(f"{placed.name}: {'; '.join(problems)}")
    print(f"{total} placements checked, {bad} with problems")
    return 1 if bad or not total else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))

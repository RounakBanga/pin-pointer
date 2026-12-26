#!/usr/bin/env python3
"""One click on a bare chip, checked against KiCad's own netlist, for all five chips.  Virtual display only.

  headless/display.sh &                 the invisible display (stop it with: headless/display.sh stop)
  essentials_check.py OUT_DIR [CHIP...]

Needs the built editor (KICAD_BUILD, default ~/src/kicad-build), gnome-shell, Xephyr, xdotool, ImageMagick, and a KiCad
settings folder from a first run (PP_KICAD_CONFIG).

For each chip: open a bare sheet, hover a pin, click "Wire the essentials", save; export the netlist and check every
entry of knowledge/chips (the right number of parts on the right pin, their other side on GND or the rail); then one
Undo, save, and check that the netlist is the bare one again.
"""
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE / "headless"))
sys.path.insert(0, str(ROOT / "src"))

import driver as d  # noqa: E402  (refuses the real display)
from make_sheet import CHIPS  # noqa: E402

from pinpointer.normalize.anchors import AnchorRegistry  # noqa: E402

KEYS = {"ESP32": ("ESP32-WROOM-32", "esp32"), "STM32": ("STM32F103", "stm32f1"), "ATMEGA": ("ATmega328P", "atmega328p"),
        "RP2040": ("RP2040", "rp2040"), "AMS1117": ("AMS1117", "ams1117")}
KICAD_BUILD = Path(os.environ.get("KICAD_BUILD", Path.home() / "src" / "kicad-build"))


def netlist(sheet: Path, work: Path):
    """[(net name, [(ref, pin, pin function)])], {ref: value}"""
    out = work / "n.net"
    env = dict(os.environ, KICAD_RUN_FROM_BUILD_DIR="1", KICAD_CONFIG_HOME=str(work / "clicfg"))
    env.pop("DISPLAY", None)
    for attempt in (1, 2, 3):
        out.unlink(missing_ok=True)
        subprocess.run([str(KICAD_BUILD / "kicad" / "kicad-cli"), "sch", "export", "netlist", "-o", str(out), str(sheet)],
                       capture_output=True, env=env, timeout=180)
        if out.exists():
            break
    text = out.read_text()
    values = dict(re.findall(r'\(comp\s*\(ref "([^"]+)"\)\s*\(value "([^"]*)"\)', text))
    nets = []
    for block in re.split(r"\n\s*\(net\b", text)[1:]:
        name = re.search(r'\(name "([^"]*)"', block).group(1)
        nodes = re.findall(r'\(node\s*\(ref "([^"]+)"\)\s*\(pin "([^"]+)"\)(?:\s*\(pinfunction "([^"]*)")?', block)
        nets.append((name, nodes))
    return nets, values


def judge(chip: str, nets, values, pin_positions) -> list[str]:
    """Every essential of the knowledge file, checked on the netlist."""
    chip_key, file = KEYS[chip]
    anchors = AnchorRegistry(ROOT / "configs" / "anchors.yaml")
    essentials = yaml.safe_load((ROOT / "knowledge" / "chips" / f"{file}.yaml").read_text())["essentials"]
    net_of = {(r, p): (name, nodes) for name, nodes in nets for r, p, _ in nodes}
    problems = []
    wanted: dict[str, Counter] = {}                              # pin number -> values expected beside it
    for item in essentials:
        numbers = [n for n, (name, key) in pin_positions.items() if key in item["pins"] or name in item["pins"]]
        if not numbers:
            continue
        if "power" in item:
            for n in numbers:
                if not net_of.get(("U1", n), ("", []))[0].endswith(item["power"]):
                    problems.append(f"pin {n}: not on {item['power']}")
            continue
        for n in numbers if item.get("per_pin") else numbers[:1]:
            wanted.setdefault(n, Counter())[(str(item["value"]), item["label"], item.get("rail", ""))] += 1
    for n, parts in wanted.items():
        name, nodes = net_of.get(("U1", n), ("", []))
        have = Counter(values.get(r, "") for r, _, _ in nodes if r != "U1")
        for (value, label, rail), count in parts.items():
            if have[value] < count:
                problems.append(f"pin {n} ({pin_positions[n][1]}): {value} missing, net has {dict(have)}")
                continue
            for r, p, _ in nodes:
                if r == "U1" or values.get(r) != value:
                    continue
                other = [net_of[k][0] for k in net_of if k[0] == r and k[1] != p]
                want = rail if ":pullup" in label else "GND"
                if not other or not other[0].endswith(want):
                    problems.append(f"{r} ({value}) on pin {n}: other side on {other}, expected {want}")
            if rail and ":pullup" not in label and not name.endswith(rail):
                problems.append(f"pin {n}: net is {name}, expected {rail}")
    chip_pins = Counter()
    for name, nodes in nets:
        pins = sorted({anchors.canonicalize_pin(chip_key, f or "") for r, p, f in nodes if r == "U1"})
        chip_pins[name] = len(pins)
        if len(pins) > 1 and not name.endswith(("GND", "+3V3", "VCC", "+1V1")):
            problems.append(f"net {name} joins chip pins {pins}")
    return problems


def pins_of(sheet: Path, chip: str) -> dict[str, tuple[str, str]]:
    """pin number -> (symbol pin name, canonical key), one pin per connection point."""
    from pinpointer.parse.kicad_parser import parse_schematic

    anchors = AnchorRegistry(ROOT / "configs" / "anchors.yaml")
    design = parse_schematic(sheet.read_text(), file_name=sheet.name)
    seen, out = set(), {}
    for p in sorted(design.pins, key=lambda p: (getattr(p, "hidden", False), p.number)):
        if (p.x, p.y) in seen:
            continue
        seen.add((p.x, p.y))
        out[p.number] = (p.name, anchors.canonicalize_pin(KEYS[chip][0], p.name, p.number))
    return out


def run(chip: str, out_dir: Path) -> dict:
    work = out_dir / chip
    d.W.mkdir(parents=True, exist_ok=True)
    d.start(zoom_clicks=2, chip=chip, frame=False)
    sheet = d.W / "demo" / "demo.kicad_sch"
    work.mkdir(parents=True, exist_ok=True)
    bare_nets, _ = netlist(sheet, work)
    pins = pins_of(sheet, chip)
    d.reset_panel()
    from pinpointer.parse.kicad_parser import parse_schematic
    design = parse_schematic(sheet.read_text(), file_name=sheet.name)
    at = d.mapping()
    offered = None
    for p in design.pins:                                        # hover pins until the offer appears
        d.park()
        d.x("mousemove", *at(p.x, p.y))
        time.sleep(1.0)
        offered = d.trace(r"essentials offered \d+ at \d+,\d+")
        if offered:
            break
    if not offered:
        return {"chip": chip, "problems": ["no essentials offered"]}
    count, bx, by = map(int, re.findall(r"\d+", offered[-1])[:3])
    d.park()
    d.grab(work / "1_offer.png")
    d.x("mousemove", bx * 2, by * 2)                             # the panel reports logical pixels; the display is 2x
    time.sleep(0.4)
    d.x("click", 1)
    time.sleep(4)
    d.park()
    d.grab(work / "2_done.png")
    result = {"chip": chip, "offered": count, "done": d.trace(r"essentials: \d+ added, \d+ failed")[-1:],
              "failed": d.trace(r"essential not placed.*")}
    d.x("mousemove", 900, 1150)
    d.x("key", "ctrl+s")
    time.sleep(2.5)
    nets, values = netlist(sheet, work)
    (work / "after.kicad_sch").write_text(sheet.read_text())
    result["problems"] = judge(chip, nets, values, pins)
    result["parts"] = sorted(f"{r}={v}" for r, v in values.items() if r != "U1")
    d.x("mousemove", 900, 700)
    d.x("key", "ctrl+z")
    time.sleep(2)
    d.x("key", "ctrl+s")
    time.sleep(2.5)
    d.grab(work / "3_undone.png")
    undone, undone_values = netlist(sheet, work)
    result["one_undo_restores"] = sorted(map(repr, undone)) == sorted(map(repr, bare_nets)) and set(undone_values) == {"U1"}
    return result


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    results = []
    for chip in sys.argv[2:] or list(CHIPS):
        results.append(run(chip, out))
        print(json.dumps(results[-1], ensure_ascii=False), flush=True)
    d.close()
    sys.exit(0 if all(not r["problems"] and r.get("one_undo_restores") for r in results) else 1)

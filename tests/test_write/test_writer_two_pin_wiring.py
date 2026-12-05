"""Two-pin parts of every family must come out wired to the chip pin, as seen by KiCad's own netlist."""
import shutil
import subprocess
from pathlib import Path

import pytest

from pinpointer.kicad.writer import apply_suggestion
from pinpointer.parse import parse_schematic
from pinpointer.parse.sexpr import find_all, parse_sexpr

DEMO = Path(__file__).resolve().parents[2] / "demo" / "esp32_wroom_32_67c7c4b729df48c2.kicad_sch"
pytestmark = pytest.mark.skipif(shutil.which("kicad-cli") is None or not DEMO.exists(), reason="needs kicad-cli and the demo")


def nets_of(sch: Path, out: Path):
    subprocess.run(["kicad-cli", "sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(out), str(sch)],
                   check=True, capture_output=True)
    result = []
    for net in find_all(parse_sexpr(out.read_text()), "net"):
        nodes = set()
        for item in net:
            if isinstance(item, list) and item and item[0] == "node":
                ref = pin = ""
                for sub in item:
                    if isinstance(sub, list) and len(sub) >= 2:
                        if sub[0] == "ref":
                            ref = str(sub[1])
                        elif sub[0] == "pin":
                            pin = str(sub[1])
                nodes.add((ref, pin))
        result.append(nodes)
    return result


@pytest.mark.parametrize("label,family", [
    ("led:indicator", "led"), ("diode:esd_protection", "diode"), ("diode:clamp", "diode"),
    ("tvs_esd:esd_protection", "tvs_esd"), ("fuse:other", "fuse"), ("resistor:pullup:4.7k-10k", "resistor"),
])
def test_new_part_is_wired_to_the_chip_pin(tmp_path, label, family):
    work = tmp_path / DEMO.name
    shutil.copy(DEMO, work)
    for sub in DEMO.parent.glob("*.kicad_sch"):
        shutil.copy(sub, tmp_path / sub.name)
    design = parse_schematic(work.read_text(), file_name=work.name)
    chip = next(p for p in design.parts if p.ref == "U5")
    pin = next(p for p in design.pins if p.part_id == chip.part_id and p.number == "3")
    result = apply_suggestion(work, "U5", pin.number, label)
    assert result.applied, result.message
    new_ref = result.new_refs[0]
    nets = nets_of(work, tmp_path / "o.net")
    assert any(("U5", "3") in n and any(r == new_ref for r, _ in n) for n in nets), \
        f"{new_ref} is not on the net of U5.3 for {label}"

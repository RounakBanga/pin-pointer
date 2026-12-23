"""The rules applied around the ranker: pin-name aliases, flash pins, second pull resistors, unplaceable parts."""
from pathlib import Path

import pytest

from pinpointer.omission.detector import detect_omissions
from pinpointer.rules.engine import RulesEngine
from pinpointer.rules.repeat import demote_repeated_pulls, demote_unplaceable

ROOT = Path(__file__).resolve().parents[2]
ESP = "ESP32-WROOM-32"


@pytest.fixture(scope="module")
def rules():
    return RulesEngine(ROOT / "knowledge" / "chips")


def cands(*labels):
    return [{"label": x} for x in labels]


def labels(items):
    return [c["label"] for c in items]


@pytest.mark.parametrize("pin", ["SCK/CLK", "SDO/SD0", "SDI/SD1", "SHD/SD2", "SWP/SD3", "SCS/CMD", "GPIO6", "CLK", "SD0"])
def test_flash_pins_are_refused_under_every_symbol_name(rules, pin):
    assert rules.filter_and_annotate(ESP, pin, cands("connector:header_breakout", "resistor:pullup:4.7k-10k")) == []
    assert rules.pin_warnings(ESP, pin), pin


def test_ordinary_pin_has_no_pin_warning(rules):
    assert rules.pin_warnings(ESP, "GPIO21") == []
    assert rules.filter_and_annotate(ESP, "GPIO21", cands("connector:header_breakout"))


@pytest.mark.parametrize("supply", ["VDD", "3V3"])
def test_decoupling_warning_clears_under_either_supply_pin_name(rules, supply):
    def supply_flags(attachments):
        return [f for f in detect_omissions(ESP, "U1", attachments, rules_engine=rules)
                if "decoupling" in f["description"]]

    assert supply_flags({}), "a bare chip is warned"
    assert not supply_flags({supply: ["capacitor:bypass_to_gnd:100nF-1µF"]})


def test_second_pull_up_goes_last_and_other_direction_stays():
    ranked = cands("resistor:pullup:4.7k-10k", "capacitor:bypass_to_gnd:100nF-1µF", "resistor:pulldown:10k-100k",
                   "resistor:pullup:1k-4.7k")
    out = demote_repeated_pulls(ranked, ["reset_enable"], ["resistor:pullup:4.7k-10k"], "EN")
    assert labels(out) == ["capacitor:bypass_to_gnd:100nF-1µF", "resistor:pulldown:10k-100k",
                           "resistor:pullup:4.7k-10k", "resistor:pullup:1k-4.7k"]


@pytest.mark.parametrize(("functions", "pin"), [(["power_out"], "3V3"), (["unspecified"], "IOVDD"), (["ground"], "GND")])
def test_supply_pins_keep_their_order(functions, pin):
    ranked = cands("resistor:pullup:4.7k-10k", "connector:header_breakout")
    assert demote_repeated_pulls(ranked, functions, ["resistor:pullup:4.7k-10k"], pin) == ranked


def test_nothing_changes_on_a_bare_net():
    ranked = cands("resistor:pullup:4.7k-10k", "switch:user_button")
    assert demote_repeated_pulls(ranked, ["gpio"], [], "GPIO4") == ranked


def test_unplaceable_parts_go_last_in_their_own_order():
    ranked = cands("other:other", "connector:header_breakout", "~:peripheral", "XIAO-ESP32-C6:peripheral", "led:indicator")
    assert labels(demote_unplaceable(ranked)) == ["connector:header_breakout", "XIAO-ESP32-C6:peripheral",
                                                  "led:indicator", "other:other", "~:peripheral"]

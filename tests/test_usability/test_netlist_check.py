"""The netlist checker of the placement matrix must fail on the faults it exists to find."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "verify_netlists", Path(__file__).resolve().parents[2] / "kicad" / "tests" / "e2e" / "verify_netlists.py")
vn = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vn)

A = frozenset({("U1", "3"), ("R7", "1")})
B = frozenset({("U1", "4"), ("C2", "1")})


def test_clean_placement_passes():
    assert vn.check([A, B], [A | {("R9", "1")}, B, frozenset({("R9", "2")})], "U1", "3") == []


def test_merged_split_and_missed_nets_are_reported():
    assert any("merged" in p for p in vn.check([A, B], [A | B | {("R9", "1")}], "U1", "3"))
    assert any("split" in p for p in vn.check([A, B], [frozenset({("U1", "3")}), frozenset({("R7", "1")}), B], "U1", "3"))
    assert any("no new part" in p for p in vn.check([A, B], [A, B, frozenset({("R9", "1")})], "U1", "3"))

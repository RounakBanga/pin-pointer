"""The evaluation harness is checked against hand-computed answers on tiny synthetic data."""
import numpy as np

from pinpointer.eval import suite


def ev(design, group, pin, label, etype="input", chip="C", atts=0, ref="U1"):
    return {"design_uid": design, "group_id": group, "chip_key": chip, "chip_ref": ref, "pin_key": pin, "label": label,
            "pin_etype": etype, "net_attachments": [{}] * atts}


def test_label_levels():
    assert suite.label_at_level("capacitor:bypass_to_gnd:100nF-1µF", "full") == "capacitor:bypass_to_gnd:100nF-1µF"
    assert suite.label_at_level("capacitor:bypass_to_gnd:100nF-1µF", "family_role") == "capacitor:bypass_to_gnd"
    assert suite.label_at_level("capacitor:bypass_to_gnd:100nF-1µF", "family") == "capacitor"
    assert suite.label_at_level("CH340C:peripheral", "family_role") == "CH340C:peripheral"


def test_topk_counts_distinct_coarse_labels():
    ranked = ["resistor:pullup:1k", "resistor:pullup:10k", "resistor:series:100", "capacitor:bypass:1u"]
    assert not suite.topk_hit(ranked, "resistor:series:100", 2, "full")   # rank 3 at the full level: not in the top 2
    assert suite.topk_hit(ranked, "resistor:series:100", 3, "full")
    # at family_role the two pull-ups are one label, so series is the 2nd distinct label
    assert suite.topk_hit(ranked, "resistor:series:100", 2, "family_role")
    assert suite.topk_hit(ranked, "capacitor:x:y", 2, "family")


def test_dedup_counts_a_design_once():
    events = [ev("d1", "g1", "VDD", "cap"), ev("d1", "g1", "VDD", "cap"), ev("d1", "g1", "VDD", "cap"), ev("d2", "g2", "VDD", "cap")]
    assert suite.dedup_mask(events).tolist() == [1, 0, 0, 1]


def test_weighting_changes_the_answer():
    # d1 has the common label three times, d2 has a rare one once; a frequency table predicting "cap" wins 3 of 4 events
    # but only 1 of 2 distinct tuples.
    events = [ev("d1", "g1", "VDD", "cap")] * 3 + [ev("d2", "g2", "VDD", "led")]
    res = suite.evaluate({"always_cap": lambda e: ["cap"]}, events, n_boot=200)
    r = res["systems"]["always_cap"]
    assert abs(r["event"]["all"]["full"][1][0] - 0.75) < 1e-9
    assert abs(r["design"]["all"]["full"][1][0] - 0.5) < 1e-9


def test_slices_and_macro():
    events = [ev("d1", "g1", "VDD", "cap", etype="power_in"), ev("d1", "g1", "IO1", "led", atts=1),
              ev("d2", "g2", "IO1", "led", atts=0), ev("d2", "g2", "IO2", "sw", atts=0)]
    res = suite.evaluate({"s": lambda e: ["led"]}, events, n_boot=200)
    r = res["systems"]["s"]["event"]
    assert r["power_pins"]["full"][1][0] == 0.0          # the one power event is wrong
    assert abs(r["signal_pins"]["full"][1][0] - 2 / 3) < 1e-9
    assert r["net_loaded"]["full"][1][0] == 1.0
    # macro: pins VDD 0/1, IO1 2/2, IO2 0/1 -> (0 + 1 + 0) / 3
    assert abs(res["macro"]["s"]["full"][1][0] - 1 / 3) < 1e-9


def test_interval_contains_the_point_and_paired_gain_is_exact():
    rng = np.random.default_rng(0)
    events = [ev(f"d{i}", f"g{i % 40}", "P", "a" if rng.random() < 0.6 else "b") for i in range(400)]
    res = suite.evaluate({"a": lambda e: ["a"], "b": lambda e: ["b"]}, events, n_boot=300)
    p, lo, hi = res["systems"]["a"]["event"]["all"]["full"][1]
    assert lo <= p <= hi and hi - lo < 0.2
    gain = suite.paired_difference(res, "a", "b", "event", "all", "full", 1)
    pa = res["systems"]["a"]["event"]["all"]["full"][1][0]
    pb = res["systems"]["b"]["event"]["all"]["full"][1][0]
    assert abs(gain[0] - (pa - pb)) < 1e-9 and gain[1] <= gain[0] <= gain[2]


def test_decision_rule():
    rng = np.random.default_rng(1)
    events = []
    for i in range(600):          # a candidate that is right 70 % of the time vs a baseline right 50 % of the time
        events.append(ev(f"d{i}", f"g{i % 60}", f"P{i % 5}", "a"))
    flip = rng.random(600)
    base = {"base": lambda e: ["a"] if hash(e["design_uid"]) % 2 == 0 else ["b"]}
    res = suite.evaluate({**base, "cand": lambda e: ["a"], "weak": lambda e: ["b", "a"]}, events, n_boot=300)
    out = suite.decide(res, "cand", ["base"])
    assert out["pass"] and out["best_simple"] == "base"
    assert not suite.decide(res, "base", ["cand"])["pass"]
    del flip

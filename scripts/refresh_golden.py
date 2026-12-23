#!/usr/bin/env python3
"""
Bring the native engine's fixtures up to date after a change of rules (not of model):

  * the "rules" and "filters" sections of the v2 bundle are rewritten from knowledge/chips/ and configs/ (its model is
    untouched), so that it matches what the Python reference reads;
  * tests/golden_v3/cases.ndjson keeps its queries and gets new expectations from the Python reference, plus hand-written
    queries for the situations the random ones miss (flash pins, a second pull resistor, the six-part threshold).

The v2 golden vectors come from scripts/make_golden.py and the model bundle of the editor from export_context_model.py.
"""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from make_corpus_sweep_v3 import make_engine  # noqa: E402

from pinpointer.export.export_model import _filters, _rules  # noqa: E402
from pinpointer.normalize.anchors import AnchorRegistry  # noqa: E402

CASES = ROOT / "kicad" / "engine" / "tests" / "golden_v3" / "cases.ndjson"
FAMILIES = {"ESP32-WROOM-32": "ESP32", "STM32F103": "STM32F1", "RP2040": "RP2040", "ATmega328P": "ATmega328P"}
PULL_UP = "resistor:pullup:4.7k-10k"
CAP = "capacitor:bypass_to_gnd:100nF-1µF"


def expectation(engine, query: dict, uid: str) -> dict:
    design = types.SimpleNamespace(design_uid=uid, file_name=query["file_name"], hints=query["hints"])
    chip = {"chip_ref": query["chip_ref"], "chip_key": query["chip_key"], "chip_family": query["chip_family"],
            "attachments_by_pin": query["attachments_by_pin"], "board_parts": query["board_parts"], "hints": query["hints"],
            "context_parts": {f"P{i}": p for i, p in enumerate(query["chip_parts"])}}
    payload = engine.suggest_for_pin(design, {query["chip_ref"]: chip}, query["chip_ref"], query["pin_key"])
    return {"abstain": payload["abstain"], "top3": payload["top3"], "flags": payload["flags"], "pin": payload["target"]["pin"]}


def handwritten(anchors: AnchorRegistry) -> list[dict]:
    def q(chip, pin, on_pin=(), others=0):
        parts = [{"label": x, "pins": [pin], "funcs": anchors.get_pin_functions(chip, pin)[:1]} for x in on_pin]
        parts += [{"label": CAP, "pins": [f"GPIO{i}"], "funcs": ["gpio"]} for i in range(others)]
        return {"chip_ref": "U1", "chip_key": chip, "chip_family": FAMILIES[chip], "pin_key": pin,
                "pin_functions": anchors.get_pin_functions(chip, pin), "file_name": "hand.kicad_sch",
                "net_attachments": [{"label": x, "role": x.split(":")[1], "family": x.split(":")[0]} for x in on_pin],
                "board_parts": [{"family": p["label"].split(":")[0], "value": "", "lib_id": ""} for p in parts], "hints": [],
                "attachments_by_pin": {pin: list(on_pin)} if on_pin else {}, "chip_parts": parts}

    esp = "ESP32-WROOM-32"
    return [q(esp, "SDO/SD0"), q(esp, "SCK/CLK"), q(esp, "VDD"), q(esp, "VDD", [CAP]), q(esp, "3V3", [CAP]),
            q(esp, "EN"), q(esp, "EN", [PULL_UP]), q(esp, "EN", [PULL_UP], others=8), q(esp, "GPIO0", others=4),
            q(esp, "GPIO0", others=5), q(esp, "GPIO0", others=6), q(esp, "GPIO0", others=12), q(esp, "GPIO34"),
            q(esp, "GPIO21", [PULL_UP], others=7)]


def main():
    v2 = ROOT / "models" / "v2" / "pinpointer-model-v2.json"
    bundle = json.loads(v2.read_text(encoding="utf-8"))
    bundle["rules"] = _rules(ROOT)
    bundle["filters"] = _filters(ROOT)
    with open(v2, "w", encoding="utf-8") as f:
        json.dump(bundle, f, separators=(",", ":"), ensure_ascii=False)

    engine = make_engine()
    old = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines()]
    queries = [c["query"] for c in old if c["query"]["file_name"] != "hand.kicad_sch"]
    queries += handwritten(AnchorRegistry(ROOT / "configs" / "anchors.yaml"))
    changed = 0
    with open(CASES, "w", encoding="utf-8") as f:
        for i, query in enumerate(queries):
            expect = expectation(engine, query, f"golden{i}")
            changed += i < len(old) and [s["label"] for s in expect["top3"]] != [s["label"] for s in old[i]["expect"]["top3"]]
            f.write(json.dumps({"query": query, "expect": expect}, separators=(",", ":"), ensure_ascii=False) + "\n")
    print(f"{len(queries)} cases written, {changed} of the previous ones rank differently")


if __name__ == "__main__":
    main()

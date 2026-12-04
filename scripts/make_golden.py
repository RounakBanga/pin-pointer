#!/usr/bin/env python3
"""
Golden vectors for the native engine (kicad/engine/tests). Every expected value is produced by the Python
reference implementation, so the C++ port can be checked number for number.

Reads only the validation split (never the frozen test set).
"""
from __future__ import annotations

import json
import pickle
import random
import sys
import types
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pinpointer.features.builder import build_feature_vector  # noqa: E402
from pinpointer.features.hashed_hints import DIM, HashedHintEmbedder, embed_text  # noqa: E402
from pinpointer.normalize.anchors import AnchorRegistry  # noqa: E402
from pinpointer.normalize.values import detect_family, get_value_bucket, is_stoplist, normalize_part_key  # noqa: E402
from pinpointer.service.engine import PinPointerEngine  # noqa: E402
from pinpointer.stage2.reranker import Stage2Reranker  # noqa: E402

OUT = ROOT / "kicad" / "engine" / "tests" / "golden"
random.seed(7)


def dump(name, obj):
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / name, "w") as f:
        json.dump(obj, f, separators=(",", ":"), ensure_ascii=False)
    print(f"{name}: {(OUT / name).stat().st_size // 1024} KB", flush=True)


def main():
    val = pickle.load(open(ROOT / "data" / "processed" / "events_val.pkl", "rb"))
    sample = random.sample(val[:20000], 3000)

    # --- 1. normalisation corpus ------------------------------------------------------------
    values, keys, fams = set(), set(), set()
    for ev in sample:
        for p in ev["board_parts"]:
            values.add((p["value"], p["family"]))
            keys.add((p["lib_id"], p["value"]))
        for a in ev["net_attachments"]:
            values.add((a["value"], a["family"]))
            keys.add((a["lib_id"], a["value"]))
            fams.add((a["ref"], a["lib_id"], a["value"], a.get("keywords", "") or ""))
    edge = ["4k7", "4M7", "1M", "10K", "10kΩ", "10k 1%", "R47", "100R", "0.1uF", "100nF 16V X7R", "1µF", "1μF",
            "22pF", "4.7n", "10u", "1e3", "inf", "nan", "", " ", "abc", "100", "0", "1.", ".5", "47 kΩ", "2.2k/0.25W", "1m"]
    for v in edge:
        values.add((v, "resistor"))
        values.add((v, "capacitor"))
    dump("normalize.json", {
        "bucket": [{"value": v, "family": f, "bucket": get_value_bucket(v, f)}
                   for v, f in sorted(values) if f in ("resistor", "capacitor")],
        "part_key": [{"lib_id": lib, "value": v, "key": normalize_part_key(lib, v)} for lib, v in sorted(keys)],
        "family": [{"ref": r, "lib_id": lib, "value": v, "keywords": k, "family": detect_family(r, lib, v, k),
                    "stoplist": is_stoplist(r, detect_family(r, lib, v, k), v, k)} for r, lib, v, k in sorted(fams)][:4000],
    })

    # --- 2. anchors ---------------------------------------------------------------------------
    anchors = AnchorRegistry(ROOT / "configs" / "anchors.yaml")
    res_cases, pin_cases = [], []
    seen = set()
    for ev in sample:
        for p in ev["board_parts"]:
            k = (p["lib_id"], p["value"], p["ref"])
            if k in seen:
                continue
            seen.add(k)
            res_cases.append({"lib_id": k[0], "value": k[1], "ref": k[2], "chip": anchors.resolve_chip(*k)})
    extra = [("RF_Module:ESP32-WROOM-32", "ESP32-WROOM-32", "U5"), ("", "ESP32-WROOM-32D-N4", "U1"),
             ("MCU_RaspberryPi:RP2040", "RP2040", "U3"), ("Regulator_Linear:AMS1117-3.3", "AMS1117-3.3", "U2"),
             ("MCU_ST_STM32F1:STM32F103C8Tx", "STM32F103C8Tx", "U1"), ("Device:R", "ESP32-WROOM-32", "R7"),
             ("Device:R", "RP2040", "RP1"), ("", "", "")]
    for lib, val_, ref in extra:
        res_cases.append({"lib_id": lib, "value": val_, "ref": ref, "chip": anchors.resolve_chip(lib, val_, ref)})
    for chip_key, cfg in anchors.chips.items():
        names = list(cfg.get("pin_map", {})) + list(cfg.get("pin_functions", {})) + [
            "~{EN}", "IO25/DAC1", "GPIO25/ADC2_CH8", "TXD0", "VDD", "VSS", "GND", "3V3", "GP12", "unknown_pin", "", "42"]
        for nm in names:
            for num in ("", "7"):
                pk = anchors.canonicalize_pin(chip_key, nm, num)
                pin_cases.append({"chip": chip_key, "name": nm, "number": num, "pin_key": pk,
                                  "functions": anchors.get_pin_functions(chip_key, pk),
                                  "family": anchors.get_family(chip_key)})
    dump("anchors.json", {"resolve": res_cases, "pins": pin_cases})

    # --- 3. engine setup (v2 model: Stage 1 v1 + Stage 2 trained without hints) ------------
    eng = PinPointerEngine(ROOT)
    eng.stage1 = __import__("pickle").load(open(ROOT / "models" / "stage1.pkl", "rb"))
    s2_path = ROOT / "models" / "v2" / "stage2.pkl"
    eng.stage2 = Stage2Reranker.load(s2_path)
    eng.embedder = None
    eng.models_loaded = True

    # --- 4. stage 1 ------------------------------------------------------------------------
    s1_cases = []
    for ev in random.sample(sample, 400):
        cands = eng.stage1.predict(ev["chip_key"], ev["chip_family"], ev["pin_key"], ev["pin_functions"])
        s1_cases.append({"chip_key": ev["chip_key"], "chip_family": ev["chip_family"], "pin_key": ev["pin_key"],
                         "functions": ev["pin_functions"],
                         "expect": [{k: c[k] for k in ("label", "p_seen", "n_support", "n_denominator", "backoff_level",
                                                       "backoff_name", "rank")} for c in cands]})
    dump("stage1.json", s1_cases)

    # --- 5. full engine payloads + feature vectors -----------------------------------------
    eng_cases, feat_cases = [], []
    for i, ev in enumerate(random.sample(sample, 300)):
        labels = [a["label"] for a in ev["net_attachments"]]
        design = types.SimpleNamespace(design_uid=f"golden{i}", file_name=ev.get("file_name", "golden.kicad_sch"),
                                       hints=ev["hints"])
        chips_info = {ev["chip_ref"]: {
            "chip_ref": ev["chip_ref"], "chip_key": ev["chip_key"], "chip_family": ev["chip_family"],
            "attachments_by_pin": {ev["pin_key"]: labels}, "board_parts": ev["board_parts"], "hints": ev["hints"]}}
        payload = eng.suggest_for_pin(design, chips_info, ev["chip_ref"], ev["pin_key"])
        eng_cases.append({
            "query": {
                "chip_ref": ev["chip_ref"], "chip_key": ev["chip_key"], "chip_family": ev["chip_family"],
                "pin_key": ev["pin_key"], "pin_functions": ev["pin_functions"], "file_name": design.file_name,
                "net_attachments": [{"label": lb, "role": lb.split(":")[1] if ":" in lb else "", "family": lb.split(":")[0]}
                                    for lb in labels],
                "board_parts": [{"family": p["family"], "value": p["value"], "lib_id": p["lib_id"]}
                                for p in ev["board_parts"]],
                "hints": ev["hints"],
                "attachments_by_pin": {ev["pin_key"]: labels},
            },
            "expect": {"abstain": payload["abstain"], "top3": payload["top3"], "flags": payload["flags"],
                       "pin": payload["target"]["pin"]},
        })
        # feature vectors for the stage-2 candidates of this query
        cands = eng.stage1.predict(ev["chip_key"], ev["chip_family"], ev["pin_key"], ev["pin_functions"])
        cands = eng.rules.filter_and_annotate(ev["chip_key"], ev["pin_key"], cands)
        for c in cands[:3]:
            vec = build_feature_vector(
                stage1_candidate=c, pin_functions=ev["pin_functions"],
                net_attachments=[{"label": lb, "role": lb.split(":")[1] if ":" in lb else "", "family": lb.split(":")[0]}
                                 for lb in labels],
                board_parts=ev["board_parts"], hints=ev["hints"],
                constraint_ok=c.get("constraints", {}).get("ok", True))
            feat_cases.append({"case": i, "cand": {k: c[k] for k in ("label", "p_seen", "n_support", "backoff_level", "rank")}
                               | {"constraints_ok": c.get("constraints", {}).get("ok", True)},
                               "vec": [float(x) for x in vec]})
    dump("engine.json", eng_cases)
    dump("features.json", {"feature_names": Stage2Reranker.FEATURE_NAMES, "cases": feat_cases})

    # --- 6. booster: raw LightGBM scores for real feature rows -----------------------------
    sys.path.insert(0, str(ROOT / "scripts"))
    from train_models import build_ranking_matrix

    X, _y, _g = build_ranking_matrix(val[:3000], eng.stage1, eng.rules, embedder=None, max_events=3000)
    idx = np.random.RandomState(3).choice(len(X), size=min(1500, len(X)), replace=False)
    Xs = X[idx]
    scores = eng.stage2.model.predict(Xs)
    dump("booster.json", {"rows": [[float(v) for v in r] for r in Xs], "scores": [float(s) for s in scores]})

    # --- 7. hashed name-hint embedding (optional model feature) ------------------------------
    texts = ["", "ESP32 audio player", "esp32 AUDIO player", "Incomprehensible_Mad_RetroClock.kicad_sch", "I2S mic + DAC",
             "µC board", "Ünïcode ß 日本語 test", "a", "ab", "abc", "x" * 40, "USB-C power | LDO 3.3V", "123 456",
             "Net-(U1-Pad1)", "  spaced   out  "]
    hints_cases = [
        [{"kind": "filename", "text": "my_audio-board.kicad_sch"}, {"kind": "title", "text": "Audio Player"}],
        [{"kind": "net_label", "text": "Net-(U1-Pad3)"}, {"kind": "net_label", "text": "unconnected-(U1-Pad4)"}],
        [{"kind": "title", "text": "Same"}, {"kind": "comment", "text": "same"}, {"kind": "comment", "text": "SAME"}],
        [{"kind": "x", "text": f"label {i}"} for i in range(30)],
    ]
    emb = HashedHintEmbedder()
    dump("hashed.json", {
        "dim": DIM,
        "embed": [{"text": t, "vec": [float(x) for x in embed_text(t)]} for t in texts],
        "hints_to_text": [{"hints": h, "text": emb.hints_to_text(h)} for h in hints_cases],
    })


if __name__ == "__main__":
    main()

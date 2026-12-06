#!/usr/bin/env python3
"""
The product as the user sees it: ranking model PLUS the editor's quality filters (docs/EVAL_PROTOCOL.md, Amendment 3).

  eval_filters.py val        four policies x {candidate B, B1, S1+rules} on validation, KiCad nets; selects the policy by the
                             pre-registered rule and writes results/filters_val.json
  eval_filters.py external   scores ONLY the selected policy and `current` on the external set (KiCad nets), once
"""
from __future__ import annotations

import json
import os
import pickle
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import eval_external as ee  # noqa: E402
import eval_suite as es  # noqa: E402

from pinpointer.eval import suite  # noqa: E402
from pinpointer.eval.candidates_robust import LooIndex, LooRanker  # noqa: E402
from pinpointer.eval.systems import baseline_systems, filter_labels, stage1_systems  # noqa: E402
from pinpointer.rules.engine import RulesEngine  # noqa: E402
from pinpointer.stage1.shortlist import Stage1Model  # noqa: E402

CFG = yaml.safe_load(open(ROOT / "configs" / "suggest_filters.yaml"))
ORDER = ("current", "max2", "suppress", "none")
BUDGET = 0.02


def rankings(events, systems, split):
    out = {}
    for name, system in systems.items():
        f = es.CACHE / f"rank_{split}__{name}.pkl"
        if f.exists():
            out[name] = pickle.load(open(f, "rb"))
            continue
        out[name] = [list(system(ev))[:20] for ev in events]
        es.CACHE.mkdir(parents=True, exist_ok=True)
        pickle.dump(out[name], open(f, "wb"))
    return out


def policy_systems(events, ranks, policies):
    index = {id(ev): i for i, ev in enumerate(events)}
    systems = {}
    for sname, rl in ranks.items():
        for pol in policies:
            systems[f"{sname}|{pol}"] = (lambda ev, _rl=rl, _p=pol: filter_labels(_rl[index[id(ev)]], ev["pin_functions"], _p, CFG))
    return systems


def build(split_events, loo):
    train = es.load(ROOT / "data" / "processed" / "events_train.pkl")
    rules = RulesEngine(ROOT / "knowledge" / "chips")
    s1 = Stage1Model.load(ROOT / "models" / "stage1.pkl")
    b_dir = ROOT / "models" / "v3-context-removal"
    base = baseline_systems(train)
    st = stage1_systems(ROOT, with_stage2=False)
    return {"B1": base["B1"], "S1+rules": st["S1+rules"],
            "ctx-B": LooRanker(s1, rules, ee.Booster(b_dir / "ranker.txt"), json.loads((b_dir / "vocab.json").read_text()), LooIndex(loo))}


def f(t):
    return f"{100 * t[0]:.1f}% ({100 * t[1]:.1f}-{100 * t[2]:.1f})"


def table(res, names):
    rows = ["| system | event Top-1 | event Top-3 | design Top-3 | design Top-3 family:role |", "|---|---|---|---|---|"]
    for n in names:
        r = res["systems"][n]
        rows.append(f"| {n} | {f(r['event']['all']['full'][1])} | {f(r['event']['all']['full'][3])} | "
                    f"{f(r['design']['all']['full'][3])} | {f(r['design']['all']['family_role'][3])} |")
    return "\n".join(rows)


def run_val():
    kw = pickle.load(open(ROOT / "data" / "processed" / "kw_val.pkl", "rb"))
    events = kw["events"]
    ranks = rankings(events, build(events, kw["loo"]), "kwval")
    systems = policy_systems(events, ranks, ORDER)
    res = suite.evaluate(systems, events)
    base = res["systems"]["ctx-B|none"]["design"]["all"]["full"][3][0]
    sel = None
    for pol in ORDER:
        d = res["systems"][f"ctx-B|{pol}"]["design"]["all"]["full"][3][0]
        if base - d <= BUDGET + 1e-12:
            sel = pol
            break
    out = {"selected_policy": sel, "none_design_top3": base, "budget": BUDGET,
           "loss_vs_none": {p: base - res["systems"][f"ctx-B|{p}"]["design"]["all"]["full"][3][0] for p in ORDER}}
    for pol in ORDER:
        for other in ("B1", "S1+rules"):
            out[f"ctx-B|{pol} minus {other}|{pol}, design Top-3"] = suite.paired_difference(
                res, f"ctx-B|{pol}", f"{other}|{pol}", "design", "all", "full", 3)
        out[f"ctx-B|{pol} minus B1|none, design Top-3"] = suite.paired_difference(
            res, f"ctx-B|{pol}", "B1|none", "design", "all", "full", 3)
    (ROOT / "results" / "filters_val.json").write_text(json.dumps(out, default=float, indent=1))
    (ROOT / "results" / "filters_val.md").write_text(
        "# Product as shipped: model plus quality filters, validation, KiCad nets\n\n" + table(res, list(systems)) + "\n")
    print(table(res, list(systems)))
    print(json.dumps(out, default=float, indent=1))
    sys.stdout.flush()
    os._exit(0)


def run_external():
    sel = json.loads((ROOT / "results" / "filters_val.json").read_text())["selected_policy"]
    kw = pickle.load(open(ROOT / "data" / "processed" / "kw_external.pkl", "rb"))
    events = kw["events"]
    ranks = rankings(events, build(events, kw["loo"]), "kwext")
    pols = list(dict.fromkeys(["current", sel, "none"]))        # `none` is the unfiltered reference the claim compares with
    systems = policy_systems(events, ranks, pols)
    res = suite.evaluate(systems, events)
    out = {"selected_policy": sel}
    for pol in dict.fromkeys(["current", sel]):
        for other, opol in (("B1", pol), ("B1", "none"), ("S1+rules", pol)):
            out[f"ctx-B|{pol} minus {other}|{opol}"] = {
                w: suite.paired_difference(res, f"ctx-B|{pol}", f"{other}|{opol}", w, "all", "full", 3) for w in ("event", "design")}
    (ROOT / "results" / "filters_external.json").write_text(json.dumps(out, default=float, indent=1))
    (ROOT / "results" / "filters_external.md").write_text(
        "# Product as shipped: model plus quality filters, external, KiCad nets\n\n" + table(res, list(systems)) + "\n")
    print(table(res, list(systems)))
    print(json.dumps(out, default=float, indent=1))
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    {"val": run_val, "external": run_external}[sys.argv[1]]()

#!/usr/bin/env python3
"""
docs/EVAL_PROTOCOL.md, Amendment 5: the ranker on a sheet that is still being drawn (validation only).

  eval_sparse.py matrix-g3    training rows for G3, streamed to disk
  eval_sparse.py train-g3     retrain B's recipe with half of the events given a random subset of their context
  eval_sparse.py score        score B, freq, G1, G2, G3 and the second-pull rule; writes results/sparse_val.{md,json}
"""
from __future__ import annotations

import ctypes
import gc
import hashlib
import json
import os
import pickle
import random
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import train_candidates as tc  # noqa: E402

from pinpointer.eval import suite  # noqa: E402
from pinpointer.eval.candidates import build_vocab, context_features  # noqa: E402
from pinpointer.eval.candidates_robust import LooIndex  # noqa: E402
from pinpointer.features.builder import build_feature_vector  # noqa: E402
from pinpointer.rules.engine import RulesEngine  # noqa: E402
from pinpointer.rules.repeat import demote_repeated_pulls, demote_unplaceable  # noqa: E402
from pinpointer.stage1.shortlist import Stage1Model  # noqa: E402

KS = (0, 2, 5)
NS = (1, 3, 6, 10)
ALPHAS = (0.25, 0.33, 0.5)
G3_DIR = ROOT / "models" / "v3-context-sparse"


def digest(path: Path) -> str:
    fd = os.open(path, os.O_RDONLY)
    os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
    os.close(fd)
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(1 << 22):
            h.update(block)
    return h.hexdigest()


def load(path: Path):
    """Unpickle only after two uncached reads of the file agree (the machine this ran on once flipped single bits)."""
    if digest(path) != digest(path):
        raise OSError(f"two reads of {path} differ: check the machine's memory")
    with open(path, "rb") as f:
        return pickle.load(f)


def trim() -> None:
    gc.collect()
    ctypes.CDLL("libc.so.6").malloc_trim(0)


def slim(events: list) -> list:
    """Keep only what the features read; board part lists are shared so each design is stored once."""
    keys = ("chip_key", "chip_family", "pin_key", "pin_functions", "pin_etype", "label", "design_uid", "chip_ref",
            "attached_ref", "group_id", "hints")
    boards: dict[tuple, list] = {}
    for i, e in enumerate(events):
        k = (e["design_uid"], tuple(b["ref"] for b in e["board_parts"]))
        if k not in boards:
            boards[k] = [{"ref": b["ref"], "family": b.get("family", ""), "value": b.get("value", ""),
                          "lib_id": b.get("lib_id", "")} for b in e["board_parts"]]
        small = {x: e[x] for x in keys if x in e}
        small["board_parts"] = boards[k]
        small["net_attachments"] = e["net_attachments"][:1]        # only "is the net loaded" is used by the metrics
        events[i] = small
    trim()
    return events


def seed_of(ev: dict, salt: str) -> int:
    key = f"{salt}|{ev['design_uid']}|{ev.get('chip_ref', '')}|{ev['attached_ref']}"
    return int(hashlib.md5(key.encode()).hexdigest()[:12], 16)


def view(ev: dict, index: LooIndex, keep: int | None, rng: random.Random | None = None):
    """(chip context, pin net, board parts) the ranker may see.  keep=None: everything (complete design)."""
    parts, net, board = index.others(ev), index.net(ev), ev["board_parts"]
    if keep is None:
        return parts, net, board
    refs = sorted(parts)
    chosen = set(rng.sample(refs, min(keep, len(refs))))
    parts = {r: v for r, v in parts.items() if r in chosen}
    net = [a for a in net if a["ref"] in chosen]
    board = [b for b in board if b["ref"] in chosen or b["ref"] == ev.get("chip_ref")]
    return parts, net, board


def rows(ev, cands, parts, net, board, vocab) -> np.ndarray:
    return np.array([list(build_feature_vector(
        stage1_candidate=c, pin_functions=ev["pin_functions"], net_attachments=net, board_parts=board, hints=ev["hints"],
        constraint_ok=c.get("constraints", {}).get("ok", True))) + context_features(ev, parts, c["label"], vocab)
        for c in cands], dtype=np.float32)


class Base:
    def __init__(self):
        self.rules = RulesEngine(ROOT / "knowledge/chips")
        self.s1 = Stage1Model.load(ROOT / "models/stage1.pkl")

    def candidates(self, ev):
        c = self.s1.predict(ev["chip_key"], ev["chip_family"], ev["pin_key"], ev["pin_functions"])
        return self.rules.filter_and_annotate(ev["chip_key"], ev["pin_key"], c) if c else []


MATRIX = tc.CACHE / "sparse_g3"          # X.f32 (raw rows), rest.npz


def matrix_g3():
    """Feature rows of the training events, half of them with a random subset of their context, streamed to disk."""
    base = Base()
    train = slim(load(ROOT / "data/processed/events_train.pkl"))
    index = LooIndex(load(ROOT / "data/processed/loo_train.pkl"))
    vocab = build_vocab(train)
    MATRIX.mkdir(parents=True, exist_ok=True)
    y, sizes, gid, width = [], [], [], 0
    with open(MATRIX / "X.f32.tmp", "wb") as out:
        for n, ev in enumerate(train):
            cands = base.candidates(ev)
            if not cands:
                continue
            rng = random.Random(seed_of(ev, "g3"))
            keep = rng.randint(0, len(index.others(ev))) if rng.random() < 0.5 else None
            x = rows(ev, cands, *view(ev, index, keep, rng), vocab)
            width = x.shape[1]
            x.tofile(out)
            y.extend(1 if c["label"] == ev["label"] else 0 for c in cands)
            sizes.append(len(cands))
            gid.append(tc.fold(ev["group_id"]))
            if n % 20000 == 0:
                print("matrix", n, "of", len(train), flush=True)
    np.savez(MATRIX / "rest.npz", y=np.array(y, np.int8), sizes=np.array(sizes), gid=np.array(gid), width=width,
             vocab=np.array(vocab))
    (MATRIX / "X.f32.tmp").rename(MATRIX / "X.f32")
    print("matrix done", len(y), "rows", width, "columns", flush=True)


def train_g3():
    z = np.load(MATRIX / "rest.npz")
    y, sizes, gid, width = z["y"], z["sizes"], z["gid"], int(z["width"])
    X = np.memmap(MATRIX / "X.f32", dtype=np.float32, mode="r", shape=(len(y), width))
    cfg = yaml.safe_load(open(ROOT / "configs/stage2.yaml"))["model"]
    params = {k: cfg[k] for k in ("objective", "metric", "eval_at", "max_depth", "learning_rate", "num_leaves",
                                  "min_child_samples", "subsample", "colsample_bytree", "reg_alpha", "reg_lambda", "seed", "verbose")}
    params["num_threads"] = 4
    model = tc.fit_ranker(X, y, sizes, gid, params)
    G3_DIR.mkdir(parents=True, exist_ok=True)
    model.save_model(str(G3_DIR / "ranker.txt"))
    (G3_DIR / "vocab.json").write_text(json.dumps([str(v) for v in z["vocab"]]))
    (G3_DIR / "SHA256").write_text("\n".join(f"{hashlib.sha256((G3_DIR / n).read_bytes()).hexdigest()}  {n}"
                                             for n in ("ranker.txt", "vocab.json")) + "\n")
    print("best iteration", model.best_iteration, flush=True)


def floor_order(ranked: list[dict], alpha: float) -> list[dict]:
    """G2: keep the ranker's order, but everything below alpha x the largest share goes after everything above it."""
    if not ranked:
        return ranked
    floor = alpha * max(c["p_seen"] for c in ranked)
    return [c for c in ranked if c["p_seen"] >= floor] + [c for c in ranked if c["p_seen"] < floor]


def score():
    import lightgbm as lgb
    base = Base()
    val = slim(load(ROOT / "data/processed/events_val.pkl"))
    index = LooIndex(load(ROOT / "data/processed/loo_val.pkl"))
    models = {}
    for name, d in (("B", ROOT / "models/v3-context-removal"), ("G3", G3_DIR)):
        if (d / "ranker.txt").exists():
            models[name] = (lgb.Booster(model_file=str(d / "ranker.txt")), json.loads((d / "vocab.json").read_text()))
    conditions = {"complete": None, **{f"k{k}": k for k in KS}}
    table = suite.EventTable(val)
    out: dict[str, dict] = {}
    for cond, keep in conditions.items():
        hit: dict[str, dict] = defaultdict(lambda: {(lv, k): np.zeros(len(val)) for lv in suite.LEVELS for k in suite.KS})
        weak: dict[str, np.ndarray] = defaultdict(lambda: np.zeros(len(val)))
        for i, ev in enumerate(val):
            cands = base.candidates(ev)
            if not cands:
                continue
            rng = random.Random(seed_of(ev, f"val{keep}"))
            parts, net, board = view(ev, index, keep, rng)
            ranked = {"freq": cands}
            for name, (model, vocab) in models.items():
                s = model.predict(rows(ev, cands, parts, net, board, vocab), num_threads=1)
                ranked[name] = [cands[j] for j in np.argsort(-s, kind="stable")]
            for n in NS:
                ranked[f"G1({n})"] = ranked["freq"] if len(parts) < n else ranked["B"]
            for a in ALPHAS:
                ranked[f"G2({a})"] = floor_order(ranked["B"], a)
            for name in [r for r in ranked if r != "freq"] + ["freq"]:
                ranked[name + "+pull"] = demote_repeated_pulls(ranked[name], ev["pin_functions"], [x["label"] for x in net],
                                                               ev["pin_key"])
                ranked[name + "+pull+place"] = demote_unplaceable(ranked[name + "+pull"])
            top = max(c["p_seen"] for c in cands)
            for name, r in ranked.items():
                labels = [c["label"] for c in r][:20]
                weak[name][i] = r[0]["p_seen"] < top / 3
                for lv in suite.LEVELS:
                    for k in suite.KS:
                        hit[name][(lv, k)][i] = suite.topk_hit(labels, ev["label"], k, lv)
        res = suite.evaluate({n: None for n in hit}, val, precomputed=dict(hit))
        for name in hit:
            r = res["systems"][name]
            out.setdefault(name, {})[cond] = {
                "design_top3": 100 * r["design"]["all"]["full"][3][0], "design_top1": 100 * r["design"]["all"]["full"][1][0],
                "event_top3": 100 * r["event"]["all"]["full"][3][0], "event_top1": 100 * r["event"]["all"]["full"][1][0],
                "weak_first": 100 * float(weak[name].mean())}
        print("scored", cond, flush=True)
        del res, hit
    del table
    for name, c in out.items():
        c["sparse"] = {m: sum(c[f"k{k}"][m] for k in KS) / len(KS) for m in c["complete"]}
    (ROOT / "results/sparse_val.json").write_text(json.dumps(out, indent=1))
    cols = ("design_top1", "design_top3", "event_top3", "weak_first")
    lines = ["# Sparse-sheet validation (EVAL_PROTOCOL Amendment 5)", "",
             "| system | " + " | ".join(f"{s} {m}" for s in ("complete", "sparse") for m in cols) + " |",
             "|---|" + "---|" * (2 * len(cols))]
    for name in sorted(out):
        lines.append(f"| {name} | " + " | ".join(f"{out[name][s][m]:.2f}" for s in ("complete", "sparse") for m in cols) + " |")
    (ROOT / "results/sparse_val.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines), flush=True)


def external():
    """A re-measurement, not a test: the external set was already spent on candidate B.  It reports what the editor now
    ships (context ranker above the six-part threshold, frequency order below, then the two rules) next to B1."""
    import lightgbm as lgb

    from pinpointer.eval.candidates import CONTEXT_MIN_PARTS
    from pinpointer.eval.systems import baseline_systems

    base = Base()
    train = slim(load(ROOT / "data/processed/events_train.pkl"))
    b1 = baseline_systems(train)["B1"]
    d = ROOT / "models/v3-context-removal"
    model, vocab = lgb.Booster(model_file=str(d / "ranker.txt")), json.loads((d / "vocab.json").read_text())
    del train
    trim()
    out, lines = {}, ["# The shipped product on the external set (re-measurement, not a confirmation)", "",
                      "| nets | system | design Top-1 | design Top-3 | event Top-3 |", "|---|---|---|---|---|"]
    for nets in ("parser", "kicad"):
        if nets == "parser":
            events, loo = slim(load(ROOT / "data/external/events_external.pkl")), load(ROOT / "data/processed/loo_external.pkl")
        else:
            kw = load(ROOT / "data/processed/kw_external.pkl")
            events, loo = slim(kw["events"]), kw["loo"]
        index = LooIndex(loo)
        names = ("B1", "model alone (B)", "shipped")
        hit = {n: {(lv, k): np.zeros(len(events)) for lv in suite.LEVELS for k in suite.KS} for n in names}
        for i, ev in enumerate(events):
            cands = base.candidates(ev)
            ranked = {"B1": b1(ev), "model alone (B)": [], "shipped": []}
            if cands:
                parts, net, board = view(ev, index, None)
                scores = model.predict(rows(ev, cands, parts, net, board, vocab), num_threads=1)
                b = [cands[j] for j in np.argsort(-scores, kind="stable")]
                shipped = b if len(parts) >= CONTEXT_MIN_PARTS else cands
                shipped = demote_unplaceable(demote_repeated_pulls(shipped, ev["pin_functions"], [a["label"] for a in net],
                                                                   ev["pin_key"]))
                ranked["model alone (B)"] = [c["label"] for c in b]
                ranked["shipped"] = [c["label"] for c in shipped]
            for n in names:
                for lv in suite.LEVELS:
                    for k in suite.KS:
                        hit[n][(lv, k)][i] = suite.topk_hit(ranked[n][:20], ev["label"], k, lv)
        res = suite.evaluate({n: None for n in names}, events, precomputed=hit)
        out[nets] = {n: {w: {f"top{k}": res["systems"][n][w]["all"]["full"][k] for k in (1, 3)} for w in ("design", "event")}
                     for n in names}
        for w in ("design", "event"):
            for k in (1, 3):
                out[nets][f"shipped_minus_B1/{w}/top{k}"] = suite.paired_difference(res, "shipped", "B1", w, "all", "full", k)

        def f(t):
            return f"{100 * t[0]:.1f} ({100 * t[1]:.1f} to {100 * t[2]:.1f})"

        for n in names:
            m = out[nets][n]
            lines.append(f"| {nets} | {n} | {f(m['design']['top1'])} | {f(m['design']['top3'])} | {f(m['event']['top3'])} |")

        def g(t):
            return f"{100 * t[0]:+.1f} ({100 * t[1]:+.1f} to {100 * t[2]:+.1f})"

        o = out[nets]
        lines.append(f"| {nets} | shipped minus B1 | {g(o['shipped_minus_B1/design/top1'])} | {g(o['shipped_minus_B1/design/top3'])} "
                     f"| {g(o['shipped_minus_B1/event/top3'])} |")
        print("scored", nets, flush=True)
        del events, loo, index, hit, res
        trim()
    (ROOT / "results/shipped_external.json").write_text(json.dumps(out, default=float, indent=1))
    (ROOT / "results/shipped_external.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines), flush=True)


if __name__ == "__main__":
    {"matrix-g3": matrix_g3, "train-g3": train_g3, "score": score, "external": external}[sys.argv[1]]()
    sys.stdout.flush()
    os._exit(0)

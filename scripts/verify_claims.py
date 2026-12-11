#!/usr/bin/env python3
"""
Re-check the evidence of docs/RESULTS.md from the committed manifest, on any machine.

  verify_claims.py [--fetch] [--rescore]

1. The frozen models match their SHA256 files (models/v3-context-removal, models/v3-context-kicad if present).
2. The external set: every file of data/external/MANIFEST.json is present with the recorded sha256 (--fetch downloads the
   missing ones from GitHub at the recorded commit with `gh api`), then the events are rebuilt with this repository's parser and
   their canonical hash is compared with the one in the manifest (portable: independent of Python's pickle format).
3. --rescore: scores the frozen candidate and the baselines on the rebuilt external set (needs the dataset events of
   data/processed, i.e. REPRODUCE.md steps 1-3) and compares the headline gains with results/decision.json (tolerance 0.3 point).

Exit status 0 only if every requested check passes.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
EXT = ROOT / "data" / "external"
TOLERANCE = 0.003


def canonical(obj):
    if isinstance(obj, dict):
        return {str(k): canonical(v) for k, v in sorted(obj.items(), key=lambda kv: str(kv[0]))}
    if isinstance(obj, (set, frozenset)):
        return sorted(canonical(x) for x in obj)
    if isinstance(obj, (list, tuple)):
        return [canonical(x) for x in obj]
    if isinstance(obj, float):
        return round(obj, 9)
    return obj


def canonical_hash(events) -> str:
    rows = sorted(json.dumps(canonical(e), sort_keys=True, ensure_ascii=False) for e in events)
    h = hashlib.sha256()
    for r in rows:
        h.update(r.encode())
        h.update(b"\n")
    return h.hexdigest()


def check_models() -> bool:
    ok = True
    for d in ("v3-context-removal", "v3-context-kicad"):
        sums = ROOT / "models" / d / "SHA256"
        if not sums.exists():
            continue
        for line in sums.read_text().splitlines():
            digest, name = line.split()
            good = hashlib.sha256((sums.parent / name).read_bytes()).hexdigest() == digest
            print(f"[{'ok' if good else 'FAIL'}] model file {d}/{name}")
            ok &= good
    return ok


def fetch(repo: str, path: str, commit: str, dest: Path) -> bool:
    p = subprocess.run(["gh", "api", f"repos/{repo}/contents/{path}", "-f", f"ref={commit}", "--jq", ".content"],
                       capture_output=True, text=True)
    if p.returncode != 0:
        return False
    dest.write_bytes(base64.b64decode(p.stdout))
    return True


def rebuild_events(manifest):
    from pinpointer.examples.hide_events import extract_design_attachments
    from pinpointer.normalize.anchors import AnchorRegistry
    from pinpointer.parse import parse_schematic
    anchors = AnchorRegistry(ROOT / "configs" / "anchors.yaml")
    events = []
    for f in manifest["files"]:
        d = parse_schematic((EXT / "raw" / f["file"]).read_text(errors="replace"), design_uid=f["file"], file_name=f["file"])
        for ev in extract_design_attachments(d, anchors):
            ev["split"], ev["group_id"], ev["design_uid"] = "external", f["repo"], f["file"]
            events.append(ev)
    return events


def check_external(do_fetch: bool):
    manifest = json.loads((EXT / "MANIFEST.json").read_text())
    ok = True
    (EXT / "raw").mkdir(parents=True, exist_ok=True)
    bad = 0
    for f in manifest["files"]:
        p = EXT / "raw" / f["file"]
        if not p.exists() and do_fetch:
            fetch(f["repo"], f["path"], f["commit"], p)
        if not p.exists() or hashlib.sha256(p.read_bytes()).hexdigest() != f["sha256"]:
            bad += 1
    print(f"[{'ok' if not bad else 'FAIL'}] external files: {len(manifest['files']) - bad} of {len(manifest['files'])} present with the recorded sha256")
    ok &= not bad
    if bad:
        print("      (run with --fetch to download the missing ones at the recorded commits)")
        return ok, None
    events = rebuild_events(manifest)
    want = manifest.get("events_canonical_sha256")
    got = canonical_hash(events)
    if want is None:
        print(f"[note] manifest has no canonical hash yet; computed {got}")
    else:
        good = got == want
        print(f"[{'ok' if good else 'FAIL'}] rebuilt events: {len(events)} events, canonical sha256 {'matches' if good else 'DIFFERS'}")
        ok &= good
    return ok, events


def rescore(events) -> bool:
    sys.path.insert(0, str(ROOT / "scripts"))
    import eval_suite as es

    from pinpointer.eval import suite
    from pinpointer.eval.candidates_robust import LooIndex, LooRanker  # noqa: F401
    committed = json.loads((ROOT / "results" / "decision.json").read_text())
    # the removal context of the external events is rebuilt exactly as scripts/build_loo.py does
    import build_loo
    build_loo.init()
    loo = {}
    for uid in sorted({e["design_uid"] for e in events}):
        refs = sorted({e["attached_ref"] for e in events if e["design_uid"] == uid})
        loo.update(build_loo.one(("external", uid, refs)))
    import eval_external as ee

    from pinpointer.eval.candidates import ContextIndex  # noqa: F401
    train = es.load(ROOT / "data" / "processed" / "events_train.pkl")
    from pinpointer.eval.systems import baseline_systems, stage1_systems
    from pinpointer.rules.engine import RulesEngine
    from pinpointer.stage1.shortlist import Stage1Model
    rules = RulesEngine(ROOT / "knowledge" / "chips")
    s1 = Stage1Model.load(ROOT / "models" / "stage1.pkl")
    b_dir = ROOT / "models" / "v3-context-removal"
    systems = {**baseline_systems(train), **stage1_systems(ROOT, with_stage2=False)}
    systems["ctx-B"] = LooRanker(s1, rules, ee.Booster(b_dir / "ranker.txt"), json.loads((b_dir / "vocab.json").read_text()), LooIndex(loo))
    res = suite.evaluate(systems, events)
    d = suite.decide(res, "ctx-B", ["B0", "B1", "B1-dedup", "S1+rules"])
    ok = True
    for key in ("event_top3_gain", "design_top3_gain", "event_top1_gain"):
        diff = abs(d[key][0] - committed[key][0])
        good = diff <= TOLERANCE
        print(f"[{'ok' if good else 'FAIL'}] {key}: rescored {100 * d[key][0]:+.1f} pt, committed {100 * committed[key][0]:+.1f} pt")
        ok &= good
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--rescore", action="store_true")
    a = ap.parse_args()
    ok = check_models()
    ext_ok, events = check_external(a.fetch)
    ok &= ext_ok
    if a.rescore and events is not None:
        ok &= rescore(events)
    print("ALL CHECKS PASSED" if ok else "SOME CHECKS FAILED")
    sys.stdout.flush()
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()

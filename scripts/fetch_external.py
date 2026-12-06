#!/usr/bin/env python3
"""
Fetch an independent external test set (docs/EVAL_PROTOCOL.md): public GitHub repositories whose KiCad schematics use one
of the five anchor chips, none of which is in the training dataset.

  fetch_external.py search   [--pages N]     collect candidate files via GitHub code search   -> data/external/candidates.json
  fetch_external.py download [--max-repos N] fetch blobs of the kept repos                    -> data/external/raw/*.kicad_sch
  fetch_external.py build                    parse, de-duplicate against the dataset, build events, write the manifest

Needs the GitHub CLI (`gh auth status`).  Downloaded files are untrusted data: they are only read by this project's parser,
never executed or opened as a KiCad project.  Nothing here is committed except data/external/MANIFEST.json and the hash of
the event file.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import pickle
import random
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

EXT = ROOT / "data" / "external"
RAW = EXT / "raw"
CHIP_QUERIES = {
    "ESP32-WROOM-32": ["ESP32-WROOM-32"],
    "STM32F103": ["STM32F103"],
    "ATmega328P": ["ATmega328P"],
    "RP2040": ["RP2040"],
    "AMS1117": ["AMS1117"],
}
SIZE_BUCKETS = ["<15000", "15000..40000", "40000..100000", "100000..300000"]
MAX_BYTES = 3_000_000


def gh(*args: str, retries: int = 4) -> dict | list:
    for attempt in range(retries):
        p = subprocess.run(["gh", "api", *args], capture_output=True, text=True)
        if p.returncode == 0:
            return json.loads(p.stdout)
        msg = (p.stderr or p.stdout)[:200]
        if "rate limit" in msg.lower() or "403" in msg or "abuse" in msg.lower():
            time.sleep(30 * (attempt + 1))
            continue
        raise RuntimeError(f"gh api {' '.join(args)} failed: {msg}")
    raise RuntimeError("gave up after rate limiting")


def search(pages: int) -> None:
    EXT.mkdir(parents=True, exist_ok=True)
    found: dict[str, dict] = {}
    log = []
    for chip, terms in CHIP_QUERIES.items():
        for term in terms:
            for bucket in SIZE_BUCKETS:
                for page in range(1, pages + 1):
                    q = f"{term} extension:kicad_sch size:{bucket}"
                    r = gh("-X", "GET", "search/code", "-f", f"q={q}", "-F", "per_page=100", "-F", f"page={page}")
                    log.append({"query": q, "page": page, "total_count": r.get("total_count"), "returned": len(r.get("items", []))})
                    print(f"{q!r} page {page}: {len(r.get('items', []))} of {r.get('total_count')}", flush=True)
                    for it in r.get("items", []):
                        key = f"{it['repository']['full_name']}::{it['path']}"
                        found.setdefault(key, {"repo": it["repository"]["full_name"], "path": it["path"], "blob_sha": it["sha"],
                                               "fork": it["repository"]["fork"], "chips": set()})["chips"].add(chip)
                    time.sleep(7)          # code search allows 10 requests a minute
                    if len(r.get("items", [])) < 100:
                        break
    for v in found.values():
        v["chips"] = sorted(v["chips"])
    (EXT / "candidates.json").write_text(json.dumps({"fetched_at": datetime.now(timezone.utc).isoformat(), "queries": log,
                                                      "files": list(found.values())}, indent=1))
    print(f"{len(found)} candidate files in {len({v['repo'] for v in found.values()})} repositories")


def dataset_repos() -> set[str]:
    import pyarrow.parquet as pq
    t = pq.read_table(ROOT / "data" / "designs.parquet", columns=["repo"]).to_pydict()
    return {r.lower() for r in t["repo"]}


def download(max_repos: int) -> None:
    cands = json.loads((EXT / "candidates.json").read_text())["files"]
    ours = dataset_repos()
    RAW.mkdir(parents=True, exist_ok=True)
    by_repo: dict[str, list[dict]] = {}
    for c in cands:
        if c["fork"] or c["repo"].lower() in ours:
            continue
        by_repo.setdefault(c["repo"], []).append(c)
    print(f"{len(by_repo)} repositories not in the dataset and not forks")
    manifest_path = EXT / "downloads.json"
    done = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    order = sorted(by_repo.items())
    random.Random(1).shuffle(order)            # seeded: the sample is not biased by repository name
    for n, (repo, files) in enumerate(order):
        if n >= max_repos:
            break
        if repo in done:
            continue
        try:
            info = gh(f"repos/{repo}")
            if info.get("fork"):
                done[repo] = {"skipped": "fork"}
                continue
            head = gh(f"repos/{repo}/commits/{info['default_branch']}")["sha"]
            entries = []
            for f in files[:2]:                      # at most two files per repository
                blob = gh(f"repos/{repo}/git/blobs/{f['blob_sha']}")
                if blob.get("size", 0) > MAX_BYTES:
                    continue
                data = base64.b64decode(blob["content"])
                digest = hashlib.sha256(data).hexdigest()
                name = re.sub(r"[^A-Za-z0-9_.-]", "_", f"{repo}__{f['path']}")[:150]
                (RAW / f"{name}.kicad_sch").write_bytes(data)
                entries.append({"file": f"{name}.kicad_sch", "path": f["path"], "blob_sha": f["blob_sha"],
                                "sha256": digest, "bytes": len(data), "chips_found_by_search": f["chips"]})
            done[repo] = {"commit": head, "license": (info.get("license") or {}).get("spdx_id"), "default_branch": info["default_branch"],
                          "stars": info.get("stargazers_count"), "files": entries}
        except RuntimeError as exc:
            done[repo] = {"skipped": str(exc)[:120]}
        manifest_path.write_text(json.dumps(done, indent=1))
        print(f"[{n + 1}] {repo}: {len(done[repo].get('files', []))} files", flush=True)
        time.sleep(0.3)
    manifest_path.write_text(json.dumps(done, indent=1))


def build() -> None:
    import pyarrow.parquet as pq

    from pinpointer.dedup.dedup import find_near_duplicates
    from pinpointer.examples.hide_events import extract_design_attachments
    from pinpointer.normalize.anchors import AnchorRegistry
    from pinpointer.normalize.values import detect_family, normalize_part_key
    from pinpointer.parse import parse_schematic

    anchors = AnchorRegistry(ROOT / "configs" / "anchors.yaml")
    downloads = json.loads((EXT / "downloads.json").read_text())
    tbl = pq.read_table(ROOT / "data" / "designs.parquet", columns=["design_uid", "sha256"]).to_pydict()
    dataset_hashes = set(tbl["sha256"])

    def features(design) -> set[str]:
        part_map = {p.part_id: p for p in design.parts}
        feats = set()
        for pin in design.pins:
            p = part_map.get(pin.part_id)
            if p and not p.is_power:
                feats.add(f"{normalize_part_key(p.lib_id, p.value)}:{pin.name}:{detect_family(p.ref, p.lib_id, p.value)}")
        return feats

    # dataset anchor designs (their features), for the near-duplicate check
    summary = json.loads((ROOT / "data" / "processed" / "build_summary.json").read_text())
    del summary
    ds_events = set()
    for split in ("train", "val", "test"):
        with open(ROOT / "data" / "processed" / f"events_{split}.pkl", "rb") as f:
            ds_events |= {e["design_uid"] for e in pickle.load(f)}
    ds_feats = []
    for uid in sorted(ds_events):
        d = parse_schematic((ROOT / "data" / "raw" / f"{uid}.kicad_sch").read_text(errors="replace"), file_name=f"{uid}.kicad_sch")
        ds_feats.append({"design_uid": "ds:" + uid, "features": features(d)})
    print(f"{len(ds_feats)} dataset anchor designs featurised")

    items, designs = [], {}
    for repo, rec in downloads.items():
        for f in rec.get("files", []):
            if f["sha256"] in dataset_hashes:
                continue
            raw = (RAW / f["file"]).read_text(errors="replace")
            d = parse_schematic(raw, design_uid=f["file"], file_name=f["file"])
            if d.parse_errors or not d.parts:
                continue
            events = extract_design_attachments(d, anchors)
            if len(events) < 5:
                continue
            designs[f["file"]] = (repo, rec, f, d, events)
            items.append({"design_uid": "ex:" + f["file"], "features": features(d)})
    pairs = find_near_duplicates(ds_feats + items, threshold=0.90, num_perm=128)
    drop = set()
    for a, b in pairs:
        for x, y in ((a, b), (b, a)):
            if x.startswith("ex:") and y.startswith("ds:"):
                drop.add(x[3:])
    # near-duplicates among external designs: keep the first
    ext_pairs = [(a[3:], b[3:]) for a, b in pairs if a.startswith("ex:") and b.startswith("ex:")]
    for a, b in ext_pairs:
        if a not in drop:
            drop.add(b)
    kept, events_all, manifest = 0, [], []
    for fname, (repo, rec, f, d, events) in sorted(designs.items()):
        if fname in drop:
            continue
        kept += 1
        for ev in events:
            ev["split"], ev["group_id"], ev["design_uid"] = "external", repo, fname
        events_all.extend(events)
        manifest.append({"repo": repo, "file": f["file"], "path": f["path"], "commit": rec["commit"], "license": rec["license"],
                         "sha256": f["sha256"], "bytes": f["bytes"], "events": len(events),
                         "chips": sorted({e["chip_key"] for e in events})})
    out = EXT / "events_external.pkl"
    out.write_bytes(pickle.dumps(events_all))
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    (EXT / "events_external.sha256").write_text(digest + "\n")
    (EXT / "MANIFEST.json").write_text(json.dumps({
        "built_at": datetime.now(timezone.utc).isoformat(), "events_sha256": digest, "designs": len(manifest),
        "repositories": len({m["repo"] for m in manifest}), "events": len(events_all),
        "excluded_near_duplicates_of_dataset": len([x for x in drop]), "files": manifest}, indent=1))
    by_chip: dict[str, int] = {}
    for m in manifest:
        for c in m["chips"]:
            by_chip[c] = by_chip.get(c, 0) + 1
    print(f"external set: {kept} designs from {len({m['repo'] for m in manifest})} repositories, {len(events_all)} events; "
          f"designs per chip {by_chip}; sha256 {digest[:16]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("phase", choices=["search", "download", "build"])
    ap.add_argument("--pages", type=int, default=3)
    ap.add_argument("--max-repos", type=int, default=400)
    a = ap.parse_args()
    {"search": lambda: search(a.pages), "download": lambda: download(a.max_repos), "build": build}[a.phase]()


if __name__ == "__main__":
    main()

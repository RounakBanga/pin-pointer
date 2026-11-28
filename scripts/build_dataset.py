#!/usr/bin/env python3
"""
Build the processed dataset:
1. Parse all raw .kicad_sch files in parallel (multiprocessing)
2. Run anchor chip census (Gate G0)
3. Exact + MinHash near-duplicate deduplication
4. Group-based train/val/test split (70/15/15)
5. Extract hide-and-predict events with leakage guards
6. Save processed parquet/pickle artifacts to data/processed/
"""
from __future__ import annotations

import json
import logging
import pickle
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pyarrow.parquet as pq
import yaml

from pinpointer.dedup.dedup import compute_exact_hash, find_exact_duplicates, find_near_duplicates
from pinpointer.examples.hide_events import extract_design_attachments
from pinpointer.normalize.anchors import AnchorRegistry
from pinpointer.normalize.values import detect_family, normalize_part_key
from pinpointer.parse import parse_schematic
from pinpointer.split.splitter import build_groups, split_by_groups

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1]
_ANCHORS: AnchorRegistry | None = None


def _init_worker(anchors_path: str):
    global _ANCHORS
    _ANCHORS = AnchorRegistry(Path(anchors_path))


def _process_one_file(args: tuple[str, str, str]) -> dict | None:
    uid, repo, file_name = args
    raw_path = ROOT / "data" / "raw" / f"{uid}.kicad_sch"
    if not raw_path.exists():
        return None
    try:
        content = raw_path.read_text(encoding="utf-8", errors="replace")
        design = parse_schematic(content, design_uid=uid, file_name=file_name)
        if design.parse_errors or not design.parts:
            return {"uid": uid, "ok": False, "error": "; ".join(design.parse_errors) or "no_parts"}

        # Check if any anchor chip is present
        assert _ANCHORS is not None
        anchor_chips = set()
        part_tuples = []
        dedup_feats = set()

        part_map = {p.part_id: p for p in design.parts}
        net_map = {n.net_id: n for n in design.nets}

        for p in design.parts:
            if not p.is_power:
                ck = _ANCHORS.resolve_chip(p.lib_id, p.value)
                if ck:
                    anchor_chips.add(ck)

        for pin in design.pins:
            p = part_map.get(pin.part_id)
            if not p or p.is_power:
                continue
            nid = design.pin_net.get(pin.pin_id)
            nname = net_map[nid].name if nid in net_map else ""
            pkey = normalize_part_key(p.lib_id, p.value)
            part_tuples.append({"part_key": pkey, "pin_name": pin.name, "net_name": "" if nid in net_map and net_map[nid].name_is_auto else nname})
            dedup_feats.add(f"{pkey}:{pin.name}:{detect_family(p.ref, p.lib_id, p.value)}")

        events = extract_design_attachments(design, _ANCHORS) if anchor_chips else []

        return {
            "uid": uid,
            "repo": repo,
            "file_name": file_name,
            "ok": True,
            "anchor_chips": sorted(anchor_chips),
            "content_hash": compute_exact_hash(part_tuples),
            "dedup_feats": dedup_feats,
            "events": events,
        }
    except Exception as e:
        return {"uid": uid, "ok": False, "error": str(e)}


def main():
    designs_pq = ROOT / "data" / "designs.parquet"
    if not designs_pq.exists():
        raise FileNotFoundError(f"{designs_pq} not found — run scripts/ingest.py first")

    table = pq.read_table(designs_pq, columns=["design_uid", "repo", "file_name"])
    d = table.to_pydict()
    tasks = list(zip(d["design_uid"], d["repo"], d["file_name"]))
    logger.info(f"Loaded {len(tasks)} design records. Parsing with 16 workers...")

    anchors_path = str(ROOT / "configs" / "anchors.yaml")
    parsed_ok = []
    parse_failures = 0

    with ProcessPoolExecutor(max_workers=16, initializer=_init_worker, initargs=(anchors_path,)) as pool:
        for i, res in enumerate(pool.map(_process_one_file, tasks, chunksize=64), 1):
            if not res or not res.get("ok"):
                parse_failures += 1
            else:
                parsed_ok.append(res)
            if i % 5000 == 0 or i == len(tasks):
                logger.info(f"Parsed {i}/{len(tasks)}: ok={len(parsed_ok)}, fail={parse_failures}")

    parse_rate = len(parsed_ok) / max(1, len(tasks))
    logger.info(f"Parse success rate: {parse_rate:.1%} ({len(parsed_ok)}/{len(tasks)})")

    # Exact deduplication
    dup_map = find_exact_duplicates([{"design_uid": r["uid"], "content_hash": r["content_hash"]} for r in parsed_ok])
    unique_designs = [r for r in parsed_ok if r["uid"] not in dup_map]
    logger.info(f"After exact dedup: {len(unique_designs)} unique designs")

    # Near-duplicate detection on designs that have anchor chips (fast & focused)
    anchor_designs = [r for r in unique_designs if r["anchor_chips"]]
    logger.info(f"Designs containing anchor chips: {len(anchor_designs)}")

    with open(ROOT / "configs" / "split.yaml") as f:
        split_cfg = yaml.safe_load(f)

    near_dups = find_near_duplicates(
        [{"design_uid": r["uid"], "features": r["dedup_feats"]} for r in anchor_designs],
        threshold=split_cfg.get("near_dup_threshold", 0.90),
        num_perm=split_cfg.get("minhash_num_perm", 128),
    )

    uid_to_group = build_groups(
        [{"design_uid": r["uid"], "repo": r["repo"]} for r in anchor_designs],
        near_dups,
    )

    # Anchor census (distinct groups per anchor chip)
    chip_groups: dict[str, set[str]] = {}
    for r in anchor_designs:
        gid = uid_to_group[r["uid"]]
        for ck in r["anchor_chips"]:
            chip_groups.setdefault(ck, set()).add(gid)

    census = {ck: len(gids) for ck, gids in sorted(chip_groups.items(), key=lambda x: -len(x[1]))}
    logger.info(f"Gate G0 Anchor Census (distinct groups): {census}")

    # Group-based train/val/test split
    ratios = split_cfg.get("ratios", {"train": 0.70, "val": 0.15, "test": 0.15})
    uid_to_split = split_by_groups(
        [{"design_uid": r["uid"]} for r in anchor_designs],
        uid_to_group,
        seed=split_cfg.get("seed", 42),
        ratios=(ratios["train"], ratios["val"], ratios["test"]),
    )

    # Collect hide events by split
    events_by_split: dict[str, list[dict]] = {"train": [], "val": [], "test": []}
    for r in anchor_designs:
        sp = uid_to_split[r["uid"]]
        gid = uid_to_group[r["uid"]]
        for ev in r["events"]:
            ev["split"] = sp
            ev["group_id"] = gid
            events_by_split[sp].append(ev)

    out_dir = ROOT / "data" / "processed"
    out_dir.mkdir(parents=True, exist_ok=True)

    for sp, evs in events_by_split.items():
        with open(out_dir / f"events_{sp}.pkl", "wb") as f:
            pickle.dump(evs, f)
        logger.info(f"Saved {len(evs)} {sp} hide events")

    # Save a few unseen test design paths for demo
    test_uids = [r["uid"] for r in anchor_designs if uid_to_split[r["uid"]] == "test"]
    demo_candidates = [
        {"uid": r["uid"], "file_name": r["file_name"], "chips": r["anchor_chips"], "n_events": len(r["events"])}
        for r in anchor_designs
        if uid_to_split[r["uid"]] == "test" and len(r["events"]) >= 5
    ]
    demo_candidates.sort(key=lambda x: -x["n_events"])

    summary = {
        "total_files": len(tasks),
        "parsed_ok": len(parsed_ok),
        "parse_rate": round(parse_rate, 4),
        "unique_designs": len(unique_designs),
        "anchor_designs": len(anchor_designs),
        "near_dup_pairs": len(near_dups),
        "anchor_census_groups": census,
        "split_event_counts": {sp: len(evs) for sp, evs in events_by_split.items()},
        "top_demo_candidates": demo_candidates[:20],
    }
    with open(out_dir / "build_summary.json", "w") as f:
        json.dump(summary, f, indent=2)
    logger.info("Dataset build complete!")


if __name__ == "__main__":
    main()

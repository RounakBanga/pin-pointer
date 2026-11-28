"""
Data ingestion — download Open Schematics from HuggingFace using column-pruned
Parquet reads (skipping images and PCB files) and extract .kicad_sch files.
"""
from __future__ import annotations

import hashlib
import json
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from huggingface_hub import HfApi, HfFileSystem

logger = logging.getLogger(__name__)


def _read_shard(
    fs: HfFileSystem,
    dataset_name: str,
    shard_path: str,
    raw_dir: Path,
) -> tuple[list[dict], int, int, int]:
    """Read a single parquet shard with column pruning and write .kicad_sch files."""
    rows: list[dict] = []
    written = 0
    skipped = 0
    errors = 0

    try:
        with fs.open(f"datasets/{dataset_name}/{shard_path}", "rb") as f:
            pf = pq.ParquetFile(f)
            avail = set(pf.schema_arrow.names)
            cols = [c for c in ["schematic", "name", "components_used"] if c in avail]
            table = pf.read(columns=cols)
            data = table.to_pydict()
    except Exception as e:
        logger.warning(f"Failed reading shard {shard_path}: {e}")
        return rows, 0, 0, 1

    schematics = data.get("schematic", [])
    names = data.get("name", [""] * len(schematics))
    comps_list = data.get("components_used", [[]] * len(schematics))

    for idx, schematic in enumerate(schematics):
        try:
            if not schematic or not isinstance(schematic, str) or not schematic.strip().startswith("(kicad_sch"):
                skipped += 1
                continue

            content_bytes = schematic.encode("utf-8", errors="replace")
            content_hash = hashlib.sha256(content_bytes).hexdigest()
            design_uid = content_hash[:16]
            repo_name = str(names[idx] or "")
            comps = comps_list[idx] if idx < len(comps_list) and comps_list[idx] else []

            sch_path = raw_dir / f"{design_uid}.kicad_sch"
            if not sch_path.exists():
                sch_path.write_bytes(content_bytes)
                written += 1

            rows.append({
                "design_uid": design_uid,
                "repo": repo_name,
                "file_name": f"{repo_name.replace('/', '_')}.kicad_sch" if repo_name else f"{design_uid}.kicad_sch",
                "source_dataset": dataset_name,
                "sha256": content_hash,
                "size_bytes": len(content_bytes),
                "components_used": [str(c) for c in comps] if isinstance(comps, list) else [],
            })
        except Exception:
            errors += 1

    return rows, written, skipped, errors


def ingest_open_schematics(
    output_dir: Path,
    dataset_name: str = "bshada/open-schematics",
    max_shards: int | None = None,
    workers: int = 8,
) -> dict:
    """
    Download/stream Open Schematics with column pruning and write .kicad_sch files.
    """
    output_dir = Path(output_dir)
    raw_dir = output_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    api = HfApi()
    shards = sorted(
        f for f in api.list_repo_files(dataset_name, repo_type="dataset") if f.endswith(".parquet")
    )
    if max_shards is not None:
        shards = shards[:max_shards]

    logger.info(f"Ingesting {len(shards)} parquet shards from {dataset_name} with {workers} workers")

    fs = HfFileSystem()
    all_rows: list[dict] = []
    total_written = 0
    total_skipped = 0
    total_errors = 0

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_read_shard, fs, dataset_name, s, raw_dir): s for s in shards}
        for i, fut in enumerate(as_completed(futures), 1):
            rows, written, skipped, errors = fut.result()
            all_rows.extend(rows)
            total_written += written
            total_skipped += skipped
            total_errors += errors
            if i % 50 == 0 or i == len(shards):
                logger.info(
                    f"Shards {i}/{len(shards)}: {len(all_rows)} designs, "
                    f"{total_written} files written, {total_skipped} skipped, {total_errors} errors"
                )

    # Deduplicate by design_uid in case identical schematics appear across shards
    unique_rows: dict[str, dict] = {}
    for r in all_rows:
        unique_rows.setdefault(r["design_uid"], r)
    dedup_rows = list(unique_rows.values())

    if dedup_rows:
        table = pa.table({
            "design_uid": [r["design_uid"] for r in dedup_rows],
            "repo": [r["repo"] for r in dedup_rows],
            "file_name": [r["file_name"] for r in dedup_rows],
            "source_dataset": [r["source_dataset"] for r in dedup_rows],
            "sha256": [r["sha256"] for r in dedup_rows],
            "size_bytes": [r["size_bytes"] for r in dedup_rows],
            "components_used": [r["components_used"] for r in dedup_rows],
        })
        pq.write_table(table, output_dir / "designs.parquet")

    manifest = {
        "dataset": dataset_name,
        "date": datetime.now(timezone.utc).isoformat(),
        "shards_processed": len(shards),
        "files_written": total_written,
        "files_skipped": total_skipped,
        "errors": total_errors,
        "total_designs": len(dedup_rows),
    }

    with open(output_dir / "MANIFEST.json", "w") as f:
        json.dump(manifest, f, indent=2)

    return manifest

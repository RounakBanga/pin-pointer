#!/usr/bin/env python3
"""Ingest Open Schematics dataset into data/raw/ and data/designs.parquet."""
import argparse
import logging
from pathlib import Path

from pinpointer.ingest.download import ingest_open_schematics

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, default=Path("data"))
    parser.add_argument("--max-shards", type=int, default=None)
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    manifest = ingest_open_schematics(args.output_dir, max_shards=args.max_shards, workers=args.workers)
    print("Manifest:", manifest)

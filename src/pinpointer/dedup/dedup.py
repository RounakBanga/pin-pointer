"""
Deduplication — exact and near-duplicate detection using MinHash LSH.
"""
from __future__ import annotations

import hashlib
import logging
from collections import defaultdict
from typing import Optional

logger = logging.getLogger(__name__)


def compute_exact_hash(parts_data: list[dict]) -> str:
    """
    Compute a canonical hash for a design from its parsed parts/nets.
    
    Uses sorted tuples of (part_key, pin_name, net_signature).
    """
    tuples = []
    for p in parts_data:
        key = (p.get('part_key', ''), p.get('pin_name', ''), p.get('net_name', ''))
        tuples.append(key)
    tuples.sort()
    content = str(tuples).encode()
    return hashlib.sha256(content).hexdigest()


def find_exact_duplicates(designs: list[dict]) -> dict[str, str]:
    """
    Find exact duplicates. Returns mapping of duplicate design_uid -> canonical design_uid.
    """
    hash_to_uid: dict[str, str] = {}
    dup_map: dict[str, str] = {}
    
    for d in designs:
        h = d.get('content_hash', '')
        uid = d['design_uid']
        if h in hash_to_uid:
            dup_map[uid] = hash_to_uid[h]
        else:
            hash_to_uid[h] = uid
    
    logger.info(f"Found {len(dup_map)} exact duplicates out of {len(designs)} designs")
    return dup_map


def compute_minhash_signature(features: set[str], num_perm: int = 128) -> list[int]:
    """
    Compute a MinHash signature for a set of features.
    
    Simple implementation without datasketch dependency.
    Uses hash functions h_i(x) = (a_i * hash(x) + b_i) mod p
    """
    import struct
    
    p = (1 << 61) - 1  # Mersenne prime
    signature = [float('inf')] * num_perm
    
    if not features:
        return [0] * num_perm
    
    for feat in features:
        h = int(hashlib.md5(feat.encode()).hexdigest(), 16)
        for i in range(num_perm):
            # Simple hash family
            a = (i * 0x5DEECE66D + 0xB) & 0xFFFFFFFF
            b = ((i + 1) * 0x27BB2EE6B + 0x11) & 0xFFFFFFFF
            val = (a * h + b) % p
            if val < signature[i]:
                signature[i] = val
    
    return signature


def estimate_jaccard(sig1: list[int], sig2: list[int]) -> float:
    """Estimate Jaccard similarity from MinHash signatures."""
    if not sig1 or not sig2:
        return 0.0
    matches = sum(1 for a, b in zip(sig1, sig2) if a == b)
    return matches / len(sig1)


def find_near_duplicates(
    designs: list[dict],
    threshold: float = 0.90,
    num_perm: int = 128,
) -> list[tuple[str, str]]:
    """
    Find near-duplicate pairs using MinHash LSH.
    
    Each design dict should have 'design_uid' and 'features' (set of strings).
    Returns list of (uid1, uid2) pairs that are near-duplicates.
    """
    # Compute signatures
    sigs: dict[str, list[int]] = {}
    for d in designs:
        uid = d['design_uid']
        features = d.get('features', set())
        sigs[uid] = compute_minhash_signature(features, num_perm)
    
    # LSH banding
    num_bands = 32
    rows_per_band = num_perm // num_bands
    
    # Build LSH index
    band_buckets: list[dict[int, list[str]]] = [defaultdict(list) for _ in range(num_bands)]
    
    for uid, sig in sigs.items():
        for band_idx in range(num_bands):
            start = band_idx * rows_per_band
            end = start + rows_per_band
            band_hash = hash(tuple(sig[start:end]))
            band_buckets[band_idx][band_hash].append(uid)
    
    # Find candidate pairs
    candidates: set[tuple[str, str]] = set()
    for band_idx in range(num_bands):
        for bucket_hash, uids in band_buckets[band_idx].items():
            if len(uids) > 1:
                for i in range(len(uids)):
                    for j in range(i + 1, len(uids)):
                        pair = tuple(sorted([uids[i], uids[j]]))
                        candidates.add(pair)
    
    # Verify candidates
    near_dups = []
    for uid1, uid2 in candidates:
        sim = estimate_jaccard(sigs[uid1], sigs[uid2])
        if sim >= threshold:
            near_dups.append((uid1, uid2))
    
    logger.info(f"Found {len(near_dups)} near-duplicate pairs from {len(candidates)} candidates")
    return near_dups

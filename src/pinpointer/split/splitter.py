"""
Data split — group-based train/val/test splitting with stratification.
"""
from __future__ import annotations

import hashlib
import logging
from collections import defaultdict

logger = logging.getLogger(__name__)


class UnionFind:
    """Union-Find data structure for grouping designs."""
    
    def __init__(self):
        self.parent: dict[str, str] = {}
        self.rank: dict[str, int] = {}
    
    def find(self, x: str) -> str:
        if x not in self.parent:
            self.parent[x] = x
            self.rank[x] = 0
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x
    
    def union(self, x: str, y: str):
        rx, ry = self.find(x), self.find(y)
        if rx == ry:
            return
        if self.rank[rx] < self.rank[ry]:
            rx, ry = ry, rx
        self.parent[ry] = rx
        if self.rank[rx] == self.rank[ry]:
            self.rank[rx] += 1
    
    def groups(self) -> dict[str, list[str]]:
        """Return dict of root -> list of members."""
        g = defaultdict(list)
        for x in self.parent:
            g[self.find(x)].append(x)
        return dict(g)


def build_groups(
    designs: list[dict],
    near_dup_pairs: list[tuple[str, str]],
) -> dict[str, str]:
    """
    Build design groups from repo membership and near-duplicate pairs.
    
    Returns mapping of design_uid -> group_id.
    """
    uf = UnionFind()
    
    # Group by repo
    repo_designs = defaultdict(list)
    for d in designs:
        uid = d['design_uid']
        repo = d.get('repo', '')
        uf.find(uid)  # register
        if repo:
            repo_designs[repo].append(uid)
    
    # Union designs from the same repo
    for repo, uids in repo_designs.items():
        for i in range(1, len(uids)):
            uf.union(uids[0], uids[i])
    
    # Union near-duplicate pairs
    for uid1, uid2 in near_dup_pairs:
        uf.union(uid1, uid2)
    
    # Build group mapping
    groups = uf.groups()
    uid_to_group = {}
    for root, members in groups.items():
        group_id = f"g_{hashlib.md5(root.encode()).hexdigest()[:8]}"
        for m in members:
            uid_to_group[m] = group_id
    
    logger.info(f"Built {len(groups)} groups from {len(designs)} designs")
    return uid_to_group


def split_by_groups(
    designs: list[dict],
    uid_to_group: dict[str, str],
    seed: int = 42,
    ratios: tuple[float, float, float] = (0.70, 0.15, 0.15),
    anchor_chips: list[str] | None = None,
    min_test_per_anchor: int = 30,
) -> dict[str, str]:
    """
    Split designs into train/val/test by group.
    
    Returns mapping of design_uid -> split ("train", "val", "test").
    """
    # Collect unique groups
    group_designs = defaultdict(list)
    for d in designs:
        uid = d['design_uid']
        group = uid_to_group.get(uid, uid)
        group_designs[group].append(d)
    
    all_groups = list(group_designs.keys())
    
    # Deterministic assignment by hashing group_id with seed
    def group_hash(group_id: str) -> float:
        h = hashlib.md5(f"{seed}_{group_id}".encode()).hexdigest()
        return int(h[:8], 16) / 0xFFFFFFFF
    
    train_ratio, val_ratio, test_ratio = ratios
    
    uid_to_split = {}
    split_counts = {'train': 0, 'val': 0, 'test': 0}
    
    for group_id in all_groups:
        h = group_hash(group_id)
        if h < train_ratio:
            split = 'train'
        elif h < train_ratio + val_ratio:
            split = 'val'
        else:
            split = 'test'
        
        for d in group_designs[group_id]:
            uid_to_split[d['design_uid']] = split
            split_counts[split] += 1
    
    logger.info(f"Split: train={split_counts['train']}, val={split_counts['val']}, test={split_counts['test']}")
    
    return uid_to_split

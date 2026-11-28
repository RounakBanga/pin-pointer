"""
KiCad 10 active schematic discovery (Spike E1).
Chain:
1. KiCad lock files (~<name>.kicad_sch.lck) in candidate dirs
2. Running kicad / eeschema processes via psutil (open files & cmdline)
3. Fallback: most recently modified .kicad_sch in search_roots
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable

import psutil


def is_open_in_kicad(sch_path: Path) -> bool:
    """Check if KiCad currently holds a lock file for sch_path."""
    lck = sch_path.parent / f"~{sch_path.name}.lck"
    if lck.exists():
        return True
    for proc in psutil.process_iter(["name"]):
        try:
            pname = (proc.info.get("name") or "").lower()
            if "kicad" in pname or "eeschema" in pname:
                for of in proc.open_files():
                    if Path(of.path).resolve() == sch_path.resolve():
                        return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return False


def discover_active_schematic(search_roots: Iterable[Path] | None = None) -> Path | None:
    """Discover the schematic currently open or most recently edited."""
    roots = [Path(r) for r in (search_roots or []) if Path(r).exists()]

    # 1. Lock files (~*.kicad_sch.lck)
    for root in roots:
        for lck in root.rglob("~*.kicad_sch.lck"):
            target_name = lck.name[1:-4]  # strip leading ~ and trailing .lck
            cand = lck.parent / target_name
            if cand.exists():
                return cand

    # 2. Running KiCad/eeschema process cmdline or open_files
    for proc in psutil.process_iter(["name", "cmdline"]):
        try:
            pname = (proc.info.get("name") or "").lower()
            if "kicad" not in pname and "eeschema" not in pname:
                continue
            for arg in proc.info.get("cmdline") or []:
                if arg.endswith(".kicad_sch") and Path(arg).exists():
                    return Path(arg).resolve()
            for of in proc.open_files():
                if of.path.endswith(".kicad_sch") and Path(of.path).exists():
                    return Path(of.path).resolve()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    # 3. Fallback: most recently modified .kicad_sch
    candidates: list[Path] = []
    for root in roots:
        candidates.extend(root.glob("*.kicad_sch"))
    if candidates:
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return candidates[0]

    return None

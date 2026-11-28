"""
KiCad 10 active schematic discovery (Spike E1).
Chain:
1. KiCad lock files (~<name>.kicad_sch.lck) in candidate dirs
2. Running kicad / eeschema processes via psutil (open files & cmdline)
3. Fallback: most recently modified .kicad_sch in search_roots
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Iterable

import psutil


def launch_in_kicad(sch_path: Path) -> bool:
    """Open *sch_path* in real KiCad Eeschema (detached)."""
    try:
        subprocess.Popen(["eeschema", str(Path(sch_path).resolve())], start_new_session=True)
        return True
    except OSError:
        return False


def kicad_running() -> bool:
    """True if a KiCad / Eeschema process is currently running."""
    for proc in psutil.process_iter(["name"]):
        pname = (proc.info.get("name") or "").lower()
        if pname in ("kicad", "eeschema") or pname.startswith("kicad"):
            return True
    return False


def _discover_from_kicad_mru() -> Path | None:
    """Read KiCad 10 MRU schematic/project paths from kicad_common.json."""
    cfg = Path.home() / ".config" / "kicad" / "10.0" / "kicad_common.json"
    if not cfg.exists():
        return None
    try:
        data = json.loads(cfg.read_text(encoding="utf-8", errors="ignore"))
        mru = data.get("session", {}).get("mru_path") or data.get("mru") or []
        if isinstance(mru, str):
            mru = [mru]
        for entry in mru:
            p = Path(str(entry))
            if p.suffix == ".kicad_pro":
                sch = p.with_suffix(".kicad_sch")
                if sch.exists():
                    return sch.resolve()
            elif p.suffix == ".kicad_sch" and p.exists():
                return p.resolve()
    except Exception:
        return None
    return None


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
        # Depth-limited (root + one level): an unbounded rglob over cwd/home froze the UI.
        for lck in [*root.glob("~*.kicad_sch.lck"), *root.glob("*/~*.kicad_sch.lck")]:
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

    # 3. KiCad 10 MRU in ~/.config/kicad/10.0/kicad_common.json
    mru_hit = _discover_from_kicad_mru()
    if mru_hit is not None:
        return mru_hit

    # 4. Fallback: most recently modified .kicad_sch
    candidates: list[Path] = []
    for root in roots:
        candidates.extend(root.glob("*.kicad_sch"))
    if candidates:
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return candidates[0]

    return None

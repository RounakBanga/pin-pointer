"""
KiCad 10 Scripting Console & External Bridge Plugin for Pin-Pointer.

KiCad 10 does not expose a native Eeschema action-plugin hook or schematic IPC API
(scheduled for KiCad 11). This module bridges that gap cleanly:
  - Auto-discovers the schematic currently open in KiCad
  - Queries a running `pinpointer serve` instance (or falls back to in-process inference)
  - Prints pin suggestions & omission flags directly in KiCad's Scripting Console
  - Copies KiCad S-expression snippets to the clipboard (Ctrl+V in Eeschema)
    or writes atomically to disk with backup (File -> Revert in Eeschema)
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from pinpointer.kicad.discovery import discover_active_schematic, is_open_in_kicad
from pinpointer.kicad.writer import ApplyResult, apply_suggestion, build_kicad_clipboard_snippet

DEFAULT_SERVER_URL = os.environ.get("PINPOINTER_URL", "http://127.0.0.1:8000")


def resolve_schematic(schematic: str | Path | None = None) -> Path:
    """Resolve explicit path or auto-discover the active KiCad schematic."""
    if schematic is not None:
        p = Path(schematic).expanduser().resolve()
        if not p.exists():
            raise FileNotFoundError(f"Schematic not found: {p}")
        return p

    roots = [Path.cwd(), Path.cwd() / "demo"]
    found = discover_active_schematic(roots)
    if found is None:
        raise FileNotFoundError(
            "No active KiCad schematic found. Open a .kicad_sch in KiCad or pass schematic=<path>."
        )
    return found.resolve()


def copy_to_clipboard(text: str) -> bool:
    """Copy *text* to the system clipboard on Wayland or X11."""
    candidates = [
        ["wl-copy"],
        ["xclip", "-selection", "clipboard"],
        ["xsel", "--clipboard", "--input"],
    ]
    for cmd in candidates:
        if shutil.which(cmd[0]) is None:
            continue
        try:
            subprocess.run(cmd, input=text.encode("utf-8"), check=True, timeout=2.0)
            return True
        except (OSError, subprocess.SubprocessError):
            continue
    return False


def _http_json(
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
    timeout: float = 2.0,
) -> dict[str, Any] | None:
    """Send a JSON HTTP request; returns None if the server is unreachable."""
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        return None


def _suggest_via_local_engine(sch_path: Path, chip_ref: str | None, pin: str | None) -> dict[str, Any]:
    """Run Pin-Pointer inference in-process when `pinpointer serve` is not running."""
    from pinpointer.features.builder import build_feature_vector
    from pinpointer.omission.detector import detect_omissions
    from pinpointer.parse import parse_schematic
    from pinpointer.service.engine import PinPointerEngine, collect_chip_pin_attachments

    engine = PinPointerEngine()
    engine.load_models()
    content = sch_path.read_text(encoding="utf-8", errors="replace")
    design = parse_schematic(content, file_name=sch_path.name)
    chips_info = collect_chip_pin_attachments(design, engine.anchors)

    if not chip_ref or not pin:
        all_flags: list[dict[str, Any]] = []
        for c in chips_info.values():
            all_flags.extend(
                detect_omissions(
                    chip_key=c["chip_key"],
                    chip_ref=c["chip_ref"],
                    pin_attachments=c["attachments_by_pin"],
                    rules_engine=engine.rules,
                    stage1_model=engine.stage1,
                )
            )
        return {
            "design": {"file": sch_path.name, "path": str(sch_path)},
            "chips": [
                {
                    "chip_ref": c["chip_ref"],
                    "chip_key": c["chip_key"],
                    "pins": [p["pin_key"] for p in c["pins"]],
                }
                for c in chips_info.values()
            ],
            "flags": all_flags,
        }

    chip = chips_info.get(chip_ref)
    if not chip:
        raise ValueError(f"Anchor chip {chip_ref!r} not found in {sch_path.name}. Available: {list(chips_info)}")

    pin_key = engine.anchors.canonicalize_pin(chip["chip_key"], pin)
    pin_funcs = engine.anchors.get_pin_functions(chip["chip_key"], pin_key)
    shortlist = engine.stage1.predict(
        chip_key=chip["chip_key"],
        chip_family=chip["chip_family"],
        pin_key=pin_key,
        pin_functions=pin_funcs,
    )
    filtered = engine.rules.filter_and_annotate(chip["chip_key"], pin_key, shortlist)

    if engine.stage2 and engine.stage2.model is not None and filtered:
        import numpy as np

        net_atts = [
            {"label": lbl, "role": lbl.split(":")[1] if ":" in lbl else "", "family": lbl.split(":")[0]}
            for lbl in chip["attachments_by_pin"].get(pin_key, [])
        ]
        X = np.vstack([
            build_feature_vector(
                stage1_candidate=cand,
                pin_functions=pin_funcs,
                net_attachments=net_atts,
                board_parts=chip["board_parts"],
                hints=design.hints,
                constraint_ok=cand.get("constraints", {}).get("ok", True),
                hint_embedding=None,
                candidate_embedding=engine.embedder.candidate_desc_embs.get(cand["label"]) if engine.embedder else None,
                profile_embedding=engine.embedder.candidate_profiles.get(cand["label"]) if engine.embedder else None,
            )
            for cand in filtered
        ])
        filtered = engine.stage2.rerank(filtered, X)

    top3 = [
        {
            "rank": idx,
            "label": {"raw": cand["label"]},
            "seen_in": {
                "fraction": round(cand["p_seen"], 4),
                "n": cand["n_support"],
                "denominator": cand["n_denominator"],
                "backoff_level": cand["backoff_name"],
            },
            "reasons": [
                {"type": "rule", "text": note}
                for note in cand.get("constraints", {}).get("notes", [])
            ],
        }
        for idx, cand in enumerate(filtered[:3], 1)
    ]
    flags_list = detect_omissions(
        chip_key=chip["chip_key"],
        chip_ref=chip["chip_ref"],
        pin_attachments=chip["attachments_by_pin"],
        rules_engine=engine.rules,
        stage1_model=engine.stage1,
    )
    return {
        "design": {"file": sch_path.name, "path": str(sch_path)},
        "target": {"chip_ref": chip["chip_ref"], "chip_key": chip["chip_key"], "pin": pin_key, "functions": pin_funcs},
        "abstain": len(top3) == 0,
        "top3": top3,
        "flags": flags_list,
    }


def suggest(
    chip_ref: str | None = None,
    pin: str | None = None,
    schematic: str | Path | None = None,
    *,
    copy_rank: int | None = None,
    server_url: str = DEFAULT_SERVER_URL,
) -> dict[str, Any]:
    """
    Get Pin-Pointer suggestions (or chip/flag overview if chip_ref/pin omitted).
    Uses the running `pinpointer serve` API if available, otherwise local engine.
    """
    sch_path = resolve_schematic(schematic)
    base = server_url.rstrip("/")

    data: dict[str, Any] | None = None
    loaded = _http_json("POST", f"{base}/designs/load-path", {"path": str(sch_path)})
    if loaded and "design_id" in loaded:
        did = loaded["design_id"]
        if chip_ref and pin:
            data = _http_json("POST", f"{base}/suggest", {"design_id": did, "chip_ref": chip_ref, "pin": pin})
        else:
            pins_data = _http_json("GET", f"{base}/designs/{did}/pins")
            flags_data = _http_json("GET", f"{base}/designs/{did}/flags")
            if pins_data and flags_data:
                data = {
                    "design": {"file": sch_path.name, "path": str(sch_path)},
                    "chips": [
                        {"chip_ref": c["chip_ref"], "chip_key": c["chip_key"], "pins": [p["pin_key"] for p in c["pins"]]}
                        for c in pins_data.get("chips", [])
                    ],
                    "flags": flags_data.get("flags", []),
                }

    if data is None:
        data = _suggest_via_local_engine(sch_path, chip_ref, pin)

    if "top3" in data:
        tgt = data["target"]
        print(f"\n[Pin-Pointer] {data['design']['file']} · {tgt['chip_ref']} ({tgt['chip_key']}) · {tgt['pin']}")
        if data.get("abstain"):
            print("  (abstain — no high-confidence candidate)")
        for item in data["top3"]:
            lbl = item["label"]["raw"]
            seen = item["seen_in"]
            pct = round(seen["fraction"] * 100)
            print(f"  #{item['rank']}  {lbl}  ({pct}%, n={seen['n']}/{seen['denominator']})")
        if copy_rank is not None and 1 <= copy_rank <= len(data["top3"]):
            chosen_lbl = data["top3"][copy_rank - 1]["label"]["raw"]
            snippet = build_kicad_clipboard_snippet(chosen_lbl)
            copied = copy_to_clipboard(snippet)
            status = "Copied KiCad snippet — press Ctrl+V in Eeschema" if copied else "Clipboard tool unavailable"
            print(f"  -> #{copy_rank} ({chosen_lbl}): {status}")
    else:
        print(f"\n[Pin-Pointer] {data['design']['file']} — {len(data.get('chips', []))} anchor chip(s)")
        for c in data.get("chips", []):
            print(f"  {c['chip_ref']} ({c['chip_key']}): {len(c['pins'])} pins")
        if data.get("flags"):
            print(f"  Omission flags ({len(data['flags'])}):")
            for fl in data["flags"][:8]:
                print(f"    ! [{fl['severity']}] {fl['chip_ref']}.{fl['pin']}: {fl['description']}")

    return data


def flags(schematic: str | Path | None = None, *, server_url: str = DEFAULT_SERVER_URL) -> list[dict[str, Any]]:
    """Print and return omission & datasheet lint flags for the active schematic."""
    res = suggest(None, None, schematic, server_url=server_url)
    return res.get("flags", [])


def apply(
    chip_ref: str,
    pin: str,
    label: str,
    schematic: str | Path | None = None,
    *,
    dry_run: bool = False,
) -> ApplyResult:
    """Apply a suggested component directly to the .kicad_sch file with backup."""
    sch_path = resolve_schematic(schematic)
    res = apply_suggestion(sch_path, chip_ref, pin, label, dry_run=dry_run)
    print(f"[Pin-Pointer] {res.message}")
    if res.applied and is_open_in_kicad(sch_path):
        print("  KiCad has this schematic open: choose File -> Revert in Eeschema to reload.")
    return res


def install_kicad_plugin(extra_dirs: list[Path] | None = None) -> list[Path]:
    """Install pinpointer_kicad.py into KiCad 10 scripting plugin directories."""
    target_dirs = extra_dirs or [
        Path.home() / ".local" / "share" / "kicad" / "10.0" / "scripting" / "plugins",
        Path.home() / ".config" / "kicad" / "10.0" / "scripting" / "plugins",
    ]
    src = Path(__file__).resolve()
    installed: list[Path] = []
    for d in target_dirs:
        d.mkdir(parents=True, exist_ok=True)
        dst = d / "pinpointer_kicad.py"
        shutil.copy2(src, dst)
        installed.append(dst)
    return installed

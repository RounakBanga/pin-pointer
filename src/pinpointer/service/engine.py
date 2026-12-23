"""
Shared in-process inference engine for Pin-Pointer.
Used directly by the PySide6 desktop app (no HTTP round-trip) and by FastAPI.
"""
from __future__ import annotations

import hashlib
import logging
import os
import subprocess
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from ..examples.hide_events import extract_design_attachments
from ..features.builder import build_feature_vector
from ..features.hints import HintEmbedder
from ..normalize.anchors import AnchorRegistry
from ..omission.detector import detect_omissions
from ..parse import ParsedDesign
from ..rules.engine import RulesEngine
from ..rules.repeat import demote_repeated_pulls, demote_unplaceable
from ..stage1.shortlist import Stage1Model
from ..stage2.reranker import Stage2Reranker

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# SVG disk cache — keyed by Blake2b hash of content so re-opening the same
# unchanged file skips the ~600ms kicad-cli subprocess entirely.
# The cache lives on-disk under ~/.cache/pinpointer/svg/ so it survives
# process restarts and is shared across tabs / multiple app launches.
# ---------------------------------------------------------------------------
_SVG_CACHE_DIR = Path.home() / ".cache" / "pinpointer" / "svg"
_SVG_CACHE_MAX_FILES = 30


def _svg_cache_path(content_hash: str) -> Path:
    return _SVG_CACHE_DIR / f"{content_hash}.svg"


def _content_hash(content: str) -> str:
    return hashlib.blake2b(content.encode(), digest_size=16).hexdigest()


def get_cached_svg(content: str) -> str | None:
    """Return cached SVG for *content* if it exists on disk, else None."""
    h = _content_hash(content)
    p = _svg_cache_path(h)
    if p.exists():
        try:
            p.touch(exist_ok=True)
            return p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass
    return None


def store_svg_cache(content: str, svg: str) -> None:
    """Persist *svg* to the disk cache keyed by a hash of *content*, evicting oldest entries."""
    try:
        _SVG_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        h = _content_hash(content)
        _svg_cache_path(h).write_text(svg, encoding="utf-8")
        cached = sorted(_SVG_CACHE_DIR.glob("*.svg"), key=lambda p: p.stat().st_mtime)
        while len(cached) > _SVG_CACHE_MAX_FILES:
            victim = cached.pop(0)
            victim.unlink(missing_ok=True)
    except OSError:
        pass  # cache write failure is non-fatal


def invalidate_svg_cache_for_path(path: Path) -> None:
    """Remove cached SVG for *path* by hashing its current on-disk content.

    Called when QFileSystemWatcher detects a file change so the next load
    regenerates a fresh SVG instead of returning stale cached data.
    """
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
        h = _content_hash(content)
        cp = _svg_cache_path(h)
        if cp.exists():
            cp.unlink(missing_ok=True)
            logger.debug(f"Invalidated SVG cache for {path.name}")
    except OSError:
        pass


def export_kicad_svg(content: str, include_sheet: bool = True, use_cache: bool = True) -> str | None:
    """Export schematic content to SVG using kicad-cli.

    Results are cached on disk keyed by a Blake2b hash of *content*.
    On cache hit the ~600 ms kicad-cli subprocess is skipped entirely.
    The subprocess runs with QT_QPA_PLATFORM=offscreen so kicad-cli never
    tries to open a display and never shows the Qt "not responding" force-stop
    dialog.
    """
    # --- cache lookup ---
    if use_cache:
        cached = get_cached_svg(content)
        if cached:
            logger.debug("export_kicad_svg: cache hit")
            return cached

    try:
        # Suppress kicad-cli Qt GUI: set offscreen platform + clear DISPLAY.
        # This eliminates the "application not responding" force-stop dialog
        # that appeared when running headless.
        env = os.environ.copy()
        env["QT_QPA_PLATFORM"] = "offscreen"
        env.pop("DISPLAY", None)

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            sch_file = tmp / "board.kicad_sch"
            sch_file.write_text(content, encoding="utf-8")
            out_dir = tmp / "out"
            out_dir.mkdir()
            cmd = ["kicad-cli", "sch", "export", "svg", "--no-background-color"]
            if not include_sheet:
                cmd.append("--exclude-drawing-sheet")
            cmd.extend(["-o", str(out_dir), str(sch_file)])
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=15,
                env=env,
            )
            if res.returncode == 0:
                main_svg = out_dir / "board.svg"
                if main_svg.exists():
                    svg = main_svg.read_text(encoding="utf-8", errors="replace")
                else:
                    svgs = sorted(out_dir.glob("*.svg"))
                    svg = svgs[0].read_text(encoding="utf-8", errors="replace") if svgs else None

                if svg:
                    if use_cache:
                        store_svg_cache(content, svg)
                    return svg
    except Exception as e:
        logger.debug(f"kicad-cli SVG export failed: {e}")
    return None


def collect_chip_pin_attachments(
    design: ParsedDesign,
    anchors: AnchorRegistry,
) -> dict[str, dict[str, Any]]:
    """Build per-anchor-chip summary: chip_key, pins (with mm coords), existing attachments."""
    events = extract_design_attachments(design, anchors)
    chips_info: dict[str, dict[str, Any]] = {}

    pins_by_part = defaultdict(list)
    for pin in design.pins:
        pins_by_part[pin.part_id].append(pin)

    for part in design.parts:
        if part.is_power:
            continue
        chip_key = anchors.resolve_chip(part.lib_id, part.value, part.ref)
        if not chip_key:
            continue
        chip_family = anchors.get_family(chip_key)
        pins_list = []
        for pin in pins_by_part.get(part.part_id, []):
            pk = anchors.canonicalize_pin(chip_key, pin.name, pin.number)
            funcs = anchors.get_pin_functions(chip_key, pk)
            connected = pin.pin_id in design.pin_net
            pins_list.append({
                "pin_key": pk,
                "name": pin.name,
                "number": pin.number,
                "etype": pin.etype,
                "functions": funcs,
                "connected": connected,
                "x": round(pin.x, 3),
                "y": round(pin.y, 3),
            })

        if part.ref in chips_info:
            chips_info[part.ref]["pins"].extend(pins_list)
        else:
            chips_info[part.ref] = {
                "chip_ref": part.ref,
                "chip_key": chip_key,
                "chip_family": chip_family,
                "pins": pins_list,
                "attachments_by_pin": {},
                "board_parts": [],
                "hints": design.hints,
                "context_parts": {},
            }

    for ev in events:
        ref = ev["chip_ref"]
        if ref in chips_info:
            pk = ev["pin_key"]
            chips_info[ref]["attachments_by_pin"].setdefault(pk, []).append(ev["label"])
            # every part on any pin of the chip, once: its label (first seen), pins and first pin function
            part = chips_info[ref]["context_parts"].setdefault(ev["attached_ref"], {"label": ev["label"], "pins": [], "funcs": []})
            if pk not in part["pins"]:
                part["pins"].append(pk)
            if ev["pin_functions"] and ev["pin_functions"][0] not in part["funcs"]:
                part["funcs"].append(ev["pin_functions"][0])
            if not chips_info[ref]["board_parts"]:
                chips_info[ref]["board_parts"] = ev["board_parts"]

    return chips_info


class PinPointerEngine:
    """In-process Pin-Pointer inference engine."""

    def __init__(self, root_dir: Path | None = None):
        self.root_dir = root_dir or Path(__file__).resolve().parents[3]
        self.anchors = AnchorRegistry(self.root_dir / "configs" / "anchors.yaml")
        self.rules = RulesEngine(self.root_dir / "knowledge" / "chips")
        self.stage1: Stage1Model | None = None
        self.stage2: Stage2Reranker | None = None
        self.embedder: HintEmbedder | None = None
        self.models_loaded = False
        self.ctx_vocab: list[str] | None = None   # set when the loaded Stage 2 is a cross-pin context ranker
        self._hint_cache: dict[str, np.ndarray | None] = {}
        self._suggest_cache: dict[tuple[str, str, str], dict[str, Any]] = {}
        self._filters = self._load_filters()

    def _load_filters(self) -> dict[str, Any]:
        fpath = self.root_dir / "configs" / "suggest_filters.yaml"
        if fpath.exists():
            with open(fpath) as f:
                return yaml.safe_load(f) or {}
        return {}

    def _filter_and_diversify(
        self,
        candidates: list[dict[str, Any]],
        pin_functions: list[str],
    ) -> list[dict[str, Any]]:
        """Suppress low-information labels on general pins and enforce top-3 role diversity."""
        suppress = set(self._filters.get("suppress_labels", []))
        conn_funcs = set(self._filters.get("connector_friendly_functions", []))
        max_per_fr = int(self._filters.get("max_per_family_role", 1))
        allow_conn = bool(set(pin_functions) & conn_funcs)

        cleaned = []
        for c in candidates:
            lbl = c.get("label", "")
            if lbl in suppress:
                if lbl.startswith("connector:") and allow_conn:
                    pass
                else:
                    continue
            cleaned.append(c)

        # Fallback if filtering removed everything
        pool = cleaned if cleaned else candidates

        # Diversity: limit candidates sharing (family, role)
        diverse: list[dict[str, Any]] = []
        counts_fr: dict[tuple[str, str], int] = defaultdict(int)
        overflow: list[dict[str, Any]] = []
        for c in pool:
            parts = c.get("label", "").split(":")
            fr = (parts[0], parts[1] if len(parts) > 1 else "")
            if counts_fr[fr] < max_per_fr:
                diverse.append(c)
                counts_fr[fr] += 1
            else:
                overflow.append(c)

        return diverse + overflow

    def load_models(self) -> None:
        """Load Stage 1, Stage 2, and HintEmbedder from models/."""
        s1_path = self.root_dir / "models" / "stage1.pkl"
        if s1_path.exists() and self.stage1 is None:
            self.stage1 = Stage1Model.load(s1_path)
            logger.info("Loaded Stage 1 model")

        s2_path = self.root_dir / "models" / "stage2.pkl"
        if s2_path.exists() and self.stage2 is None:
            self.stage2 = Stage2Reranker.load(s2_path)
            logger.info("Loaded Stage 2 reranker")

        emb_path = self.root_dir / "models" / "hint_embedder.pkl"
        if emb_path.exists() and self.embedder is None:
            self.embedder = HintEmbedder.load(emb_path)
            self.embedder.warmup()
            logger.info("Loaded and warmed up HintEmbedder")

        self.models_loaded = self.stage1 is not None

    def get_hint_embedding(self, design: ParsedDesign) -> np.ndarray | None:
        if not self.embedder:
            return None
        key = design.design_uid
        if key not in self._hint_cache:
            self._hint_cache[key] = self.embedder.encode_design_hints(design.hints)
        return self._hint_cache[key]

    def suggest_for_pin(
        self,
        design: ParsedDesign,
        chips_info: dict[str, dict[str, Any]],
        chip_ref: str,
        pin_name_or_key: str,
    ) -> dict[str, Any]:
        """Compute top-3 suggestions + omission flags for a chip pin."""
        t0 = time.perf_counter()
        cache_key = (design.design_uid, chip_ref, pin_name_or_key)
        if cache_key in self._suggest_cache:
            cached = dict(self._suggest_cache[cache_key])
            cached["meta"] = {"latency_ms": round((time.perf_counter() - t0) * 1000, 2)}
            return cached

        chip = chips_info.get(chip_ref)
        if not chip:
            raise KeyError(f"Anchor chip {chip_ref} not found")
        if not self.stage1:
            raise RuntimeError("Stage 1 model not loaded")

        pin_key = self.anchors.canonicalize_pin(chip["chip_key"], pin_name_or_key)
        pin_funcs = self.anchors.get_pin_functions(chip["chip_key"], pin_key)

        shortlist = self.stage1.predict(
            chip_key=chip["chip_key"],
            chip_family=chip["chip_family"],
            pin_key=pin_key,
            pin_functions=pin_funcs,
        )
        filtered = self.rules.filter_and_annotate(chip["chip_key"], pin_key, shortlist)

        # A context ranker is only used once the chip carries enough parts to give it context.
        context_ready = True
        if self.ctx_vocab is not None:
            from ..eval.candidates import CONTEXT_MIN_PARTS
            context_ready = len(chip.get("context_parts", {})) >= CONTEXT_MIN_PARTS

        if self.stage2 and self.stage2.model is not None and filtered and context_ready:
            net_atts = [
                {"label": lbl, "role": lbl.split(":")[1] if ":" in lbl else "", "family": lbl.split(":")[0]}
                for lbl in chip["attachments_by_pin"].get(pin_key, [])
            ]
            h_emb = self.get_hint_embedding(design)
            X = np.vstack([
                build_feature_vector(
                    stage1_candidate=cand,
                    pin_functions=pin_funcs,
                    net_attachments=net_atts,
                    board_parts=chip["board_parts"],
                    hints=design.hints,
                    constraint_ok=cand.get("constraints", {}).get("ok", True),
                    hint_embedding=h_emb,
                    candidate_embedding=self.embedder.candidate_desc_embs.get(cand["label"]) if self.embedder else None,
                    profile_embedding=self.embedder.candidate_profiles.get(cand["label"]) if self.embedder else None,
                )
                for cand in filtered
            ])
            if self.ctx_vocab is not None:
                from ..eval.candidates import context_features
                ev_like = {"pin_functions": pin_funcs, "pin_key": pin_key}
                parts = chip.get("context_parts", {})
                X = np.hstack([X, np.array([context_features(ev_like, parts, cand["label"], self.ctx_vocab)
                                            for cand in filtered], dtype=np.float32)])
            filtered = self.stage2.rerank(filtered, X)

        filtered = self._filter_and_diversify(filtered, pin_funcs)
        filtered = demote_repeated_pulls(filtered, pin_funcs, chip["attachments_by_pin"].get(pin_key, []), pin_key)
        filtered = demote_unplaceable(filtered)

        abstain = len(filtered) == 0
        top3 = []
        for idx, cand in enumerate(filtered[:3], 1):
            label = cand["label"]
            parts = label.split(":")
            part_or_fam = parts[0]
            role = parts[1] if len(parts) > 1 else ""
            val = parts[2] if len(parts) > 2 else ""

            reasons = [
                {
                    "type": "stats",
                    "text": f"seen in {round(cand['p_seen'] * 100)}% of designs (n={cand['n_support']})",
                }
            ]
            for note in cand.get("constraints", {}).get("notes", []):
                reasons.append({"type": "rule", "text": note})

            top3.append({
                "rank": idx,
                "label": {
                    "raw": label,
                    "part_or_family": part_or_fam,
                    "role": role,
                    "value_bucket": val,
                },
                "wiring": f"{part_or_fam} ({role}) -> {pin_key}",
                "seen_in": {
                    "fraction": round(cand["p_seen"], 4),
                    "n": cand["n_support"],
                    "denominator": cand["n_denominator"],
                    "backoff_level": cand["backoff_name"],
                },
                "score": round(float(cand.get("rerank_score", cand["p_seen"])), 4),
                "reasons": reasons,
                "constraints": cand.get("constraints", {"ok": True, "notes": []}),
            })

        flags = detect_omissions(
            chip_key=chip["chip_key"],
            chip_ref=chip["chip_ref"],
            pin_attachments=chip["attachments_by_pin"],
            rules_engine=self.rules,
            stage1_model=self.stage1,
        )

        pin_warnings = self.rules.pin_warnings(chip["chip_key"], pin_key)
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        payload = {
            "design": {"file": design.file_name},
            "target": {
                "chip_ref": chip["chip_ref"],
                "chip_key": chip["chip_key"],
                "pin": pin_key,
                "functions": pin_funcs,
            },
            "abstain": abstain,
            "reason": ("do not connect this pin" if pin_warnings else "not enough examples for this pin") if abstain else None,
            "pin_warnings": pin_warnings,
            "top3": top3,
            "flags": flags,
            "meta": {"latency_ms": latency_ms},
        }
        self._suggest_cache[cache_key] = payload
        return payload

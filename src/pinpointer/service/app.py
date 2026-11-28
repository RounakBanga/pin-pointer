"""
FastAPI inference service for Pin-Pointer.

Endpoints:
  POST /designs          - upload or load a .kicad_sch file, returns design_id
  GET  /designs/{id}/pins - list anchor chip pins for the UI selector
  GET  /designs/{id}/svg  - return SVG export of the schematic (via kicad-cli)
  POST /suggest          - {design_id, chip_ref, pin} -> top-3 + flags
  GET  /designs/{id}/flags - all omission flags for a design
  GET  /events           - SSE stream for live reload on file save
  GET  /health           - model status & manifest info
"""
from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from ..examples.hide_events import extract_design_attachments
from ..features.builder import build_feature_vector
from ..features.hints import HintEmbedder
from ..normalize.anchors import AnchorRegistry
from ..omission.detector import detect_omissions
from ..parse import ParsedDesign, parse_schematic
from ..rules.engine import RulesEngine
from ..stage1.shortlist import Stage1Model
from ..stage2.reranker import Stage2Reranker

logger = logging.getLogger(__name__)


class SuggestRequest(BaseModel):
    design_id: str
    chip_ref: str
    pin: str


class ApplyRequest(BaseModel):
    chip_ref: str
    pin: str
    label: str
    dry_run: bool = False


class LoadPathRequest(BaseModel):
    path: str


class AppState:
    def __init__(self, root_dir: Path):
        self.root_dir = root_dir
        self.anchors = AnchorRegistry(root_dir / "configs" / "anchors.yaml")
        self.rules = RulesEngine(root_dir / "knowledge" / "chips")
        self.stage1: Stage1Model | None = None
        self.stage2: Stage2Reranker | None = None
        self.embedder: HintEmbedder | None = None
        self.designs: dict[str, dict[str, Any]] = {}
        self.event_queues: list[asyncio.Queue] = []

        s1_path = root_dir / "models" / "stage1.pkl"
        if s1_path.exists():
            self.stage1 = Stage1Model.load(s1_path)
            logger.info("Loaded Stage 1 model")

        s2_path = root_dir / "models" / "stage2.pkl"
        if s2_path.exists():
            self.stage2 = Stage2Reranker.load(s2_path)
            logger.info("Loaded Stage 2 reranker")

        emb_path = root_dir / "models" / "hint_embedder.pkl"
        if emb_path.exists():
            self.embedder = HintEmbedder.load(emb_path)
            logger.info("Loaded HintEmbedder")

    def register_design(self, content: str, file_name: str, source_path: str | None = None) -> str:
        parsed = parse_schematic(content, file_name=file_name)
        did = parsed.design_uid
        version = self.designs[did]["version"] + 1 if did in self.designs else 1
        svg_text = _export_svg(content)
        hint_emb = self.embedder.encode_design_hints(parsed.hints) if self.embedder else None
        self.designs[did] = {
            "design": parsed,
            "content": content,
            "file_name": file_name,
            "source_path": source_path,
            "version": version,
            "svg": svg_text,
            "hint_emb": hint_emb,
        }
        return did

    async def broadcast(self, event_name: str, data: dict[str, Any]) -> None:
        payload = json.dumps(data)
        for q in list(self.event_queues):
            await q.put({"event": event_name, "data": payload})


def _export_svg(content: str) -> str | None:
    """Export schematic content to SVG using kicad-cli if available."""
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            sch_file = tmp / "board.kicad_sch"
            sch_file.write_text(content)
            out_dir = tmp / "out"
            out_dir.mkdir()
            res = subprocess.run(
                ["kicad-cli", "sch", "export", "svg", "-o", str(out_dir), str(sch_file)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if res.returncode == 0:
                svgs = list(out_dir.glob("*.svg"))
                if svgs:
                    return svgs[0].read_text()
    except Exception as e:
        logger.debug(f"kicad-cli SVG export skipped: {e}")
    return None


def _collect_chip_pin_attachments(
    design: ParsedDesign,
    anchors: AnchorRegistry,
) -> dict[str, dict[str, Any]]:
    """Build per-anchor-chip summary: chip_key, pins, existing attachments per pin."""
    events = extract_design_attachments(design, anchors)
    chips_info: dict[str, dict[str, Any]] = {}

    for part in design.parts:
        if part.is_power:
            continue
        chip_key = anchors.resolve_chip(part.lib_id, part.value, part.ref)
        if not chip_key:
            continue
        chip_family = anchors.get_family(chip_key)
        pins_list = []
        for pin in design.pins:
            if pin.part_id != part.part_id:
                continue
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
            }

    for ev in events:
        ref = ev["chip_ref"]
        if ref in chips_info:
            pk = ev["pin_key"]
            chips_info[ref]["attachments_by_pin"].setdefault(pk, []).append(ev["label"])
            if not chips_info[ref]["board_parts"]:
                chips_info[ref]["board_parts"] = ev["board_parts"]

    return chips_info


def create_app(root_dir: Path | None = None) -> FastAPI:
    root = root_dir or Path(__file__).resolve().parents[3]
    state = AppState(root)
    app = FastAPI(title="Pin-Pointer", version="0.1.0")
    app.state.pinpointer = state

    static_dir = root / "viewer" / "static"
    if static_dir.exists():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/", response_class=HTMLResponse)
    async def index():
        tmpl = root / "viewer" / "templates" / "index.html"
        if tmpl.exists():
            return HTMLResponse(tmpl.read_text())
        return HTMLResponse("<h1>Pin-Pointer API running</h1>")

    @app.get("/health")
    async def health():
        return {
            "status": "ok",
            "stage1_loaded": state.stage1 is not None,
            "stage2_loaded": state.stage2 is not None,
            "loaded_designs": list(state.designs.keys()),
            "rules_chips": list(state.rules.chips.keys()),
        }

    @app.get("/designs")
    async def list_designs():
        return [
            {
                "design_id": did,
                "file_name": info["file_name"],
                "version": info["version"],
                "has_svg": info["svg"] is not None,
            }
            for did, info in state.designs.items()
        ]

    @app.get("/active")
    async def active_design():
        if not state.designs:
            raise HTTPException(status_code=404, detail="No active design loaded")
        did, info = next(reversed(state.designs.items()))
        return {
            "design_id": did,
            "file_name": info["file_name"],
            "source_path": info.get("source_path"),
            "version": info["version"],
        }

    @app.post("/designs")
    async def upload_design(file: UploadFile = File(...)):
        raw = await file.read()
        content = raw.decode("utf-8", errors="replace")
        did = state.register_design(content, file_name=file.filename or "board.kicad_sch")
        await state.broadcast("design_updated", {"design_id": did, "file_name": file.filename})
        return {"design_id": did, "file_name": file.filename}

    @app.post("/designs/load-path")
    async def load_design_path(req: LoadPathRequest):
        p = Path(req.path)
        if not p.exists():
            raise HTTPException(status_code=404, detail=f"File not found: {req.path}")
        content = p.read_text(encoding="utf-8", errors="replace")
        did = state.register_design(content, file_name=p.name, source_path=str(p))
        await state.broadcast("design_updated", {"design_id": did, "file_name": p.name})
        return {"design_id": did, "file_name": p.name}

    @app.get("/designs/{design_id}/svg")
    async def get_svg(design_id: str):
        info = state.designs.get(design_id)
        if not info:
            raise HTTPException(status_code=404, detail="Design not found")
        if not info["svg"]:
            raise HTTPException(status_code=404, detail="SVG not available")
        return Response(content=info["svg"], media_type="image/svg+xml")

    @app.get("/designs/{design_id}/pins")
    async def get_pins(design_id: str):
        info = state.designs.get(design_id)
        if not info:
            raise HTTPException(status_code=404, detail="Design not found")
        chips_info = _collect_chip_pin_attachments(info["design"], state.anchors)
        return {
            "design_id": design_id,
            "file_name": info["file_name"],
            "chips": [
                {
                    "chip_ref": c["chip_ref"],
                    "chip_key": c["chip_key"],
                    "chip_family": c["chip_family"],
                    "pins": c["pins"],
                }
                for c in chips_info.values()
            ],
        }

    @app.get("/designs/{design_id}/flags")
    async def get_flags(design_id: str):
        info = state.designs.get(design_id)
        if not info:
            raise HTTPException(status_code=404, detail="Design not found")
        chips_info = _collect_chip_pin_attachments(info["design"], state.anchors)
        all_flags = []
        for c in chips_info.values():
            flags = detect_omissions(
                chip_key=c["chip_key"],
                chip_ref=c["chip_ref"],
                pin_attachments=c["attachments_by_pin"],
                rules_engine=state.rules,
                stage1_model=state.stage1,
            )
            all_flags.extend(flags)
        return {"design_id": design_id, "flags": all_flags}

    @app.post("/designs/{design_id}/apply")
    async def apply_design_suggestion(design_id: str, req: ApplyRequest):
        from ..kicad.writer import apply_suggestion

        info = state.designs.get(design_id)
        if not info:
            raise HTTPException(status_code=404, detail="Design not found")
        src_path = info.get("source_path")
        if not src_path:
            raise HTTPException(status_code=400, detail="Design has no local file path for write-back")
        res = apply_suggestion(Path(src_path), req.chip_ref, req.pin, req.label, dry_run=req.dry_run)
        if res.applied:
            content = Path(src_path).read_text(encoding="utf-8", errors="replace")
            state.register_design(content, file_name=Path(src_path).name, source_path=src_path)
            await state.broadcast("design_updated", {"design_id": design_id, "file_name": Path(src_path).name})
        return {
            "applied": res.applied,
            "new_refs": res.new_refs,
            "backup_path": res.backup_path,
            "message": res.message,
            "diff": res.diff_text,
        }

    @app.post("/suggest")
    async def suggest(req: SuggestRequest):
        t0 = time.perf_counter()
        info = state.designs.get(req.design_id)
        if not info:
            raise HTTPException(status_code=404, detail="Design not found")
        if not state.stage1:
            raise HTTPException(status_code=503, detail="Stage 1 model not loaded yet")

        design: ParsedDesign = info["design"]
        chips_info = _collect_chip_pin_attachments(design, state.anchors)
        chip = chips_info.get(req.chip_ref)
        if not chip:
            raise HTTPException(status_code=404, detail=f"Anchor chip {req.chip_ref} not found")

        pin_key = state.anchors.canonicalize_pin(chip["chip_key"], req.pin)
        pin_funcs = state.anchors.get_pin_functions(chip["chip_key"], pin_key)

        shortlist = state.stage1.predict(
            chip_key=chip["chip_key"],
            chip_family=chip["chip_family"],
            pin_key=pin_key,
            pin_functions=pin_funcs,
        )

        # Apply datasheet rules filter & annotations
        filtered = state.rules.filter_and_annotate(chip["chip_key"], pin_key, shortlist)

        # Stage 2 rerank if loaded and candidates exist
        if state.stage2 and state.stage2.model is not None and filtered:
            import numpy as np

            net_atts = [
                {"label": lbl, "role": lbl.split(":")[1] if ":" in lbl else "", "family": lbl.split(":")[0]}
                for lbl in chip["attachments_by_pin"].get(pin_key, [])
            ]
            h_emb = info.get("hint_emb")
            X = np.vstack([
                build_feature_vector(
                    stage1_candidate=cand,
                    pin_functions=pin_funcs,
                    net_attachments=net_atts,
                    board_parts=chip["board_parts"],
                    hints=design.hints,
                    constraint_ok=cand.get("constraints", {}).get("ok", True),
                    hint_embedding=h_emb,
                    candidate_embedding=state.embedder.candidate_desc_embs.get(cand["label"]) if state.embedder else None,
                    profile_embedding=state.embedder.candidate_profiles.get(cand["label"]) if state.embedder else None,
                )
                for cand in filtered
            ])
            filtered = state.stage2.rerank(filtered, X)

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
            rules_engine=state.rules,
            stage1_model=state.stage1,
        )

        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        return {
            "design": {"file": info["file_name"], "version": info["version"]},
            "target": {
                "chip_ref": chip["chip_ref"],
                "chip_key": chip["chip_key"],
                "pin": pin_key,
                "functions": pin_funcs,
            },
            "abstain": abstain,
            "reason": "not enough examples for this pin" if abstain else None,
            "top3": top3,
            "flags": flags,
            "meta": {"latency_ms": latency_ms},
        }

    @app.get("/events")
    async def events(request: Request):
        queue: asyncio.Queue = asyncio.Queue()
        state.event_queues.append(queue)

        async def event_generator():
            try:
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                        yield msg
                    except asyncio.TimeoutError:
                        yield {"event": "ping", "data": "{}"}
            finally:
                if queue in state.event_queues:
                    state.event_queues.remove(queue)

        return EventSourceResponse(event_generator())

    return app

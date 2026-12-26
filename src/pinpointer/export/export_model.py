"""
Write the portable model bundle (JSON, format "pinpointer-model" version 2) consumed by the native engine.

One file holds everything the C++ side needs, so the engine has no Python, YAML or pickle dependency:
anchors, datasheet rules, suggestion filters, Stage 1 count tables (training insertion order and
most_common() order are preserved, because ties are broken by them), the Stage 2 LightGBM text model and
optional hashed name-hint profiles.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

FORMAT = "pinpointer-model"
VERSION = 2


def _anchors(root: Path) -> dict[str, Any]:
    data = yaml.safe_load(open(root / "configs" / "anchors.yaml")) or {}
    chips = []
    for key, cfg in (data.get("chips") or {}).items():
        chips.append({
            "key": str(key),
            "family": str(cfg.get("family", key)),
            "aliases": [str(a) for a in cfg.get("aliases", [])],
            "pin_map": {str(k): str(v) for k, v in (cfg.get("pin_map") or {}).items()},
            "pin_functions": {str(k): [str(x) for x in v] for k, v in (cfg.get("pin_functions") or {}).items()},
        })
    return {"chips": chips}


def _rules(root: Path) -> list[dict[str, Any]]:
    out = []
    for path in sorted((root / "knowledge" / "chips").glob("*.yaml")):
        data = yaml.safe_load(open(path))
        if data and "chip_key" in data:
            out.append({
                "chip_key": data["chip_key"],
                "constraints": [
                    {"pin": c.get("pin", ""), "pin_aliases": c.get("pin_aliases", []), "type": c.get("type", ""),
                     "description": c.get("description", "")}
                    for c in data.get("constraints", [])
                ],
                "essentials_source": data.get("essentials_source", ""),
                "essentials": [
                    {"pins": [str(x) for x in e.get("pins", [])], "label": e.get("label", ""), "value": str(e.get("value", "")),
                     "rail": e.get("rail", ""), "per_pin": bool(e.get("per_pin", False)), "power": e.get("power", ""),
                     "why": e.get("why", "")}
                    for e in data.get("essentials", [])
                ],
                "expected_attachments": [
                    {
                        "pin": e.get("pin", ""),
                        "pin_aliases": e.get("pin_aliases", []),
                        "attachment": e.get("attachment", ""),
                        "description": e.get("description", ""),
                        "prevalence_expected": e.get("prevalence_expected"),
                        "severity": e.get("severity", "warning"),
                    }
                    for e in data.get("expected_attachments", [])
                ],
            })
    return out


def _filters(root: Path) -> dict[str, Any]:
    path = root / "configs" / "suggest_filters.yaml"
    data = (yaml.safe_load(open(path)) if path.exists() else {}) or {}
    return {
        "suppress_labels": list(data.get("suppress_labels", [])),
        "connector_friendly_functions": list(data.get("connector_friendly_functions", [])),
        "max_per_family_role": int(data.get("max_per_family_role", 1)),
    }


def _stage1(s1) -> dict[str, Any]:
    def keyed(counts, denoms, nkey):
        rows = []
        seen = set()
        for key, counter in counts.items():
            parts = list(key) if nkey == 2 else [key]
            rows.append(parts + [[[lbl, int(n)] for lbl, n in counter.most_common()], int(denoms.get(key, 0))])
            seen.add(key)
        for key, d in denoms.items():
            if key not in seen:
                parts = list(key) if nkey == 2 else [key]
                rows.append(parts + [[], int(d)])
        return rows

    return {
        "shortlist_size": s1.shortlist_size,
        "n_min": s1.n_min,
        "n_abstain": s1.n_abstain,
        "tables": {
            "chip_pin": keyed(s1.counts_chip_pin, s1.denom_chip_pin, 2),
            "chip_func": keyed(s1.counts_chip_func, s1.denom_chip_func, 2),
            "family_func": keyed(s1.counts_family_func, s1.denom_family_func, 2),
            "func": keyed(s1.counts_func, s1.denom_func, 1),
        },
    }


def context_feature_names(vocab) -> list[str]:
    """Names of the cross-pin context features appended to the 50 base features (order = columns of the model)."""
    from ..eval.candidates import CONTEXT_NAMES
    return list(CONTEXT_NAMES) + [f"ctx_bag:{v}" for v in vocab]


def _stage2(s2, context_vocab=None) -> dict[str, Any]:
    if s2 is None or s2.model is None:
        return {"feature_names": [], "lightgbm": None}
    booster = s2.model
    best = getattr(booster, "best_iteration", 0) or -1
    names = list(s2.feature_names)
    out: dict[str, Any] = {"lightgbm": booster.model_to_string(num_iteration=best if best > 0 else None)}
    if context_vocab is not None:                       # additive: older readers ignore "context"
        names = names + context_feature_names(context_vocab)
        from ..eval.candidates import CONTEXT_MIN_PARTS
        out["context"] = {"vocab": list(context_vocab), "min_parts": CONTEXT_MIN_PARTS}
    out["feature_names"] = names
    return out


def _hints(embedder) -> dict[str, Any]:
    if embedder is None:
        return {"kind": "none"}
    from ..features.hashed_hints import DIM

    return {
        "kind": "hashed_ngram_v1",
        "dim": DIM,
        "profiles": {k: [float(x) for x in v] for k, v in embedder.candidate_profiles.items()},
        "descs": {k: [float(x) for x in v] for k, v in embedder.candidate_desc_embs.items()},
    }


def build_bundle(root: Path, stage1, stage2=None, embedder=None, name: str = "pinpointer", context_vocab=None) -> dict[str, Any]:
    return {
        "format": FORMAT,
        "version": VERSION,
        "name": name,
        "anchors": _anchors(root),
        "rules": _rules(root),
        "filters": _filters(root),
        "stage1": _stage1(stage1),
        "stage2": _stage2(stage2, context_vocab),
        "hints": _hints(embedder),
    }


def export_model(root: Path, out_path: Path, stage1, stage2=None, embedder=None, name: str = "pinpointer",
                 context_vocab=None) -> Path:
    bundle = build_bundle(root, stage1, stage2, embedder, name, context_vocab)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w") as f:
        json.dump(bundle, f, separators=(",", ":"), ensure_ascii=False)
    return out_path

"""
Hint embedding engine — encodes schematic hint strings (filename, title,
comments, net labels) and candidate descriptors using all-MiniLM-L6-v2,
and builds per-candidate training hint profiles.
"""
from __future__ import annotations

import logging
import pickle
from collections import defaultdict
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)


class HintEmbedder:
    """Caches unique hint embeddings and candidate profiles on CPU."""

    def __init__(self, model_name: str = "all-MiniLM-L6-v2"):
        self.model_name = model_name
        self._model = None
        self.text_cache: dict[str, np.ndarray] = {}
        self.candidate_profiles: dict[str, np.ndarray] = {}
        self.candidate_desc_embs: dict[str, np.ndarray] = {}

    def _get_model(self):
        if self._model is None:
            from sentence_transformers import SentenceTransformer

            try:
                self._model = SentenceTransformer(self.model_name, device="cpu", local_files_only=True)
            except Exception:
                self._model = SentenceTransformer(self.model_name, device="cpu")
        return self._model

    def warmup(self) -> None:
        """Pre-load SentenceTransformer weights (safe to call from a background thread)."""
        self._get_model()

    @staticmethod
    def hints_to_text(hints: list[dict[str, str]]) -> str:
        """Concatenate non-empty hint texts into a single query string."""
        parts = []
        for h in hints:
            t = str(h.get("text", "")).strip()
            if t and not t.startswith("Net-(") and not t.startswith("unconnected-("):
                parts.append(t.replace(".kicad_sch", "").replace("_", " ").replace("-", " "))
        # Deduplicate while preserving order
        seen = set()
        uniq = []
        for p in parts:
            pl = p.lower()
            if pl not in seen:
                seen.add(pl)
                uniq.append(p)
        return " | ".join(uniq[:20])

    def encode_texts(self, texts: list[str]) -> dict[str, np.ndarray]:
        """Encode unique non-cached texts in batches."""
        missing = [t for t in set(texts) if t and t not in self.text_cache]
        if missing:
            model = self._get_model()
            embs = model.encode(missing, batch_size=64, show_progress_bar=False, normalize_embeddings=True)
            for t, vec in zip(missing, embs):
                self.text_cache[t] = vec.astype(np.float32)
        return {t: self.text_cache[t] for t in texts if t in self.text_cache}

    def encode_design_hints(self, hints: list[dict[str, str]]) -> np.ndarray | None:
        text = self.hints_to_text(hints)
        if not text:
            return None
        if text not in self.text_cache:
            model = self._get_model()
            vec = model.encode([text], show_progress_bar=False, normalize_embeddings=True)[0]
            self.text_cache[text] = vec.astype(np.float32)
        return self.text_cache[text]

    def fit_profiles(self, train_events: list[dict]) -> None:
        """Compute mean hint embedding (candidate profile) from train split only."""
        hint_texts = [self.hints_to_text(ev.get("hints", [])) for ev in train_events]
        cand_labels = sorted({ev["label"] for ev in train_events})
        cand_descs = {lbl: lbl.replace(":", " ").replace("_", " ") for lbl in cand_labels}

        self.encode_texts([t for t in hint_texts if t] + list(cand_descs.values()))

        for lbl, desc in cand_descs.items():
            if desc in self.text_cache:
                self.candidate_desc_embs[lbl] = self.text_cache[desc]

        accum: dict[str, list[np.ndarray]] = defaultdict(list)
        for ev, ht in zip(train_events, hint_texts):
            if ht and ht in self.text_cache:
                accum[ev["label"]].append(self.text_cache[ht])

        for lbl, vecs in accum.items():
            mean_vec = np.mean(vecs, axis=0)
            norm = np.linalg.norm(mean_vec)
            if norm > 0:
                mean_vec = mean_vec / norm
            self.candidate_profiles[lbl] = mean_vec.astype(np.float32)

        logger.info(
            f"Fitted HintEmbedder: {len(self.candidate_profiles)} candidate profiles, "
            f"{len(self.text_cache)} cached strings"
        )

    def save(self, path: Path) -> None:
        """Save profiles & descriptor embeddings (without the heavy transformer weights)."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "model_name": self.model_name,
            "candidate_profiles": self.candidate_profiles,
            "candidate_desc_embs": self.candidate_desc_embs,
        }
        with open(path, "wb") as f:
            pickle.dump(payload, f)

    @classmethod
    def load(cls, path: Path) -> "HintEmbedder":
        with open(path, "rb") as f:
            payload = pickle.load(f)
        obj = cls(model_name=payload["model_name"])
        obj.candidate_profiles = payload["candidate_profiles"]
        obj.candidate_desc_embs = payload["candidate_desc_embs"]
        return obj

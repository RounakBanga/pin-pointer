"""
Deterministic hashed character-n-gram text embedding for name hints.

Replaces the all-MiniLM-L6-v2 hint embedder with something that is byte-for-byte reproducible in C++
(so the engine inside KiCad needs no neural network). Spec ("hashed_ngram_v1"):

  text      = hints_to_text(hints)            (same filtering/dedup as HintEmbedder.hints_to_text)
  bytes     = text.encode("utf-8"), ASCII A-Z lower-cased, other bytes unchanged
  words     = maximal runs of bytes in [0-9a-z] or >= 0x80
  for each word w: s = b" " + w + b" "; for n in 3..5: every length-n byte window of s is an n-gram
  h         = FNV-1a 32-bit (offset 2166136261, prime 16777619) of the n-gram bytes
  index     = h % DIM ; sign = -1 if (h & 0x80000000) else +1 ; vec[index] += sign
  embedding = vec / ||vec||_2        (zero vector stays zero)

Candidate-description embedding = embed(label with ':' and '_' replaced by ' ').
Candidate profile = L2-normalised mean of the hint embeddings of the training events with that label.
Stored profile/description vectors are rounded to float32 so Python and C++ read identical numbers.
"""
from __future__ import annotations

import logging
from collections import defaultdict

import numpy as np

from .hints import HintEmbedder

logger = logging.getLogger(__name__)

DIM = 256
NGRAMS = (3, 4, 5)
FNV_OFFSET = 2166136261
FNV_PRIME = 16777619


def _fnv1a(data: bytes) -> int:
    h = FNV_OFFSET
    for b in data:
        h ^= b
        h = (h * FNV_PRIME) & 0xFFFFFFFF
    return h


def _words(raw: bytes) -> list[bytes]:
    out, cur = [], bytearray()
    for b in raw:
        if 48 <= b <= 57 or 97 <= b <= 122 or b >= 128:
            cur.append(b)
        else:
            if cur:
                out.append(bytes(cur))
                cur = bytearray()
    if cur:
        out.append(bytes(cur))
    return out


def embed_text(text: str, dim: int = DIM) -> np.ndarray:
    raw = bytes((b + 32) if 65 <= b <= 90 else b for b in text.encode("utf-8"))
    vec = np.zeros(dim, dtype=np.float64)
    for w in _words(raw):
        s = b" " + w + b" "
        for n in NGRAMS:
            for i in range(0, len(s) - n + 1):
                h = _fnv1a(s[i:i + n])
                vec[h % dim] += -1.0 if (h & 0x80000000) else 1.0
    norm = float(np.sqrt(np.dot(vec, vec)))
    return vec / norm if norm > 0 else vec


def _f32(v: np.ndarray) -> np.ndarray:
    return v.astype(np.float32).astype(np.float64)


class HashedHintEmbedder(HintEmbedder):
    """Drop-in replacement for HintEmbedder with no model weights."""

    def __init__(self, dim: int = DIM):
        super().__init__(model_name="hashed_ngram_v1")
        self.dim = dim

    def warmup(self) -> None:  # nothing to load
        return

    def encode_texts(self, texts: list[str]) -> dict[str, np.ndarray]:
        for t in set(texts):
            if t and t not in self.text_cache:
                self.text_cache[t] = embed_text(t, self.dim)
        return {t: self.text_cache[t] for t in texts if t in self.text_cache}

    def encode_design_hints(self, hints: list[dict[str, str]]):
        text = self.hints_to_text(hints)
        if not text:
            return None
        if text not in self.text_cache:
            self.text_cache[text] = embed_text(text, self.dim)
        return self.text_cache[text]

    def fit_profiles(self, train_events: list[dict]) -> None:
        hint_texts = [self.hints_to_text(ev.get("hints", [])) for ev in train_events]
        cand_labels = sorted({ev["label"] for ev in train_events})
        for lbl in cand_labels:
            desc = lbl.replace(":", " ").replace("_", " ")
            self.candidate_desc_embs[lbl] = _f32(embed_text(desc, self.dim))
        accum: dict[str, list[np.ndarray]] = defaultdict(list)
        for ev, ht in zip(train_events, hint_texts):
            if ht:
                accum[ev["label"]].append(self.encode_texts([ht])[ht])
        for lbl, vecs in accum.items():
            mean_vec = np.mean(vecs, axis=0)
            n = float(np.linalg.norm(mean_vec))
            self.candidate_profiles[lbl] = _f32(mean_vec / n) if n > 0 else _f32(mean_vec)
        logger.info("Fitted HashedHintEmbedder: %d profiles, dim=%d", len(self.candidate_profiles), self.dim)

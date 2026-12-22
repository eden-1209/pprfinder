"""§8: L2-normalised embeddings, raw cosine clipped at 0."""
from __future__ import annotations

import math
from collections import Counter
from typing import Protocol

import numpy as np

from . import text

DEFAULT_MODEL = "minishlab/potion-base-8M"


class Embedder(Protocol):
    name: str  # "model2vec" | "tfidf"; selects the noise floor
    def encode(self, texts: list[str]): ...


def _l2_normalise(m: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return m / norms


class Model2VecEmbedder:
    name = "model2vec"  # minishlab/potion-base-8M, import lazily

    def __init__(self, model_name: str = DEFAULT_MODEL):
        self.model_name = model_name
        self._model = None

    def _load(self):
        if self._model is None:
            from model2vec import StaticModel  # lazy: optional dependency
            self._model = StaticModel.from_pretrained(self.model_name)
        return self._model

    def encode(self, texts: list[str]) -> np.ndarray:
        model = self._load()
        vecs = np.asarray(model.encode([t or "" for t in texts]), dtype=float)
        if vecs.ndim == 1:
            vecs = vecs.reshape(1, -1)
        return _l2_normalise(vecs)


class TfidfEmbedder:
    """NumPy TF-IDF over the pool passed to the first encode() call."""
    name = "tfidf"

    def __init__(self):
        self.vocab: dict[str, int] = {}
        self.idf: np.ndarray | None = None

    @staticmethod
    def _tokens(s: str) -> list[str]:
        return [text.stem(t) for t in text.tokenize(s)]

    def fit(self, texts: list[str]) -> "TfidfEmbedder":
        docs = [self._tokens(t) for t in texts]
        df: Counter = Counter()
        for toks in docs:
            df.update(set(toks))
        self.vocab = {w: i for i, w in enumerate(sorted(df))}
        n = max(1, len(docs))
        self.idf = np.array([math.log((1 + n) / (1 + df[w])) + 1.0 for w in self.vocab],
                            dtype=float)
        return self

    def encode(self, texts: list[str]) -> np.ndarray:
        if not self.vocab:
            self.fit(texts)
        assert self.idf is not None
        m = np.zeros((len(texts), len(self.vocab)), dtype=float)
        for row, t in enumerate(texts):
            toks = self._tokens(t)
            if not toks:
                continue
            counts = Counter(toks)
            total = len(toks)
            for w, c in counts.items():
                j = self.vocab.get(w)
                if j is not None:
                    m[row, j] = (c / total) * self.idf[j]
        return _l2_normalise(m)


def cosine(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Cosine similarity rows, clipped at 0 (§8)."""
    sims = a @ b.T if a.ndim == 2 and b.ndim == 2 else a @ b
    return np.clip(np.asarray(sims, dtype=float), 0.0, 1.0)


def get_embedder(preferred: str = "model2vec") -> tuple[Embedder, str | None]:
    """Return (embedder, fallback_reason). Degrades to TF-IDF when model2vec is absent."""
    if preferred == "tfidf":
        return TfidfEmbedder(), None
    try:
        emb = Model2VecEmbedder()
        emb._load()
        return emb, None
    except Exception as e:  # missing package, offline model download, ...
        return TfidfEmbedder(), f"model2vec unavailable ({type(e).__name__}); using tfidf"

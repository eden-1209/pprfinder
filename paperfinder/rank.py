"""§10: min-max similarity, winsorised impact percentile (never delete landmarks), recency, MMR.

Impact is winsorised, not removed: log1p(citations/year) is clipped at the 99th percentile
and converted to a percentile rank. A paper with 50,000 citations is a landmark, not noise;
deleting it would be a bug, not a feature.
"""
from __future__ import annotations

import math
from datetime import date

import numpy as np

from .config import MMR_LAMBDA, RECENCY_HALF_LIFE, Weights


def _minmax(x: np.ndarray) -> np.ndarray:
    if x.size == 0:
        return x
    lo, hi = float(x.min()), float(x.max())
    if hi - lo <= 1e-12:
        return np.ones_like(x, dtype=float)
    return (x - lo) / (hi - lo)


def _impact_pct(papers, now: int) -> list[float | None]:
    raw = []
    present = [i for i, p in enumerate(papers) if p.citations is not None]
    for i in present:
        p = papers[i]
        age = max(1, now - p.year) if p.year else 1
        raw.append(math.log1p(max(0, p.citations) / age))
    out: list[float | None] = [None] * len(papers)
    if not raw:
        return out
    arr = np.asarray(raw, dtype=float)
    cap = float(np.quantile(arr, 0.99))
    arr = np.minimum(arr, cap)
    n = len(present)
    for k, i in enumerate(present):
        v = arr[k]
        less = float(np.sum(arr < v))
        equal = float(np.sum(arr == v))
        out[i] = (less + 0.5 * equal) / n
    return out


def rank(papers, vectors, weights: Weights, top: int, current_year: int | None = None) -> list:
    """Score, optionally diversify with MMR, then restore descending score order for display."""
    if not papers:
        return []
    now = current_year or date.today().year
    vecs = np.asarray(vectors, dtype=float) if vectors is not None else None
    sims = np.asarray([p.similarity for p in papers], dtype=float)
    sim_norm = _minmax(sims)
    impact = _impact_pct(papers, now)
    recency = [0.5 ** (max(0, now - p.year) / RECENCY_HALF_LIFE) if p.year else 0.0 for p in papers]

    w = weights
    scores = []
    for i, p in enumerate(papers):
        comps = {"relevance": float(sim_norm[i]), "recency": float(recency[i])}
        imp = impact[i]
        if imp is not None:
            comps["impact"] = float(imp)
        total_w = w.relevance + w.recency + (w.impact if imp is not None else 0.0)
        num = w.relevance * comps["relevance"] + w.recency * comps["recency"]
        if imp is not None:
            num += w.impact * comps["impact"]
        p.score = num / total_w if total_w > 0 else 0.0
        p.components = comps
        scores.append(p.score)

    k = min(max(1, top), len(papers))
    order: list[int] = []
    if vecs is not None and k < len(papers) and vecs.size:
        remaining = list(range(len(papers)))
        first = max(remaining, key=lambda i: (scores[i], -i))
        order.append(first)
        remaining.remove(first)
        while remaining and len(order) < k:
            def mmr(i: int) -> float:
                max_sim = max(float(vecs[i] @ vecs[j]) for j in order)
                return MMR_LAMBDA * sim_norm[i] - (1 - MMR_LAMBDA) * max_sim
            nxt = max(remaining, key=lambda i: (mmr(i), scores[i], -i))
            order.append(nxt)
            remaining.remove(nxt)
        # Restore score ordering for display so the ranking reads monotonically.
        order.sort(key=lambda i: (-scores[i], i))
    else:
        order = sorted(range(len(papers)), key=lambda i: (-scores[i], i))[:k]

    result = []
    for pos, i in enumerate(order, 1):
        p = papers[i]
        p.rank = pos
        result.append(p)
    return result

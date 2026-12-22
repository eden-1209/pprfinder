"""§9: exact DOI/title, then cosine >= DUP_COSINE (O(n^2), pools under a few thousand).
Keep the higher citations/max(1, age)."""
from __future__ import annotations

from datetime import date

import numpy as np

from . import text
from .config import DUP_COSINE


def _impact(p, now: int) -> float:
    age = max(1, now - p.year) if p.year else 1
    return (p.citations or 0) / age


def dedupe(papers, vectors=None, current_year: int | None = None) -> tuple[list, int]:
    """Return (kept_papers, removed_count). Vectors align with the input papers."""
    now = current_year or date.today().year
    vecs = None
    if vectors is not None:
        vecs = np.asarray(vectors, dtype=float)
    removed = 0

    # Exact duplicates: same normalised DOI or same normalised title.
    kept_idx: list[int] = []
    by_doi: dict[str, int] = {}
    by_title: dict[str, int] = {}
    for i, p in enumerate(papers):
        doi = text.norm_doi(p.doi)
        title = text.norm_title(p.title)
        match = None
        if doi and doi in by_doi:
            match = by_doi[doi]
        elif title and title in by_title:
            match = by_title[title]
        if match is None:
            kept_idx.append(i)
            if doi:
                by_doi[doi] = i
            if title:
                by_title.setdefault(title, i)
        else:
            removed += 1
            if _impact(p, now) > _impact(papers[match], now):
                kept_idx[kept_idx.index(match)] = i
                if doi:
                    by_doi[doi] = i
                if title:
                    by_title[title] = i

    # Fuzzy duplicates: abstract cosine >= DUP_COSINE.
    if vecs is not None:
        accepted: list[int] = []
        for i in kept_idx:
            dup_at = None
            for a_pos, a in enumerate(accepted):
                cos = float(vecs[i] @ vecs[a])
                if cos >= DUP_COSINE:
                    dup_at = a_pos
                    break
            if dup_at is None:
                accepted.append(i)
            else:
                removed += 1
                a = accepted[dup_at]
                if _impact(papers[i], now) > _impact(papers[a], now):
                    accepted[dup_at] = i
        kept_idx = accepted

    return [papers[i] for i in kept_idx], removed

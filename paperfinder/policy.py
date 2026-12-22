"""§5: derive thresholds from the flagged keywords.

target_keep     = clamp(0.55 - 0.35*r_bar, 0.15, 0.60)
abs_floor       = clamp(quantile(sims, 1-target_keep), NOISE_FLOOR, 0.75)
modz_cut        = -(3.5 - r_bar)   # tighter (more negative) for specific queries; see README q1
iqr_mult        = clamp(1.5 + 0.5*log10(pool_size/50), 1.0, 2.5)
cut             = max(iqr_floor, modz_floor, abs_floor)
min_anchor_hits = 0 if no anchors, 1 if <=2, else min(3, ceil(n/2))
weights         = intent multipliers, renormalise, keep relevance >= 0.50
fallback        = pool_size < 10, zero anchors, degenerate sims, or missing input; never NaN
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date

import numpy as np

from .config import NOISE_FLOOR, Bounds, Limits, Weights

# Fixed defaults used when policy.mode == "fallback" (§5.5).
FALLBACK_TARGET_KEEP = 0.35
FALLBACK_MODZ_CUT = -3.0
FALLBACK_IQR_MULT = 1.5

# Intent classes that change the ranking weights (§5.2).
FOUNDATIONAL_FLAGS = {"foundational", "historical"}
RECENCY_FLAGS = {"recency"}
REVIEW_FLAGS = {"review"}


@dataclass
class Policy:
    mode: str = "fallback"
    rarity_source: str = "static"
    n_anchors: int = 0
    anchors: list = field(default_factory=list)
    r_bar: float = 0.0
    r_max: float = 0.0
    target_keep: float | None = None
    abs_floor: float = 0.0
    modz_cut: float = FALLBACK_MODZ_CUT
    iqr_mult: float = FALLBACK_IQR_MULT
    effective_cut: float = 0.0
    cut_bound_by: str = "abs"
    min_anchor_hits: int = 0
    weights: Weights = field(default_factory=Weights)
    max_age: int = 30
    clamps_fired: list = field(default_factory=list)

    def to_dict(self) -> dict:
        w = self.weights
        return {
            "mode": self.mode,
            "rarity_source": self.rarity_source,
            "n_anchors": self.n_anchors,
            "anchors": list(self.anchors),
            "r_bar": round(self.r_bar, 4),
            "target_keep": None if self.target_keep is None else round(self.target_keep, 4),
            "abs_floor": round(self.abs_floor, 4),
            "modz_cut": round(self.modz_cut, 4),
            "iqr_mult": round(self.iqr_mult, 4),
            "effective_cut": round(self.effective_cut, 4),
            "min_anchor_hits": self.min_anchor_hits,
            "weights": {"relevance": round(w.relevance, 4),
                        "impact": round(w.impact, 4),
                        "recency": round(w.recency, 4)},
            "max_age": self.max_age,
            "clamps_fired": list(self.clamps_fired),
        }


def clamp(value: float, lo: float, hi: float, name: str, fired: list) -> float:
    out = min(max(value, lo), hi)
    if out != value and name not in fired:
        fired.append(name)
    return out


def _noise_floor(embedder: str) -> float:
    return NOISE_FLOOR.get(embedder, NOISE_FLOOR["tfidf"])


def _iqr_mult(pool_size: int, fired: list) -> float:
    raw = 1.5 + 0.5 * math.log10(max(pool_size, 1) / 50.0)
    return clamp(raw, *Bounds().iqr_mult, "iqr_mult", fired)


def _anchor_hits(n_anchors: int, fired: list) -> int:
    if n_anchors <= 0:
        return 0
    hits = 1 if n_anchors <= 2 else math.ceil(0.5 * n_anchors)
    lo, hi = Bounds().min_anchor_hits
    return int(clamp(hits, lo, hi, "min_anchor_hits", fired))


def _floors(arr: np.ndarray, iqr_mult: float, modz_cut: float, abs_floor: float):
    """Return (effective_cut, binding_rule). Degenerate distributions never produce NaN."""
    if arr.size == 0:
        return abs_floor, "abs"
    q1, med, q3 = np.quantile(arr, [0.25, 0.5, 0.75])
    iqr = float(q3 - q1)
    iqr_floor = float(q1 - iqr_mult * iqr)

    mad = float(np.median(np.abs(arr - med)))
    if mad > 0:
        modz_floor = float(med + (modz_cut / 0.6745) * mad)
    else:
        std = float(arr.std())
        if std > 0:
            modz_floor = float(arr.mean() + modz_cut * std)
        else:
            modz_floor = float(med)  # all similarities identical (or zero spread)
    floors = {"iqr": iqr_floor, "modz": modz_floor, "abs": float(abs_floor)}
    rule = max(floors, key=lambda k: floors[k])
    cut = floors[rule]
    if not math.isfinite(cut):
        cut, rule = float(abs_floor), "abs"
    return cut, rule


def _weights(intent_flags: set[str], fired: list) -> Weights:
    base = Weights()
    rel, imp, rec = base.relevance, base.impact, base.recency
    flags = set(intent_flags or ())
    if flags & FOUNDATIONAL_FLAGS:
        rec *= 0.3
        imp *= 1.6
    if flags & RECENCY_FLAGS:
        rec *= 1.8
        imp *= 0.7
    if flags & REVIEW_FLAGS:
        imp *= 1.3
    total = rel + imp + rec
    rel, imp, rec = rel / total, imp / total, rec / total
    lo, hi = Bounds().w_rel
    clamped = clamp(rel, lo, hi, "w_rel", fired)
    if clamped != rel:
        rel = clamped
        rest = 1.0 - rel
        if imp + rec <= 0:
            imp = rec = rest / 2.0
        else:
            imp, rec = imp / (imp + rec) * rest, rec / (imp + rec) * rest
    return Weights(relevance=rel, impact=imp, recency=rec)


def derive_policy(n_anchors: int, r_bar: float, r_max: float, sims, intent_flags: set[str],
                  pool_size: int, embedder: str, anchors=None, max_age: int | None = None,
                  rarity_source: str = "static") -> Policy:
    fired: list = []
    noise = _noise_floor(embedder)
    p = Policy()
    p.rarity_source = rarity_source
    p.n_anchors = int(n_anchors or 0)
    p.anchors = list(anchors or [])
    p.r_max = float(r_max) if r_max is not None and math.isfinite(r_max) else 0.0
    p.max_age = int(clamp(max_age if max_age is not None else Limits().max_age,
                          *Bounds().max_age, "max_age", fired))

    arr = np.asarray(list(sims) if sims is not None else [], dtype=float).ravel()
    arr = arr[np.isfinite(arr)] if arr.size else arr
    valid_pool = isinstance(pool_size, (int, float)) and pool_size >= 10

    r_bar_ok = r_bar is not None and math.isfinite(float(r_bar))
    p.r_bar = float(r_bar) if r_bar_ok else 0.0

    degenerate = (not valid_pool or arr.size == 0 or p.n_anchors == 0 or not r_bar_ok
                  or float(np.ptp(arr)) == 0.0)
    if degenerate:
        p.mode = "fallback"
        p.target_keep = FALLBACK_TARGET_KEEP
        p.modz_cut = FALLBACK_MODZ_CUT
        p.iqr_mult = FALLBACK_IQR_MULT
        if arr.size:
            q = float(np.quantile(arr, 1 - FALLBACK_TARGET_KEEP))
            p.abs_floor = clamp(max(q, noise), noise, Bounds().abs_floor_max, "abs_floor", fired)
        else:
            p.abs_floor = noise
        p.min_anchor_hits = _anchor_hits(p.n_anchors, fired)
        p.weights = Weights()
        p.effective_cut, p.cut_bound_by = _floors(arr, p.iqr_mult, p.modz_cut, p.abs_floor)
        p.clamps_fired = fired
        return p

    p.mode = "adaptive"
    p.target_keep = clamp(0.55 - 0.35 * p.r_bar, *Bounds().target_keep, "target_keep", fired)
    q = float(np.quantile(arr, 1 - p.target_keep))
    p.abs_floor = clamp(max(q, noise), noise, Bounds().abs_floor_max, "abs_floor", fired)
    p.modz_cut = clamp(-(3.5 - 1.0 * p.r_bar), *Bounds().modz_cut, "modz_cut", fired)
    p.iqr_mult = _iqr_mult(int(pool_size), fired)
    p.effective_cut, p.cut_bound_by = _floors(arr, p.iqr_mult, p.modz_cut, p.abs_floor)
    p.min_anchor_hits = _anchor_hits(p.n_anchors, fired)
    p.weights = _weights(intent_flags, fired)
    p.clamps_fired = fired
    return p


_YEAR_RANGE = re.compile(r"\b(19\d{2}|20\d{2}|2100)\s*(?:-|–|to)\s*(19\d{2}|20\d{2}|2100)\b")
_SINCE_YEAR = re.compile(r"\b(?:since|from|after|between|in)\s+(19\d{2}|20\d{2}|2100)\b")
_ANY_YEAR = re.compile(r"\b(19\d{2}|20\d{2}|2100)\b")
_LAST_N = re.compile(r"\blast\s+(\d{1,2})\s+years?\b")


def parse_max_age(topic: str, default: int = 30, now_year: int | None = None) -> int:
    """§5.2 year window. Conservative: 1900-2100 years, 'last N years', 'past decade'."""
    now = now_year or date.today().year
    low = topic.lower()
    age = None
    m = _YEAR_RANGE.search(low) or _SINCE_YEAR.search(low) or _ANY_YEAR.search(low)
    if m:
        year = int(m.group(1))
        if 1900 <= year <= 2100:
            age = now - year
    if age is None:
        m = _LAST_N.search(low)
        if m:
            age = int(m.group(1))
    if age is None and "past decade" in low:
        age = 10
    if age is None:
        return int(default)
    return int(clamp(age, *Bounds().max_age, "max_age", []))

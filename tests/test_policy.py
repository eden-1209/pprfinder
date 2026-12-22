import math

import numpy as np
import pytest

from paperfinder.policy import (FALLBACK_IQR_MULT, FALLBACK_MODZ_CUT, FALLBACK_TARGET_KEEP,
                                Policy, _weights, clamp, derive_policy, parse_max_age)


def sims_dist(n=50, lo=0.10, hi=0.90):
    return list(np.linspace(lo, hi, n))


def test_specific_vs_broad():
    sims = sims_dist()
    specific = derive_policy(3, 0.9, 0.95, sims, set(), 100, "model2vec")
    broad = derive_policy(3, 0.2, 0.25, sims, set(), 100, "model2vec")
    assert specific.mode == broad.mode == "adaptive"
    assert specific.target_keep < broad.target_keep
    assert specific.abs_floor >= broad.abs_floor
    # Tighter z cut for specific queries: threshold is higher (closer to zero).
    assert specific.modz_cut > broad.modz_cut
    assert specific.effective_cut >= broad.effective_cut


def test_foundational_shifts_weights():
    base = derive_policy(3, 0.5, 0.5, sims_dist(), set(), 100, "tfidf")
    found = derive_policy(3, 0.5, 0.5, sims_dist(), {"foundational"}, 100, "tfidf")
    assert found.weights.impact > base.weights.impact
    assert found.weights.recency < base.weights.recency
    assert found.weights.relevance >= 0.50
    assert math.isclose(found.weights.relevance + found.weights.impact + found.weights.recency,
                        1.0, rel_tol=1e-9)
    # relevance never drops below 0.50 under every intent combination
    all_flags = {"foundational", "historical", "recency", "review"}
    sub = set()
    for f in all_flags:
        for extra in (set(), {f}):
            flags = sub | extra
            w = _weights(flags, [])
            assert w.relevance >= 0.50 - 1e-12
            assert math.isclose(w.relevance + w.impact + w.recency, 1.0, rel_tol=1e-9)
        sub.add(f)


def test_clamps_recorded():
    # clamp() itself fires at each boundary and records the name
    fired = []
    assert clamp(0.9, 0.15, 0.60, "target_keep", fired) == 0.60
    assert clamp(0.01, 0.15, 0.60, "target_keep", fired) == 0.15
    assert fired == ["target_keep"]
    for name in ("abs_floor", "modz_cut", "iqr_mult", "min_anchor_hits", "w_rel", "max_age"):
        f = []
        clamp(100.0, -1.0, 1.0, name, f)
        assert name in f

    # derive_policy fires iqr_mult, abs_floor, max_age and min_anchor_hits clamps
    high = list(np.linspace(0.90, 0.99, 40))
    p = derive_policy(20, 0.5, 0.5, high, set(), 100000, "tfidf", max_age=500)
    assert p.iqr_mult == 2.5
    assert p.abs_floor == 0.75
    assert p.max_age == 60
    assert p.min_anchor_hits == 3
    for name in ("iqr_mult", "abs_floor", "max_age", "min_anchor_hits"):
        assert name in p.clamps_fired


def test_degenerate_inputs_fallback():
    cases = [
        derive_policy(3, 0.5, 0.5, [0.5] * 20, set(), 50, "tfidf"),       # identical sims
        derive_policy(3, 0.5, 0.5, sims_dist(5), set(), 5, "tfidf"),       # small pool
        derive_policy(0, 0.0, 0.0, sims_dist(), set(), 100, "tfidf"),      # zero anchors
        derive_policy(3, None, None, sims_dist(), set(), 100, "tfidf"),    # missing input
        derive_policy(3, 0.5, 0.5, [], set(), 100, "tfidf"),               # no sims
    ]
    for p in cases:
        assert isinstance(p, Policy)
        assert p.mode == "fallback"
        assert p.target_keep == FALLBACK_TARGET_KEEP
        assert p.modz_cut == FALLBACK_MODZ_CUT
        assert p.iqr_mult == FALLBACK_IQR_MULT
        for value in (p.r_bar, p.abs_floor, p.effective_cut, p.max_age):
            assert math.isfinite(value)
        assert p.n_anchors == 0 or p.min_anchor_hits >= 0


def test_monotonic_in_r_bar():
    sims = sims_dist()
    prev_keep = None
    prev_floor = None
    for r_bar in np.linspace(0.0, 1.0, 21):
        p = derive_policy(3, float(r_bar), float(r_bar), sims, set(), 100, "model2vec")
        assert p.mode == "adaptive"
        if prev_keep is not None:
            assert p.target_keep <= prev_keep + 1e-12
            assert p.abs_floor >= prev_floor - 1e-12
        prev_keep = p.target_keep
        prev_floor = p.abs_floor


def test_parse_max_age():
    assert parse_max_age("bone loss since 2015", now_year=2026) == 11
    assert parse_max_age("papers 2015-2020 on bone loss", now_year=2026) == 11
    assert parse_max_age("last 5 years of bone research", now_year=2026) == 5
    assert parse_max_age("the past decade of bone research", now_year=2026) == 10
    assert parse_max_age("bone density loss", default=30, now_year=2026) == 30
    assert parse_max_age("bone loss since 1850", default=30, now_year=2026) == 30
    assert parse_max_age("bone loss in 2026", default=30, now_year=2026) == 1  # clamped to 1

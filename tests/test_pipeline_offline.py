import json
from pathlib import Path

import pytest

from paperfinder import pipeline, report

FIXTURES = Path(__file__).parent / "fixtures"

CASES = [
    {
        "topic": "bone density loss in astronauts during long-duration spaceflight",
        "pool": "pool_bones.json",
        "top": ["10.1000/bones.001", "10.1000/bones.008"],
        "anchors": ["long duration spaceflight"],
        "filters": {"short_abstract": 1, "too_old": 1, "retracted": 1,
                    "non_research": 1, "non_english": 1},
        "removed": {"topical_outliers": 6, "anchor_gate": 3, "duplicates": 1},
        "after_filters": 12,
        "final": 2,
        "min_anchor_hits": 1,
        "effective_cut": 0.4588,
    },
    {
        "topic": "graph neural network for molecular property prediction",
        "pool": "pool_gnn.json",
        "top": ["10.1000/gnn.002", "10.1000/gnn.003"],
        "anchors": ["molecular property prediction"],
        "filters": {"short_abstract": 1, "too_old": 1},
        "removed": {"topical_outliers": 7, "anchor_gate": 1, "duplicates": 1},
        "after_filters": 11,
        "final": 2,
        "min_anchor_hits": 1,
        "effective_cut": 0.5482,
    },
    {
        "topic": "physical exercise and cardiovascular health: a systematic review",
        "pool": "pool_broad.json",
        "top": ["10.1000/broad.001", "10.1000/broad.007", "10.1000/broad.009",
                "10.1000/broad.002"],
        "anchors": ["cardiovascular health"],
        "filters": {"short_abstract": 1, "retracted": 1, "non_english": 1,
                    "non_research": 1},
        "removed": {"topical_outliers": 7, "anchor_gate": 1, "duplicates": 0},
        "after_filters": 12,
        "final": 4,
        "min_anchor_hits": 1,
        "effective_cut": 0.262,
    },
]


def run_case(case):
    pool = json.loads((FIXTURES / case["pool"]).read_text("utf-8"))
    return pipeline.run(case["topic"], pool=pool, top=5, embedder="tfidf", current_year=2026)


@pytest.mark.parametrize("case", CASES, ids=[c["pool"] for c in CASES])
def test_top5_ordering(case):
    result = run_case(case)
    assert [p.doi for p in result.papers] == case["top"]
    assert [p.rank for p in result.papers] == list(range(1, len(case["top"]) + 1))
    # scores read monotonically and every row reports its components
    scores = [p.score for p in result.papers]
    assert scores == sorted(scores, reverse=True)
    for p in result.papers:
        assert {"relevance", "recency"} <= set(p.components)


@pytest.mark.parametrize("case", CASES, ids=[c["pool"] for c in CASES])
def test_diagnostic_counts(case):
    result = run_case(case)
    d = result.diagnostics
    pol = result.policy
    assert d["sources"] == {"fixture": {"returned": len(json.loads(
        (FIXTURES / case["pool"]).read_text("utf-8")))}}
    assert d["filters"] == case["filters"]
    assert d["removed"] == case["removed"]
    assert d["after_filters"] == case["after_filters"]
    assert d["final"] == case["final"]
    assert d["embedder"] == "tfidf"
    assert pol.mode == "adaptive"
    assert pol.rarity_source == "pool"
    assert pol.anchors == case["anchors"]
    assert pol.n_anchors == len(case["anchors"])
    assert pol.min_anchor_hits == case["min_anchor_hits"]
    assert round(pol.effective_cut, 4) == case["effective_cut"]
    assert pol.clamps_fired == []


def test_json_schema_and_explain():
    pool = json.loads((FIXTURES / "pool_bones.json").read_text("utf-8"))
    result = pipeline.run(CASES[0]["topic"], pool=pool, top=5, embedder="tfidf",
                          current_year=2026)
    plain = json.loads(report.to_json(result, explain=False))
    explained = json.loads(report.to_json(result, explain=True))
    assert set(plain) == {"query", "policy", "papers", "diagnostics"}
    assert set(plain["query"]) == {"topic", "retrieval_query", "keyphrases"}
    assert plain["query"]["retrieval_query"] == "bone density loss astronauts long duration spaceflight"
    for key in ("mode", "rarity_source", "n_anchors", "anchors", "r_bar", "target_keep",
                "abs_floor", "modz_cut", "iqr_mult", "effective_cut", "min_anchor_hits",
                "weights", "max_age", "clamps_fired"):
        assert key in plain["policy"]
    assert "components" not in plain["papers"][0]
    assert set(explained["papers"][0]["components"]) == {"relevance", "impact", "recency"}
    for row in plain["papers"]:
        for key in ("rank", "title", "year", "venue", "doi", "url", "pdf_url", "citations",
                    "source", "similarity", "anchor_hits", "score"):
            assert key in row


def test_year_window_from_topic():
    pool = json.loads((FIXTURES / "pool_bones.json").read_text("utf-8"))
    result = pipeline.run(CASES[0]["topic"] + " since 2022", pool=pool, top=5,
                          embedder="tfidf", current_year=2026)
    assert result.policy.max_age == 4
    assert all(p.year >= 2022 for p in result.papers)

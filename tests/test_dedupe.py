import numpy as np

from paperfinder.dedupe import dedupe
from paperfinder.sources.base import Paper


def mk(title, year, cites, doi=None):
    return Paper(title=title, year=year, citations=cites, doi=doi, abstract="x")


def test_doi_match():
    papers = [mk("First title", 2020, 10, "10.1/A"), mk("Other title", 2020, 50, "https://doi.org/10.1/a")]
    kept, removed = dedupe(papers, current_year=2026)
    assert removed == 1 and len(kept) == 1
    assert kept[0].citations == 50


def test_title_match():
    papers = [mk("Bone-Loss: A Study!", 2020, 10, "10.1/a"),
              mk("bone loss a study", 2020, 50, "10.1/b")]
    kept, removed = dedupe(papers, current_year=2026)
    assert removed == 1 and len(kept) == 1
    assert kept[0].doi == "10.1/b"


def test_fuzzy_match():
    papers = [mk("A", 2020, 10, "10.1/a"), mk("B", 2020, 20, "10.1/b"),
              mk("C", 2020, 30, "10.1/c")]
    v = np.array([[1.0, 0.0], [0.999, 0.04], [0.0, 1.0]])
    v = v / np.linalg.norm(v, axis=1, keepdims=True)
    kept, removed = dedupe(papers, v, current_year=2026)
    assert removed == 1
    assert [p.title for p in kept] == ["B", "C"]


def test_keeps_higher_impact():
    # same year: more citations wins; different years: citations / age wins
    papers = [mk("A", 2025, 5, "10.1/a"), mk("B", 2016, 60, "10.1/a")]
    kept, removed = dedupe(papers, current_year=2026)
    assert removed == 1
    # B impact = 60/10 = 6, A impact = 5/1 = 5 -> B kept
    assert kept[0].title == "B"
    kept, removed = dedupe([mk("A", 2025, 50, "10.1/a"), mk("B", 2016, 60, "10.1/a")],
                           current_year=2026)
    assert kept[0].title == "A"  # 50/1 > 60/10

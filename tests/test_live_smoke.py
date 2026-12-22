"""Live smoke test (§12.7). Skipped by default; run with `pytest -m network`."""
import pytest

from paperfinder import pipeline
from paperfinder.sources.base import fetch

pytestmark = pytest.mark.network


def test_live_smoke():
    result = pipeline.run("microgravity bone density loss in astronauts",
                          sources="europepmc,crossref,doaj", top=5, per_source=10,
                          embedder="tfidf")
    assert result.papers
    for p in result.papers:
        if p.pdf_url:
            body, err = fetch(p.pdf_url, "paperfinder/0.1 (mailto:test@example.org)",
                              timeout=20, tries=1)
            assert err is None and body, f"{p.pdf_url} failed: {err}"

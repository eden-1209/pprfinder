"""§7: eligibility rules, applied in spec order, counting each drop."""
from __future__ import annotations

from datetime import date

from . import text
from .config import MIN_ABSTRACT_WORDS

NON_RESEARCH_TYPES = ("editorial", "erratum", "letter", "comment", "paratext",
                      "peer-review", "peer review", "dataset", "grant")


def _drop(counts: dict, key: str) -> None:
    counts[key] = counts.get(key, 0) + 1


def apply_filters(papers, max_age: int, oa_only: bool = False,
                  current_year: int | None = None) -> tuple[list, dict]:
    now = current_year or date.today().year
    kept = []
    counts: dict[str, int] = {}
    for p in papers:
        if not (p.title or "").strip():
            _drop(counts, "empty_title")
            continue
        if len(text.tokenize(p.abstract)) < MIN_ABSTRACT_WORDS:
            _drop(counts, "short_abstract")
            continue
        if p.year is None or p.year < 1900 or p.year > now + 1:
            _drop(counts, "bad_year")
            continue
        if now - p.year > max_age:
            _drop(counts, "too_old")
            continue
        if p.is_retracted:
            _drop(counts, "retracted")
            continue
        raw_lang = p.language
        if isinstance(raw_lang, (list, tuple)):
            raw_lang = " ".join(str(x) for x in raw_lang)
        lang = str(raw_lang or "").strip().lower()
        if lang and not lang.startswith(("en", "english")):
            _drop(counts, "non_english")
            continue
        raw_type = p.pub_type
        if isinstance(raw_type, (list, tuple)):
            raw_type = "; ".join(str(x) for x in raw_type)
        ptype = str(raw_type or "").strip().lower()
        if ptype and any(t in ptype for t in NON_RESEARCH_TYPES) and "article" not in ptype:
            _drop(counts, "non_research")
            continue
        if oa_only and not (p.is_oa or p.pdf_url):
            _drop(counts, "not_oa")
            continue
        kept.append(p)
    return kept, counts

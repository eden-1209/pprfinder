"""api_key param; retraction flags and OA locations (spec §6)."""
from __future__ import annotations

import json
import logging
import urllib.parse

from .. import text
from ..config import Limits, SourceConfig
from .base import Paper, fetch

log = logging.getLogger(__name__)


def _reconstruct_abstract(inv: dict | None) -> str:
    if not inv:
        return ""
    positions: list[tuple[int, str]] = []
    for word, idxs in inv.items():
        for i in idxs or []:
            positions.append((int(i), word))
    positions.sort()
    return " ".join(w for _, w in positions)


class OpenAlex:
    name = "openalex"
    requires_key = True

    def __init__(self, api_key: str | None = None,
                 user_agent: str = SourceConfig().user_agent,
                 timeout: int = Limits().timeout, tries: int = Limits().retries,
                 email: str | None = None):
        self.api_key = api_key or SourceConfig().api_keys.get("openalex")
        self.user_agent = user_agent
        self.timeout = timeout
        self.tries = tries
        self.email = email
        self.last_error: str | None = None

    def search(self, query: str, limit: int) -> list[Paper]:
        self.last_error = None
        if not self.api_key:
            self.last_error = "missing api key"
            return []
        try:
            url = ("https://api.openalex.org/works?search="
                   f"{urllib.parse.quote_plus(query)}&per-page={int(limit)}"
                   f"&api-key={urllib.parse.quote(self.api_key)}")
            if self.email:
                url += f"&mailto={urllib.parse.quote(self.email)}"
            body, err = fetch(url, self.user_agent, timeout=self.timeout, tries=self.tries)
            if body is None:
                self.last_error = err or "no response"
                return []
            data = json.loads(body)
            out: list[Paper] = []
            for item in data.get("results") or []:
                title = text.clean(item.get("title"))
                if not title:
                    continue
                loc = item.get("primary_location") or {}
                src = (loc.get("source") or {}).get("display_name") or ""
                best = item.get("best_oa_location") or {}
                oa = item.get("open_access") or {}
                pdf = best.get("pdf_url")
                landing = best.get("landing_page_url") or oa.get("oa_url")
                doi_raw = item.get("doi") or ""
                doi = doi_raw.replace("https://doi.org/", "") if doi_raw else None
                out.append(Paper(
                    title=title, abstract=_reconstruct_abstract(item.get("abstract_inverted_index")),
                    year=item.get("publication_year"), venue=src, doi=doi,
                    url=landing or doi_raw, pdf_url=pdf,
                    citations=item.get("cited_by_count"), source=self.name,
                    pub_type=str(item.get("type") or ""),
                    language=str(item.get("language") or ""),
                    is_retracted=bool(item.get("is_retracted")),
                    is_oa=bool(oa.get("is_oa") or pdf),
                ))
            return out
        except Exception as e:
            self.last_error = f"{type(e).__name__}: {e}"
            log.warning("openalex search failed: %s", self.last_error)
            return []

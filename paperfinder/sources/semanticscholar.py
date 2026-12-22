"""1 RPS with key; optional only (spec §6)."""
from __future__ import annotations

import json
import logging
import urllib.parse

from .. import text
from ..config import Limits, SourceConfig
from .base import Paper, fetch

log = logging.getLogger(__name__)
_FIELDS = ("title,abstract,year,venue,externalIds,url,openAccessPdf,citationCount,"
           "publicationTypes,isOpenAccess,isRetracted")


class SemanticScholar:
    name = "semanticscholar"
    requires_key = True

    def __init__(self, api_key: str | None = None,
                 user_agent: str = SourceConfig().user_agent,
                 timeout: int = Limits().timeout, tries: int = Limits().retries):
        self.api_key = api_key or SourceConfig().api_keys.get("semanticscholar")
        self.user_agent = user_agent
        self.timeout = timeout
        self.tries = tries
        self.last_error: str | None = None

    def search(self, query: str, limit: int) -> list[Paper]:
        self.last_error = None
        if not self.api_key:
            self.last_error = "missing api key"
            return []
        try:
            url = ("https://api.semanticscholar.org/graph/v1/paper/search?"
                   f"query={urllib.parse.quote_plus(query)}&limit={int(limit)}&fields={_FIELDS}")
            body, err = fetch(url, self.user_agent, timeout=self.timeout, tries=self.tries,
                              headers={"x-api-key": self.api_key})
            if body is None:
                self.last_error = err or "no response"
                return []
            data = json.loads(body)
            out: list[Paper] = []
            for item in data.get("data") or []:
                title = text.clean(item.get("title"))
                if not title:
                    continue
                doi = (item.get("externalIds") or {}).get("DOI")
                oa = item.get("openAccessPdf") or {}
                types = item.get("publicationTypes") or []
                out.append(Paper(
                    title=title, abstract=text.clean(item.get("abstract")),
                    year=item.get("year"), venue=item.get("venue") or "", doi=doi,
                    url=item.get("url") or "", pdf_url=oa.get("url"),
                    citations=item.get("citationCount"), source=self.name,
                    pub_type="; ".join(types) if types else "article",
                    language="", is_retracted=bool(item.get("isRetracted")),
                    is_oa=bool(item.get("isOpenAccess") or oa.get("url")),
                ))
            return out
        except Exception as e:
            self.last_error = f"{type(e).__name__}: {e}"
            log.warning("semanticscholar search failed: %s", self.last_error)
            return []

"""Open-access aggregator (spec §6)."""
from __future__ import annotations

import json
import logging
import urllib.parse

from .. import text
from ..config import Limits, SourceConfig
from .base import Paper, fetch

log = logging.getLogger(__name__)


class CORE:
    name = "core"
    requires_key = True

    def __init__(self, api_key: str | None = None,
                 user_agent: str = SourceConfig().user_agent,
                 timeout: int = Limits().timeout, tries: int = Limits().retries):
        self.api_key = api_key or SourceConfig().api_keys.get("core")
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
            url = ("https://api.core.ac.uk/v3/search/works?"
                   f"q={urllib.parse.quote_plus(query)}&limit={int(limit)}")
            body, err = fetch(url, self.user_agent, timeout=self.timeout, tries=self.tries,
                              headers={"Authorization": f"Bearer {self.api_key}"})
            if body is None:
                self.last_error = err or "no response"
                return []
            data = json.loads(body)
            out: list[Paper] = []
            for item in data.get("results") or []:
                title = text.clean(item.get("title"))
                if not title:
                    continue
                links = item.get("links") or []
                pdf = item.get("downloadUrl") or (links[0].get("url") if links else None)
                lang = ((item.get("language") or {}).get("code")
                        if isinstance(item.get("language"), dict) else str(item.get("language") or ""))
                out.append(Paper(
                    title=title, abstract=text.clean(item.get("abstract")),
                    year=item.get("yearPublished"), venue=item.get("publisher") or "",
                    doi=item.get("doi"), url=item.get("sourceFulltextUrls", [None])[0] or pdf or "",
                    pdf_url=pdf, citations=item.get("citationCount"), source=self.name,
                    pub_type=str(item.get("documentType") or "article"), language=lang or "",
                    is_oa=True,
                ))
            return out
        except Exception as e:
            self.last_error = f"{type(e).__name__}: {e}"
            log.warning("core search failed: %s", self.last_error)
            return []

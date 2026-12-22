"""Everything returned is open access; no citation counts (spec §6)."""
from __future__ import annotations

import json
import logging
import urllib.parse

from .. import text
from ..config import Limits, SourceConfig
from .base import Paper, fetch

log = logging.getLogger(__name__)


class DOAJ:
    name = "doaj"
    requires_key = False

    def __init__(self, user_agent: str = SourceConfig().user_agent,
                 timeout: int = Limits().timeout, tries: int = Limits().retries):
        self.user_agent = user_agent
        self.timeout = timeout
        self.tries = tries
        self.last_error: str | None = None

    def search(self, query: str, limit: int) -> list[Paper]:
        self.last_error = None
        try:
            if not query.strip():
                return []
            url = ("https://doaj.org/api/search/articles/"
                   f"{urllib.parse.quote(query, safe='')}?pageSize={int(limit)}")
            body, err = fetch(url, self.user_agent, timeout=self.timeout, tries=self.tries)
            if body is None:
                self.last_error = err or "no response"
                return []
            data = json.loads(body)
            out: list[Paper] = []
            for res in data.get("results") or []:
                bib = res.get("bibjson") or {}
                title = text.clean(bib.get("title"))
                if not title:
                    continue
                journal = (bib.get("journal") or {}).get("title") or ""
                doi = None
                for ident in bib.get("identifier") or []:
                    if (ident.get("type") or "").lower() == "doi" and ident.get("id"):
                        doi = ident["id"]
                        break
                landing = pdf = None
                for link in bib.get("link") or []:
                    u = link.get("url")
                    if not u:
                        continue
                    if link.get("type") == "fulltext":
                        landing = landing or u
                        if (link.get("content_type") or "").lower() == "application/pdf":
                            pdf = pdf or u
                    if not landing:
                        landing = u
                year = bib.get("year")
                try:
                    year = int(year) if year is not None else None
                except (TypeError, ValueError):
                    year = None
                lang = (bib.get("journal") or {}).get("language") or ""
                if isinstance(lang, (list, tuple)):
                    lang = ", ".join(str(x) for x in lang)
                out.append(Paper(
                    title=title, abstract=text.clean(bib.get("abstract")), year=year,
                    venue=text.clean(journal), doi=doi,
                    url=landing or (f"https://doi.org/{doi}" if doi else ""),
                    pdf_url=pdf or landing, citations=None, source=self.name,
                    pub_type="article", language=str(lang),
                    is_oa=True,
                ))
            return out
        except Exception as e:
            self.last_error = f"{type(e).__name__}: {e}"
            log.warning("doaj search failed: %s", self.last_error)
            return []

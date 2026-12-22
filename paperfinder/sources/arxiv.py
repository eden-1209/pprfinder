"""AND-ed bare terms; long quoted phrases are rejected (spec §6)."""
from __future__ import annotations

import logging
import urllib.parse
import xml.etree.ElementTree as ET

from .. import text
from ..config import Limits, SourceConfig
from .base import Paper, fetch

log = logging.getLogger(__name__)
ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV = "{http://arxiv.org/schemas/atom}"


class Arxiv:
    name = "arxiv"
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
            terms = [t for t in query.split() if t]
            if not terms:
                return []
            sq = "+AND+".join(f"all:{urllib.parse.quote_plus(t)}" for t in terms)
            url = (f"http://export.arxiv.org/api/query?search_query={sq}"
                   f"&start=0&max_results={int(limit)}&sortBy=relevance")
            body, err = fetch(url, self.user_agent, timeout=self.timeout, tries=self.tries)
            if body is None:
                self.last_error = err or "no response"
                return []
            root = ET.fromstring(body)
            out: list[Paper] = []
            for entry in root.findall(f"{ATOM}entry"):
                title = text.clean(entry.findtext(f"{ATOM}title"))
                if not title or title.lower() == "error":
                    continue
                abstract = text.clean(entry.findtext(f"{ATOM}summary"))
                published = entry.findtext(f"{ATOM}published") or ""
                year = int(published[:4]) if published[:4].isdigit() else None
                ident = text.clean(entry.findtext(f"{ATOM}id"))
                doi = text.clean(entry.findtext(f"{ARXIV}doi")) or None
                journal_ref = text.clean(entry.findtext(f"{ARXIV}journal_ref"))
                pdf = None
                for link in entry.findall(f"{ATOM}link"):
                    if link.get("title") == "pdf" or link.get("type") == "application/pdf":
                        pdf = link.get("href")
                authors = entry.findall(f"{ATOM}author")
                first_author = text.clean(authors[0].findtext(f"{ATOM}name")) if authors else ""
                out.append(Paper(
                    title=title, abstract=abstract, year=year,
                    venue=journal_ref or ("arXiv" + (f" ({first_author})" if first_author else "")),
                    doi=doi, url=ident, pdf_url=pdf or ident,
                    citations=None, source=self.name, pub_type="article",
                    language="en", is_oa=True,
                ))
            return out
        except Exception as e:  # never raise from search()
            self.last_error = f"{type(e).__name__}: {e}"
            log.warning("arxiv search failed: %s", self.last_error)
            return []

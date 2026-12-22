"""Send mailto; clean() the JATS abstracts (spec §6)."""
from __future__ import annotations

import json
import logging
import urllib.parse

from .. import text
from ..config import Limits, SourceConfig
from .base import Paper, fetch

log = logging.getLogger(__name__)
_SELECT = ("title,abstract,issued,container-title,DOI,URL,is-referenced-by-count,"
           "type,language,link,author")


class Crossref:
    name = "crossref"
    requires_key = False

    def __init__(self, user_agent: str = SourceConfig().user_agent,
                 timeout: int = Limits().timeout, tries: int = Limits().retries,
                 email: str | None = None):
        self.user_agent = user_agent
        self.timeout = timeout
        self.tries = tries
        self.email = email or SourceConfig().email
        self.last_error: str | None = None

    def search(self, query: str, limit: int) -> list[Paper]:
        self.last_error = None
        try:
            url = ("https://api.crossref.org/works?query="
                   f"{urllib.parse.quote_plus(query)}&rows={int(limit)}")
            if self.email:
                url += f"&mailto={urllib.parse.quote(self.email)}"
            body, err = fetch(url, self.user_agent, timeout=self.timeout, tries=self.tries)
            if body is None:
                self.last_error = err or "no response"
                return []
            data = json.loads(body)
            out: list[Paper] = []
            for item in (data.get("message") or {}).get("items") or []:
                titles = item.get("title") or []
                title = text.clean(titles[0]) if titles else ""
                if not title:
                    continue
                abstract = text.clean(item.get("abstract"))
                year = None
                parts = ((item.get("issued") or {}).get("date-parts") or [[]])[0]
                if parts and isinstance(parts[0], int):
                    year = parts[0]
                venues = item.get("container-title") or []
                doi = item.get("doi")
                pdf = None
                for link in item.get("link") or []:
                    if (link.get("content-type") or "").lower() == "application/pdf":
                        pdf = link.get("URL")
                        break
                out.append(Paper(
                    title=title, abstract=abstract, year=year,
                    venue=text.clean(venues[0]) if venues else "",
                    doi=doi, url=item.get("URL") or (f"https://doi.org/{doi}" if doi else ""),
                    pdf_url=pdf, citations=item.get("is-referenced-by-count"),
                    source=self.name, pub_type=str(item.get("type") or ""),
                    language=str(item.get("language") or ""), is_oa=pdf is not None,
                ))
            return out
        except Exception as e:
            self.last_error = f"{type(e).__name__}: {e}"
            log.warning("crossref search failed: %s", self.last_error)
            return []

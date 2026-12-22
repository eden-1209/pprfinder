"""resultType=core, citedByCount, OA full-text URLs (spec §6)."""
from __future__ import annotations

import json
import logging
import urllib.parse

from .. import text
from ..config import Limits, SourceConfig
from .base import Paper, fetch

log = logging.getLogger(__name__)


class EuropePMC:
    name = "europepmc"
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
            q = " AND ".join(f'"{t}"' for t in terms)
            url = ("https://www.ebi.ac.uk/europepmc/webservices/rest/search?"
                   f"query={urllib.parse.quote(q)}&format=json&resultType=core"
                   f"&pageSize={int(limit)}")
            body, err = fetch(url, self.user_agent, timeout=self.timeout, tries=self.tries)
            if body is None:
                self.last_error = err or "no response"
                return []
            data = json.loads(body)
            out: list[Paper] = []
            for item in (data.get("resultList") or {}).get("result") or []:
                title = text.clean(item.get("title"))
                if not title:
                    continue
                abstract = text.clean(item.get("abstractText"))
                year_s = str(item.get("pubYear") or "")
                year = int(year_s[:4]) if year_s[:4].isdigit() else None
                journal = ((item.get("journalInfo") or {}).get("journal") or {}).get("title") or ""
                doi = item.get("doi")
                is_oa = str(item.get("isOpenAccess") or "").upper() == "Y"
                pdf = None
                url_landing = ""
                for ft in ((item.get("fullTextUrlList") or {}).get("fullTextUrl") or []):
                    u = ft.get("url")
                    if not u:
                        continue
                    if ft.get("availability") == "Open access":
                        is_oa = True
                        url_landing = url_landing or u
                        if (ft.get("documentStyle") or "").lower() == "pdf" and not pdf:
                            pdf = u
                src = item.get("source") or "MED"
                landing = (url_landing or (f"https://doi.org/{doi}" if doi else "")
                           or (f"https://europepmc.org/article/{src}/{item.get('id')}"
                               if item.get("id") else ""))
                ptypes = (item.get("pubTypeList") or {}).get("pubType") or []
                pub_type = "; ".join(ptypes) if ptypes else "article"
                out.append(Paper(
                    title=title, abstract=abstract, year=year, venue=text.clean(journal),
                    doi=doi, url=landing, pdf_url=pdf,
                    citations=item.get("citedByCount"), source=self.name,
                    pub_type=pub_type, language=str(item.get("language") or ""),
                    is_retracted=str(item.get("isRetracted") or "").lower() in ("y", "yes", "true"),
                    is_oa=is_oa,
                ))
            return out
        except Exception as e:
            self.last_error = f"{type(e).__name__}: {e}"
            log.warning("europepmc search failed: %s", self.last_error)
            return []

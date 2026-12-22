from __future__ import annotations

import json
import logging
import re
import urllib.parse

from ..config import Limits, SourceConfig
from .base import fetch

log = logging.getLogger(__name__)
_PLACEHOLDER = re.compile(r"(example\.(com|org|net)|change_me|your@|test\.com|placeholder)", re.I)


def _valid_email(email: str | None) -> bool:
    if not email or "@" not in email or "." not in email.split("@", 1)[1]:
        return False
    return not _PLACEHOLDER.search(email)


class Unpaywall:
    name = "unpaywall"

    def __init__(self, email: str, user_agent: str = SourceConfig().user_agent,
                 timeout: int = Limits().timeout, tries: int = Limits().retries):
        self.email = email  # real address required; placeholders get 422
        self.user_agent = user_agent
        self.timeout = timeout
        self.tries = tries

    def resolve(self, doi: str) -> str | None:
        if not doi or not _valid_email(self.email):
            return None
        try:
            url = (f"https://api.unpaywall.org/v2/{urllib.parse.quote(doi, safe='/')}"
                   f"?email={urllib.parse.quote(self.email)}")
            body, err = fetch(url, self.user_agent, timeout=self.timeout, tries=self.tries)
            if body is None:
                log.warning("unpaywall failed for %s: %s", doi, err)
                return None
            data = json.loads(body)
            best = data.get("best_oa_location") or {}
            if best.get("url_for_pdf"):
                return best["url_for_pdf"]
            for loc in data.get("oa_locations") or []:
                if loc.get("url_for_pdf"):
                    return loc["url_for_pdf"]
        except Exception as e:
            log.warning("unpaywall resolve failed for %s: %s", doi, e)
        return None

import logging
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Protocol

log = logging.getLogger(__name__)


def _ssl_context():
    """Use certifi's CA bundle when present (macOS/python.org builds often lack system CAs)."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return None


_SSL_CONTEXT = _ssl_context()


@dataclass
class Paper:
    title: str
    abstract: str = ""
    year: int | None = None
    venue: str = ""
    doi: str | None = None
    url: str = ""
    pdf_url: str | None = None    # open-access routes only
    citations: int | None = None  # None = unknown, never impute
    source: str = ""
    pub_type: str = ""
    language: str = ""
    is_retracted: bool = False
    is_oa: bool = False
    similarity: float = 0.0
    anchor_hits: int = 0
    score: float = 0.0
    components: dict = field(default_factory=dict)


class Source(Protocol):
    name: str
    requires_key: bool
    def search(self, query: str, limit: int) -> list[Paper]: ...


class Resolver(Protocol):
    name: str
    def resolve(self, doi: str) -> str | None: ...


def fetch(url: str, user_agent: str, timeout: int = 30, tries: int = 3,
          headers: dict | None = None) -> tuple[bytes | None, str | None]:
    """GET with linear backoff on 429/5xx and network errors.
    Returns (body, None) on success, (None, reason) on failure. Never raises."""
    hdrs = {"User-Agent": user_agent}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    reason = "unknown"
    for attempt in range(1, tries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=_SSL_CONTEXT) as r:
                return r.read(), None
        except urllib.error.HTTPError as e:
            reason = f"HTTP {e.code}"
            log.warning("HTTP %s from %s", e.code, url.split("?")[0])
            if e.code != 429 and e.code < 500:
                return None, reason
        except OSError as e:
            reason = f"{type(e).__name__}: {e}"
            log.warning("%s from %s", e, url.split("?")[0])
        if attempt < tries:
            time.sleep(attempt)
    return None, reason


def http_get(url: str, user_agent: str, timeout: int = 30, tries: int = 3) -> bytes | None:
    """GET with linear backoff on 429/5xx and network errors. Never raises on those."""
    body, _reason = fetch(url, user_agent, timeout=timeout, tries=tries)
    return body

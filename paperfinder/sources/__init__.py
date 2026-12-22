from .base import Paper, Resolver, Source, fetch, http_get
from .arxiv import Arxiv
from .europepmc import EuropePMC
from .crossref import Crossref
from .doaj import DOAJ
from .openalex import OpenAlex
from .semanticscholar import SemanticScholar
from .core import CORE
from .unpaywall import Unpaywall

SOURCE_CLASSES = {
    Arxiv.name: Arxiv,
    EuropePMC.name: EuropePMC,
    Crossref.name: Crossref,
    DOAJ.name: DOAJ,
    OpenAlex.name: OpenAlex,
    SemanticScholar.name: SemanticScholar,
    CORE.name: CORE,
}


def build_source(name: str, *, user_agent: str, timeout: int, tries: int,
                 email: str | None = None, api_keys: dict | None = None):
    cls = SOURCE_CLASSES.get(name)
    if cls is None:
        return None
    keys = api_keys or {}
    if cls is Arxiv or cls is EuropePMC or cls is DOAJ:
        return cls(user_agent=user_agent, timeout=timeout, tries=tries)
    if cls is Crossref:
        return cls(user_agent=user_agent, timeout=timeout, tries=tries, email=email)
    return cls(api_key=keys.get(name), user_agent=user_agent, timeout=timeout, tries=tries,
               **({"email": email} if cls is OpenAlex else {}))


__all__ = ["Paper", "Resolver", "Source", "fetch", "http_get", "SOURCE_CLASSES",
           "build_source", "Unpaywall"]

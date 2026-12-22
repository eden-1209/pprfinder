"""Text normalisation shared by keywords, gating and dedupe."""
import html
import re
import unicodedata

STOPWORDS = frozenset("""a an and are as at be been being but by can could did do does for from
had has have how i if in into is it its may might of on or our should so such than that the their
them then there these they this those to was we were what when where which who will with would
about after also any between during more most over under using use used via want looking find
papers paper""".split())


def clean(s: str | None) -> str:
    """Strip markup (Crossref sends JATS XML), unescape entities, collapse whitespace."""
    s = re.sub(r"</?[A-Za-z][^>]*>", " ", s or "")
    return " ".join(html.unescape(s).split())


def fold(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()


def tokenize(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", fold(s))


def stem(t: str) -> str:
    """Light plural stemmer. TODO: match the prototype's behaviour when porting."""
    if len(t) > 4 and t.endswith("ies"):
        return t[:-3] + "y"
    if t.endswith("sses"):
        return t[:-2]
    if len(t) > 3 and t.endswith("s") and not t.endswith(("ss", "us", "is")):
        return t[:-1]
    return t


def ngrams(s: str, n_max: int = 3) -> list[str]:
    """1..n_max grams of adjacent content words. Never spans punctuation, stopwords
    or short tokens (strict reading of §4.1, see README open questions)."""
    out: list[str] = []
    for segment in re.split(r"[.,;:!?()\[\]\n]+", s):
        run: list[str] = []
        for tok in tokenize(segment) + [""]:  # sentinel flushes the run
            if len(tok) >= 3 and tok not in STOPWORDS:
                run.append(tok)
                continue
            for n in range(1, n_max + 1):
                out += [" ".join(run[i:i + n]) for i in range(len(run) - n + 1)]
            run = []
    return out


def norm_title(s: str) -> str:
    return " ".join(tokenize(clean(s)))


def norm_doi(s: str | None) -> str | None:
    d = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", (s or "").strip().lower())
    return d if d.startswith("10.") else None

"""§4: extraction, role flags, rarity, anchors."""
from __future__ import annotations

import json
import math
from collections import Counter
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import Callable

from . import text

Role = Enum("Role", "entity method outcome domain intent generic")
ROLE_WEIGHT = {Role.entity: 1.0, Role.method: 0.7, Role.outcome: 0.8,
               Role.domain: 0.5, Role.intent: 0.0, Role.generic: 0.2}

INTENT_LEXICON = {"review", "survey", "overview", "state of the art", "recent", "latest",
                  "foundational", "seminal", "historical", "benchmark", "comparison", "tutorial"}
METHOD_LEXICON = {"network", "model", "algorithm", "regression", "classification", "sequencing",
                  "spectroscopy", "assay", "simulation", "transformer", "embedding"}
OUTCOME_LEXICON = {"prediction", "detection", "yield", "mortality", "accuracy", "survival",
                   "risk", "efficacy", "toxicity", "loss"}
DOMAIN_LEXICON = {"patient", "astronaut", "mouse", "cell", "soil", "ocean", "student", "firm",
                  "market"}
GENERIC_LEXICON = {"effect", "impact", "role", "study", "analysis", "approach", "factor",
                   "change", "relationship"}

# Method-ish verb stems for the "-tion / -sis / -ing" rule in §4.3. The suffix alone is not
# enough ("aging", "housing" are not methods), so the stem must be a known method word.
_METHOD_SUFFIX_STEMS = {"learn", "train", "classify", "segment", "cluster", "optimize", "process",
                        "model", "sequence", "simulate", "image", "mine", "predict", "embed"}

FREQ_PATH = Path(__file__).with_name("data") / "freq_table.json"
ZIPF_MIN, ZIPF_MAX = 1.0, 8.0


@dataclass
class KeywordFlag:
    phrase: str
    tokens: list[str]
    rarity: float
    role: Role
    weight: float
    is_anchor: bool = False


@lru_cache(maxsize=1)
def _freq_table() -> dict[str, float]:
    try:
        with open(FREQ_PATH, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return {}
    return {k: float(v) for k, v in raw.items()}


def static_rarity(phrase: str) -> float:
    """Cold-start rarity from the bundled Zipf table (§4.4): 1 - normalised zipf.

    A phrase takes the rarity of its rarest token (the term that makes it specific).
    Unknown terms get zipf 1.0, i.e. rarity 1.0.
    """
    table = _freq_table()
    toks = text.tokenize(phrase) or [phrase.lower()]
    rarities = []
    for t in toks:
        z = table.get(t)
        if z is None:
            z = table.get(text.stem(t))
        if z is None:
            z = ZIPF_MIN
        rarities.append(1.0 - (max(ZIPF_MIN, min(ZIPF_MAX, z)) - ZIPF_MIN) / (ZIPF_MAX - ZIPF_MIN))
    return round(max(rarities), 4)


def pool_rarity(phrases: list[str], pool_texts: list[str]) -> list[float]:
    """Authoritative rarity (§4.4): normalised pool IDF over title+abstract texts."""
    docs = []
    for t in pool_texts:
        docs.append({text.stem(w) for w in text.tokenize(t)})
    n = len(docs)
    idfs = []
    for ph in phrases:
        toks = [text.stem(w) for w in text.tokenize(ph)]
        if not toks:
            idfs.append(0.0)
            continue
        df = sum(1 for d in docs if all(t in d for t in toks))
        idfs.append(math.log((1 + n) / (1 + df)) + 1.0)
    m = max(idfs) if idfs else 0.0
    if m <= 0:
        return [0.0 for _ in idfs]
    return [round(x / m, 4) for x in idfs]


def _lex_hit(tokens: list[str], lexicon: set[str]) -> bool:
    return any(t in lexicon or text.stem(t) in lexicon for t in tokens)


def _role_lexical(phrase: str) -> Role:
    toks = text.tokenize(phrase)
    low = phrase.lower().strip()
    if low in INTENT_LEXICON or _lex_hit(toks, INTENT_LEXICON):
        return Role.intent
    if _lex_hit(toks, METHOD_LEXICON):
        return Role.method
    for t in toks:
        if t.endswith(("tion", "sis", "ing")) and len(t) > 4:
            base = t[:-3]
            if base in _METHOD_SUFFIX_STEMS or (base + "e") in _METHOD_SUFFIX_STEMS:
                return Role.method
    if _lex_hit(toks, OUTCOME_LEXICON):
        return Role.outcome
    if _lex_hit(toks, DOMAIN_LEXICON):
        return Role.domain
    if _lex_hit(toks, GENERIC_LEXICON):
        return Role.generic
    return Role.entity


def classify_role(phrase: str, role_classifier: Callable | None = None) -> Role:
    role = _role_lexical(phrase)
    if role_classifier is not None and role in (Role.entity, Role.generic):
        try:
            override = role_classifier(phrase)
        except Exception:
            override = None
        if isinstance(override, str):
            try:
                override = Role[override.lower()]
            except KeyError:
                override = None
        if isinstance(override, Role):
            role = override
    return role


def extract_keyphrases(topic: str, top: int = 12) -> list[str]:
    """Score freq*(1+0.5*(n-1)); drop token subsets of kept phrases."""
    grams = text.ngrams(topic, 3)
    if not grams:
        return []
    counts = Counter(grams)
    first: dict[str, int] = {}
    for i, g in enumerate(grams):
        first.setdefault(g, i)
    scored = []
    for g, c in counts.items():
        n = len(g.split())
        scored.append((g, c * (1 + 0.5 * (n - 1)), n))
    scored.sort(key=lambda x: (-x[1], -x[2], first[x[0]]))
    kept: list[str] = []
    kept_sets: list[set[str]] = []
    for g, _score, _n in scored:
        toks = {text.stem(t) for t in text.tokenize(g)}
        if not toks:
            continue
        if any(toks <= ks for ks in kept_sets):
            continue
        kept.append(g)
        kept_sets.append(toks)
        if len(kept) >= top:
            break
    return kept


def flag_keyphrases(phrases: list[str], pool_texts: list[str] | None = None,
                    role_classifier: Callable | None = None) -> list[KeywordFlag]:
    """Lexical order: intent, method, outcome, domain, generic, else entity.
    Rarity: static Zipf table if pool < 10, else normalised pool IDF (§4.4)."""
    tokens = [[text.stem(t) for t in text.tokenize(p)] for p in phrases]
    if pool_texts and len(pool_texts) >= 10:
        rarities = pool_rarity(phrases, pool_texts)
    else:
        rarities = [static_rarity(p) for p in phrases]
    flags = []
    for phrase, toks, rarity in zip(phrases, tokens, rarities):
        role = classify_role(phrase, role_classifier)
        flags.append(KeywordFlag(phrase=phrase, tokens=toks, rarity=rarity, role=role,
                                 weight=ROLE_WEIGHT[role]))
    return flags


def select_anchors(flags: list[KeywordFlag]) -> list[KeywordFlag]:
    """§4.5: no intent/generic; weight>=0.7, rarity>=median; top 5 by rarity*weight."""
    for f in flags:
        f.is_anchor = False
    cands = [f for f in flags
             if f.role not in (Role.intent, Role.generic) and f.weight >= 0.7 and f.rarity > 0]
    if not cands:
        return []
    rar = sorted(f.rarity for f in cands)
    mid = len(rar) // 2
    median = rar[mid] if len(rar) % 2 else 0.5 * (rar[mid - 1] + rar[mid])
    cands = [f for f in cands if f.rarity >= median]
    cands.sort(key=lambda f: (-(f.rarity * f.weight), f.phrase))
    chosen = cands[:5]
    for f in chosen:
        f.is_anchor = True
    return chosen


def build_query(topic: str, top: int = 8) -> str:
    """§14: top content words by frequency, restored to original order. No bigrams."""
    toks = [t for t in text.tokenize(topic) if len(t) >= 3 and t not in text.STOPWORDS]
    if not toks:
        return topic.strip()
    counts = Counter(toks)
    first: dict[str, int] = {}
    for i, t in enumerate(toks):
        first.setdefault(t, i)
    chosen = sorted(counts, key=lambda t: (-counts[t], first[t]))[:top]
    chosen.sort(key=lambda t: first[t])
    return " ".join(chosen)

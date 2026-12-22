"""Orchestration, in the §5.3 order."""
from __future__ import annotations

import hashlib
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import dedupe as dedupe_mod
from . import keywords, rank as rank_mod, text
from .config import Bounds, Limits, SourceConfig
from .embed import cosine, get_embedder
from .filters import apply_filters
from .policy import clamp, derive_policy, parse_max_age
from .sources import SOURCE_CLASSES, Paper, build_source
from .sources.unpaywall import Unpaywall

log = logging.getLogger(__name__)

_PAPER_FIELDS = set(Paper.__dataclass_fields__)


@dataclass
class Result:
    query: dict = field(default_factory=dict)
    policy: object = None
    papers: list = field(default_factory=list)
    diagnostics: dict = field(default_factory=dict)
    sources_failed: bool = False


def _paper_from_dict(d: dict) -> Paper:
    return Paper(**{k: v for k, v in d.items() if k in _PAPER_FIELDS})


def _cache_path(cache_dir: str, source: str, query: str, limit: int) -> Path:
    key = hashlib.sha1(f"{source}\x00{query}\x00{limit}".encode()).hexdigest()
    return Path(cache_dir) / f"{key}.json"


def _search_one(src, query: str, limit: int, cache_dir: str | None):
    if not src.requires_key or getattr(src, "api_key", None):
        pass
    path = _cache_path(cache_dir, src.name, query, limit) if cache_dir else None
    if path is not None and path.exists():
        try:
            data = json.loads(path.read_text("utf-8"))
            return [_paper_from_dict(d) for d in data], None, True
        except (OSError, ValueError):
            pass
    papers = src.search(query, limit)
    err = getattr(src, "last_error", None)
    if papers and path is not None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps([p.__dict__ for p in papers], sort_keys=True), "utf-8")
        except OSError as e:
            log.warning("cache write failed: %s", e)
    if not papers and err:
        return [], err, False
    return papers, None, False


def _retrieve(query: str, source_names, per_source: int, cfg: SourceConfig, cache_dir: str | None):
    """Return (papers, diagnostics dict, all_failed)."""
    built = []
    diag: dict = {}
    for name in source_names:
        if name not in SOURCE_CLASSES:
            diag[name] = {"error": "unknown source"}
            continue
        src = build_source(name, user_agent=cfg.user_agent, timeout=Limits().timeout,
                           tries=Limits().retries, email=cfg.email, api_keys=cfg.api_keys)
        built.append(src)
    if not built:
        return [], diag, True
    with ThreadPoolExecutor(max_workers=len(built)) as ex:
        futures = {src.name: ex.submit(_search_one, src, query, per_source, cache_dir)
                   for src in built}
        papers: list[Paper] = []
        for name, fut in futures.items():
            try:
                got, err, cached = fut.result()
            except Exception as e:  # a dead source must never fail the run
                got, err, cached = [], f"{type(e).__name__}: {e}", False
            if err:
                diag[name] = {"error": err} if not got else {"returned": len(got), "error": err}
            else:
                diag[name] = {"returned": len(got)}
            papers.extend(got)
    all_failed = all("error" in v and not v.get("returned") for v in diag.values()) and not papers
    return papers, diag, all_failed


def _intent_flags(flags) -> set[str]:
    out: set[str] = set()
    for f in flags:
        if f.role is not keywords.Role.intent:
            continue
        low = f.phrase.lower()
        toks = set(text.tokenize(low))
        if "state of the art" in low or toks & {"review", "survey", "overview", "tutorial"}:
            out.add("review")
        if toks & {"recent", "latest"}:
            out.add("recency")
        if toks & {"foundational", "seminal"}:
            out.add("foundational")
        if "historical" in toks:
            out.add("historical")
    return out


def _doc_stems(p: Paper) -> set[str]:
    return {text.stem(t) for t in text.tokenize(p.title + " " + p.abstract)}


def run(topic: str, **options) -> Result:
    top = int(options.get("top") or Limits().top)
    per_source = int(options.get("per_source") or Limits().per_source)
    oa_only = bool(options.get("oa_only", False))
    resolve_pdf = bool(options.get("resolve_pdf", False))
    role_classifier = options.get("role_classifier")
    current_year = options.get("current_year")
    cache_dir = ".cache" if options.get("cache") else None
    embedder_pref = options.get("embedder", "model2vec")

    # 1. extract keyphrases, cold-start anchors, build_query
    phrases = keywords.extract_keyphrases(topic)
    cold_flags = keywords.flag_keyphrases(phrases, None, role_classifier)
    keywords.select_anchors(cold_flags)
    retrieval_query = keywords.build_query(topic)

    default_max_age = Limits().max_age
    if options.get("max_age") is not None:
        max_age = int(clamp(int(options["max_age"]), *Bounds().max_age, "max_age", []))
    else:
        max_age = parse_max_age(topic, default_max_age, current_year)

    # 2. fetch sources concurrently (or use an offline pool)
    cfg_defaults = SourceConfig()
    cfg = SourceConfig(
        enabled=tuple(options.get("sources") if isinstance(options.get("sources"), (list, tuple))
                      else cfg_defaults.enabled),
        user_agent=options.get("user_agent") or cfg_defaults.user_agent,
        email=options.get("email") or cfg_defaults.email,
        api_keys=options.get("api_keys") or {},
    )
    source_diag: dict = {}
    sources_failed = False
    if options.get("pool") is not None:
        raw_pool = options["pool"]
        pool = [p if isinstance(p, Paper) else _paper_from_dict(p) for p in raw_pool]
        source_diag = {"fixture": {"returned": len(pool)}}
    else:
        names = options.get("sources")
        if isinstance(names, str):
            names = [s.strip() for s in names.split(",") if s.strip()]
        if not names:
            names = list(cfg_defaults.enabled)
        pool, source_diag, sources_failed = _retrieve(
            retrieval_query, names, per_source, cfg, cache_dir)

    # 3. eligibility filters
    pool, filter_counts = apply_filters(pool, max_age, oa_only, current_year)
    after_filters = len(pool)

    query_info = {
        "topic": topic,
        "retrieval_query": retrieval_query,
        "keyphrases": [{"phrase": f.phrase, "tokens": f.tokens, "rarity": round(f.rarity, 4),
                        "role": f.role.name, "weight": f.weight, "is_anchor": f.is_anchor}
                       for f in cold_flags],
    }
    diagnostics = {
        "sources": source_diag,
        "filters": filter_counts,
        "removed": {"topical_outliers": 0, "anchor_gate": 0, "duplicates": 0},
        "after_filters": after_filters,
        "final": 0,
        "embedder": None,
    }

    if not pool:
        pol = derive_policy(0, None, None, [], set(), 0, "tfidf", anchors=[], max_age=max_age)
        diagnostics["embedder"] = "tfidf"
        return Result(query=query_info, policy=pol, papers=[], diagnostics=diagnostics,
                      sources_failed=sources_failed)

    # 4. embed and score similarity
    embedder, fallback_reason = get_embedder(embedder_pref)
    diagnostics["embedder"] = embedder.name
    if fallback_reason:
        diagnostics["embedder_note"] = fallback_reason
    pool_texts = [(p.title + ". " + p.abstract).strip() for p in pool]
    query_text = retrieval_query or topic
    vecs = np.asarray(embedder.encode([query_text] + pool_texts), dtype=float)
    qvec, dvecs = vecs[0], vecs[1:]
    sims = cosine(dvecs, qvec.reshape(1, -1)).ravel()
    for p, s in zip(pool, sims):
        p.similarity = float(s)

    # 5. recompute rarity over the pool, reselect anchors with pool-grounded rarity
    rarity_source = "pool" if len(pool_texts) >= 10 else "static"
    flags = keywords.flag_keyphrases(phrases, pool_texts if rarity_source == "pool" else None,
                                     role_classifier)
    anchors = keywords.select_anchors(flags)
    r_vals = [f.rarity for f in anchors]
    r_bar = float(np.mean(r_vals)) if r_vals else 0.0
    r_max = float(np.max(r_vals)) if r_vals else 0.0
    intent_flags = _intent_flags(flags)

    # 6. derive_policy
    pol = derive_policy(len(anchors), r_bar, r_max, sims.tolist(), intent_flags,
                        len(pool), embedder.name, anchors=[f.phrase for f in anchors],
                        max_age=max_age, rarity_source=rarity_source)
    query_info["keyphrases"] = [{"phrase": f.phrase, "tokens": f.tokens,
                                 "rarity": round(f.rarity, 4), "role": f.role.name,
                                 "weight": f.weight, "is_anchor": f.is_anchor} for f in flags]
    diagnostics["cut_bound_by"] = pol.cut_bound_by

    # 7. anchor gate, THEN similarity cut (counted separately)
    stems = [_doc_stems(p) for p in pool]
    gate_drop = 0
    pass_gate = []
    for i, p in enumerate(pool):
        hits = sum(1 for a in anchors if a.tokens and all(t in stems[i] for t in a.tokens))
        p.anchor_hits = hits
        if pol.n_anchors > 0 and hits < pol.min_anchor_hits:
            gate_drop += 1
        else:
            pass_gate.append(i)

    cut_drop = 0
    kept_idx = []
    for i in pass_gate:
        if sims[i] < pol.effective_cut:
            cut_drop += 1
        else:
            kept_idx.append(i)
    kept = [pool[i] for i in kept_idx]
    vec_map = {id(pool[i]): dvecs[i] for i in kept_idx}

    # 8. dedupe, rank, optional Unpaywall resolve
    kept, dup_count = dedupe_mod.dedupe(kept, [vec_map[id(p)] for p in kept], current_year)
    kept_vecs = [vec_map[id(p)] for p in kept]
    ranked = rank_mod.rank(kept, kept_vecs, pol.weights, top, current_year)

    if resolve_pdf and cfg.email and ranked:
        resolver = Unpaywall(cfg.email, cfg.user_agent, Limits().timeout, Limits().retries)
        for p in ranked:
            if not p.pdf_url and p.doi:
                p.pdf_url = resolver.resolve(p.doi)

    diagnostics["removed"] = {"topical_outliers": cut_drop, "anchor_gate": gate_drop,
                              "duplicates": dup_count}
    diagnostics["final"] = len(ranked)
    return Result(query=query_info, policy=pol, papers=ranked, diagnostics=diagnostics,
                  sources_failed=sources_failed)


def find(topic: str, **options) -> list:
    return run(topic, **options).papers

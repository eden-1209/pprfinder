"""§11: text report and JSON. Policy is always included; components only with --explain."""
from __future__ import annotations

import json


def _paper_dict(p, rank: int, explain: bool) -> dict:
    d = {
        "rank": rank,
        "title": p.title,
        "year": p.year,
        "venue": p.venue,
        "doi": p.doi,
        "url": p.url,
        "pdf_url": p.pdf_url,
        "citations": p.citations,
        "source": p.source,
        "similarity": round(float(p.similarity), 4),
        "anchor_hits": int(getattr(p, "anchor_hits", 0)),
        "score": round(float(p.score), 4),
    }
    if explain:
        d["components"] = {k: round(float(v), 4) for k, v in (p.components or {}).items()}
    return d


def result_to_dict(result, explain: bool = False) -> dict:
    pol = result.policy
    return {
        "query": result.query,
        "policy": pol.to_dict() if hasattr(pol, "to_dict") else (pol or {}),
        "papers": [_paper_dict(p, i, explain) for i, p in enumerate(result.papers, 1)],
        "diagnostics": result.diagnostics,
    }


def to_json(result, explain: bool = False) -> str:
    return json.dumps(result_to_dict(result, explain), indent=2, ensure_ascii=False)


def render_text(result) -> str:
    q = result.query or {}
    pol = result.policy
    lines = []
    lines.append(f"Topic: {q.get('topic', '')}")
    lines.append(f"Query: {q.get('retrieval_query', '')}")
    if pol is not None:
        anchors = ", ".join(pol.anchors) if pol.anchors else "(none)"
        lines.append(f"Policy: {pol.mode} | rarity={pol.rarity_source} | anchors: {anchors}")
        lines.append(
            f"  r_bar={pol.r_bar:.2f} target_keep={pol.target_keep} "
            f"abs_floor={pol.abs_floor:.3f} modz_cut={pol.modz_cut:.2f} "
            f"iqr_mult={pol.iqr_mult:.2f} cut={pol.effective_cut:.3f} ({pol.cut_bound_by}) "
            f"min_anchor_hits={pol.min_anchor_hits} max_age={pol.max_age}")
        w = pol.weights
        lines.append(f"  weights: relevance={w.relevance:.2f} impact={w.impact:.2f} "
                     f"recency={w.recency:.2f}")
    lines.append("")
    if not result.papers:
        lines.append("No results after filtering.")
    for i, p in enumerate(result.papers, 1):
        cites = "?" if p.citations is None else str(p.citations)
        lines.append(f"{i:2d}. {p.title} ({p.year or 'n.d.'})")
        lines.append(f"    {p.venue or 'unknown venue'} | cites={cites} | "
                     f"sim={p.similarity:.3f} | hits={p.anchor_hits} | "
                     f"score={p.score:.3f} | {p.source}")
        link = p.pdf_url or p.url or (f"https://doi.org/{p.doi}" if p.doi else "")
        if p.doi:
            lines.append(f"    doi: {p.doi}  {link}")
        elif link:
            lines.append(f"    {link}")
    d = result.diagnostics or {}
    lines.append("")
    lines.append(f"Diagnostics: after_filters={d.get('after_filters')} final={d.get('final')} "
                 f"removed={d.get('removed')} embedder={d.get('embedder')}")
    if d.get("filters"):
        lines.append(f"  filters dropped: {d['filters']}")
    if d.get("sources"):
        lines.append(f"  sources: {d['sources']}")
    if pol is not None and pol.clamps_fired:
        lines.append(f"  clamps fired: {', '.join(pol.clamps_fired)}")
    return "\n".join(lines)

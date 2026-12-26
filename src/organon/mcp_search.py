"""MCP search & UTF-8 stdio enrichment helpers for Organon v0.6.0."""

from __future__ import annotations

import pathlib
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .bm25_hybrid import execute_hybrid_query
from .models import LeafNode


def configure_utf8_stdio() -> None:
    """Safely configure UTF-8 encoding on sys.stdout / sys.stderr across macOS/POSIX locales."""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def render_enriched_mcp_search(
    tree: Any,
    hits: Sequence[Tuple[float, LeafNode]],
    *,
    query: str,
    queries: Optional[List[str]] = None,
    branch: Optional[str] = None,
    root: Optional[str | pathlib.Path] = None,
    limit: int = 8,
    mode: str = "retrieval",
    has_filters: bool = False,
    expand_hops: int = 1,
) -> str:
    """Enrich `organon_search` output with in-memory BM25 + 1-hop epistemic & antibody alerts."""
    label_parts = [s.strip() for s in ([query] + list(queries or [])) if s and s.strip()]
    q_label = " | ".join(dict.fromkeys(label_parts)) or query
    mode_tag = f" [mode={mode}]" if mode != "retrieval" else ""

    if expand_hops < 1 or not q_label.strip():
        lines = [f"Found {len(hits)} leaf(s) matching '{q_label}'{mode_tag}:"]
        for score, node in hits:
            lines.append(f"- [{score}] `{node.uri}` — {node.title}: {node.summary}")
        return "\n".join(lines)

    hybrid = execute_hybrid_query(
        tree,
        q_label,
        root=root,
        branch=branch,
        expand_hops=1,
        limit=max(limit, 8),
    )
    h_results = hybrid.get("results") or []
    h_by_base: Dict[str, Dict[str, Any]] = {str(r["uri"]).split("#", 1)[0]: r for r in h_results}

    # Merge RRF/filter hits with BM25+1-hop epistemic promotions & demotions
    merged: List[Tuple[float, str, str, str, List[str]]] = []
    seen_bases = set()

    if not has_filters and h_results:
        # When unfiltered, honor BM25+epistemic Rank-1 replacement promotion & antibody co-retrieval first,
        # then append any extra RRF hits (e.g. memory:// or alias hits) up to `limit`.
        for r in h_results:
            b_u = str(r["uri"]).split("#", 1)[0]
            seen_bases.add(b_u)
            badges = _badges_for_hybrid_row(r)
            merged.append((float(r["score"]), str(r["uri"]), str(r["title"]), str(r["summary"]), badges))
        for score, node in hits:
            b_u = node.uri.split("#", 1)[0]
            if b_u not in seen_bases:
                seen_bases.add(b_u)
                merged.append((float(score), node.uri, node.title, node.summary, []))
    else:
        # When strict filters (`tags`, `path_prefix`, `since_days`, or `qa`) were passed,
        # preserve `tree.search` filtering while promoting active replacements & surfacing epistemic badges.
        for score, node in hits:
            b_u = node.uri.split("#", 1)[0]
            hr = h_by_base.get(b_u)
            badges = _badges_for_hybrid_row(hr) if hr else []
            adj_score = float(score) * (0.2 if (hr and hr.get("status") == "deprecated") else 1.0)
            if hr:
                for al in hr.get("epistemic_alerts") or []:
                    if al.get("type") == "SUPERSEDED_BY":
                        rep_b = str(al.get("target_uri") or "").split("#", 1)[0]
                        rep_r = h_by_base.get(rep_b)
                        if rep_r and rep_b not in seen_bases:
                            seen_bases.add(rep_b)
                            merged.append(
                                (
                                    float(score) + 10.0,
                                    str(rep_r["uri"]),
                                    str(rep_r["title"]),
                                    str(rep_r["summary"]),
                                    _badges_for_hybrid_row(rep_r),
                                )
                            )
            if b_u not in seen_bases:
                seen_bases.add(b_u)
                merged.append((round(adj_score, 2), node.uri, node.title, node.summary, badges))
        merged.sort(key=lambda item: -item[0])

    final_rows = merged[:limit]
    lines = [f"Found {len(final_rows)} leaf(s) matching '{q_label}'{mode_tag}:"]
    for alert in hybrid.get("epistemic_alerts") or []:
        lines.append(f"  [⚠️ {alert['type']}] {alert['detail']}")
    for sc, uri, title, summary, extra_lines in final_rows:
        lines.append(f"- [{sc:.2f}] `{uri}` — {title}: {summary}")
        lines.extend(extra_lines)
    return "\n".join(lines)


def _badges_for_hybrid_row(row: Optional[Dict[str, Any]]) -> List[str]:
    if not row:
        return []
    out: List[str] = []
    if row.get("status") == "deprecated":
        out.append("  [⚠️ DEPRECATED leaf — prefer promoted active replacement]")
    for al in row.get("epistemic_alerts") or []:
        if al.get("type") in ("SUPERSEDED_BY", "CONTRADICTS"):
            out.append(f"  [⚠️ {al['type']}] {al.get('detail', '')}")
    for w in row.get("antibody_warnings") or []:
        out.append(f"  [🛡️ ANTIBODY `{w['antibody_uri']}`] {w['hazard']}")
    return out

"""1-Hop Epistemic & Immune Hybrid Expansion + CLI Reporting (`orgn query`)."""

from __future__ import annotations

import json
import math
import pathlib
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from .bm25 import InMemoryBM25Index, QueryHit, _IndexedDoc
from .epistemic import parse_epistemic_reason


def execute_hybrid_query(
    tree: Any,
    query: str,
    *,
    root: Optional[str | pathlib.Path] = None,
    branch: Optional[str] = None,
    expand_hops: int = 1,
    limit: int = 8,
) -> Dict[str, Any]:
    """Run in-memory Okapi BM25 + optional 1-hop epistemic & antibody hybrid expansion."""
    t0 = time.perf_counter()
    r = tree.resolve_root(root)
    syn = tree.synapses_for_root(r)
    stored_edges = syn.all_stored_edges()
    idx = InMemoryBM25Index.build(tree, root=r, branch=None, stored_edges=stored_edges)
    epi = idx.epi

    raw_scored = idx.score_query(query)

    # Build 1-hop adjacency from persisted synapses + epistemic frontmatter edges
    adj: Dict[str, List[Dict[str, Any]]] = {}
    hebbian_max_w: Dict[str, float] = {}
    for row in stored_edges:
        s_b = str(row["source_uri"]).split("#", 1)[0]
        t_b = str(row["target_uri"]).split("#", 1)[0]
        kind = str(row["kind"])
        w = float(row.get("weight") or 0.5)
        rel = str(row.get("relation") or "") or parse_epistemic_reason(str(row.get("reason") or ""))[0]
        reason = str(row.get("reason") or "")
        adj.setdefault(s_b, []).append({"target": t_b, "kind": kind, "weight": w, "relation": rel, "reason": reason})
        if kind == "antibody":
            adj.setdefault(t_b, []).append({"target": s_b, "kind": kind, "weight": w, "relation": rel, "reason": reason})
        elif kind == "hebbian":
            hebbian_max_w[s_b] = max(hebbian_max_w.get(s_b, 0.0), w)

    for ee in epi.edges:
        adj.setdefault(ee.source_uri, []).append(
            {"target": ee.target_uri, "kind": ee.origin, "weight": ee.weight, "relation": ee.relation, "reason": ee.reason}
        )
        adj.setdefault(ee.target_uri, []).append(
            {"target": ee.source_uri, "kind": ee.origin, "weight": ee.weight, "relation": f"incoming_{ee.relation}", "reason": ee.reason}
        )

    best_by_base: Dict[str, Tuple[float, _IndexedDoc]] = {}
    for sc, doc in raw_scored:
        prev = best_by_base.get(doc.base_uri)
        if prev is None or sc > prev[0]:
            best_by_base[doc.base_uri] = (sc, doc)

    hits_by_base: Dict[str, QueryHit] = {}
    global_alerts: List[Dict[str, Any]] = []
    seen_alert_keys: Set[Tuple[str, str, str]] = set()

    def _emit_alert(hit: QueryHit, alert_type: str, target_uri: str, detail: str = "") -> None:
        akey = (hit.uri.split("#", 1)[0], alert_type, target_uri)
        alert = {"type": alert_type, "source_uri": hit.uri, "target_uri": target_uri, "detail": detail}
        if not any(a["type"] == alert_type and a["target_uri"] == target_uri for a in hit.epistemic_alerts):
            hit.epistemic_alerts.append(alert)
        if akey not in seen_alert_keys:
            seen_alert_keys.add(akey)
            global_alerts.append(alert)

    top_lex_score = max((sc for sc, _ in best_by_base.values()), default=0.0)

    for base_u, (bm25_sc, doc) in best_by_base.items():
        heb_w = hebbian_max_w.get(base_u, 0.0)
        heb_boost = min(1.2, top_lex_score * 0.12, math.log1p(heb_w) * 0.45) if (expand_hops >= 1 and heb_w > 0) else 0.0
        eff_score = bm25_sc + heb_boost
        status = "deprecated" if epi.is_deprecated(base_u) else doc.status
        hits_by_base[base_u] = QueryHit(
            uri=doc.uri,
            branch=doc.leaf.branch,
            title=doc.leaf.title,
            summary=doc.leaf.summary,
            score=round(eff_score, 4),
            bm25_score=round(bm25_sc, 4),
            status=status,
            is_antibody=doc.is_retro,
            hop=0,
        )

    if expand_hops >= 1 and hits_by_base:
        seed_bases = sorted(hits_by_base.keys(), key=lambda u: hits_by_base[u].bm25_score, reverse=True)[: max(limit * 2, 12)]
        max_active_score = max((h.score for h in hits_by_base.values()), default=1.0)

        for base_u in seed_bases:
            seed_hit = hits_by_base[base_u]

            if epi.is_deprecated(base_u):
                replacement, chain, _ = epi.resolve_replacement(base_u)
                orig_score = seed_hit.score
                seed_hit.status = "deprecated"
                seed_hit.score = round(orig_score * 0.18, 4)
                if replacement:
                    _emit_alert(
                        seed_hit,
                        "SUPERSEDED_BY",
                        replacement,
                        f"'{base_u}' is deprecated and superseded by '{replacement}'",
                    )
                    rep_doc = idx.by_base.get(replacement)
                    if rep_doc is not None and not epi.is_deprecated(replacement):
                        promoted_score = round(max(max_active_score, orig_score) * 1.25 + 2.0, 4)
                        max_active_score = max(max_active_score, promoted_score)
                        if replacement in hits_by_base:
                            rep_hit = hits_by_base[replacement]
                            rep_hit.score = max(rep_hit.score, promoted_score)
                            if not rep_hit.via_synapse:
                                rep_hit.via_synapse = f"supersedes:{base_u}"
                        else:
                            rep_hit = QueryHit(
                                uri=rep_doc.uri,
                                branch=rep_doc.leaf.branch,
                                title=rep_doc.leaf.title,
                                summary=rep_doc.leaf.summary,
                                score=promoted_score,
                                bm25_score=0.0,
                                status="active",
                                is_antibody=rep_doc.is_retro,
                                hop=1,
                                via_synapse=f"supersedes:{base_u}",
                            )
                            hits_by_base[replacement] = rep_hit
                        _emit_alert(
                            rep_hit,
                            "SUPERSEDED_BY",
                            replacement,
                            f"Promoted active replacement for deprecated '{base_u}' (chain: {' -> '.join(chain)})",
                        )

            for contra_u in epi.contradictions_for(base_u):
                _emit_alert(
                    seed_hit,
                    "CONTRADICTS",
                    contra_u,
                    f"Epistemic contradiction declared between '{base_u}' and '{contra_u}'",
                )

            for nb in adj.get(base_u, ()):
                nb_base = str(nb["target"])
                nb_doc = idx.by_base.get(nb_base)
                nb_kind = str(nb["kind"])
                nb_rel = str(nb.get("relation") or "")
                nb_reason = str(nb.get("reason") or "")
                is_ab_edge = (nb_kind == "antibody") or (nb_doc is not None and nb_doc.is_retro)

                if is_ab_edge:
                    hazard_txt = (nb_doc.hazard if (nb_doc and nb_doc.hazard) else nb_reason) or "Historical pitfall guardrail"
                    warn_obj = {
                        "antibody_uri": nb_doc.uri if nb_doc else nb_base,
                        "protected_uri": seed_hit.uri,
                        "hazard": hazard_txt[:180],
                        "guards": list(nb_doc.guards) if nb_doc else [],
                    }
                    if not any(w["antibody_uri"] == warn_obj["antibody_uri"] for w in seed_hit.antibody_warnings):
                        seed_hit.antibody_warnings.append(warn_obj)
                    _emit_alert(seed_hit, "ANTIBODY_GUARD", warn_obj["antibody_uri"], hazard_txt[:180])

                    if nb_doc is not None and not epi.is_deprecated(nb_base):
                        ab_score = round(max(seed_hit.bm25_score * 0.88, 1.5), 4)
                        if nb_base not in hits_by_base:
                            hits_by_base[nb_base] = QueryHit(
                                uri=nb_doc.uri,
                                branch=nb_doc.leaf.branch,
                                title=nb_doc.leaf.title,
                                summary=nb_doc.leaf.summary or hazard_txt[:160],
                                score=ab_score,
                                bm25_score=0.0,
                                status=nb_doc.status,
                                is_antibody=True,
                                hop=1,
                                via_synapse=f"antibody:{base_u}",
                            )
                        else:
                            hits_by_base[nb_base].is_antibody = True
                            hits_by_base[nb_base].score = round(max(hits_by_base[nb_base].score, ab_score), 4)
                elif nb_doc is not None and not epi.is_deprecated(nb_base):
                    if nb_kind == "hebbian":
                        if nb_base in hits_by_base:
                            extra = min(0.8, seed_hit.bm25_score * 0.08 * min(1.5, float(nb["weight"])))
                            hits_by_base[nb_base].score = round(hits_by_base[nb_base].score + extra, 4)
                    elif nb_rel in ("corroborates", "extends") or nb_kind == "explicit":
                        hop_sc = round(seed_hit.bm25_score * (0.42 if nb_rel in ("corroborates", "extends") else 0.30), 4)
                        if nb_base not in hits_by_base and hop_sc >= 0.8:
                            hits_by_base[nb_base] = QueryHit(
                                uri=nb_doc.uri,
                                branch=nb_doc.leaf.branch,
                                title=nb_doc.leaf.title,
                                summary=nb_doc.leaf.summary,
                                score=hop_sc,
                                bm25_score=0.0,
                                status=nb_doc.status,
                                is_antibody=nb_doc.is_retro,
                                hop=1,
                                via_synapse=f"{nb_rel or nb_kind}:{base_u}",
                            )

    ranked = list(hits_by_base.values())
    if branch:
        ranked = [
            h
            for h in ranked
            if h.branch == branch or (expand_hops >= 1 and (h.is_antibody or h.via_synapse.startswith("supersedes:")))
        ]
    ranked.sort(key=lambda h: (-h.score, h.hop, h.uri))
    top_hits = ranked[:limit]
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    return {
        "query": query,
        "root": str(r),
        "expand_hops": expand_hops,
        "indexed_leaves": len(idx.docs),
        "latency_ms": elapsed_ms,
        "epistemic_alerts": global_alerts,
        "results": [
            {
                "rank": i,
                "uri": h.uri,
                "branch": h.branch,
                "title": h.title,
                "summary": h.summary,
                "score": round(h.score, 3),
                "bm25_score": round(h.bm25_score, 3),
                "status": h.status,
                "is_antibody": h.is_antibody,
                "hop": h.hop,
                "via_synapse": h.via_synapse,
                "epistemic_alerts": h.epistemic_alerts,
                "antibody_warnings": h.antibody_warnings,
            }
            for i, h in enumerate(top_hits, start=1)
        ],
    }


def render_query_report(payload: Dict[str, Any]) -> str:
    if payload.get("mode") == "check_duplicate":
        matches = payload.get("matches") or []
        verdict = "DUPLICATE DETECTED" if payload.get("is_duplicate") else "UNIQUE (no near-duplicate leaves)"
        lines = [f"Organon Duplicate Check [{payload.get('source_kind')}]: {verdict}"]
        for m in matches:
            lines.append(
                f"  - [{m['similarity']:.3f}] {m['uri']} ({m['title']}) "
                f"[jaccard={m['jaccard']:.2f}, containment={m['containment']:.2f}, bm25={m['bm25_score']:.2f}]"
            )
        return "\n".join(lines)

    results = payload.get("results") or []
    lines = [
        f"Organon BM25+Epistemic Query '{payload['query']}' "
        f"(hops={payload['expand_hops']}, indexed={payload['indexed_leaves']}, {payload['latency_ms']}ms): "
        f"{len(results)} hit(s)"
    ]
    for alert in payload.get("epistemic_alerts") or []:
        lines.append(f"  [⚠️ {alert['type']}] {alert['detail']}")
    for r in results:
        tags = []
        if r["status"] != "active":
            tags.append(r["status"].upper())
        if r["is_antibody"]:
            tags.append("🛡️ANTIBODY")
        if r["hop"] > 0 and r["via_synapse"]:
            tags.append(f"1-hop:{r['via_synapse']}")
        tag_str = f" [{' | '.join(tags)}]" if tags else ""
        lines.append(f"  #{r['rank']} [{r['score']:.2f}] {r['uri']}{tag_str}")
        if r["summary"]:
            lines.append(f"       {r['summary']}")
        for w in r.get("antibody_warnings") or []:
            lines.append(f"       🛡️ Guardrail ({w['antibody_uri']}): {w['hazard']}")
    return "\n".join(lines)


def run_query_cli(
    tree: Any,
    query_or_target: str,
    *,
    root: Optional[str | pathlib.Path] = None,
    branch: Optional[str] = None,
    expand_hops: int = 1,
    check_duplicate: bool = False,
    limit: int = 8,
    as_json: bool = False,
) -> Tuple[int, str]:
    q = (query_or_target or "").strip()
    if not q:
        err = "Error: provide a search query or candidate text/file for `orgn query`."
        return 2, (json.dumps({"error": err}, ensure_ascii=False) if as_json else err)
    if check_duplicate:
        r = tree.resolve_root(root)
        idx = InMemoryBM25Index.build(tree, root=r, branch=branch)
        res = idx.check_duplicates(q, limit=limit)
        out = json.dumps(res, indent=2, ensure_ascii=False) if as_json else render_query_report(res)
        return (1 if res["is_duplicate"] else 0), out

    payload = execute_hybrid_query(
        tree,
        q,
        root=root,
        branch=branch,
        expand_hops=expand_hops,
        limit=limit,
    )
    out = json.dumps(payload, indent=2, ensure_ascii=False) if as_json else render_query_report(payload)
    return 0, out

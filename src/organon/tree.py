"""OrganonTree: coordinates the 5 cortical branches, mounts, lateral synapses, and immune antibodies."""

from __future__ import annotations

import difflib
import os
import pathlib
import re
import time
from typing import Dict, List, Optional, Sequence, Set, Tuple

from .immune import iter_retro_candidates, scan_retro_antibodies
from .models import LeafNode, SynapseEdge
from .mounts import load_mounts
from .providers import (
    DocsProvider,
    McpProvider,
    MemoryProvider,
    RulesProvider,
    SkillProvider,
)
from .synapse import InnateSynapseIndex, SynapseGraph, is_ephemeral_probe_path, probe_db_path

GLOBAL_DETERMINISTIC_PREFIXES = (
    "skill://",
    "mcp://",
    "doc://mount/",
    "rule://mount/",
    "rule://global/",
    "memory://mount/",
    "memory://host/",
    "memory://bootstrap",
)


class OrganonTree:
    """Unified L0/L1/L2 cortical context tree with mounts, lateral synapses & immune antibodies."""

    def __init__(
        self,
        db_path: Optional[pathlib.Path] = None,
        skill_dirs: Optional[List[pathlib.Path]] = None,
        home: Optional[pathlib.Path] = None,
        mounts_path: Optional[pathlib.Path] = None,
        include_global_mounts: Optional[bool] = None,
    ) -> None:
        self.home = home
        self.mounts_path = mounts_path
        if include_global_mounts is None:
            self.include_global_mounts = not (
                skill_dirs is not None and home is None and mounts_path is None
            )
        else:
            self.include_global_mounts = bool(include_global_mounts)

        self._explicit_db = db_path is not None or bool(os.environ.get("ORGANON_DB"))
        self.synapses = SynapseGraph(db_path=db_path, home=home)
        self._probe_synapses: Optional[SynapseGraph] = None

        self.providers: Dict[str, object] = {
            "skill": SkillProvider(
                skill_dirs=skill_dirs,
                home=home,
                mounts_path=mounts_path,
                include_global_mounts=self.include_global_mounts,
            ),
            "doc": DocsProvider(
                home=home,
                mounts_path=mounts_path,
                include_global_mounts=self.include_global_mounts,
            ),
            "rule": RulesProvider(
                home=home,
                mounts_path=mounts_path,
                include_global_mounts=self.include_global_mounts,
            ),
            "mcp": McpProvider(home=home),
            "memory": MemoryProvider(
                home=home,
                mounts_path=mounts_path,
                include_global_mounts=self.include_global_mounts,
            ),
        }

    @staticmethod
    def resolve_root(root: Optional[str | pathlib.Path]) -> pathlib.Path:
        if root is None:
            return pathlib.Path.cwd().resolve()
        return pathlib.Path(root).expanduser().resolve()

    def synapses_for_root(self, root: Optional[str | pathlib.Path] = None) -> SynapseGraph:
        """Route `/tmp` ephemeral probe roots to an isolated DB unless `db_path`/`ORGANON_DB` was explicit."""
        if not self._explicit_db:
            r = self.resolve_root(root)
            if is_ephemeral_probe_path(r):
                if self._probe_synapses is None:
                    self._probe_synapses = SynapseGraph(db_path=probe_db_path())
                return self._probe_synapses
        return self.synapses

    def all_known_leaves(self, root: Optional[str | pathlib.Path] = None) -> List[LeafNode]:
        r = self.resolve_root(root)
        leaves: List[LeafNode] = []
        for prov in self.providers.values():
            leaves.extend(prov.list_leaves(r))  # type: ignore[attr-defined]
        return leaves

    def overview(self, root: Optional[str | pathlib.Path] = None) -> Dict[str, object]:
        r = self.resolve_root(root)
        syn = self.synapses_for_root(r)
        counts = {
            branch: len(prov.list_leaves(r))  # type: ignore[attr-defined]
            for branch, prov in self.providers.items()
        }
        mounts = load_mounts(
            root=r,
            home=self.home,
            mounts_path=self.mounts_path,
            include_global=self.include_global_mounts,
        )
        mount_contexts = [
            {"branch": m.branch, "alias": m.alias, "scope": m.scope, "context": m.context}
            for m in mounts
            if m.context
        ]
        return {
            "root": str(r),
            "branches": counts,
            "total_leaves": sum(counts.values()),
            "synapse_edges": syn.count_edges(),
            "mounts": len(mounts),
            "mount_contexts": mount_contexts,
            "probe_isolated": syn is not self.synapses,
        }

    def prune_with_context(
        self,
        min_weight: float = 0.15,
        max_age_days: float = 14.0,
        session_prefix: Optional[str] = None,
        prune_orphans: bool = False,
        root: Optional[str | pathlib.Path] = None,
    ) -> Dict[str, int]:
        syn = self.synapses_for_root(root)
        valid_uris: Optional[Set[str]] = None
        if prune_orphans:
            r = self.resolve_root(root)
            known = {lf.uri for lf in self.all_known_leaves(r)}
            doc_prov = self.providers.get("doc")
            if doc_prov is not None and hasattr(doc_prov, "_iter_entries"):
                for rel_key, fp in doc_prov._iter_entries(r):  # type: ignore[attr-defined]
                    for sec_node, _ in doc_prov._split_sections_by_key(rel_key, fp):  # type: ignore[attr-defined]
                        known.add(sec_node.uri)
            if root is None:
                with syn._connect() as conn:
                    rows = conn.execute("SELECT source_uri, target_uri FROM synapses").fetchall()
                for row in rows:
                    for u in (str(row["source_uri"]), str(row["target_uri"])):
                        if not u.startswith(GLOBAL_DETERMINISTIC_PREFIXES):
                            known.add(u)
            valid_uris = known
        return syn.prune(
            min_weight=min_weight,
            max_activation_age_days=max_age_days,
            session_prefix=session_prefix,
            valid_uris=valid_uris,
        )

    def search(
        self,
        query: str = "",
        branch: Optional[str] = None,
        root: Optional[str | pathlib.Path] = None,
        limit: int = 8,
        mode: str = "retrieval",
        tags: Optional[Sequence[str]] = None,
        path_prefix: Optional[str] = None,
        since_days: Optional[float] = None,
        queries: Optional[Sequence[str]] = None,
    ) -> List[Tuple[int, LeafNode]]:
        subqueries: List[str] = []
        seen_q: Set[str] = set()
        for raw_q in [query] + list(queries or []):
            sq = str(raw_q or "").strip()
            if not sq:
                continue
            qk = sq.lower()
            if qk not in seen_q:
                seen_q.add(qk)
                subqueries.append(sq)
            if len(subqueries) >= 6:
                break
        if not subqueries:
            return []

        r = self.resolve_root(root)
        norm_mode = (mode or "retrieval").strip().lower()
        if norm_mode not in ("retrieval", "qa"):
            norm_mode = "retrieval"

        req_tags = [t.strip().lstrip("#").lower() for t in (tags or []) if t and t.strip()]
        norm_prefix = (path_prefix or "").strip().lower()
        has_filters = bool(req_tags or norm_prefix or since_days is not None)
        fetch_limit = max(limit * 4, 32) if has_filters else limit * 2

        target_items = (
            [(branch, self.providers[branch])]
            if branch and branch in self.providers
            else list(self.providers.items())
        )
        cutoff_ts = (time.time() - float(since_days) * 86400.0) if since_days is not None else None
        mount_map: Optional[Dict[str, pathlib.Path]] = None
        if cutoff_ts is not None or req_tags:
            mount_map = {
                m.alias: m.path
                for m in load_mounts(
                    root=r,
                    home=self.home,
                    mounts_path=self.mounts_path,
                    include_global=self.include_global_mounts,
                )
            }

        def _resolve_leaf_file(leaf: LeafNode) -> Optional[pathlib.Path]:
            if not leaf.path:
                return None
            fp = pathlib.Path(leaf.path)
            if not fp.is_absolute():
                if leaf.path.startswith("mount/") and mount_map is not None:
                    parts = leaf.path.split("/", 2)
                    m_base = mount_map.get(parts[1]) if len(parts) >= 2 else None
                    if m_base is not None:
                        fp = m_base if m_base.is_file() else (m_base / parts[2] if len(parts) == 3 else m_base)
                    else:
                        fp = r / fp
                else:
                    fp = r / fp
            return fp

        file_tag_cache: Dict[str, Set[str]] = {}
        syn = self.synapses_for_root(r)
        fts_synced = False
        known_cache: List[LeafNode] = []
        known_map_cache: Dict[str, LeafNode] = {}

        def _run_subquery(q_str: str) -> List[Tuple[int, LeafNode]]:
            nonlocal fts_synced, known_cache, known_map_cache
            by_uri: Dict[str, Tuple[int, LeafNode]] = {}
            discovered_leaves_by_branch: Dict[str, List[LeafNode]] = {}
            for br_name, prov in target_items:
                if hasattr(prov, "search_with_leaves"):
                    hits, br_leaves = prov.search_with_leaves(q_str, root=r, limit=fetch_limit)  # type: ignore[attr-defined]
                    discovered_leaves_by_branch[br_name] = br_leaves
                else:
                    hits = prov.search(q_str, root=r, limit=fetch_limit)  # type: ignore[attr-defined]
                for sc, lf in hits:
                    prev = by_uri.get(lf.uri)
                    if prev is None or sc > prev[0]:
                        by_uri[lf.uri] = (sc, lf)

            # Blend zero-dependency SQLite FTS5 BM25 scores (supports English + CJK bigrams)
            try:
                if not fts_synced:
                    known: List[LeafNode] = []
                    for br_name, prov in self.providers.items():
                        if br_name in discovered_leaves_by_branch:
                            known.extend(discovered_leaves_by_branch[br_name])
                        else:
                            known.extend(prov.list_leaves(r))  # type: ignore[attr-defined]
                    syn.sync_fts_leaves(known)
                    known_cache = known
                    known_map_cache = {lf.uri: lf for lf in known}
                    fts_synced = True
                fts_scores = syn.search_fts(q_str, branch=branch, limit=fetch_limit)
                for u, bm25_val in fts_scores.items():
                    bonus = int(round(bm25_val * 2.0))
                    if u in by_uri:
                        prev_sc, lf = by_uri[u]
                        by_uri[u] = (prev_sc + bonus, lf)
                    elif u in known_map_cache:
                        by_uri[u] = (bonus, known_map_cache[u])
            except Exception:
                pass

            filtered: List[Tuple[int, LeafNode]] = []
            for sc, lf in by_uri.values():
                fp = _resolve_leaf_file(lf) if (req_tags or cutoff_ts is not None) else None
                if req_tags:
                    leaf_tags = {t.strip().lstrip("#").lower() for t in (lf.tags or []) if t}
                    for m in re.findall(r"(?:^|[\s>:,;(\[])#([a-zA-Z0-9_\-\u4e00-\u9fff]+)", f"{lf.title} {lf.summary}"):
                        leaf_tags.add(m.lower())
                    if fp is not None and not all(rt in leaf_tags for rt in req_tags):
                        cache_key = str(fp)
                        if cache_key not in file_tag_cache:
                            ftags: Set[str] = set()
                            try:
                                head = fp.read_text(encoding="utf-8", errors="replace")[:2048]
                                for m in re.findall(r"(?:^|[\s>:,;(\[])#([a-zA-Z0-9_\-\u4e00-\u9fff]+)", head, flags=re.M):
                                    ftags.add(m.lower())
                                fm_m = re.match(r"^---\s*\n(.*?)\n---", head, flags=re.S)
                                if fm_m:
                                    tm = re.search(r"^tags:\s*\[([^\]]+)\]", fm_m.group(1), flags=re.M)
                                    if tm:
                                        for item in tm.group(1).split(","):
                                            clean_t = item.strip().strip("\"'").lstrip("#").lower()
                                            if clean_t:
                                                ftags.add(clean_t)
                            except OSError:
                                pass
                            file_tag_cache[cache_key] = ftags
                        leaf_tags |= file_tag_cache[cache_key]
                    if not all(rt in leaf_tags for rt in req_tags):
                        continue
                if norm_prefix:
                    uri_l = lf.uri.lower()
                    path_l = (lf.path or "").lower()
                    if norm_prefix not in uri_l and norm_prefix not in path_l:
                        continue
                if cutoff_ts is not None:
                    if fp is None:
                        continue
                    try:
                        if os.path.getmtime(fp) < cutoff_ts:
                            continue
                    except OSError:
                        continue
                filtered.append((sc, lf))

            return sorted(filtered, key=lambda item: item[0], reverse=True)

        if len(subqueries) == 1:
            scored = _run_subquery(subqueries[0])
        else:
            # Reciprocal Rank Fusion (k=20) with multi-subquery hit boost
            max_raw: Dict[str, int] = {}
            ranks_by_uri: Dict[str, List[int]] = {}
            node_by_uri: Dict[str, LeafNode] = {}
            for sq in subqueries:
                sub_hits = _run_subquery(sq)
                for rank_i, (sc, lf) in enumerate(sub_hits, start=1):
                    u = lf.uri
                    ranks_by_uri.setdefault(u, []).append(rank_i)
                    prev_max = max_raw.get(u)
                    if prev_max is None or sc > prev_max:
                        max_raw[u] = sc
                        node_by_uri[u] = lf
            fused: List[Tuple[int, int, int, str, LeafNode]] = []
            for u, r_list in ranks_by_uri.items():
                rrf_sum = sum(60.0 / (20 + r_i) for r_i in r_list)
                multi_hit_boost = 1.0 + 0.5 * (len(r_list) - 1)
                fused_score = max_raw[u] + round(rrf_sum * multi_hit_boost)
                fused.append((fused_score, len(r_list), max_raw[u], u, node_by_uri[u]))
            fused.sort(key=lambda item: (-item[0], -item[1], -item[2], item[3]))
            scored = [(item[0], item[4]) for item in fused]

        if norm_mode == "qa" and scored:
            real_hits = [
                item
                for item in scored
                if not item[1].uri.startswith(("memory://search/", "memory://recall/"))
            ]
            if real_hits:
                scored = real_hits
            top_score = scored[0][0]
            if top_score >= 30:
                min_qa_score = max(int(top_score * 0.45), 15)
                scored = [item for item in scored if item[0] >= min_qa_score]

        return scored[:limit]

    def _suggest_similar_uris(
        self, uri: str, branch: str, target: str, known_leaves: Sequence[LeafNode], limit: int = 3
    ) -> List[str]:
        if not known_leaves:
            return []
        target_no_hash = target.split("#", 1)[0]
        raw_stem = pathlib.PurePosixPath(target_no_hash).stem.lower()
        same_branch_uris = [lf.uri for lf in known_leaves if lf.branch == branch]
        all_uris = [lf.uri for lf in known_leaves]
        pool = same_branch_uris if same_branch_uris else all_uris

        suggestions: List[str] = []
        seen: Set[str] = set()
        for cand in difflib.get_close_matches(uri, pool, n=limit, cutoff=0.45):
            if cand not in seen:
                seen.add(cand)
                suggestions.append(cand)
        if len(suggestions) < limit and raw_stem and len(raw_stem) >= 2:
            for cand in pool:
                if cand in seen:
                    continue
                cand_stem = pathlib.PurePosixPath(cand.split("://", 1)[-1].split("#", 1)[0]).stem.lower()
                if raw_stem in cand_stem or (len(cand_stem) >= 3 and cand_stem in raw_stem):
                    seen.add(cand)
                    suggestions.append(cand)
                    if len(suggestions) >= limit:
                        break
        if len(suggestions) < limit and pool is not all_uris:
            for cand in difflib.get_close_matches(uri, all_uris, n=limit, cutoff=0.5):
                if cand not in seen:
                    seen.add(cand)
                    suggestions.append(cand)
                    if len(suggestions) >= limit:
                        break
        return suggestions[:limit]

    def activate(
        self,
        uri: str,
        root: Optional[str | pathlib.Path] = None,
        session_id: str = "default",
        record_hebbian: bool = True,
        top_k_synapses: int = 5,
        offset: int = 1,
        outline: bool = False,
        _include_footer: bool = True,
        _known_leaves: Optional[Sequence[LeafNode]] = None,
        _innate_index: Optional[InnateSynapseIndex] = None,
        _retro_candidates: Optional[Sequence[Tuple[str, pathlib.Path, str]]] = None,
    ) -> Tuple[Optional[LeafNode], str, List[SynapseEdge]]:
        if "://" not in uri:
            return None, f"Error: invalid Organon URI '{uri}' (expected <branch>://<target>).", []

        branch, target = uri.split("://", 1)
        prov = self.providers.get(branch)
        if prov is None:
            return None, f"Error: unknown branch '{branch}'. Available: {', '.join(self.providers)}", []

        r = self.resolve_root(root)
        try:
            res = prov.activate(target, root=r, offset=offset, outline=outline)  # type: ignore[attr-defined]
        except TypeError:
            try:
                res = prov.activate(target, root=r, offset=offset)  # type: ignore[attr-defined]
            except TypeError:
                res = prov.activate(target, root=r)  # type: ignore[attr-defined]
        if res is None:
            known = _known_leaves if _known_leaves is not None else self.all_known_leaves(r)
            suggestions = self._suggest_similar_uris(uri, branch, target, known, limit=3)
            msg = f"Error: leaf '{uri}' not found under {r}."
            if suggestions:
                msg += " Did you mean: " + ", ".join(f"`{s}`" for s in suggestions) + "?"
            return None, msg, []

        node, payload = res
        canonical_uri = node.uri
        syn = self.synapses_for_root(r)

        if record_hebbian:
            syn.record_activation(session_id, canonical_uri)

        known = _known_leaves if _known_leaves is not None else self.all_known_leaves(r)
        all_edges = syn.spread(
            canonical_uri,
            content=payload,
            known_leaves=known,
            source_tags=node.tags,
            top_k=top_k_synapses + 3,
            innate_index=_innate_index,
        )
        assoc_edges = [e for e in all_edges if e.kind != "antibody"][:top_k_synapses]

        antibody_map: Dict[str, SynapseEdge] = {
            e.target_uri: e for e in all_edges if e.kind == "antibody"
        }
        for ab in scan_retro_antibodies(
            r,
            f"{canonical_uri}\n{payload}",
            limit=3,
            home=self.home,
            mounts_path=self.mounts_path,
            include_global_mounts=self.include_global_mounts,
            retro_candidates=_retro_candidates,
        ):
            if ab.target_uri != canonical_uri and ab.target_uri not in antibody_map:
                antibody_map[ab.target_uri] = ab
        antibodies = sorted(antibody_map.values(), key=lambda e: e.weight, reverse=True)[:3]

        if record_hebbian:
            raw_lines = payload.splitlines()
            snippet_lines = [
                ln.strip()
                for ln in raw_lines[1:]
                if ln.strip() and not ln.strip().startswith(("Path:", "---"))
            ][:4]
            syn.record_telemetry_event(
                kind="activate",
                session_id=session_id,
                uri=canonical_uri,
                root=str(r),
                bytes_read=len(payload.encode("utf-8")),
                lines_read=len(raw_lines),
                payload={
                    "title": node.title,
                    "summary": node.summary,
                    "snippet": "\n".join(snippet_lines)[:260],
                    "recalled": [
                        {
                            "uri": e.target_uri,
                            "kind": e.kind,
                            "weight": e.weight,
                            "coactivations": e.coactivations,
                            "reason": e.reason,
                        }
                        for e in assoc_edges
                    ],
                    "antibodies": [
                        {
                            "uri": ab.target_uri,
                            "weight": ab.weight,
                            "reason": ab.reason,
                        }
                        for ab in antibodies
                    ],
                    "retrieval_trace": [
                        {
                            "uri": e.target_uri,
                            "channel": e.kind,
                            "weight": e.weight,
                            "reason": e.reason,
                        }
                        for e in (list(antibodies) + list(assoc_edges))[:6]
                    ],
                },
            )

        rendered = payload.rstrip()
        if _include_footer:
            if assoc_edges:
                syn_lines = ["", "---", "[⚡ Organon Synapses — 关联叶子]"]
                for e in assoc_edges:
                    syn_lines.append(f"- `{e.target_uri}` (weight={e.weight:.2f}, {e.kind}: {e.reason})")
                rendered = rendered + "\n" + "\n".join(syn_lines)
            if antibodies:
                ab_lines = ["", "[🛡️ Immune Antibodies — 免疫防坑记忆]"]
                for ab in antibodies:
                    ab_lines.append(f"- `{ab.target_uri}` (weight={ab.weight:.2f}, {ab.reason})")
                rendered = rendered + "\n" + "\n".join(ab_lines)
        return node, rendered, assoc_edges + antibodies

    def activate_batch(
        self,
        uris: Sequence[str],
        root: Optional[str | pathlib.Path] = None,
        session_id: str = "default",
        record_hebbian: bool = True,
        top_k_synapses: int = 5,
        offset: int = 1,
        outline: bool = False,
        max_items: int = 10,
    ) -> Tuple[List[LeafNode], str, List[SynapseEdge]]:
        """Activate 1..N leaf URIs in one bounded round with deduplicated synapses & immune antibodies."""
        cap = max(1, min(25, int(max_items)))
        unique_uris: List[str] = []
        seen: Set[str] = set()
        for raw in uris:
            u = str(raw or "").strip()
            if u and u not in seen:
                seen.add(u)
                unique_uris.append(u)
        truncated = len(unique_uris) > cap
        batch = unique_uris[:cap]

        if not batch:
            return [], "Error: at least one leaf URI is required.", []
        if len(batch) == 1 and not truncated:
            node, rendered, edges = self.activate(
                batch[0],
                root=root,
                session_id=session_id,
                record_hebbian=record_hebbian,
                top_k_synapses=top_k_synapses,
                offset=offset,
                outline=outline,
            )
            return ([node] if node is not None else []), rendered, edges

        nodes: List[LeafNode] = []
        activated_uris: Set[str] = set()
        sections: List[str] = []
        merged_assoc: Dict[str, SynapseEdge] = {}
        merged_ab: Dict[str, SynapseEdge] = {}

        r = self.resolve_root(root)
        known_leaves = self.all_known_leaves(r)
        innate_index = InnateSynapseIndex.from_leaves(known_leaves)
        retro_candidates = iter_retro_candidates(
            r,
            home=self.home,
            mounts_path=self.mounts_path,
            include_global_mounts=self.include_global_mounts,
        )

        total = len(batch)
        for idx, u in enumerate(batch, start=1):
            node, body, edges = self.activate(
                u,
                root=r,
                session_id=session_id,
                record_hebbian=record_hebbian,
                top_k_synapses=top_k_synapses,
                offset=offset,
                outline=outline,
                _include_footer=False,
                _known_leaves=known_leaves,
                _innate_index=innate_index,
                _retro_candidates=retro_candidates,
            )
            if node is not None:
                nodes.append(node)
                activated_uris.add(node.uri)
                sections.append(f"=== [{idx}/{total}] {node.uri} ===\n{body}")
                for e in edges:
                    if e.kind == "antibody":
                        prev = merged_ab.get(e.target_uri)
                        if prev is None or e.weight > prev.weight:
                            merged_ab[e.target_uri] = e
                    else:
                        prev = merged_assoc.get(e.target_uri)
                        if prev is None or e.weight > prev.weight:
                            merged_assoc[e.target_uri] = e
            else:
                sections.append(f"=== [{idx}/{total}] {u} [NOT FOUND] ===\n{body}")

        assoc_edges = sorted(
            (e for u, e in merged_assoc.items() if u not in activated_uris),
            key=lambda e: e.weight,
            reverse=True,
        )[: max(top_k_synapses, 6)]
        antibodies = sorted(
            (e for u, e in merged_ab.items() if u not in activated_uris),
            key=lambda e: e.weight,
            reverse=True,
        )[:5]

        header = f"# Organon Batch Activation ({len(nodes)}/{total} leaves)"
        if truncated:
            header += f" [capped at {cap} of {len(unique_uris)} requested URIs]"
        parts = [header, "", "\n\n".join(sections)]
        if assoc_edges:
            syn_lines = ["---", "[⚡ Organon Synapses — 批量合并关联叶子]"]
            for e in assoc_edges:
                syn_lines.append(f"- `{e.target_uri}` (weight={e.weight:.2f}, {e.kind}: {e.reason})")
            parts.append("\n".join(syn_lines))
        if antibodies:
            ab_lines = ["[🛡️ Immune Antibodies — 批量合并免疫防坑记忆]"]
            for ab in antibodies:
                ab_lines.append(f"- `{ab.target_uri}` (weight={ab.weight:.2f}, {ab.reason})")
            parts.append("\n".join(ab_lines))

        return nodes, "\n\n".join(parts), assoc_edges + antibodies


DendriteTree = OrganonTree

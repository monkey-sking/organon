"""OrganonTree: coordinates the 5 cortical branches, mounts, lateral synapses, and immune antibodies."""

from __future__ import annotations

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
        return {
            "root": str(r),
            "branches": counts,
            "total_leaves": sum(counts.values()),
            "synapse_edges": syn.count_edges(),
            "mounts": len(mounts),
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
        query: str,
        branch: Optional[str] = None,
        root: Optional[str | pathlib.Path] = None,
        limit: int = 8,
        mode: str = "retrieval",
        tags: Optional[Sequence[str]] = None,
        path_prefix: Optional[str] = None,
        since_days: Optional[float] = None,
    ) -> List[Tuple[int, LeafNode]]:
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
        by_uri: Dict[str, Tuple[int, LeafNode]] = {}
        discovered_leaves_by_branch: Dict[str, List[LeafNode]] = {}
        for br_name, prov in target_items:
            if hasattr(prov, "search_with_leaves"):
                hits, br_leaves = prov.search_with_leaves(query, root=r, limit=fetch_limit)  # type: ignore[attr-defined]
                discovered_leaves_by_branch[br_name] = br_leaves
            else:
                hits = prov.search(query, root=r, limit=fetch_limit)  # type: ignore[attr-defined]
            for sc, lf in hits:
                prev = by_uri.get(lf.uri)
                if prev is None or sc > prev[0]:
                    by_uri[lf.uri] = (sc, lf)

        # Blend zero-dependency SQLite FTS5 BM25 scores (supports English + CJK bigrams)
        try:
            syn = self.synapses_for_root(r)
            known: List[LeafNode] = []
            for br_name, prov in self.providers.items():
                if br_name in discovered_leaves_by_branch:
                    known.extend(discovered_leaves_by_branch[br_name])
                else:
                    known.extend(prov.list_leaves(r))  # type: ignore[attr-defined]
            syn.sync_fts_leaves(known)
            fts_scores = syn.search_fts(query, branch=branch, limit=fetch_limit)
            known_map = {lf.uri: lf for lf in known}
            for u, bm25_val in fts_scores.items():
                bonus = int(round(bm25_val * 2.0))
                if u in by_uri:
                    prev_sc, lf = by_uri[u]
                    by_uri[u] = (prev_sc + bonus, lf)
                elif u in known_map:
                    by_uri[u] = (bonus, known_map[u])
        except Exception:
            pass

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

        scored = sorted(filtered, key=lambda item: item[0], reverse=True)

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

    def activate(
        self,
        uri: str,
        root: Optional[str | pathlib.Path] = None,
        session_id: str = "default",
        record_hebbian: bool = True,
        top_k_synapses: int = 5,
        offset: int = 1,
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
            res = prov.activate(target, root=r, offset=offset)  # type: ignore[attr-defined]
        except TypeError:
            res = prov.activate(target, root=r)  # type: ignore[attr-defined]
        if res is None:
            return None, f"Error: leaf '{uri}' not found under {r}.", []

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

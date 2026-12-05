"""OrganonTree: coordinates the 5 cortical branches, mounts, lateral synapses, and immune antibodies."""

from __future__ import annotations

import os
import pathlib
from typing import Dict, List, Optional, Set, Tuple

from .immune import scan_retro_antibodies
from .models import LeafNode, SynapseEdge
from .mounts import load_mounts
from .providers import (
    DocsProvider,
    McpProvider,
    MemoryProvider,
    RulesProvider,
    SkillProvider,
)
from .synapse import SynapseGraph, is_ephemeral_probe_path, probe_db_path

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
    ) -> List[Tuple[int, LeafNode]]:
        r = self.resolve_root(root)
        targets = (
            [self.providers[branch]]
            if branch and branch in self.providers
            else list(self.providers.values())
        )
        by_uri: Dict[str, Tuple[int, LeafNode]] = {}
        for prov in targets:
            for sc, lf in prov.search(query, root=r, limit=limit * 2):  # type: ignore[attr-defined]
                prev = by_uri.get(lf.uri)
                if prev is None or sc > prev[0]:
                    by_uri[lf.uri] = (sc, lf)

        # Blend zero-dependency SQLite FTS5 BM25 scores (supports English + CJK bigrams)
        try:
            syn = self.synapses_for_root(r)
            known = self.all_known_leaves(r)
            syn.sync_fts_leaves(known)
            fts_scores = syn.search_fts(query, branch=branch, limit=limit * 2)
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

        scored = sorted(by_uri.values(), key=lambda item: item[0], reverse=True)
        return scored[:limit]

    def activate(
        self,
        uri: str,
        root: Optional[str | pathlib.Path] = None,
        session_id: str = "default",
        record_hebbian: bool = True,
        top_k_synapses: int = 5,
        offset: int = 1,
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

        known = self.all_known_leaves(r)
        all_edges = syn.spread(
            canonical_uri,
            content=payload,
            known_leaves=known,
            source_tags=node.tags,
            top_k=top_k_synapses + 3,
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


DendriteTree = OrganonTree

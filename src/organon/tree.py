"""OrganonTree: coordinates the 5 cortical branches, lateral synapses, and immune antibodies."""

from __future__ import annotations

import pathlib
from typing import Dict, List, Optional, Tuple

from .immune import scan_retro_antibodies
from .models import LeafNode, SynapseEdge
from .providers import (
    DocsProvider,
    McpProvider,
    MemoryProvider,
    RulesProvider,
    SkillProvider,
)
from .synapse import SynapseGraph


class OrganonTree:
    """Unified L0/L1/L2 cortical context tree with lateral Hebbian synapses & immune antibodies."""

    def __init__(
        self,
        db_path: Optional[pathlib.Path] = None,
        skill_dirs: Optional[List[pathlib.Path]] = None,
        home: Optional[pathlib.Path] = None,
    ) -> None:
        self.home = home
        self.synapses = SynapseGraph(db_path=db_path)
        self.providers: Dict[str, object] = {
            "skill": SkillProvider(skill_dirs=skill_dirs, home=home),
            "doc": DocsProvider(),
            "rule": RulesProvider(home=home),
            "mcp": McpProvider(home=home),
            "memory": MemoryProvider(home=home),
        }

    @staticmethod
    def resolve_root(root: Optional[str | pathlib.Path]) -> pathlib.Path:
        if root is None:
            return pathlib.Path.cwd().resolve()
        return pathlib.Path(root).expanduser().resolve()

    def all_known_leaves(self, root: Optional[str | pathlib.Path] = None) -> List[LeafNode]:
        r = self.resolve_root(root)
        leaves: List[LeafNode] = []
        for prov in self.providers.values():
            leaves.extend(prov.list_leaves(r))  # type: ignore[attr-defined]
        return leaves

    def overview(self, root: Optional[str | pathlib.Path] = None) -> Dict[str, object]:
        r = self.resolve_root(root)
        counts = {
            branch: len(prov.list_leaves(r))  # type: ignore[attr-defined]
            for branch, prov in self.providers.items()
        }
        return {
            "root": str(r),
            "branches": counts,
            "total_leaves": sum(counts.values()),
            "synapse_edges": self.synapses.count_edges(),
        }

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
        scored: List[Tuple[int, LeafNode]] = []
        for prov in targets:
            scored.extend(prov.search(query, root=r, limit=limit))  # type: ignore[attr-defined]
        scored.sort(key=lambda item: item[0], reverse=True)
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

        if record_hebbian:
            self.synapses.record_activation(session_id, canonical_uri)

        known = self.all_known_leaves(r)
        all_edges = self.synapses.spread(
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
        for ab in scan_retro_antibodies(r, f"{canonical_uri}\n{payload}", limit=3):
            if ab.target_uri != canonical_uri and ab.target_uri not in antibody_map:
                antibody_map[ab.target_uri] = ab
        antibodies = sorted(antibody_map.values(), key=lambda e: e.weight, reverse=True)[:3]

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

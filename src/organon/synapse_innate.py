"""Innate structural synapse extraction and decay/hub constants."""

from __future__ import annotations

import math
import os
import pathlib
import re
import tempfile
from dataclasses import dataclass
from typing import Dict, FrozenSet, Iterable, List, Optional, Set, Tuple

from .models import LeafNode, SynapseEdge
from .providers.text_utils import tokenize_query

URI_REF_RE = re.compile(r"\b(?:skill|doc|rule|mcp|memory)://[^\s`\"')>\]]+")
RULE_PATH_RE = re.compile(r"(?:\.agents/rules/[A-Za-z0-9_.-]+\.md)")
DOC_PATH_RE = re.compile(r"(?:(?:Docs|docs)/[A-Za-z0-9_.\-/一-龥]+\.md)")
IDENT_TOKEN_RE = re.compile(r"[a-z0-9_-]+")

HALF_LIFE_DAYS = 14.0
COACTIVATION_WINDOW_SEC = 1800.0  # 30 minutes
MAX_RECENT_WINDOW = 6
SCHEMA_VERSION = 5
AUTO_PROMOTE_MIN_COACTIVATIONS = 5
AUTO_PROMOTE_MIN_SESSIONS = 3
AUTO_PROMOTE_EXCLUDED_URIS = frozenset(
    {
        "memory://bootstrap",
        "memory://BOOTSTRAP.md",
        "memory://MEMORY.md",
        "memory://pre-compact",
        "mcp://organon",
        "mcp://mcp-meta",
        "mcp://magpie",
        "rule://global/GEMINI.md",
        "rule://global/CLAUDE.md",
        "rule://global/codex/AGENTS.md",
        "rule://global/CODEBUDDY.md",
        "rule://global/dsh/AGENTS.md",
        "rule://global/opencode/AGENTS.md",
    }
)
HUB_DEGREE_THRESHOLD = 12

CONCEPT_STOPWORDS = {
    "this", "that", "with", "from", "into", "when", "where", "must", "should",
    "never", "always", "only", "none", "true", "false", "file", "files", "line",
    "lines", "mode", "rule", "rules", "skill", "skills", "docs", "test", "tests",
    "using", "used", "need", "needs", "check", "default", "path", "name", "type",
    "使用", "禁止", "必须", "默认", "规则", "文档", "模式", "页面", "卡片", "全局",
}


def _dampen_hub_weight(weight: float, target_deg: int, threshold: int = HUB_DEGREE_THRESHOLD) -> float:
    if target_deg <= threshold:
        return weight
    return weight * (math.log1p(threshold) / math.log1p(target_deg))


def _canonical_pair(uri_a: str, uri_b: str) -> tuple[str, str]:
    return (uri_a, uri_b) if uri_a <= uri_b else (uri_b, uri_a)


def is_auto_promote_excluded(uri: str) -> bool:
    """Return True if a URI is a ubiquitous global startup hub excluded from auto-promotion."""
    if not uri:
        return True
    base = uri.split("#", 1)[0]
    return uri in AUTO_PROMOTE_EXCLUDED_URIS or base in AUTO_PROMOTE_EXCLUDED_URIS


def default_db_path(home: Optional[pathlib.Path] = None) -> pathlib.Path:
    env_db = os.environ.get("ORGANON_DB")
    if env_db:
        return pathlib.Path(env_db).expanduser().resolve()
    base = home or pathlib.Path.home()
    return base / ".config" / "organon" / "synapses.db"


def probe_db_path() -> pathlib.Path:
    return pathlib.Path(tempfile.gettempdir()) / "organon-probe-synapses.db"


def is_ephemeral_probe_path(root: pathlib.Path) -> bool:
    """Return True if `root` sits inside `/tmp`, `/private/tmp`, or system temp dir."""
    try:
        resolved = root.resolve()
    except OSError:
        resolved = root
    s = resolved.as_posix()
    if s == "/tmp" or s.startswith("/tmp/") or s == "/private/tmp" or s.startswith("/private/tmp/"):
        return True
    try:
        sys_tmp = pathlib.Path(tempfile.gettempdir()).resolve().as_posix().rstrip("/")
        if sys_tmp and (s == sys_tmp or s.startswith(sys_tmp + "/")):
            return True
    except OSError:
        pass
    return False


def _decay_factor(last_fired_ts: float, now_ts: float) -> float:
    if last_fired_ts <= 0:
        return 1.0
    age_days = max(0.0, (now_ts - last_fired_ts) / 86400.0)
    return 0.5 ** (age_days / HALF_LIFE_DAYS)


def _salient_concepts(text: str) -> Set[str]:
    terms, _, _ = tokenize_query(text)
    out: Set[str] = set()
    for t in terms:
        if t in CONCEPT_STOPWORDS:
            continue
        is_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in t)
        if is_cjk:
            if len(t) >= 2:
                out.add(t)
        elif len(t) >= 5:
            out.add(t)
    return out


def _uri_exists_in_set(uri: str, valid_uris: Set[str]) -> bool:
    if uri in valid_uris:
        return True
    base = uri.split("#", 1)[0]
    if base in valid_uris:
        return True
    if uri.startswith(("memory://search/", "memory://recall/", "immune://")):
        return True
    return False


@dataclass(frozen=True)
class InnateSynapseIndex:
    """Immutable request-scoped index of known leaves for fast innate synapse extraction."""

    valid_uris: FrozenSet[str]
    doc_base_to_first_uri: Dict[str, str]
    skill_ident_to_entries: Dict[str, Tuple[Tuple[str, str], ...]]
    skill_regex_fallbacks: Tuple[Tuple[str, str, re.Pattern[str]], ...]
    mcp_ident_to_entries: Dict[str, Tuple[Tuple[str, str], ...]]
    mcp_regex_fallbacks: Tuple[Tuple[str, str, re.Pattern[str]], ...]
    rule_fname_to_uris: Dict[str, Tuple[str, ...]]
    tag_to_uris: Dict[str, Tuple[str, ...]]
    concept_to_uris: Dict[str, Tuple[str, ...]]

    @classmethod
    def from_leaves(
        cls,
        known_leaves: Iterable[LeafNode],
        salient_fn=_salient_concepts,
    ) -> "InnateSynapseIndex":
        leaves = list(known_leaves)
        valid_uris = frozenset(lf.uri for lf in leaves)
        doc_base_to_first_uri: Dict[str, str] = {}
        skill_ident_acc: Dict[str, List[Tuple[str, str]]] = {}
        skill_regex_acc: List[Tuple[str, str, re.Pattern[str]]] = []
        mcp_ident_acc: Dict[str, List[Tuple[str, str]]] = {}
        mcp_regex_acc: List[Tuple[str, str, re.Pattern[str]]] = []
        rule_fname_acc: Dict[str, List[str]] = {}
        tag_acc: Dict[str, List[str]] = {}
        concept_acc: Dict[str, List[str]] = {}

        seen_uris: Set[str] = set()
        for lf in leaves:
            if lf.branch == "doc" and lf.uri.startswith("doc://"):
                base = lf.uri.split("#", 1)[0]
                if base not in doc_base_to_first_uri:
                    doc_base_to_first_uri[base] = lf.uri

            if lf.uri in seen_uris:
                continue
            seen_uris.add(lf.uri)

            if lf.branch == "skill":
                name = lf.uri[len("skill://") :]
                if len(name) >= 4:
                    name_lower = name.lower()
                    if IDENT_TOKEN_RE.fullmatch(name_lower):
                        skill_ident_acc.setdefault(name_lower, []).append((lf.uri, name))
                    else:
                        pat = re.compile(rf"(?<![a-z0-9_-]){re.escape(name_lower)}(?![a-z0-9_-])")
                        skill_regex_acc.append((lf.uri, name, pat))
            elif lf.branch == "rule":
                fname = pathlib.Path(lf.uri[len("rule://") :]).name.lower()
                if fname:
                    rule_fname_acc.setdefault(fname, []).append(lf.uri)
            elif lf.branch == "mcp":
                srv = lf.uri[len("mcp://") :]
                if len(srv) >= 4:
                    srv_lower = srv.lower()
                    if IDENT_TOKEN_RE.fullmatch(srv_lower):
                        mcp_ident_acc.setdefault(srv_lower, []).append((lf.uri, srv))
                    else:
                        pat = re.compile(rf"(?<![a-z0-9_-]){re.escape(srv_lower)}(?![a-z0-9_-])")
                        mcp_regex_acc.append((lf.uri, srv, pat))

            if lf.tags:
                for t in {tag.lower() for tag in lf.tags if tag}:
                    tag_acc.setdefault(t, []).append(lf.uri)

            if lf.branch in ("rule", "skill"):
                leaf_concepts = salient_fn(f"{lf.title} {lf.summary}")
                for c in leaf_concepts:
                    concept_acc.setdefault(c, []).append(lf.uri)

        return cls(
            valid_uris=valid_uris,
            doc_base_to_first_uri=doc_base_to_first_uri,
            skill_ident_to_entries={k: tuple(v) for k, v in skill_ident_acc.items()},
            skill_regex_fallbacks=tuple(skill_regex_acc),
            mcp_ident_to_entries={k: tuple(v) for k, v in mcp_ident_acc.items()},
            mcp_regex_fallbacks=tuple(mcp_regex_acc),
            rule_fname_to_uris={k: tuple(v) for k, v in rule_fname_acc.items()},
            tag_to_uris={k: tuple(v) for k, v in tag_acc.items()},
            concept_to_uris={k: tuple(v) for k, v in concept_acc.items()},
        )

    def extract(
        self,
        leaf_uri: str,
        content: str,
        source_tags: Optional[List[str]] = None,
        salient_fn=_salient_concepts,
    ) -> List[SynapseEdge]:
        if not content and not source_tags:
            return []

        content_lower = content.lower()
        src_tag_set = {t.lower() for t in (source_tags or []) if t}
        src_concepts = salient_fn(content[:2500]) if content else set()

        edges: Dict[str, SynapseEdge] = {}

        def add_edge(target: str, weight: float, reason: str) -> None:
            if target == leaf_uri or not target:
                return
            prev = edges.get(target)
            if prev is None or weight > prev.weight:
                edges[target] = SynapseEdge(
                    source_uri=leaf_uri,
                    target_uri=target,
                    kind="innate",
                    weight=weight,
                    coactivations=0,
                    reason=reason,
                )

        if content:
            for m in URI_REF_RE.findall(content):
                cleaned = m.rstrip(".,;:!?")
                if cleaned in self.valid_uris or cleaned.split("#", 1)[0] in self.valid_uris:
                    add_edge(cleaned, 0.90, "explicit URI reference")

            for rp in RULE_PATH_RE.findall(content):
                cand = f"rule://{rp}"
                if cand in self.valid_uris:
                    add_edge(cand, 0.80, f"mentions {rp}")

            for dp in DOC_PATH_RE.findall(content):
                target = self.doc_base_to_first_uri.get(f"doc://{dp}")
                if target:
                    add_edge(target, 0.78, f"mentions {dp}")

            if self.skill_ident_to_entries or self.mcp_ident_to_entries:
                content_tokens = set(IDENT_TOKEN_RE.findall(content_lower))
                if self.skill_ident_to_entries:
                    for tok in content_tokens:
                        for uri, name in self.skill_ident_to_entries.get(tok, ()):
                            add_edge(uri, 0.75, f"mentions skill '{name}'")
                if self.mcp_ident_to_entries:
                    for tok in content_tokens:
                        for uri, srv in self.mcp_ident_to_entries.get(tok, ()):
                            add_edge(uri, 0.72, f"mentions MCP '{srv}'")

            for uri, name, pat in self.skill_regex_fallbacks:
                if uri != leaf_uri and pat.search(content_lower):
                    add_edge(uri, 0.75, f"mentions skill '{name}'")

            for fname, uris in self.rule_fname_to_uris.items():
                if fname in content_lower:
                    for uri in uris:
                        add_edge(uri, 0.75, f"mentions rule '{fname}'")

            for uri, srv, pat in self.mcp_regex_fallbacks:
                if uri != leaf_uri and pat.search(content_lower):
                    add_edge(uri, 0.72, f"mentions MCP '{srv}'")

        if src_tag_set and self.tag_to_uris:
            uri_to_overlap: Dict[str, Set[str]] = {}
            for tag in src_tag_set:
                for uri in self.tag_to_uris.get(tag, ()):
                    if uri != leaf_uri:
                        uri_to_overlap.setdefault(uri, set()).add(tag)
            for uri, overlap in uri_to_overlap.items():
                add_edge(uri, 0.55 + 0.05 * min(3, len(overlap)), f"shared tags: {', '.join(sorted(overlap))}")

        if src_concepts and self.concept_to_uris:
            uri_to_concepts: Dict[str, List[str]] = {}
            for concept in src_concepts:
                for uri in self.concept_to_uris.get(concept, ()):
                    if uri != leaf_uri:
                        uri_to_concepts.setdefault(uri, []).append(concept)
            for uri, matched_list in uri_to_concepts.items():
                if len(matched_list) >= 2:
                    matched = sorted(matched_list)
                    add_edge(uri, 0.68, f"concept match ({', '.join(matched[:3])})")

        return list(edges.values())

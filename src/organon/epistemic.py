"""Typed epistemic relations and leaf freshness/deprecation metadata parsing.

Supports optional typed epistemic relations on `explicit` and `antibody` links
as well as frontmatter declarations (`supersedes`, `contradicts`, `corroborates`,
`extends`, `status: deprecated`, `superseded_by`, `verified_at`, `updated_at`)
while preserving untyped `explicit` links as neutral lateral associations.
"""

from __future__ import annotations

import datetime as _dt
import pathlib
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .models import LeafNode
from .mounts import MountSpec, load_mounts
from .providers.text_utils import parse_frontmatter, parse_frontmatter_list

EPISTEMIC_RELATIONS = ("supersedes", "contradicts", "corroborates", "extends")
VALID_EPISTEMIC_SET = frozenset(EPISTEMIC_RELATIONS)
DEPRECATED_STATUSES = frozenset({"deprecated", "obsolete", "superseded", "retired"})

_REL_TAG_RE = re.compile(r"\[(?:relation|epistemic)\s*:\s*([a-z_]+)\]", re.IGNORECASE)
_ISO_DATE_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})(?:[T\s](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?$"
)


def normalize_relation(raw: Optional[str]) -> str:
    """Normalize an epistemic relation subtype or return '' if untyped/unknown."""
    val = (raw or "").strip().lower()
    return val if val in VALID_EPISTEMIC_SET else ""


def encode_epistemic_reason(reason: str, relation: Optional[str]) -> str:
    """Embed `[relation:<subtype>]` prefix into a synapse reason string idempotently."""
    rel = normalize_relation(relation)
    cleaned = strip_epistemic_tag(reason)
    if not rel:
        return cleaned
    return f"[relation:{rel}] {cleaned}" if cleaned else f"[relation:{rel}]"


def parse_epistemic_reason(reason: str) -> Tuple[str, str]:
    """Extract `(relation, clean_reason)` from a persisted synapse reason string."""
    raw = reason or ""
    m = _REL_TAG_RE.search(raw)
    if not m:
        return "", raw
    rel = normalize_relation(m.group(1))
    if not rel:
        return "", raw
    return rel, _REL_TAG_RE.sub("", raw, count=1).strip()


def strip_epistemic_tag(reason: str) -> str:
    return parse_epistemic_reason(reason)[1]


def parse_timestamp_value(raw: Optional[str]) -> Optional[float]:
    """Parse ISO-8601 date/datetime or unix epoch string into UTC seconds."""
    text = (raw or "").strip().strip("\"'")
    if not text:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        try:
            return float(text)
        except ValueError:
            return None
    iso = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = _dt.datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_dt.timezone.utc)
        return dt.timestamp()
    except ValueError:
        pass
    m = _ISO_DATE_RE.match(text)
    if not m:
        return None
    yr, mo, dy = int(m.group(1)), int(m.group(2)), int(m.group(3))
    hr, mn, sc = int(m.group(4) or 0), int(m.group(5) or 0), int(m.group(6) or 0)
    try:
        return _dt.datetime(yr, mo, dy, hr, mn, sc, tzinfo=_dt.timezone.utc).timestamp()
    except ValueError:
        return None


@dataclass
class LeafEpistemicMeta:
    """Parsed epistemic frontmatter and file-backed metadata for a leaf."""

    uri: str
    base_uri: str
    branch: str
    status: str = "active"
    superseded_by_raw: str = ""
    superseded_by: str = ""
    relations_raw: Dict[str, List[str]] = field(default_factory=dict)
    relations: Dict[str, List[str]] = field(default_factory=dict)
    verified_at_raw: str = ""
    updated_at_raw: str = ""
    verified_at_ts: Optional[float] = None
    updated_at_ts: Optional[float] = None
    tags: List[str] = field(default_factory=list)
    triggers: str = ""
    is_retro: bool = False
    file_path: Optional[pathlib.Path] = None

    @property
    def is_deprecated(self) -> bool:
        return self.status in DEPRECATED_STATUSES or bool(self.superseded_by)


@dataclass
class EpistemicEdge:
    """A directed typed epistemic edge between two canonical base URIs."""

    source_uri: str
    target_uri: str
    relation: str
    origin: str
    weight: float = 1.15
    reason: str = ""


class EpistemicIndex:
    """In-memory epistemic graph built from leaf frontmatter and persisted synapses."""

    def __init__(
        self,
        meta_by_base: Dict[str, LeafEpistemicMeta],
        edges: List[EpistemicEdge],
        known_bases: Set[str],
    ) -> None:
        self.meta_by_base = meta_by_base
        self.edges = edges
        self.known_bases = known_bases
        self.outgoing: Dict[str, List[EpistemicEdge]] = {}
        self.incoming: Dict[str, List[EpistemicEdge]] = {}
        self.superseded_to_replacements: Dict[str, List[str]] = {}
        for edge in edges:
            self.outgoing.setdefault(edge.source_uri, []).append(edge)
            self.incoming.setdefault(edge.target_uri, []).append(edge)
            if edge.relation == "supersedes":
                lst = self.superseded_to_replacements.setdefault(edge.target_uri, [])
                if edge.source_uri not in lst:
                    lst.append(edge.source_uri)
        for base_u, meta in meta_by_base.items():
            if meta.superseded_by:
                lst = self.superseded_to_replacements.setdefault(base_u, [])
                if meta.superseded_by not in lst:
                    lst.insert(0, meta.superseded_by)

    def is_deprecated(self, uri: str) -> bool:
        base = uri.split("#", 1)[0]
        meta = self.meta_by_base.get(base)
        return (meta is not None and meta.is_deprecated) or (base in self.superseded_to_replacements)

    def resolve_replacement(self, uri: str, max_hops: int = 8) -> Tuple[Optional[str], List[str], bool]:
        """Follow `supersedes`/`superseded_by` chain -> `(terminal_uri, chain, has_cycle)`."""
        base = uri.split("#", 1)[0]
        visited: List[str] = [base]
        visited_set: Set[str] = {base}
        cur = base
        has_cycle = False
        for _ in range(max_hops):
            cands = self.superseded_to_replacements.get(cur) or []
            if not cands:
                break
            nxt = cands[0]
            if nxt in visited_set:
                visited.append(nxt)
                has_cycle = True
                break
            visited.append(nxt)
            visited_set.add(nxt)
            cur = nxt
        return (None if cur == base else cur), visited, has_cycle

    def find_supersedes_cycles(self) -> List[List[str]]:
        cycles: List[List[str]] = []
        seen_cycle_keys: Set[Tuple[str, ...]] = set()
        for start in sorted(self.superseded_to_replacements):
            _, chain, has_cycle = self.resolve_replacement(start, max_hops=16)
            if has_cycle and len(chain) >= 2:
                idx = chain.index(chain[-1])
                core = chain[idx:-1]
                if core:
                    min_rot = min(range(len(core)), key=lambda i: core[i:] + core[:i])
                    canon = tuple(core[min_rot:] + core[:min_rot])
                    if canon not in seen_cycle_keys:
                        seen_cycle_keys.add(canon)
                        cycles.append(list(canon) + [canon[0]])
        return cycles

    def contradictions_for(self, uri: str) -> List[str]:
        base = uri.split("#", 1)[0]
        out: List[str] = []
        for e in self.outgoing.get(base, ()):
            if e.relation == "contradicts" and e.target_uri not in out:
                out.append(e.target_uri)
        for e in self.incoming.get(base, ()):
            if e.relation == "contradicts" and e.source_uri not in out:
                out.append(e.source_uri)
        return out


def resolve_leaf_file_path(leaf: LeafNode, root: pathlib.Path, mounts: Sequence[MountSpec]) -> Optional[pathlib.Path]:
    if not leaf.path:
        return None
    p = pathlib.Path(leaf.path)
    if p.is_absolute():
        return p
    if leaf.path.startswith("mount/"):
        parts = leaf.path.split("/", 2)
        alias = parts[1] if len(parts) >= 2 else ""
        rel = parts[2] if len(parts) == 3 else ""
        for m in mounts:
            if m.alias == alias:
                return m.path if m.path.is_file() else ((m.path / rel) if rel else m.path)
    return root / p


def resolve_target_reference(
    raw_ref: str,
    source_meta: LeafEpistemicMeta,
    known_bases: Set[str],
    stem_to_bases: Dict[str, List[str]],
    path_to_base: Dict[str, str],
    root: pathlib.Path,
) -> str:
    ref = (raw_ref or "").strip().strip("\"'`")
    if not ref:
        return ""
    if ref.startswith("[[") and ref.endswith("]]"):
        ref = ref[2:-2].split("|", 1)[0].strip()
    ref_no_hash = ref.split("#", 1)[0].strip()
    if "://" in ref_no_hash or not ref_no_hash:
        return ref_no_hash

    candidates: List[pathlib.Path] = []
    if source_meta.file_path is not None:
        bp = source_meta.file_path.parent
        candidates.extend([bp / ref_no_hash, bp / f"{ref_no_hash}.md"])
    candidates.extend([root / ref_no_hash, root / f"{ref_no_hash}.md"])
    for cand in candidates:
        try:
            rp = str(cand.resolve())
        except OSError:
            continue
        if rp in path_to_base:
            return path_to_base[rp]

    clean_rel = ref_no_hash.lstrip("./")
    for prefix in (f"{source_meta.branch}://", "doc://", "rule://", "skill://"):
        for cand_u in (f"{prefix}{clean_rel}", f"{prefix}{clean_rel}.md"):
            if cand_u in known_bases:
                return cand_u

    matches = stem_to_bases.get(pathlib.PurePosixPath(clean_rel).stem.lower()) or []
    if len(matches) == 1:
        return matches[0]
    same_br = [u for u in matches if u.startswith(f"{source_meta.branch}://")]
    return same_br[0] if len(same_br) == 1 else (matches[0] if matches else ref_no_hash)


def parse_frontmatter_epistemic_fields(
    meta: Dict[str, str],
) -> Tuple[str, str, Dict[str, List[str]], str, str, List[str], str]:
    status = (meta.get("status") or "active").strip().lower() or "active"
    sup_by = (meta.get("superseded_by") or meta.get("replaced_by") or "").strip()
    if sup_by and status == "active":
        status = "deprecated"
    relations_raw = {
        rel: items
        for rel in EPISTEMIC_RELATIONS
        if (items := parse_frontmatter_list(meta.get(rel) or ""))
    }
    verified_at = (meta.get("verified_at") or meta.get("last_verified") or "").strip()
    updated_at = (meta.get("updated_at") or meta.get("last_updated") or "").strip()
    tags = parse_frontmatter_list(meta.get("tags") or "")
    triggers = " ".join(
        filter(None, ((meta.get(k) or "").strip() for k in ("triggers", "keywords", "hazard", "guard")))
    )
    return status, sup_by, relations_raw, verified_at, updated_at, tags, triggers


def build_epistemic_index(
    tree: Any,
    root: Optional[str | pathlib.Path] = None,
    leaves: Optional[Sequence[LeafNode]] = None,
    stored_edges: Optional[Iterable[Dict[str, Any]]] = None,
) -> EpistemicIndex:
    from .immune import is_retro_document

    r = tree.resolve_root(root)
    all_leaves = list(leaves) if leaves is not None else tree.all_known_leaves(r)
    mounts = load_mounts(root=r, home=tree.home, mounts_path=tree.mounts_path, include_global=tree.include_global_mounts)

    known_bases: Set[str] = set()
    stem_to_bases: Dict[str, List[str]] = {}
    path_to_base: Dict[str, str] = {}
    meta_by_base: Dict[str, LeafEpistemicMeta] = {}
    file_head_cache: Dict[str, Tuple[Dict[str, str], str]] = {}

    for lf in all_leaves:
        base_u = lf.uri.split("#", 1)[0]
        known_bases.add(base_u)
        stem = pathlib.PurePosixPath(base_u.split("://", 1)[-1]).stem.lower()
        if stem and base_u not in stem_to_bases.setdefault(stem, []):
            stem_to_bases[stem].append(base_u)
        if base_u in meta_by_base:
            continue

        fp = resolve_leaf_file_path(lf, r, mounts)
        fm: Dict[str, str] = {}
        head_txt = ""
        if fp is not None and fp.is_file():
            try:
                rk = str(fp.resolve())
                path_to_base[rk] = base_u
            except OSError:
                rk = str(fp)
            if rk not in file_head_cache:
                try:
                    with fp.open("rb") as fh:
                        head_txt = fh.read(4096).decode("utf-8", errors="replace")
                except OSError:
                    head_txt = ""
                file_head_cache[rk] = (parse_frontmatter(head_txt)[0] if head_txt.startswith("---") else {}, head_txt)
            fm, head_txt = file_head_cache[rk]

        status, sup_by_raw, rels_raw, ver_raw, upd_raw, fm_tags, triggers = parse_frontmatter_epistemic_fields(fm)
        if lf.status and lf.status != "active" and status == "active":
            status = lf.status
        if lf.superseded_by and not sup_by_raw:
            sup_by_raw = lf.superseded_by
            status = "deprecated" if status == "active" else status

        is_retro = bool(fp is not None and base_u.startswith("doc://") and is_retro_document(base_u[6:], fp, text=head_txt))
        meta_by_base[base_u] = LeafEpistemicMeta(
            uri=lf.uri,
            base_uri=base_u,
            branch=lf.branch,
            status=status,
            superseded_by_raw=sup_by_raw,
            relations_raw=rels_raw,
            verified_at_raw=ver_raw,
            updated_at_raw=upd_raw,
            verified_at_ts=parse_timestamp_value(ver_raw),
            updated_at_ts=parse_timestamp_value(upd_raw),
            tags=list(dict.fromkeys([*(lf.tags or []), *fm_tags])),
            triggers=triggers,
            is_retro=is_retro,
            file_path=fp if (fp is not None and fp.is_file()) else None,
        )

    edges: List[EpistemicEdge] = []
    seen_edges: Set[Tuple[str, str, str]] = set()

    def _add_edge(src: str, dst: str, rel: str, origin: str, weight: float = 1.15, reason: str = "") -> None:
        if src and dst and src != dst and rel in VALID_EPISTEMIC_SET and (src, dst, rel) not in seen_edges:
            seen_edges.add((src, dst, rel))
            edges.append(EpistemicEdge(src, dst, rel, origin, weight=weight, reason=reason))

    for base_u, m in meta_by_base.items():
        if m.superseded_by_raw:
            m.superseded_by = resolve_target_reference(m.superseded_by_raw, m, known_bases, stem_to_bases, path_to_base, r)
            if m.superseded_by:
                _add_edge(m.superseded_by, base_u, "supersedes", "frontmatter", 1.35, f"superseded_by: {m.superseded_by}")
        for rel, targets in m.relations_raw.items():
            res_list: List[str] = []
            for raw_t in targets:
                rt = resolve_target_reference(raw_t, m, known_bases, stem_to_bases, path_to_base, r)
                if rt and rt not in res_list:
                    res_list.append(rt)
                    _add_edge(base_u, rt, rel, "frontmatter", 1.25, f"frontmatter {rel}")
                    if rel == "supersedes" and rt in meta_by_base and not meta_by_base[rt].superseded_by:
                        meta_by_base[rt].superseded_by = base_u
            if res_list:
                m.relations[rel] = res_list

    for lf in all_leaves:
        m = meta_by_base.get(lf.uri.split("#", 1)[0])
        if m is not None:
            lf.status = m.status
            lf.superseded_by = m.superseded_by or None

    for row in (list(stored_edges) if stored_edges is not None else tree.synapses_for_root(r).all_stored_edges()):
        kind = str(row.get("kind") or "")
        if kind not in ("explicit", "antibody"):
            continue
        raw_reason = str(row.get("reason") or "")
        rel = normalize_relation(str(row.get("relation") or "")) or parse_epistemic_reason(raw_reason)[0]
        if rel:
            _add_edge(
                str(row.get("source_uri") or "").split("#", 1)[0],
                str(row.get("target_uri") or "").split("#", 1)[0],
                rel,
                kind,
                float(row.get("weight") or 1.15),
                parse_epistemic_reason(raw_reason)[1],
            )

    return EpistemicIndex(meta_by_base=meta_by_base, edges=edges, known_bases=known_bases)

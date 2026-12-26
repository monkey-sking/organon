"""Pure-stdlib Multi-Field In-Memory Okapi BM25 Index (`bm25.py`).

Zero `.sqlite` index files, zero disk cache writes, zero third-party packages.
Indexes leaf `title/id` (weight boost), `tags/frontmatter`, `antibody/retro triggers`,
and `body` on the fly in memory (<100ms on ~300-500 leaves) with `--check-duplicate`.
"""

from __future__ import annotations

import math
import pathlib
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from .epistemic import EpistemicIndex, build_epistemic_index, resolve_leaf_file_path
from .immune import _extract_retro_summary, is_retro_document
from .models import LeafNode
from .mounts import load_mounts
from .providers.text_utils import parse_frontmatter

_EN_WORD_RE = re.compile(r"[a-z0-9][a-z0-9_.-]*")
_CJK_SEQ_RE = re.compile(r"[\u4e00-\u9fff]+")

_BM25_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "have",
        "how", "in", "into", "is", "it", "of", "on", "or", "that", "the", "this", "to",
        "was", "were", "what", "when", "where", "which", "who", "why", "with",
    }
)

FIELD_WEIGHTS: Dict[str, float] = {
    "title": 3.6,
    "tags": 2.6,
    "triggers": 2.4,
    "body": 1.0,
}
BM25_K1 = 1.5
BM25_B = 0.75


def tokenize_bm25(text: str, drop_stopwords: bool = True) -> List[str]:
    """Tokenize English identifiers/subwords and CJK unigrams + bigrams in pure stdlib."""
    if not text:
        return []
    low = text.lower()
    tokens: List[str] = []
    for raw in _EN_WORD_RE.findall(low):
        tok = raw.strip("._-")
        if not tok:
            continue
        if not (drop_stopwords and tok in _BM25_STOPWORDS):
            tokens.append(tok)
        for sep in ("-", "_", "."):
            if sep in tok:
                for sub in tok.split(sep):
                    sub = sub.strip("._-")
                    if len(sub) >= 2 and not (drop_stopwords and sub in _BM25_STOPWORDS):
                        tokens.append(sub)
                break

    for seq in _CJK_SEQ_RE.findall(low):
        if len(seq) == 1:
            tokens.append(seq)
        else:
            tokens.extend(seq[i : i + 2] for i in range(len(seq) - 1))
            if len(seq) <= 4:
                tokens.append(seq)
    return tokens


@dataclass
class _IndexedDoc:
    uri: str
    base_uri: str
    leaf: LeafNode
    status: str
    is_retro: bool
    hazard: str
    guards: List[str]
    field_tfs: Dict[str, Counter[str]]
    field_lens: Dict[str, int]
    shingles: Set[str]


@dataclass
class QueryHit:
    uri: str
    branch: str
    title: str
    summary: str
    score: float
    bm25_score: float
    status: str = "active"
    is_antibody: bool = False
    hop: int = 0
    via_synapse: str = ""
    epistemic_alerts: List[Dict[str, Any]] = field(default_factory=list)
    antibody_warnings: List[Dict[str, Any]] = field(default_factory=list)


class InMemoryBM25Index:
    """Zero-persistence multi-field Okapi BM25 index built directly in RAM."""

    def __init__(self, docs: List[_IndexedDoc], epi: EpistemicIndex) -> None:
        self.docs = docs
        self.epi = epi
        self.by_uri: Dict[str, _IndexedDoc] = {d.uri: d for d in docs}
        self.by_base: Dict[str, _IndexedDoc] = {}
        for d in docs:
            if d.base_uri not in self.by_base:
                self.by_base[d.base_uri] = d

        n_docs = max(1, len(docs))
        self.n_docs = n_docs
        self.avgdl: Dict[str, float] = {}
        self.df: Dict[str, Dict[str, int]] = {f: {} for f in FIELD_WEIGHTS}

        for fname in FIELD_WEIGHTS:
            tot_len = 0
            f_df = self.df[fname]
            for d in docs:
                tot_len += d.field_lens[fname]
                for term in d.field_tfs[fname]:
                    f_df[term] = f_df.get(term, 0) + 1
            self.avgdl[fname] = max(1.0, tot_len / n_docs)

    @classmethod
    def build(
        cls,
        tree: Any,
        root: Optional[str | pathlib.Path] = None,
        branch: Optional[str] = None,
        stored_edges: Optional[List[Dict[str, Any]]] = None,
    ) -> "InMemoryBM25Index":
        r = tree.resolve_root(root)
        all_leaves = tree.all_known_leaves(r)
        leaves = [lf for lf in all_leaves if lf.branch == branch] if branch else all_leaves

        mounts = load_mounts(root=r, home=tree.home, mounts_path=tree.mounts_path, include_global=tree.include_global_mounts)
        edges = stored_edges if stored_edges is not None else tree.synapses_for_root(r).all_stored_edges()
        epi = build_epistemic_index(tree, root=r, leaves=all_leaves, stored_edges=edges)

        file_cache: Dict[str, Tuple[Dict[str, str], str, List[str]]] = {}
        ab_triggers_by_base: Dict[str, List[str]] = {}
        for row in edges:
            if row.get("kind") == "antibody":
                reason = str(row.get("reason") or "")
                for ep in (str(row.get("source_uri") or ""), str(row.get("target_uri") or "")):
                    ab_triggers_by_base.setdefault(ep.split("#", 1)[0], []).append(reason)

        indexed: List[_IndexedDoc] = []
        seen_uris: Set[str] = set()
        for lf in leaves:
            if lf.uri in seen_uris or lf.uri.startswith(("memory://search/", "memory://recall/")):
                continue
            seen_uris.add(lf.uri)
            base_u = lf.uri.split("#", 1)[0]
            meta = epi.meta_by_base.get(base_u)
            fp = meta.file_path if meta is not None else resolve_leaf_file_path(lf, r, mounts)

            fm: Dict[str, str] = {}
            raw_text = ""
            lines: List[str] = []
            if fp is not None and fp.is_file():
                ck = str(fp)
                if ck not in file_cache:
                    try:
                        raw_text = fp.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        raw_text = ""
                    fm_p = parse_frontmatter(raw_text)[0] if raw_text.startswith("---") else {}
                    file_cache[ck] = (fm_p, raw_text, raw_text.splitlines())
                fm, raw_text, lines = file_cache[ck]

            if lines and lf.start_line is not None and lf.end_line is not None:
                s_idx = max(0, lf.start_line - 1)
                e_idx = min(len(lines), lf.end_line)
                body_slice = "\n".join(lines[s_idx:e_idx])[:6000]
            else:
                body_slice = raw_text[:6000] if raw_text else lf.summary

            is_retro = bool(
                (meta is not None and meta.is_retro)
                or (fp is not None and base_u.startswith("doc://") and is_retro_document(base_u[6:], fp, text=raw_text[:1000]))
            )
            hazard = ""
            guards: List[str] = []
            if is_retro and raw_text:
                _, guards, hazard = _extract_retro_summary(raw_text, fp.stem if fp else lf.title)

            id_slug = base_u.split("://", 1)[-1]
            title_text = f"{lf.title} {id_slug}"
            tags_parts = list(meta.tags if meta else (lf.tags or []))
            for k in ("description", "category", "type", "kind", "domain", "role"):
                if fm.get(k):
                    tags_parts.append(fm[k])
            tags_text = " ".join(tags_parts)

            trig_parts = []
            if meta and meta.triggers:
                trig_parts.append(meta.triggers)
            if hazard:
                trig_parts.append(hazard)
            if guards:
                trig_parts.extend(guards)
            if base_u in ab_triggers_by_base:
                trig_parts.extend(ab_triggers_by_base[base_u])
            triggers_text = " ".join(trig_parts)
            full_body = f"{lf.summary}\n{body_slice}"

            field_tokens = {
                "title": tokenize_bm25(title_text),
                "tags": tokenize_bm25(tags_text),
                "triggers": tokenize_bm25(triggers_text),
                "body": tokenize_bm25(full_body),
            }
            field_tfs = {f: Counter(toks) for f, toks in field_tokens.items()}
            field_lens = {f: len(toks) for f, toks in field_tokens.items()}

            all_toks = field_tokens["title"] + field_tokens["tags"] + field_tokens["body"][:250]
            shingles = set(all_toks)
            for i in range(len(all_toks) - 1):
                shingles.add(f"{all_toks[i]}_{all_toks[i + 1]}")

            indexed.append(
                _IndexedDoc(
                    uri=lf.uri,
                    base_uri=base_u,
                    leaf=lf,
                    status=meta.status if meta else lf.status,
                    is_retro=is_retro,
                    hazard=hazard,
                    guards=guards,
                    field_tfs=field_tfs,
                    field_lens=field_lens,
                    shingles=shingles,
                )
            )
        return cls(indexed, epi)

    def score_query(self, query_text: str) -> List[Tuple[float, _IndexedDoc]]:
        q_terms = list(dict.fromkeys(tokenize_bm25(query_text)))
        if not q_terms:
            q_terms = list(dict.fromkeys(tokenize_bm25(query_text, drop_stopwords=False)))
        if not q_terms:
            return []

        q_lower = query_text.strip().lower()
        results: List[Tuple[float, _IndexedDoc]] = []
        for doc in self.docs:
            total = 0.0
            for fname, fweight in FIELD_WEIGHTS.items():
                tfs = doc.field_tfs[fname]
                if not tfs:
                    continue
                dl = doc.field_lens[fname]
                avgdl = self.avgdl[fname]
                f_df = self.df[fname]
                norm_denom = BM25_K1 * (1.0 - BM25_B + BM25_B * (dl / avgdl))
                f_score = 0.0
                for term in q_terms:
                    tf = tfs.get(term, 0)
                    if tf <= 0:
                        continue
                    df = f_df.get(term, 0)
                    idf = math.log(1.0 + (self.n_docs - df + 0.5) / (df + 0.5))
                    f_score += idf * ((tf * (BM25_K1 + 1.0)) / (tf + norm_denom))
                total += fweight * f_score

            if total > 0.0 and len(q_lower) >= 3:
                if q_lower in doc.leaf.title.lower() or q_lower in doc.uri.lower():
                    total += 2.5
            if total > 0.0:
                results.append((total, doc))

        results.sort(key=lambda item: (-item[0], item[1].uri))
        return results

    def check_duplicates(
        self,
        candidate_text_or_path: str,
        *,
        threshold: float = 0.38,
        limit: int = 5,
        exclude_uris: Optional[Set[str]] = None,
    ) -> Dict[str, Any]:
        """Detect near-duplicate leaves/rules against existing in-memory index."""
        raw_input = candidate_text_or_path.strip()
        cand_path = pathlib.Path(raw_input).expanduser()
        source_kind = "text"
        if "\n" not in raw_input and len(raw_input) < 400 and cand_path.is_file():
            try:
                text = cand_path.read_text(encoding="utf-8", errors="replace")
                source_kind = "file"
            except OSError:
                text = raw_input
        else:
            text = raw_input

        fm, body = parse_frontmatter(text) if text.startswith("---") else ({}, text)
        cand_title = fm.get("title") or fm.get("name") or ""
        if not cand_title:
            for ln in body.splitlines()[:15]:
                if ln.strip().startswith("#"):
                    cand_title = ln.strip().lstrip("#").strip()
                    break
        query_probe = f"{cand_title} {fm.get('description', '')} {body[:1200]}".strip()
        cand_toks = tokenize_bm25(query_probe)
        cand_tok_set = set(cand_toks)
        cand_shingles = set(cand_toks)
        for i in range(len(cand_toks) - 1):
            cand_shingles.add(f"{cand_toks[i]}_{cand_toks[i + 1]}")

        bm25_hits = self.score_query(query_probe)
        max_bm25 = bm25_hits[0][0] if bm25_hits else 1.0
        bm25_map = {d.uri: sc for sc, d in bm25_hits[:30]}
        excl = exclude_uris or set()

        candidates_out: List[Dict[str, Any]] = []
        for doc in self.docs:
            if doc.uri in excl or doc.base_uri in excl or self.epi.is_deprecated(doc.base_uri):
                continue
            doc_tok_set = set(doc.field_tfs["title"]) | set(doc.field_tfs["tags"]) | set(doc.field_tfs["body"])
            if not cand_tok_set or not doc_tok_set:
                continue
            inter_sh = len(cand_shingles & doc.shingles)
            union_sh = max(1, len(cand_shingles | doc.shingles))
            jaccard = inter_sh / union_sh
            containment = len(cand_tok_set & doc_tok_set) / max(1, min(len(cand_tok_set), len(doc_tok_set)))
            bm25_norm = (bm25_map.get(doc.uri, 0.0) / max(1.0, max_bm25)) if doc.uri in bm25_map else 0.0
            sim = round(0.45 * jaccard + 0.35 * containment + 0.20 * bm25_norm, 3)
            if sim >= threshold or jaccard >= 0.32 or containment >= 0.72:
                candidates_out.append(
                    {
                        "uri": doc.uri,
                        "branch": doc.leaf.branch,
                        "title": doc.leaf.title,
                        "similarity": sim,
                        "jaccard": round(jaccard, 3),
                        "containment": round(containment, 3),
                        "bm25_score": round(bm25_map.get(doc.uri, 0.0), 3),
                    }
                )

        candidates_out.sort(key=lambda x: (-float(x["similarity"]), -float(x["bm25_score"]), str(x["uri"])))
        top = candidates_out[:limit]
        return {
            "mode": "check_duplicate",
            "source_kind": source_kind,
            "is_duplicate": len(top) > 0,
            "threshold": threshold,
            "matches": top,
        }


_HYBRID_EXPORTS = frozenset({"execute_hybrid_query", "render_query_report", "run_query_cli"})


def __getattr__(name: str) -> Any:
    if name in _HYBRID_EXPORTS:
        from . import bm25_hybrid

        return getattr(bm25_hybrid, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

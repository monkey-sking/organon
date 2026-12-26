"""Lateral synapse engine: innate structural links + Hebbian co-activation & live telemetry."""

from __future__ import annotations

import math
import sqlite3
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set

from .epistemic import parse_epistemic_reason
from .models import LeafNode, SynapseEdge
from .synapse_db import (
    _LOCK_RETRY_ATTEMPTS,
    _LOCK_RETRY_BASE_DELAY,
    SynapseDBBase,
    _is_readonly_or_permission_error,
    _is_transient_lock_error,
)
from .synapse_hebbian import SynapseHebbianMixin
from .synapse_innate import (
    AUTO_PROMOTE_EXCLUDED_URIS,
    AUTO_PROMOTE_MIN_COACTIVATIONS,
    AUTO_PROMOTE_MIN_SESSIONS,
    COACTIVATION_WINDOW_SEC,
    CONCEPT_STOPWORDS,
    DOC_PATH_RE,
    HALF_LIFE_DAYS,
    HUB_DEGREE_THRESHOLD,
    IDENT_TOKEN_RE,
    MAX_RECENT_WINDOW,
    RULE_PATH_RE,
    SCHEMA_VERSION,
    URI_REF_RE,
    InnateSynapseIndex as _BaseInnateSynapseIndex,
    _canonical_pair,
    _dampen_hub_weight,
    _decay_factor,
    _salient_concepts as _base_salient_concepts,
    _uri_exists_in_set,
    default_db_path,
    is_auto_promote_excluded,
    is_ephemeral_probe_path,
    probe_db_path,
)
from .synapse_mutations import SynapseMutationsMixin
from .synapse_telemetry import SynapseTelemetryFTSMixin


def _salient_concepts(text: str) -> Set[str]:
    return _base_salient_concepts(text)


class InnateSynapseIndex(_BaseInnateSynapseIndex):
    """Subclasses base index so mock.patch on `synapse._salient_concepts` works identically."""

    @classmethod
    def from_leaves(cls, known_leaves: Iterable[LeafNode]) -> "InnateSynapseIndex":  # type: ignore[override]
        built = _BaseInnateSynapseIndex.from_leaves(known_leaves, salient_fn=_salient_concepts)
        return cls(**built.__dict__)

    def extract(
        self,
        leaf_uri: str,
        content: str,
        source_tags: Optional[List[str]] = None,
        salient_fn: Any = None,
    ) -> List[SynapseEdge]:  # type: ignore[override]
        fn = salient_fn if salient_fn is not None else _salient_concepts
        return super().extract(leaf_uri, content, source_tags=source_tags, salient_fn=fn)


def extract_innate_synapses(
    leaf_uri: str,
    content: str,
    known_leaves: Iterable[LeafNode] = (),
    source_tags: Optional[List[str]] = None,
    *,
    index: Optional[_BaseInnateSynapseIndex] = None,
) -> List[SynapseEdge]:
    if not content and not source_tags:
        return []
    idx = index if index is not None else InnateSynapseIndex.from_leaves(known_leaves)
    return idx.extract(leaf_uri, content, source_tags=source_tags, salient_fn=_salient_concepts)


class SynapseGraph(SynapseDBBase, SynapseHebbianMixin, SynapseMutationsMixin, SynapseTelemetryFTSMixin):
    """Persistent SQLite lateral synapse store with sandbox-safe fallback, WAL & telemetry."""

    def count_edges(self) -> int:
        try:
            with self._read_conn() as conn:
                row = conn.execute("SELECT COUNT(*) AS cnt FROM synapses WHERE COALESCE(invalid_at, 0) = 0").fetchone()
                return int(row["cnt"]) if row else 0
        except (sqlite3.OperationalError, OSError):
            return 0

    def _pair_distinct_sessions(self, conn: sqlite3.Connection, uri_a: str, uri_b: str) -> int:
        ua, ub = _canonical_pair(uri_a, uri_b)
        row = conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM (
                SELECT session_id FROM synapse_sessions WHERE uri_a = ? AND uri_b = ?
                UNION
                SELECT a1.session_id
                FROM activations a1
                JOIN activations a2
                  ON a1.session_id = a2.session_id
                 AND ABS(a1.fired_ts - a2.fired_ts) <= ?
                WHERE a1.uri = ? AND a2.uri = ?
            )
            """,
            (ua, ub, COACTIVATION_WINDOW_SEC, ua, ub),
        ).fetchone()
        return int(row["cnt"]) if row else 0

    def _batch_pair_distinct_sessions(
        self,
        conn: sqlite3.Connection,
        pairs: Sequence[tuple[str, str]],
    ) -> Dict[tuple[str, str], int]:
        unique_pairs = list(dict.fromkeys(_canonical_pair(a, b) for a, b in pairs))
        if not unique_pairs:
            return {}
        counts: Dict[tuple[str, str], int] = {pair: 0 for pair in unique_pairs}
        chunk_size = 200
        for i in range(0, len(unique_pairs), chunk_size):
            chunk = unique_pairs[i : i + chunk_size]
            values_sql = ", ".join("(?, ?)" for _ in chunk)
            params: List[Any] = []
            for ua, ub in chunk:
                params.extend((ua, ub))
            params.append(COACTIVATION_WINDOW_SEC)
            rows = conn.execute(
                f"""
                WITH target_pairs(uri_a, uri_b) AS (VALUES {values_sql})
                SELECT uri_a, uri_b, COUNT(*) AS cnt FROM (
                    SELECT ss.uri_a, ss.uri_b, ss.session_id
                    FROM synapse_sessions ss
                    JOIN target_pairs tp ON ss.uri_a = tp.uri_a AND ss.uri_b = tp.uri_b
                    UNION
                    SELECT tp.uri_a, tp.uri_b, a1.session_id
                    FROM target_pairs tp
                    JOIN activations a1 ON a1.uri = tp.uri_a
                    JOIN activations a2
                      ON a2.uri = tp.uri_b
                     AND a2.session_id = a1.session_id
                     AND ABS(a1.fired_ts - a2.fired_ts) <= ?
                )
                GROUP BY uri_a, uri_b
                """,
                params,
            ).fetchall()
            for r in rows:
                counts[(str(r["uri_a"]), str(r["uri_b"]))] = int(r["cnt"])
        return counts

    def _session_counts_map(self, conn: sqlite3.Connection) -> Dict[tuple[str, str], int]:
        try:
            rows = conn.execute(
                "SELECT uri_a, uri_b, COUNT(*) AS cnt FROM synapse_sessions GROUP BY uri_a, uri_b"
            ).fetchall()
        except sqlite3.OperationalError:
            return {}
        return {(str(r["uri_a"]), str(r["uri_b"])): int(r["cnt"]) for r in rows}

    def all_stored_edges(
        self,
        now: Optional[float] = None,
        min_prune_weight: float = 0.15,
        include_invalid: bool = False,
        include_staged: bool = False,
    ) -> List[Dict[str, Any]]:
        ts = float(now if now is not None else time.time())
        clauses = []
        if not include_invalid:
            clauses.append("COALESCE(invalid_at, 0) = 0")
        if not include_staged:
            clauses.append("kind != 'candidate_antibody'")
        where_clause = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        try:
            with self._read_conn() as conn:
                rows = conn.execute(
                    f"SELECT source_uri, target_uri, kind, base_weight, coactivations, last_fired_ts, reason, invalid_at, invalid_reason, COALESCE(auto_promoted_at, 0) AS auto_promoted_at FROM synapses {where_clause}"
                ).fetchall()
                sess_map = self._session_counts_map(conn)
        except (sqlite3.OperationalError, OSError):
            return []

        out: List[Dict[str, Any]] = []
        for r in rows:
            kind = str(r["kind"])
            base_w = float(r["base_weight"])
            fired_ts = float(r["last_fired_ts"])
            age_days = max(0.0, (ts - fired_ts) / 86400.0) if fired_ts > 0 else 0.0
            if kind in ("antibody", "candidate_antibody", "explicit"):
                decayed = base_w
                days_left: Optional[float] = None
            else:
                decayed = base_w * _decay_factor(fired_ts, ts)
                if base_w > min_prune_weight:
                    total_life = HALF_LIFE_DAYS * math.log2(base_w / min_prune_weight)
                    days_left = round(max(0.0, total_life - age_days), 1)
                else:
                    days_left = 0.0
            s_uri, t_uri = str(r["source_uri"]), str(r["target_uri"])
            auto_ts = float(r["auto_promoted_at"] or 0.0)
            raw_reason = str(r["reason"])
            out.append(
                {
                    "source_uri": s_uri,
                    "target_uri": t_uri,
                    "kind": kind,
                    "relation": parse_epistemic_reason(raw_reason)[0],
                    "weight": round(decayed, 3),
                    "base_weight": round(base_w, 3),
                    "coactivations": int(r["coactivations"]),
                    "distinct_sessions": sess_map.get(_canonical_pair(s_uri, t_uri), 0),
                    "age_days": round(age_days, 1),
                    "days_left": days_left,
                    "reason": raw_reason,
                    "invalid_at": float(r["invalid_at"] or 0.0),
                    "invalid_reason": str(r["invalid_reason"] or ""),
                    "auto_promoted": auto_ts > 0.0,
                    "auto_promoted_at": auto_ts,
                }
            )
        return out

    def top_hebbian_edges(self, min_coactivations: int = 2, limit: int = 10) -> List[SynapseEdge]:
        now_ts = time.time()
        try:
            with self._read_conn() as conn:
                rows = conn.execute(
                    """
                    SELECT source_uri, target_uri, kind, base_weight, coactivations, last_fired_ts, reason
                    FROM synapses
                    WHERE kind = 'hebbian' AND coactivations >= ? AND COALESCE(invalid_at, 0) = 0
                    ORDER BY coactivations DESC, base_weight DESC LIMIT ?
                    """,
                    (min_coactivations, limit * 2),
                ).fetchall()
                seen_pairs: Set[tuple[str, str]] = set()
                selected: List[tuple[sqlite3.Row, str, str, tuple[str, str]]] = []
                for r in rows:
                    s_uri, t_uri = str(r["source_uri"]), str(r["target_uri"])
                    pair = _canonical_pair(s_uri, t_uri)
                    if pair not in seen_pairs:
                        seen_pairs.add(pair)
                        selected.append((r, s_uri, t_uri, pair))
                        if len(selected) >= limit:
                            break
                sess_counts = self._batch_pair_distinct_sessions(conn, [p for _, _, _, p in selected])
                return [
                    SynapseEdge(
                        source_uri=s_uri,
                        target_uri=t_uri,
                        kind="hebbian",
                        weight=round(float(r["base_weight"]) * _decay_factor(float(r["last_fired_ts"]), now_ts), 3),
                        coactivations=int(r["coactivations"]),
                        reason=str(r["reason"]),
                        distinct_sessions=sess_counts.get(pair, 0),
                    )
                    for r, s_uri, t_uri, pair in selected
                ]
        except (sqlite3.OperationalError, OSError):
            return []

    def recent_auto_promotions(self, limit: int = 8) -> List[Dict[str, Any]]:
        try:
            with self._read_conn() as conn:
                rows = conn.execute(
                    """
                    SELECT source_uri, target_uri, base_weight, coactivations, reason, auto_promoted_at
                    FROM synapses
                    WHERE kind = 'explicit' AND COALESCE(auto_promoted_at, 0) > 0 AND COALESCE(invalid_at, 0) = 0
                    ORDER BY auto_promoted_at DESC, coactivations DESC LIMIT ?
                    """,
                    (limit * 2,),
                ).fetchall()
                seen_pairs: Set[tuple[str, str]] = set()
                selected: List[tuple[sqlite3.Row, str, str, tuple[str, str]]] = []
                for r in rows:
                    s_uri, t_uri = str(r["source_uri"]), str(r["target_uri"])
                    pair = _canonical_pair(s_uri, t_uri)
                    if pair not in seen_pairs:
                        seen_pairs.add(pair)
                        selected.append((r, s_uri, t_uri, pair))
                        if len(selected) >= limit:
                            break
                sess_counts = self._batch_pair_distinct_sessions(conn, [p for _, _, _, p in selected])
                return [
                    {
                        "source_uri": s_uri,
                        "target_uri": t_uri,
                        "coactivations": int(r["coactivations"]),
                        "distinct_sessions": sess_counts.get(pair, 0),
                        "weight": round(float(r["base_weight"]), 3),
                        "reason": str(r["reason"]),
                        "auto_promoted_at": float(r["auto_promoted_at"] or 0.0),
                    }
                    for r, s_uri, t_uri, pair in selected
                ]
        except (sqlite3.OperationalError, OSError):
            return []

    def stored_edges_for(self, uri: str, now: Optional[float] = None) -> List[SynapseEdge]:
        ts = float(now if now is not None else time.time())
        try:
            with self._read_conn() as conn:
                rows = conn.execute(
                    "SELECT source_uri, target_uri, kind, base_weight, coactivations, last_fired_ts, reason FROM synapses WHERE source_uri = ? AND COALESCE(invalid_at, 0) = 0 AND kind != 'candidate_antibody'",
                    (uri,),
                ).fetchall()
        except (sqlite3.OperationalError, OSError):
            return []
        out = [
            SynapseEdge(
                source_uri=str(r["source_uri"]),
                target_uri=str(r["target_uri"]),
                kind=str(r["kind"]),
                weight=round(
                    float(r["base_weight"])
                    * (1.0 if str(r["kind"]) in ("antibody", "explicit") else _decay_factor(float(r["last_fired_ts"]), ts)),
                    3,
                ),
                coactivations=int(r["coactivations"]),
                reason=str(r["reason"]),
                relation=parse_epistemic_reason(str(r["reason"]))[0],
            )
            for r in rows
        ]
        out.sort(key=lambda e: e.weight, reverse=True)
        return out

    def _stored_edges_for_spread(self, uri: str, now: Optional[float] = None) -> List[SynapseEdge]:
        ts = float(now if now is not None else time.time())
        try:
            with self._read_conn() as conn:
                rows = conn.execute(
                    """
                    SELECT source_uri, target_uri, kind, base_weight, coactivations, last_fired_ts, reason,
                           COALESCE(auto_promoted_at, 0) AS auto_promoted_at
                    FROM synapses WHERE source_uri = ? AND COALESCE(invalid_at, 0) = 0 AND kind != 'candidate_antibody'
                    """,
                    (uri,),
                ).fetchall()
                dampen_targets = list(
                    dict.fromkeys(
                        str(r["target_uri"])
                        for r in rows
                        if str(r["kind"]) == "hebbian"
                        or (str(r["kind"]) == "explicit" and float(r["auto_promoted_at"] or 0.0) > 0.0)
                    )
                )
                deg_map: Dict[str, int] = {}
                if dampen_targets:
                    ph = ",".join("?" for _ in dampen_targets)
                    deg_rows = conn.execute(
                        f"SELECT source_uri, COUNT(*) AS deg FROM synapses WHERE source_uri IN ({ph}) AND COALESCE(invalid_at, 0) = 0 AND kind != 'candidate_antibody' GROUP BY source_uri",
                        dampen_targets,
                    ).fetchall()
                    deg_map = {str(dr["source_uri"]): int(dr["deg"]) for dr in deg_rows}
        except (sqlite3.OperationalError, OSError):
            return []
        out: List[SynapseEdge] = []
        for r in rows:
            kind, t_uri = str(r["kind"]), str(r["target_uri"])
            auto_ts = float(r["auto_promoted_at"] or 0.0)
            decay = 1.0 if kind in ("antibody", "explicit") else _decay_factor(float(r["last_fired_ts"]), ts)
            eff_w = float(r["base_weight"]) * decay
            if kind == "hebbian" or (kind == "explicit" and auto_ts > 0.0):
                eff_w = _dampen_hub_weight(eff_w, deg_map.get(t_uri, 0))
            raw_reason = str(r["reason"])
            out.append(
                SynapseEdge(
                    source_uri=str(r["source_uri"]),
                    target_uri=t_uri,
                    kind=kind,
                    weight=round(eff_w, 3),
                    coactivations=int(r["coactivations"]),
                    reason=raw_reason,
                    relation=parse_epistemic_reason(raw_reason)[0],
                )
            )
        out.sort(key=lambda e: e.weight, reverse=True)
        return out

    def spread(
        self,
        uri: str,
        content: str = "",
        known_leaves: Optional[Iterable[LeafNode]] = None,
        source_tags: Optional[List[str]] = None,
        top_k: int = 5,
        now: Optional[float] = None,
        *,
        innate_index: Optional[_BaseInnateSynapseIndex] = None,
    ) -> List[SynapseEdge]:
        combined: Dict[str, SynapseEdge] = {
            edge.target_uri: edge for edge in self._stored_edges_for_spread(uri, now=now)
        }
        if innate_index is not None:
            innate_edges = innate_index.extract(uri, content, source_tags=source_tags, salient_fn=_salient_concepts)
        elif known_leaves is not None:
            innate_edges = extract_innate_synapses(uri, content, known_leaves, source_tags=source_tags)
        else:
            innate_edges = []

        for innate in innate_edges:
            prev = combined.get(innate.target_uri)
            if prev is None:
                combined[innate.target_uri] = innate
            else:
                combined[innate.target_uri] = SynapseEdge(
                    source_uri=uri,
                    target_uri=innate.target_uri,
                    kind=f"{prev.kind}+innate",
                    weight=round(prev.weight + innate.weight, 3),
                    coactivations=prev.coactivations,
                    reason=f"{prev.reason}; {innate.reason}".strip("; "),
                    relation=prev.relation,
                )
        return sorted(combined.values(), key=lambda e: e.weight, reverse=True)[:top_k]

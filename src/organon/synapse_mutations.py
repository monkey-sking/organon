"""Explicit/antibody wiring, disconnection, and sleep pruning mixin for SynapseGraph."""

from __future__ import annotations

import sqlite3
import time
from typing import Dict, List, Optional, Set, Tuple

from .epistemic import encode_epistemic_reason, normalize_relation, parse_epistemic_reason
from .models import SynapseEdge
from .synapse_innate import _canonical_pair, _decay_factor, _uri_exists_in_set


class SynapseMutationsMixin:
    """Explicit/antibody edge management and sleep consolidation pruning."""

    def connect(
        self,
        source_uri: str,
        target_uri: str,
        reason: str = "explicit connection",
        weight: float = 1.0,
        bidirectional: Optional[bool] = None,
        now: Optional[float] = None,
        relation: Optional[str] = None,
    ) -> None:
        if source_uri == target_uri:
            return
        norm_rel = normalize_relation(relation)
        if not norm_rel:
            norm_rel, _ = parse_epistemic_reason(reason)
        stored_reason = encode_epistemic_reason(reason, norm_rel) if norm_rel else reason
        eff_bidir = (norm_rel not in ("supersedes", "extends")) if bidirectional is None else bool(bidirectional)
        ts = float(now if now is not None else time.time())
        pairs = [(source_uri, target_uri)]
        if eff_bidir:
            pairs.append((target_uri, source_uri))

        def _op(conn: sqlite3.Connection) -> None:
            for src, dst in pairs:
                conn.execute(
                    """
                    INSERT INTO synapses (source_uri, target_uri, kind, base_weight, coactivations, last_fired_ts, reason, invalid_at, invalid_reason, auto_promoted_at)
                    VALUES (?, ?, 'explicit', ?, 0, ?, ?, 0, '', 0)
                    ON CONFLICT(source_uri, target_uri) DO UPDATE SET
                        kind = 'explicit',
                        base_weight = MAX(synapses.base_weight, excluded.base_weight),
                        last_fired_ts = excluded.last_fired_ts,
                        reason = excluded.reason,
                        invalid_at = 0,
                        invalid_reason = '',
                        auto_promoted_at = 0
                    """,
                    (src, dst, weight, ts, stored_reason),
                )

        self._run_write(_op)  # type: ignore[attr-defined]

    def add_antibody(
        self,
        source_uri: str,
        target_uri: str,
        hazard: str,
        guard: str = "",
        weight: float = 1.25,
        now: Optional[float] = None,
        staging: bool = False,
        relation: Optional[str] = None,
    ) -> None:
        if source_uri == target_uri:
            return
        ts = float(now if now is not None else time.time())
        kind = "candidate_antibody" if staging else "antibody"
        prefix = "🧪 [staged] " if staging else "🛡️ "
        norm_rel = normalize_relation(relation)
        rel_tag = f"[relation:{norm_rel}] " if norm_rel else ""
        reason = f"{prefix}{rel_tag}{hazard}" + (f" | guard: {guard}" if guard else "")

        def _op(conn: sqlite3.Connection) -> None:
            conn.execute(
                """
                INSERT INTO synapses (source_uri, target_uri, kind, base_weight, coactivations, last_fired_ts, reason, invalid_at, invalid_reason)
                VALUES (?, ?, ?, ?, 0, ?, ?, 0, '')
                ON CONFLICT(source_uri, target_uri) DO UPDATE SET
                    kind = CASE WHEN synapses.kind = 'antibody' AND COALESCE(synapses.invalid_at, 0) = 0 THEN 'antibody' ELSE excluded.kind END,
                    base_weight = MAX(synapses.base_weight, excluded.base_weight),
                    last_fired_ts = excluded.last_fired_ts,
                    reason = CASE WHEN synapses.kind = 'antibody' AND COALESCE(synapses.invalid_at, 0) = 0 AND excluded.kind = 'candidate_antibody' THEN synapses.reason ELSE excluded.reason END,
                    invalid_at = 0,
                    invalid_reason = ''
                """,
                (source_uri, target_uri, kind, weight, ts, reason),
            )

        self._run_write(_op)  # type: ignore[attr-defined]

    def list_candidate_antibodies(self) -> List[SynapseEdge]:
        try:
            with self._read_conn() as conn:  # type: ignore[attr-defined]
                rows = conn.execute(
                    """
                    SELECT source_uri, target_uri, kind, base_weight, coactivations, reason
                    FROM synapses WHERE kind = 'candidate_antibody' AND COALESCE(invalid_at, 0) = 0
                    ORDER BY last_fired_ts DESC
                    """
                ).fetchall()
        except (sqlite3.OperationalError, OSError):
            return []
        return [
            SynapseEdge(
                source_uri=str(r["source_uri"]),
                target_uri=str(r["target_uri"]),
                kind=str(r["kind"]),
                weight=round(float(r["base_weight"]), 3),
                coactivations=int(r["coactivations"]),
                reason=str(r["reason"]),
                relation=parse_epistemic_reason(str(r["reason"]))[0],
            )
            for r in rows
        ]

    def promote_antibody(self, source_uri: str, target_uri: str, now: Optional[float] = None) -> int:
        ts = float(now if now is not None else time.time())

        def _op(conn: sqlite3.Connection) -> int:
            row = conn.execute(
                "SELECT reason FROM synapses WHERE source_uri = ? AND target_uri = ? AND kind = 'candidate_antibody' AND COALESCE(invalid_at, 0) = 0",
                (source_uri, target_uri),
            ).fetchone()
            if not row:
                return 0
            old_reason = str(row["reason"] or "")
            new_reason = (
                "🛡️ " + old_reason[len("🧪 [staged] ") :]
                if old_reason.startswith("🧪 [staged] ")
                else (old_reason if old_reason.startswith("🛡️ ") else f"🛡️ {old_reason}")
            )
            cur = conn.execute(
                """
                UPDATE synapses SET kind = 'antibody', last_fired_ts = ?, reason = ?, invalid_at = 0, invalid_reason = ''
                WHERE source_uri = ? AND target_uri = ? AND kind = 'candidate_antibody' AND COALESCE(invalid_at, 0) = 0
                """,
                (ts, new_reason, source_uri, target_uri),
            )
            return cur.rowcount if cur.rowcount is not None else 0

        return int(self._run_write(_op))  # type: ignore[attr-defined]

    def discard_candidate_antibody(
        self,
        source_uri: str,
        target_uri: str,
        reason: str = "discarded",
        now: Optional[float] = None,
    ) -> int:
        return self.disconnect(source_uri, target_uri, bidirectional=False, kind="candidate_antibody", reason=reason, hard=False, now=now)

    def disconnect(
        self,
        source_uri: str,
        target_uri: str,
        bidirectional: bool = True,
        kind: Optional[str] = None,
        reason: str = "superseded",
        hard: bool = False,
        now: Optional[float] = None,
    ) -> int:
        ts = float(now if now is not None else time.time())
        pairs = [(source_uri, target_uri)]
        if bidirectional and target_uri != source_uri:
            pairs.append((target_uri, source_uri))

        def _op(conn: sqlite3.Connection) -> int:
            removed = 0
            for src, dst in pairs:
                if hard:
                    cur = (
                        conn.execute("DELETE FROM synapses WHERE source_uri = ? AND target_uri = ? AND kind = ?", (src, dst, kind))
                        if kind
                        else conn.execute("DELETE FROM synapses WHERE source_uri = ? AND target_uri = ?", (src, dst))
                    )
                else:
                    cur = (
                        conn.execute(
                            "UPDATE synapses SET invalid_at = ?, invalid_reason = ? WHERE source_uri = ? AND target_uri = ? AND kind = ? AND COALESCE(invalid_at, 0) = 0",
                            (ts, reason, src, dst, kind),
                        )
                        if kind
                        else conn.execute(
                            "UPDATE synapses SET invalid_at = ?, invalid_reason = ? WHERE source_uri = ? AND target_uri = ? AND COALESCE(invalid_at, 0) = 0",
                            (ts, reason, src, dst),
                        )
                    )
                removed += cur.rowcount if cur.rowcount is not None else 0
            if removed > 0 and (kind is None or kind in ("hebbian", "explicit")):
                ua, ub = _canonical_pair(source_uri, target_uri)
                conn.execute("DELETE FROM synapse_sessions WHERE uri_a = ? AND uri_b = ?", (ua, ub))
            return removed

        return int(self._run_write(_op))  # type: ignore[attr-defined,arg-type]

    def prune(
        self,
        min_weight: float = 0.15,
        max_activation_age_days: float = 14.0,
        now: Optional[float] = None,
        session_prefix: Optional[str] = None,
        valid_uris: Optional[Set[str]] = None,
    ) -> Dict[str, int]:
        ts = float(now if now is not None else time.time())
        act_cutoff = ts - max_activation_age_days * 86400.0

        def _op(conn: sqlite3.Connection) -> Dict[str, int]:
            pruned_activations = 0
            pruned_synapses = 0
            pruned_orphans = 0

            if session_prefix:
                like_pat = f"{session_prefix}%"
                sess_uris = [
                    str(r["uri"])
                    for r in conn.execute(
                        "SELECT DISTINCT uri FROM activations WHERE session_id = ? OR session_id LIKE ?",
                        (session_prefix, like_pat),
                    ).fetchall()
                ]
                cur_s = conn.execute(
                    "DELETE FROM activations WHERE session_id = ? OR session_id LIKE ?",
                    (session_prefix, like_pat),
                )
                pruned_activations += cur_s.rowcount if cur_s.rowcount is not None else 0
                if len(sess_uris) >= 2:
                    ph = ",".join("?" for _ in sess_uris)
                    cur_e = conn.execute(
                        f"DELETE FROM synapses WHERE kind = 'hebbian' AND coactivations <= 1 AND source_uri IN ({ph}) AND target_uri IN ({ph})",
                        (*sess_uris, *sess_uris),
                    )
                    pruned_synapses += cur_e.rowcount if cur_e.rowcount is not None else 0

            cur_act = conn.execute("DELETE FROM activations WHERE fired_ts < ?", (act_cutoff,))
            pruned_activations += cur_act.rowcount if cur_act.rowcount is not None else 0
            promoted = self._auto_promote_in_conn(conn, ts=ts)  # type: ignore[attr-defined]

            rows = conn.execute(
                "SELECT source_uri, target_uri, base_weight, last_fired_ts FROM synapses WHERE kind = 'hebbian'"
            ).fetchall()
            decayed_edges = [
                (str(r["source_uri"]), str(r["target_uri"]))
                for r in rows
                if float(r["base_weight"]) * _decay_factor(float(r["last_fired_ts"]), ts) < min_weight
            ]
            if decayed_edges:
                conn.executemany("DELETE FROM synapses WHERE source_uri = ? AND target_uri = ?", decayed_edges)
                conn.executemany(
                    "DELETE FROM synapse_sessions WHERE uri_a = ? AND uri_b = ?",
                    list({_canonical_pair(s, t) for s, t in decayed_edges}),
                )
                pruned_synapses += len(decayed_edges)

            if valid_uris is not None:
                cand_rows = conn.execute(
                    "SELECT source_uri, target_uri FROM synapses WHERE kind NOT IN ('antibody', 'candidate_antibody')"
                ).fetchall()
                orphan_edges = [
                    (str(r["source_uri"]), str(r["target_uri"]))
                    for r in cand_rows
                    if not _uri_exists_in_set(str(r["source_uri"]), valid_uris)
                    or not _uri_exists_in_set(str(r["target_uri"]), valid_uris)
                ]
                if orphan_edges:
                    conn.executemany("DELETE FROM synapses WHERE source_uri = ? AND target_uri = ?", orphan_edges)
                    conn.executemany(
                        "DELETE FROM synapse_sessions WHERE uri_a = ? AND uri_b = ?",
                        list({_canonical_pair(s, t) for s, t in orphan_edges}),
                    )
                    pruned_orphans += len(orphan_edges)
                    pruned_synapses += len(orphan_edges)

            row_rem = conn.execute("SELECT COUNT(*) AS cnt FROM synapses WHERE COALESCE(invalid_at, 0) = 0").fetchone()
            return {
                "pruned_synapses": pruned_synapses,
                "pruned_orphans": pruned_orphans,
                "pruned_activations": pruned_activations,
                "auto_promoted": len(promoted),
                "remaining_synapses": int(row_rem["cnt"]) if row_rem else 0,
            }

        stats: Dict[str, int] = self._run_write(_op)  # type: ignore[attr-defined,assignment]
        self.checkpoint_wal(mode="TRUNCATE")
        return stats

    def checkpoint_wal(self, mode: str = "PASSIVE") -> Tuple[int, int, int]:
        safe_mode = mode.upper() if mode.upper() in ("PASSIVE", "FULL", "RESTART", "TRUNCATE") else "PASSIVE"
        try:
            with self._connect() as conn:  # type: ignore[attr-defined]
                row = conn.execute(f"PRAGMA wal_checkpoint({safe_mode})").fetchone()
                if row is not None:
                    return (int(row[0]), int(row[1]), int(row[2]))
        except (sqlite3.OperationalError, OSError):
            pass
        return (0, 0, 0)

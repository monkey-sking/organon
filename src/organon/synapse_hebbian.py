"""Hebbian co-activation and auto-promotion mixin for SynapseGraph."""

from __future__ import annotations

import sqlite3
import time
from typing import Any, Dict, List, Optional, Set

from .synapse_innate import (
    AUTO_PROMOTE_MIN_COACTIVATIONS,
    AUTO_PROMOTE_MIN_SESSIONS,
    COACTIVATION_WINDOW_SEC,
    MAX_RECENT_WINDOW,
    _canonical_pair,
    is_auto_promote_excluded,
)


class SynapseHebbianMixin:
    """Hebbian activation recording and cross-session auto-promotion."""

    def _auto_promote_in_conn(
        self,
        conn: sqlite3.Connection,
        ts: float,
        min_coactivations: int = AUTO_PROMOTE_MIN_COACTIVATIONS,
        min_sessions: int = AUTO_PROMOTE_MIN_SESSIONS,
    ) -> List[Dict[str, Any]]:
        rows = conn.execute(
            """
            SELECT source_uri, target_uri, base_weight, coactivations
            FROM synapses
            WHERE kind = 'hebbian'
              AND coactivations >= ?
              AND COALESCE(invalid_at, 0) = 0
            ORDER BY coactivations DESC, base_weight DESC
            """,
            (min_coactivations,),
        ).fetchall()

        seen_pairs: Set[tuple[str, str]] = set()
        candidates: List[tuple[str, str, int, float]] = []
        for r in rows:
            ua, ub = _canonical_pair(str(r["source_uri"]), str(r["target_uri"]))
            if (ua, ub) in seen_pairs:
                continue
            seen_pairs.add((ua, ub))
            if is_auto_promote_excluded(ua) or is_auto_promote_excluded(ub):
                continue
            candidates.append((ua, ub, int(r["coactivations"]), float(r["base_weight"])))

        sess_counts = self._batch_pair_distinct_sessions(conn, [(ua, ub) for ua, ub, _, _ in candidates])  # type: ignore[attr-defined]
        promoted: List[Dict[str, Any]] = []
        for ua, ub, co, base_w in candidates:
            sess_cnt = sess_counts.get((ua, ub), 0)
            if sess_cnt < min_sessions:
                continue
            new_w = max(base_w, 1.0)
            reason = f"auto-promoted ({co}x across {sess_cnt} sessions)"
            for src, dst in ((ua, ub), (ub, ua)):
                conn.execute(
                    """
                    UPDATE synapses
                    SET kind = 'explicit',
                        base_weight = MAX(base_weight, ?),
                        last_fired_ts = ?,
                        reason = ?,
                        auto_promoted_at = ?,
                        invalid_at = 0,
                        invalid_reason = ''
                    WHERE source_uri = ? AND target_uri = ? AND kind = 'hebbian' AND COALESCE(invalid_at, 0) = 0
                    """,
                    (new_w, ts, reason, ts, src, dst),
                )
            promoted.append(
                {
                    "source_uri": ua,
                    "target_uri": ub,
                    "coactivations": co,
                    "distinct_sessions": sess_cnt,
                    "weight": round(new_w, 3),
                    "reason": reason,
                }
            )
        return promoted

    def auto_promote_hebbian(
        self,
        min_coactivations: int = AUTO_PROMOTE_MIN_COACTIVATIONS,
        min_sessions: int = AUTO_PROMOTE_MIN_SESSIONS,
        now: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        ts = float(now if now is not None else time.time())
        return self._run_write(  # type: ignore[attr-defined,return-value]
            lambda conn: self._auto_promote_in_conn(conn, ts=ts, min_coactivations=min_coactivations, min_sessions=min_sessions)
        )

    def _record_activation_in_conn(
        self,
        conn: sqlite3.Connection,
        session_id: str,
        uri: str,
        ts: float,
        auto_promote: bool = True,
    ) -> List[str]:
        cutoff = ts - COACTIVATION_WINDOW_SEC
        sess_key = (session_id or "").strip() or "default"
        prev_row = conn.execute(
            """
            SELECT uri, fired_ts FROM activations
            WHERE session_id = ?
            ORDER BY fired_ts DESC, rowid DESC LIMIT 1
            """,
            (session_id,),
        ).fetchone()
        if prev_row is not None and str(prev_row["uri"]) == uri and float(prev_row["fired_ts"]) >= cutoff:
            conn.execute("INSERT INTO activations (session_id, uri, fired_ts) VALUES (?, ?, ?)", (session_id, uri, ts))
            return []

        wired: List[str] = []
        rows = conn.execute(
            """
            SELECT uri, MAX(fired_ts) AS last_ts FROM activations
            WHERE session_id = ? AND fired_ts >= ? AND uri != ?
            GROUP BY uri ORDER BY last_ts DESC LIMIT ?
            """,
            (session_id, cutoff, uri, MAX_RECENT_WINDOW),
        ).fetchall()

        for r in rows:
            prev_uri = str(r["uri"])
            ua, ub = _canonical_pair(prev_uri, uri)
            unbound_explicit = conn.execute(
                """
                SELECT 1 FROM synapses
                WHERE ((source_uri = ? AND target_uri = ?) OR (source_uri = ? AND target_uri = ?))
                  AND kind = 'explicit' AND COALESCE(invalid_at, 0) > 0
                LIMIT 1
                """,
                (ua, ub, ub, ua),
            ).fetchone()
            if unbound_explicit:
                continue

            wired.append(prev_uri)
            conn.execute(
                "INSERT OR IGNORE INTO synapse_sessions (uri_a, uri_b, session_id, first_seen_ts) VALUES (?, ?, ?, ?)",
                (ua, ub, sess_key, ts),
            )

            pair_is_hebbian = True
            pair_co = 0
            for src, dst in ((prev_uri, uri), (uri, prev_uri)):
                existing = conn.execute(
                    "SELECT kind, coactivations, base_weight, COALESCE(invalid_at, 0) AS invalid_at FROM synapses WHERE source_uri = ? AND target_uri = ?",
                    (src, dst),
                ).fetchone()
                if existing:
                    was_invalid = float(existing["invalid_at"] or 0.0) > 0.0
                    co = 1 if (was_invalid and existing["kind"] == "hebbian") else (int(existing["coactivations"]) + 1)
                    new_weight = min(2.0, 0.5 + 0.25 * co)
                    if existing["kind"] == "explicit":
                        new_weight = max(float(existing["base_weight"]), new_weight)
                    kind = str(existing["kind"])
                    if kind != "hebbian":
                        pair_is_hebbian = False
                    pair_co = max(pair_co, co)
                    reason = f"co-activated {co}x in session" if kind == "hebbian" else str(existing["kind"])
                    conn.execute(
                        """
                        UPDATE synapses
                        SET coactivations = ?, base_weight = ?, last_fired_ts = ?,
                            reason = CASE WHEN kind = 'hebbian' THEN ? ELSE reason END,
                            invalid_at = 0, invalid_reason = ''
                        WHERE source_uri = ? AND target_uri = ?
                        """,
                        (co, new_weight, ts, reason, src, dst),
                    )
                else:
                    co = 1
                    pair_co = max(pair_co, co)
                    new_weight = min(2.0, 0.5 + 0.25 * co)
                    conn.execute(
                        """
                        INSERT INTO synapses (source_uri, target_uri, kind, base_weight, coactivations, last_fired_ts, reason)
                        VALUES (?, ?, 'hebbian', ?, ?, ?, ?)
                        """,
                        (src, dst, new_weight, co, ts, "co-activated 1x in session"),
                    )

            if (
                auto_promote
                and pair_is_hebbian
                and pair_co >= AUTO_PROMOTE_MIN_COACTIVATIONS
                and not is_auto_promote_excluded(ua)
                and not is_auto_promote_excluded(ub)
            ):
                sess_cnt = self._pair_distinct_sessions(conn, ua, ub)  # type: ignore[attr-defined]
                if sess_cnt >= AUTO_PROMOTE_MIN_SESSIONS:
                    promo_reason = f"auto-promoted ({pair_co}x across {sess_cnt} sessions)"
                    for src, dst in ((ua, ub), (ub, ua)):
                        conn.execute(
                            """
                            UPDATE synapses
                            SET kind = 'explicit', base_weight = MAX(base_weight, 1.0),
                                last_fired_ts = ?, reason = ?, auto_promoted_at = ?,
                                invalid_at = 0, invalid_reason = ''
                            WHERE source_uri = ? AND target_uri = ? AND kind = 'hebbian'
                            """,
                            (ts, promo_reason, ts, src, dst),
                        )

        conn.execute("INSERT INTO activations (session_id, uri, fired_ts) VALUES (?, ?, ?)", (session_id, uri, ts))
        return wired

    def record_activation(
        self,
        session_id: str,
        uri: str,
        now: Optional[float] = None,
        auto_promote: bool = True,
    ) -> List[str]:
        ts = float(now if now is not None else time.time())
        return self._run_write(  # type: ignore[attr-defined,return-value]
            lambda conn: self._record_activation_in_conn(conn, session_id, uri, ts=ts, auto_promote=auto_promote)
        )

    def record_activation_and_telemetry(
        self,
        session_id: str,
        uri: str,
        *,
        kind: str = "activate",
        root: str = "",
        bytes_read: int = 0,
        lines_read: int = 0,
        payload: Optional[Dict[str, Any]] = None,
        max_keep: int = 1000,
        now: Optional[float] = None,
        auto_promote: bool = True,
    ) -> List[str]:
        ts = float(now if now is not None else time.time())

        def _op(conn: sqlite3.Connection) -> List[str]:
            wired = self._record_activation_in_conn(conn, session_id, uri, ts=ts, auto_promote=auto_promote)
            self._record_telemetry_in_conn(  # type: ignore[attr-defined]
                conn,
                kind=kind,
                session_id=session_id,
                uri=uri,
                root=root,
                bytes_read=bytes_read,
                lines_read=lines_read,
                payload=payload,
                max_keep=max_keep,
                ts=ts,
            )
            return wired

        return self._run_write(_op)  # type: ignore[attr-defined,return-value]

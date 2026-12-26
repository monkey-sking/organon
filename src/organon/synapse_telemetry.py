"""SQLite telemetry event & FTS5 sync mixin for SynapseGraph."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .models import LeafNode


class SynapseTelemetryFTSMixin:
    """Telemetry recording, chronological replay queries, and incremental FTS5 sync."""

    def _record_telemetry_in_conn(
        self,
        conn: sqlite3.Connection,
        kind: str,
        session_id: str,
        uri: str,
        root: str = "",
        bytes_read: int = 0,
        lines_read: int = 0,
        payload: Optional[Dict[str, Any]] = None,
        max_keep: int = 1000,
        ts: Optional[float] = None,
    ) -> None:
        eff_ts = float(ts if ts is not None else time.time())
        blob = json.dumps(payload or {}, ensure_ascii=False)
        cur = conn.execute(
            """
            INSERT INTO telemetry_events (ts, kind, session_id, uri, root, bytes_read, lines_read, payload_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (eff_ts, kind, session_id, uri, root, int(bytes_read), int(lines_read), blob),
        )
        last_id = int(cur.lastrowid or 0)
        if last_id > max_keep and (max_keep < 100 or last_id % 10 == 0):
            conn.execute(
                "DELETE FROM telemetry_events WHERE id <= ?",
                (last_id - max_keep,),
            )

    def record_telemetry_event(
        self,
        kind: str,
        session_id: str,
        uri: str,
        root: str = "",
        bytes_read: int = 0,
        lines_read: int = 0,
        payload: Optional[Dict[str, Any]] = None,
        max_keep: int = 1000,
        now: Optional[float] = None,
    ) -> None:
        ts = float(now if now is not None else time.time())

        def _op(conn: sqlite3.Connection) -> None:
            self._record_telemetry_in_conn(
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

        self._run_write(_op)  # type: ignore[attr-defined]

    def recent_telemetry_events(self, limit: int = 16) -> List[Dict[str, Any]]:
        try:
            with self._read_conn() as conn:  # type: ignore[attr-defined]
                rows = conn.execute(
                    """
                    SELECT id, ts, kind, session_id, uri, root, bytes_read, lines_read, payload_json
                    FROM telemetry_events
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
        except (sqlite3.OperationalError, OSError):
            return []
        return self._decode_telemetry_rows(rows)

    def telemetry_events_since(
        self,
        since_ts: float,
        kind: Optional[str] = "activate",
        limit: int = 300,
    ) -> List[Dict[str, Any]]:
        try:
            with self._read_conn() as conn:  # type: ignore[attr-defined]
                if kind:
                    rows = conn.execute(
                        """
                        SELECT id, ts, kind, session_id, uri, root, bytes_read, lines_read, payload_json
                        FROM telemetry_events
                        WHERE ts >= ? AND kind = ?
                        ORDER BY ts ASC, id ASC
                        LIMIT ?
                        """,
                        (float(since_ts), kind, int(limit)),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT id, ts, kind, session_id, uri, root, bytes_read, lines_read, payload_json
                        FROM telemetry_events
                        WHERE ts >= ?
                        ORDER BY ts ASC, id ASC
                        LIMIT ?
                        """,
                        (float(since_ts), int(limit)),
                    ).fetchall()
        except (sqlite3.OperationalError, OSError):
            return []
        return self._decode_telemetry_rows(rows)

    def activations_since(
        self,
        since_ts: float = 0.0,
        limit: int = 300,
    ) -> List[Dict[str, Any]]:
        try:
            with self._read_conn() as conn:  # type: ignore[attr-defined]
                if since_ts > 0:
                    rows = conn.execute(
                        """
                        SELECT rowid AS id, fired_ts AS ts, session_id, uri
                        FROM activations
                        WHERE fired_ts >= ?
                        ORDER BY fired_ts ASC, rowid ASC
                        LIMIT ?
                        """,
                        (float(since_ts), int(limit)),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT id, ts, session_id, uri FROM (
                            SELECT rowid AS id, fired_ts AS ts, session_id, uri
                            FROM activations
                            ORDER BY fired_ts DESC, rowid DESC
                            LIMIT ?
                        ) ORDER BY ts ASC, id ASC
                        """,
                        (int(limit),),
                    ).fetchall()
        except (sqlite3.OperationalError, OSError):
            return []
        return [
            {
                "id": int(r["id"]),
                "ts": float(r["ts"]),
                "kind": "activate",
                "session_id": str(r["session_id"]),
                "uri": str(r["uri"]),
                "root": "",
                "bytes_read": 0,
                "lines_read": 0,
                "payload": {},
            }
            for r in rows
        ]

    def activation_counts_by_uri(self) -> Dict[str, int]:
        """Aggregate cumulative real activation counts per base URI (deduped across tables)."""
        act_counts: Dict[str, int] = {}
        telem_counts: Dict[str, int] = {}
        try:
            with self._read_conn() as conn:  # type: ignore[attr-defined]
                for r in conn.execute("SELECT uri, COUNT(*) AS cnt FROM activations GROUP BY uri").fetchall():
                    base_u = str(r["uri"] or "").split("#", 1)[0].strip()
                    if base_u:
                        act_counts[base_u] = act_counts.get(base_u, 0) + int(r["cnt"] or 0)
                for r in conn.execute(
                    "SELECT uri, COUNT(*) AS cnt FROM telemetry_events WHERE kind = 'activate' GROUP BY uri"
                ).fetchall():
                    base_u = str(r["uri"] or "").split("#", 1)[0].strip()
                    if base_u:
                        telem_counts[base_u] = telem_counts.get(base_u, 0) + int(r["cnt"] or 0)
        except (sqlite3.OperationalError, OSError):
            return {}
        merged: Dict[str, int] = {}
        for u in set(act_counts.keys()) | set(telem_counts.keys()):
            merged[u] = max(act_counts.get(u, 0), telem_counts.get(u, 0))
        return merged

    @staticmethod
    def _decode_telemetry_rows(rows: List[sqlite3.Row]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for r in rows:
            try:
                parsed = json.loads(str(r["payload_json"] or "{}"))
            except json.JSONDecodeError:
                parsed = {}
            out.append(
                {
                    "id": int(r["id"]),
                    "ts": float(r["ts"]),
                    "kind": str(r["kind"]),
                    "session_id": str(r["session_id"]),
                    "uri": str(r["uri"]),
                    "root": str(r["root"]),
                    "bytes_read": int(r["bytes_read"]),
                    "lines_read": int(r["lines_read"]),
                    "payload": parsed if isinstance(parsed, dict) else {},
                }
            )
        return out

    @staticmethod
    def _fts_tokenize(text: str) -> str:
        parts: List[str] = []
        for tok in re.findall(r"[A-Za-z0-9_./:-]{2,}|[\u4e00-\u9fff]+", text or ""):
            if tok[0] >= "\u4e00":
                if len(tok) == 1:
                    parts.append(tok)
                else:
                    parts.extend(tok[i : i + 2] for i in range(len(tok) - 1))
            else:
                parts.append(tok.lower())
        return " ".join(parts)

    @staticmethod
    def _leaf_fts_digest(lf: LeafNode) -> str:
        h = hashlib.sha1()
        h.update(lf.uri.encode("utf-8", errors="ignore"))
        h.update(b"\x1f")
        h.update(lf.branch.encode("utf-8", errors="ignore"))
        h.update(b"\x1f")
        h.update(lf.title.encode("utf-8", errors="ignore"))
        h.update(b"\x1f")
        h.update(lf.summary.encode("utf-8", errors="ignore"))
        return h.hexdigest()[:12]

    @staticmethod
    def _leaves_fts_digest(leaves: Sequence[LeafNode]) -> str:
        h = hashlib.sha1()
        for lf in sorted(leaves, key=lambda x: x.uri):
            h.update(lf.uri.encode("utf-8", errors="ignore"))
            h.update(b"\x1f")
            h.update(lf.branch.encode("utf-8", errors="ignore"))
            h.update(b"\x1f")
            h.update(lf.title.encode("utf-8", errors="ignore"))
            h.update(b"\x1f")
            h.update(lf.summary.encode("utf-8", errors="ignore"))
            h.update(b"\x1e")
        return h.hexdigest()

    @staticmethod
    def _load_fts_uri_digests(conn: sqlite3.Connection) -> Tuple[bool, Dict[str, str]]:
        row = conn.execute("SELECT value FROM kv_meta WHERE key = 'fts_uri_digests'").fetchone()
        if row is None:
            return False, {}
        try:
            parsed = json.loads(str(row["value"]))
            if isinstance(parsed, dict):
                return True, {str(k): str(v) for k, v in parsed.items()}
        except (ValueError, TypeError):
            pass
        return False, {}

    def sync_fts_leaves(self, leaves: Sequence[LeafNode]) -> bool:
        """Incrementally sync local SQLite FTS5 index without multi-repo thrashing."""
        batch_leaves: Dict[str, LeafNode] = {}
        incoming_digests: Dict[str, str] = {}
        for lf in leaves:
            batch_leaves[lf.uri] = lf
            incoming_digests[lf.uri] = self._leaf_fts_digest(lf)
        batch_digest = self._leaves_fts_digest(list(batch_leaves.values()))

        try:
            with self._read_conn() as conn:  # type: ignore[attr-defined]
                last_row = conn.execute("SELECT value FROM kv_meta WHERE key = 'fts_last_batch_digest'").fetchone()
                if last_row is not None and str(last_row["value"]) == batch_digest:
                    return False
                had_uri_map, stored_digests = self._load_fts_uri_digests(conn)
                if had_uri_map:
                    has_changes = any(stored_digests.get(u) != d for u, d in incoming_digests.items())
                    if not has_changes:
                        return False
        except (sqlite3.OperationalError, OSError):
            pass

        def _op(conn: sqlite3.Connection) -> bool:
            try:
                had_uri_map, stored_digests = self._load_fts_uri_digests(conn)
                if not had_uri_map:
                    conn.execute("DELETE FROM leaf_fts")
                    to_delete: List[str] = []
                    to_insert = list(batch_leaves.keys())
                else:
                    to_delete = [
                        u for u, d in incoming_digests.items() if u in stored_digests and stored_digests[u] != d
                    ]
                    to_insert = [u for u, d in incoming_digests.items() if stored_digests.get(u) != d]

                if not to_insert and not to_delete and had_uri_map:
                    return False

                chunk_size = 500
                for i in range(0, len(to_delete), chunk_size):
                    chunk = to_delete[i : i + chunk_size]
                    placeholders = ",".join("?" for _ in chunk)
                    conn.execute(f"DELETE FROM leaf_fts WHERE uri IN ({placeholders})", chunk)

                rows_data = [
                    (
                        batch_leaves[u].uri,
                        batch_leaves[u].branch,
                        batch_leaves[u].title,
                        batch_leaves[u].summary,
                        self._fts_tokenize(
                            f"{batch_leaves[u].uri} {batch_leaves[u].title} {batch_leaves[u].summary}"
                        ),
                    )
                    for u in to_insert
                ]
                if rows_data:
                    conn.executemany(
                        "INSERT INTO leaf_fts (uri, branch, title, summary, tokens) VALUES (?, ?, ?, ?, ?)",
                        rows_data,
                    )

                merged_digests = dict(stored_digests)
                merged_digests.update(incoming_digests)
                conn.execute(
                    "INSERT OR REPLACE INTO kv_meta (key, value) VALUES ('fts_uri_digests', ?)",
                    (json.dumps(merged_digests, ensure_ascii=False, separators=(",", ":")),),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO kv_meta (key, value) VALUES ('fts_last_batch_digest', ?)",
                    (batch_digest,),
                )
                return bool(rows_data or to_delete)
            except sqlite3.OperationalError:
                return False

        return bool(self._run_write(_op))  # type: ignore[attr-defined]

    def search_fts(self, query: str, branch: Optional[str] = None, limit: int = 25) -> Dict[str, float]:
        toks = self._fts_tokenize(query).split()
        if not toks:
            return {}
        safe_terms = [f'"{t.replace(chr(34), "")}"' for t in toks[:10] if t.replace('"', "")]
        if not safe_terms:
            return {}
        fts_expr = " OR ".join(safe_terms)
        try:
            with self._read_conn() as conn:  # type: ignore[attr-defined]
                if branch:
                    rows = conn.execute(
                        "SELECT uri, bm25(leaf_fts) AS rank FROM leaf_fts "
                        "WHERE leaf_fts MATCH ? AND branch = ? ORDER BY rank LIMIT ?",
                        (fts_expr, branch, int(limit)),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT uri, bm25(leaf_fts) AS rank FROM leaf_fts "
                        "WHERE leaf_fts MATCH ? ORDER BY rank LIMIT ?",
                        (fts_expr, int(limit)),
                    ).fetchall()
        except (sqlite3.OperationalError, OSError):
            return {}
        scores: Dict[str, float] = {}
        for r in rows:
            raw = abs(float(r["rank"] or 0.0))
            scores[str(r["uri"])] = round(1.0 + min(20.0, raw), 3)
        return scores

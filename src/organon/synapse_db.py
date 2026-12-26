"""SQLite connection, WAL schema, and fallback base class for SynapseGraph."""

from __future__ import annotations

import contextlib
import errno
import pathlib
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Iterator, Optional

from .synapse_innate import SCHEMA_VERSION, default_db_path

_LOCK_RETRY_ATTEMPTS = 5
_LOCK_RETRY_BASE_DELAY = 0.05


def _is_transient_lock_error(exc: BaseException) -> bool:
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


def _is_readonly_or_permission_error(exc: BaseException) -> bool:
    if isinstance(exc, PermissionError):
        return True
    if isinstance(exc, OSError) and exc.errno in (errno.EACCES, errno.EROFS, errno.EPERM):
        return True
    if isinstance(exc, sqlite3.OperationalError):
        if _is_transient_lock_error(exc):
            return False
        msg = str(exc).lower()
        return any(
            token in msg
            for token in ("readonly", "read-only", "unable to open database file", "permission denied")
        )
    return False


class SynapseDBBase:
    """SQLite WAL connection manager with sandbox-safe temp fallback and lock retries."""

    def __init__(self, db_path: Optional[pathlib.Path] = None, home: Optional[pathlib.Path] = None) -> None:
        self.db_path = pathlib.Path(db_path) if db_path else default_db_path(home=home)
        self.fallback_used = False
        self._read_local = threading.local()
        self._init_schema_with_fallback()

    def _fallback_path(self) -> pathlib.Path:
        return pathlib.Path(tempfile.gettempdir()) / "organon-synapses.db"

    def _switch_to_fallback(self, reason: str = "") -> None:
        if self.fallback_used:
            return
        old_path = self.db_path
        fb = self._fallback_path()
        fb.parent.mkdir(parents=True, exist_ok=True)
        if old_path.is_file() and not fb.exists():
            try:
                shutil.copy2(old_path, fb)
            except OSError:
                pass
        self.db_path = fb
        self.fallback_used = True
        detail = f" ({reason})" if reason else ""
        print(
            f"[organon] warning: primary synapse DB '{old_path}' is not writable{detail}; "
            f"falling back to '{fb}'",
            file=sys.stderr,
        )

    def _init_schema_once(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if self.db_path.is_file() and self.db_path.stat().st_size > 0:
            with self._connect() as conn:
                ver_row = conn.execute("PRAGMA user_version").fetchone()
                if ver_row is not None and int(ver_row[0]) >= SCHEMA_VERSION:
                    return
                self._create_tables(conn)
                return
        with self._connect() as conn:
            self._create_tables(conn)

    def _init_schema_with_fallback(self) -> None:
        for attempt in range(_LOCK_RETRY_ATTEMPTS):
            try:
                self._init_schema_once()
                return
            except Exception as exc:
                if _is_transient_lock_error(exc):
                    if attempt + 1 < _LOCK_RETRY_ATTEMPTS:
                        time.sleep(_LOCK_RETRY_BASE_DELAY * (2 ** attempt))
                        continue
                    raise
                if _is_readonly_or_permission_error(exc):
                    self._switch_to_fallback(reason=str(exc))
                    for fb_attempt in range(_LOCK_RETRY_ATTEMPTS):
                        try:
                            with self._connect() as conn:
                                self._create_tables(conn)
                            return
                        except sqlite3.OperationalError as fb_exc:
                            if _is_transient_lock_error(fb_exc) and fb_attempt + 1 < _LOCK_RETRY_ATTEMPTS:
                                time.sleep(_LOCK_RETRY_BASE_DELAY * (2 ** fb_attempt))
                                continue
                            raise
                raise

    def _create_tables(self, conn: sqlite3.Connection) -> None:
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA wal_autocheckpoint=400")
        except sqlite3.OperationalError:
            pass
        conn.execute("CREATE TABLE IF NOT EXISTS kv_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS synapses (
                source_uri TEXT NOT NULL,
                target_uri TEXT NOT NULL,
                kind TEXT NOT NULL,
                base_weight REAL NOT NULL,
                coactivations INTEGER NOT NULL DEFAULT 0,
                last_fired_ts REAL NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                invalid_at REAL NOT NULL DEFAULT 0,
                invalid_reason TEXT NOT NULL DEFAULT '',
                auto_promoted_at REAL NOT NULL DEFAULT 0,
                PRIMARY KEY (source_uri, target_uri)
            )
            """
        )
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(synapses)").fetchall()}
        if "invalid_at" not in cols:
            conn.execute("ALTER TABLE synapses ADD COLUMN invalid_at REAL NOT NULL DEFAULT 0")
        if "invalid_reason" not in cols:
            conn.execute("ALTER TABLE synapses ADD COLUMN invalid_reason TEXT NOT NULL DEFAULT ''")
        if "auto_promoted_at" not in cols:
            conn.execute("ALTER TABLE synapses ADD COLUMN auto_promoted_at REAL NOT NULL DEFAULT 0")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS synapse_sessions (
                uri_a TEXT NOT NULL,
                uri_b TEXT NOT NULL,
                session_id TEXT NOT NULL,
                first_seen_ts REAL NOT NULL,
                PRIMARY KEY (uri_a, uri_b, session_id)
            )
            """
        )
        try:
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS leaf_fts USING fts5(
                    uri UNINDEXED,
                    branch UNINDEXED,
                    title,
                    summary,
                    tokens
                )
                """
            )
        except sqlite3.OperationalError:
            pass
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS activations (
                session_id TEXT NOT NULL,
                uri TEXT NOT NULL,
                fired_ts REAL NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_act_session_ts ON activations(session_id, fired_ts DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_act_uri_session ON activations(uri, session_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_act_fired_ts ON activations(fired_ts DESC)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS telemetry_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                kind TEXT NOT NULL,
                session_id TEXT NOT NULL,
                uri TEXT NOT NULL,
                root TEXT NOT NULL DEFAULT '',
                bytes_read INTEGER NOT NULL DEFAULT 0,
                lines_read INTEGER NOT NULL DEFAULT 0,
                payload_json TEXT NOT NULL DEFAULT '{}'
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_telemetry_ts ON telemetry_events(ts DESC)")
        try:
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        except sqlite3.OperationalError:
            pass

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            try:
                conn.execute("PRAGMA synchronous=NORMAL")
                conn.execute("PRAGMA busy_timeout=5000")
                conn.execute("PRAGMA temp_store=MEMORY")
            except sqlite3.OperationalError:
                pass
            yield conn
            conn.commit()
        except BaseException:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    @contextlib.contextmanager
    def read_session(self) -> Iterator[sqlite3.Connection]:
        existing = getattr(self._read_local, "conn", None)
        if existing is not None:
            yield existing
            return
        with self._connect() as conn:
            self._read_local.conn = conn
            try:
                yield conn
            finally:
                self._read_local.conn = None

    @contextlib.contextmanager
    def _read_conn(self) -> Iterator[sqlite3.Connection]:
        existing = getattr(self._read_local, "conn", None)
        if existing is not None:
            yield existing
            return
        with self._connect() as conn:
            yield conn

    def _run_write(self, fn: Callable[[sqlite3.Connection], Any]) -> Any:
        for attempt in range(_LOCK_RETRY_ATTEMPTS):
            try:
                with self._connect() as conn:
                    return fn(conn)
            except sqlite3.OperationalError as exc:
                if _is_transient_lock_error(exc) and attempt + 1 < _LOCK_RETRY_ATTEMPTS:
                    time.sleep(_LOCK_RETRY_BASE_DELAY * (2 ** attempt))
                    continue
                raise
        raise sqlite3.OperationalError("database is locked")

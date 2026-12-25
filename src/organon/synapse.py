"""Lateral synapse engine: innate structural links + Hebbian co-activation & live telemetry."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import math
import os
import pathlib
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, Iterable, Iterator, List, Optional, Sequence, Set, Tuple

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

CONCEPT_STOPWORDS = {
    "this", "that", "with", "from", "into", "when", "where", "must", "should",
    "never", "always", "only", "none", "true", "false", "file", "files", "line",
    "lines", "mode", "rule", "rules", "skill", "skills", "docs", "test", "tests",
    "using", "used", "need", "needs", "check", "default", "path", "name", "type",
    "使用", "禁止", "必须", "默认", "规则", "文档", "模式", "页面", "卡片", "全局",
}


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
    def from_leaves(cls, known_leaves: Iterable[LeafNode]) -> "InnateSynapseIndex":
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
                leaf_concepts = _salient_concepts(f"{lf.title} {lf.summary}")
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
    ) -> List[SynapseEdge]:
        if not content and not source_tags:
            return []

        content_lower = content.lower()
        src_tag_set = {t.lower() for t in (source_tags or []) if t}
        src_concepts = _salient_concepts(content[:2500]) if content else set()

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

        # 1. Explicit URI references
        if content:
            for m in URI_REF_RE.findall(content):
                cleaned = m.rstrip(".,;:!?")
                if cleaned in self.valid_uris or cleaned.split("#", 1)[0] in self.valid_uris:
                    add_edge(cleaned, 0.90, "explicit URI reference")

            # 2. Rule and Doc path references
            for rp in RULE_PATH_RE.findall(content):
                cand = f"rule://{rp}"
                if cand in self.valid_uris:
                    add_edge(cand, 0.80, f"mentions {rp}")

            for dp in DOC_PATH_RE.findall(content):
                target = self.doc_base_to_first_uri.get(f"doc://{dp}")
                if target:
                    add_edge(target, 0.78, f"mentions {dp}")

            # 3. Skill / rule / MCP name mentions
            if self.skill_ident_to_entries or self.mcp_ident_to_entries:
                content_tokens = set(IDENT_TOKEN_RE.findall(content_lower))
                if self.skill_ident_to_entries:
                    for tok in content_tokens:
                        entries = self.skill_ident_to_entries.get(tok)
                        if entries:
                            for uri, name in entries:
                                add_edge(uri, 0.75, f"mentions skill '{name}'")
                if self.mcp_ident_to_entries:
                    for tok in content_tokens:
                        entries = self.mcp_ident_to_entries.get(tok)
                        if entries:
                            for uri, srv in entries:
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

        # 4. Shared tags
        if src_tag_set and self.tag_to_uris:
            uri_to_overlap: Dict[str, Set[str]] = {}
            for tag in src_tag_set:
                uris = self.tag_to_uris.get(tag)
                if uris:
                    for uri in uris:
                        if uri != leaf_uri:
                            uri_to_overlap.setdefault(uri, set()).add(tag)
            for uri, overlap in uri_to_overlap.items():
                add_edge(uri, 0.55 + 0.05 * min(3, len(overlap)), f"shared tags: {', '.join(sorted(overlap))}")

        # 5. Concept overlap (rule and skill leaves)
        if src_concepts and self.concept_to_uris:
            uri_to_concepts: Dict[str, List[str]] = {}
            for concept in src_concepts:
                uris = self.concept_to_uris.get(concept)
                if uris:
                    for uri in uris:
                        if uri != leaf_uri:
                            uri_to_concepts.setdefault(uri, []).append(concept)
            for uri, matched_list in uri_to_concepts.items():
                if len(matched_list) >= 2:
                    matched = sorted(matched_list)
                    add_edge(uri, 0.68, f"concept match ({', '.join(matched[:3])})")

        return list(edges.values())


def extract_innate_synapses(
    leaf_uri: str,
    content: str,
    known_leaves: Iterable[LeafNode] = (),
    source_tags: Optional[List[str]] = None,
    *,
    index: Optional[InnateSynapseIndex] = None,
) -> List[SynapseEdge]:
    """Infer structural synapses from explicit URIs, paths, names, concepts, and tags."""
    if not content and not source_tags:
        return []
    idx = index if index is not None else InnateSynapseIndex.from_leaves(known_leaves)
    return idx.extract(leaf_uri, content, source_tags=source_tags)


_LOCK_RETRY_ATTEMPTS = 5
_LOCK_RETRY_BASE_DELAY = 0.05


def _is_transient_lock_error(exc: BaseException) -> bool:
    """Return True if `exc` is a transient SQLite lock/busy OperationalError."""
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


def _is_readonly_or_permission_error(exc: BaseException) -> bool:
    """Return True if `exc` indicates a read-only filesystem or permission failure."""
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
            for token in (
                "readonly",
                "read-only",
                "unable to open database file",
                "permission denied",
            )
        )
    return False


class SynapseGraph:
    """Persistent SQLite lateral synapse store with sandbox-safe fallback, WAL & telemetry."""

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
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS kv_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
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
        # Bi-temporal & auto-promotion migration for existing DBs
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
        """Request-scoped read session reusing one SQLite connection and closing it on exit."""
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

    def _run_write(self, fn) -> object:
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
        """Compute distinct session counts for candidate pairs in batched set-based queries."""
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
                params.append(ua)
                params.append(ub)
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
        """Return persisted edges with live decayed weight, half-life days, and bi-temporal status."""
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
            s_uri = str(r["source_uri"])
            t_uri = str(r["target_uri"])
            auto_ts = float(r["auto_promoted_at"] or 0.0)
            out.append(
                {
                    "source_uri": s_uri,
                    "target_uri": t_uri,
                    "kind": kind,
                    "weight": round(decayed, 3),
                    "base_weight": round(base_w, 3),
                    "coactivations": int(r["coactivations"]),
                    "distinct_sessions": sess_map.get(_canonical_pair(s_uri, t_uri), 0),
                    "age_days": round(age_days, 1),
                    "days_left": days_left,
                    "reason": str(r["reason"]),
                    "invalid_at": float(r["invalid_at"] or 0.0),
                    "invalid_reason": str(r["invalid_reason"] or ""),
                    "auto_promoted": auto_ts > 0.0,
                    "auto_promoted_at": auto_ts,
                }
            )
        return out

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

        self._run_write(_op)

    def recent_telemetry_events(self, limit: int = 16) -> List[Dict[str, Any]]:
        try:
            with self._read_conn() as conn:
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
        """Return telemetry events with `ts >= since_ts` in chronological order (oldest -> newest)."""
        try:
            with self._read_conn() as conn:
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
        """Return raw activations with `fired_ts >= since_ts` in chronological order."""
        try:
            with self._read_conn() as conn:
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

    def top_hebbian_edges(self, min_coactivations: int = 2, limit: int = 10) -> List[SynapseEdge]:
        """Return strongest recurring Hebbian edges (deduplicated undirected pairs)."""
        now_ts = time.time()
        try:
            with self._read_conn() as conn:
                rows = conn.execute(
                    """
                    SELECT source_uri, target_uri, kind, base_weight, coactivations, last_fired_ts, reason
                    FROM synapses
                    WHERE kind = 'hebbian' AND coactivations >= ? AND COALESCE(invalid_at, 0) = 0
                    ORDER BY coactivations DESC, base_weight DESC
                    LIMIT ?
                    """,
                    (min_coactivations, limit * 2),
                ).fetchall()

                seen_pairs: Set[tuple[str, str]] = set()
                selected: List[tuple[sqlite3.Row, str, str, tuple[str, str]]] = []
                for r in rows:
                    s_uri = str(r["source_uri"])
                    t_uri = str(r["target_uri"])
                    pair = _canonical_pair(s_uri, t_uri)
                    if pair in seen_pairs:
                        continue
                    seen_pairs.add(pair)
                    selected.append((r, s_uri, t_uri, pair))
                    if len(selected) >= limit:
                        break

                sess_counts = self._batch_pair_distinct_sessions(conn, [pair for _, _, _, pair in selected])
                out: List[SynapseEdge] = []
                for r, s_uri, t_uri, pair in selected:
                    decayed = float(r["base_weight"]) * _decay_factor(float(r["last_fired_ts"]), now_ts)
                    out.append(
                        SynapseEdge(
                            source_uri=s_uri,
                            target_uri=t_uri,
                            kind="hebbian",
                            weight=round(decayed, 3),
                            coactivations=int(r["coactivations"]),
                            reason=str(r["reason"]),
                            distinct_sessions=sess_counts.get(pair, 0),
                        )
                    )
                return out
        except (sqlite3.OperationalError, OSError):
            return []

    def recent_auto_promotions(self, limit: int = 8) -> List[Dict[str, Any]]:
        """Return recently auto-promoted permanent explicit edges (deduplicated undirected pairs)."""
        try:
            with self._read_conn() as conn:
                rows = conn.execute(
                    """
                    SELECT source_uri, target_uri, base_weight, coactivations, reason, auto_promoted_at
                    FROM synapses
                    WHERE kind = 'explicit'
                      AND COALESCE(auto_promoted_at, 0) > 0
                      AND COALESCE(invalid_at, 0) = 0
                    ORDER BY auto_promoted_at DESC, coactivations DESC
                    LIMIT ?
                    """,
                    (limit * 2,),
                ).fetchall()
                seen_pairs: Set[tuple[str, str]] = set()
                selected: List[tuple[sqlite3.Row, str, str, tuple[str, str]]] = []
                for r in rows:
                    s_uri = str(r["source_uri"])
                    t_uri = str(r["target_uri"])
                    pair = _canonical_pair(s_uri, t_uri)
                    if pair in seen_pairs:
                        continue
                    seen_pairs.add(pair)
                    selected.append((r, s_uri, t_uri, pair))
                    if len(selected) >= limit:
                        break

                sess_counts = self._batch_pair_distinct_sessions(conn, [pair for _, _, _, pair in selected])
                out: List[Dict[str, Any]] = []
                for r, s_uri, t_uri, pair in selected:
                    out.append(
                        {
                            "source_uri": s_uri,
                            "target_uri": t_uri,
                            "coactivations": int(r["coactivations"]),
                            "distinct_sessions": sess_counts.get(pair, 0),
                            "weight": round(float(r["base_weight"]), 3),
                            "reason": str(r["reason"]),
                            "auto_promoted_at": float(r["auto_promoted_at"] or 0.0),
                        }
                    )
                return out
        except (sqlite3.OperationalError, OSError):
            return []

    def _auto_promote_in_conn(
        self,
        conn: sqlite3.Connection,
        ts: float,
        min_coactivations: int = AUTO_PROMOTE_MIN_COACTIVATIONS,
        min_sessions: int = AUTO_PROMOTE_MIN_SESSIONS,
    ) -> List[Dict[str, Any]]:
        """Consolidate high-frequency cross-session Hebbian pairs into permanent explicit synapses."""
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

        sess_counts = self._batch_pair_distinct_sessions(conn, [(ua, ub) for ua, ub, _, _ in candidates])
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
        """Promote recurring cross-session Hebbian pairs into permanent explicit synapses."""
        ts = float(now if now is not None else time.time())

        def _op(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
            return self._auto_promote_in_conn(
                conn,
                ts=ts,
                min_coactivations=min_coactivations,
                min_sessions=min_sessions,
            )

        return self._run_write(_op)  # type: ignore[return-value]

    def connect(
        self,
        source_uri: str,
        target_uri: str,
        reason: str = "explicit connection",
        weight: float = 1.0,
        bidirectional: bool = True,
        now: Optional[float] = None,
    ) -> None:
        if source_uri == target_uri:
            return
        ts = float(now if now is not None else time.time())
        pairs = [(source_uri, target_uri)]
        if bidirectional:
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
                    (src, dst, weight, ts, reason),
                )

        self._run_write(_op)

    def add_antibody(
        self,
        source_uri: str,
        target_uri: str,
        hazard: str,
        guard: str = "",
        weight: float = 1.25,
        now: Optional[float] = None,
        staging: bool = False,
    ) -> None:
        """Persist an immune antibody (or staged `candidate_antibody` when `staging=True`)."""
        if source_uri == target_uri:
            return
        ts = float(now if now is not None else time.time())
        kind = "candidate_antibody" if staging else "antibody"
        prefix = "🧪 [staged] " if staging else "🛡️ "
        reason = f"{prefix}{hazard}" + (f" | guard: {guard}" if guard else "")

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

        self._run_write(_op)

    def list_candidate_antibodies(self) -> List[SynapseEdge]:
        """List staged (`candidate_antibody`) entries waiting for human/prune review."""
        try:
            with self._read_conn() as conn:
                rows = conn.execute(
                    """
                    SELECT source_uri, target_uri, kind, base_weight, coactivations, reason
                    FROM synapses
                    WHERE kind = 'candidate_antibody' AND COALESCE(invalid_at, 0) = 0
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
            )
            for r in rows
        ]

    def promote_antibody(
        self,
        source_uri: str,
        target_uri: str,
        now: Optional[float] = None,
    ) -> int:
        """Promote a staged `candidate_antibody` edge into an active immune `antibody`."""
        ts = float(now if now is not None else time.time())

        def _op(conn: sqlite3.Connection) -> int:
            row = conn.execute(
                """
                SELECT reason FROM synapses
                WHERE source_uri = ? AND target_uri = ? AND kind = 'candidate_antibody' AND COALESCE(invalid_at, 0) = 0
                """,
                (source_uri, target_uri),
            ).fetchone()
            if not row:
                return 0
            old_reason = str(row["reason"] or "")
            if old_reason.startswith("🧪 [staged] "):
                new_reason = "🛡️ " + old_reason[len("🧪 [staged] ") :]
            elif old_reason.startswith("🛡️ "):
                new_reason = old_reason
            else:
                new_reason = f"🛡️ {old_reason}"
            cur = conn.execute(
                """
                UPDATE synapses
                SET kind = 'antibody',
                    last_fired_ts = ?,
                    reason = ?,
                    invalid_at = 0,
                    invalid_reason = ''
                WHERE source_uri = ? AND target_uri = ? AND kind = 'candidate_antibody' AND COALESCE(invalid_at, 0) = 0
                """,
                (ts, new_reason, source_uri, target_uri),
            )
            return cur.rowcount if cur.rowcount is not None else 0

        return int(self._run_write(_op))

    def discard_candidate_antibody(
        self,
        source_uri: str,
        target_uri: str,
        reason: str = "discarded",
        now: Optional[float] = None,
    ) -> int:
        """Soft-invalidate a staged `candidate_antibody` without promoting it."""
        return self.disconnect(
            source_uri,
            target_uri,
            bidirectional=False,
            kind="candidate_antibody",
            reason=reason,
            hard=False,
            now=now,
        )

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
        """Invalidate (bi-temporal soft delete) or hard-delete persisted synapse/antibody edge(s)."""
        ts = float(now if now is not None else time.time())
        pairs = [(source_uri, target_uri)]
        if bidirectional and target_uri != source_uri:
            pairs.append((target_uri, source_uri))

        def _op(conn: sqlite3.Connection) -> int:
            removed = 0
            for src, dst in pairs:
                if hard:
                    if kind:
                        cur = conn.execute(
                            "DELETE FROM synapses WHERE source_uri = ? AND target_uri = ? AND kind = ?",
                            (src, dst, kind),
                        )
                    else:
                        cur = conn.execute(
                            "DELETE FROM synapses WHERE source_uri = ? AND target_uri = ?",
                            (src, dst),
                        )
                else:
                    if kind:
                        cur = conn.execute(
                            "UPDATE synapses SET invalid_at = ?, invalid_reason = ? "
                            "WHERE source_uri = ? AND target_uri = ? AND kind = ? AND COALESCE(invalid_at, 0) = 0",
                            (ts, reason, src, dst, kind),
                        )
                    else:
                        cur = conn.execute(
                            "UPDATE synapses SET invalid_at = ?, invalid_reason = ? "
                            "WHERE source_uri = ? AND target_uri = ? AND COALESCE(invalid_at, 0) = 0",
                            (ts, reason, src, dst),
                        )
                removed += cur.rowcount if cur.rowcount is not None else 0
            if removed > 0 and (kind is None or kind in ("hebbian", "explicit")):
                ua, ub = _canonical_pair(source_uri, target_uri)
                conn.execute("DELETE FROM synapse_sessions WHERE uri_a = ? AND uri_b = ?", (ua, ub))
            return removed

        return int(self._run_write(_op))  # type: ignore[arg-type]

    @staticmethod
    def _fts_tokenize(text: str) -> str:
        """Build FTS5-friendly token string supporting both English words and CJK bigrams."""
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
        row = conn.execute(
            "SELECT value FROM kv_meta WHERE key = 'fts_uri_digests'"
        ).fetchone()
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
        """Incrementally sync the local zero-dependency SQLite FTS5 index without multi-repo thrashing.

        Returns True only when `leaf_fts` rows were actually inserted or updated, False otherwise (0 writes).
        """
        batch_leaves: Dict[str, LeafNode] = {}
        incoming_digests: Dict[str, str] = {}
        for lf in leaves:
            batch_leaves[lf.uri] = lf
            incoming_digests[lf.uri] = self._leaf_fts_digest(lf)
        batch_digest = self._leaves_fts_digest(list(batch_leaves.values()))

        try:
            with self._read_conn() as conn:
                last_row = conn.execute(
                    "SELECT value FROM kv_meta WHERE key = 'fts_last_batch_digest'"
                ).fetchone()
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
                    to_insert = [
                        u for u, d in incoming_digests.items() if stored_digests.get(u) != d
                    ]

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

        return bool(self._run_write(_op))

    def search_fts(self, query: str, branch: Optional[str] = None, limit: int = 25) -> Dict[str, float]:
        """Run BM25 FTS5 search over indexed leaves; returns `{uri: normalized_bm25_score}`."""
        toks = self._fts_tokenize(query).split()
        if not toks:
            return {}
        # Quote each token safely for FTS5 OR matching
        safe_terms = [f'"{t.replace(chr(34), "")}"' for t in toks[:10] if t.replace('"', "")]
        if not safe_terms:
            return {}
        fts_expr = " OR ".join(safe_terms)
        try:
            with self._read_conn() as conn:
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
            # SQLite bm25() returns negative numbers (more negative = better match)
            raw = abs(float(r["rank"] or 0.0))
            scores[str(r["uri"])] = round(1.0 + min(20.0, raw), 3)
        return scores

    def prune(
        self,
        min_weight: float = 0.15,
        max_activation_age_days: float = 14.0,
        now: Optional[float] = None,
        session_prefix: Optional[str] = None,
        valid_uris: Optional[Set[str]] = None,
    ) -> Dict[str, int]:
        """Sleep consolidation: prune decayed Hebbian edges, probe sessions, & orphan URIs (preserving antibodies)."""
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
                    placeholders = ",".join("?" for _ in sess_uris)
                    cur_e = conn.execute(
                        f"""
                        DELETE FROM synapses
                        WHERE kind = 'hebbian' AND coactivations <= 1
                          AND source_uri IN ({placeholders})
                          AND target_uri IN ({placeholders})
                        """,
                        (*sess_uris, *sess_uris),
                    )
                    pruned_synapses += cur_e.rowcount if cur_e.rowcount is not None else 0

            cur_act = conn.execute("DELETE FROM activations WHERE fired_ts < ?", (act_cutoff,))
            pruned_activations += cur_act.rowcount if cur_act.rowcount is not None else 0

            # Sleep consolidation: promote qualifying cross-session Hebbian pairs before pruning decayed ones
            promoted = self._auto_promote_in_conn(conn, ts=ts)

            rows = conn.execute(
                "SELECT source_uri, target_uri, base_weight, last_fired_ts FROM synapses WHERE kind = 'hebbian'"
            ).fetchall()
            decayed_edges: List[tuple[str, str]] = []
            decayed_pairs: Set[tuple[str, str]] = set()
            for r in rows:
                decayed = float(r["base_weight"]) * _decay_factor(float(r["last_fired_ts"]), ts)
                if decayed < min_weight:
                    s_u = str(r["source_uri"])
                    t_u = str(r["target_uri"])
                    decayed_edges.append((s_u, t_u))
                    decayed_pairs.add(_canonical_pair(s_u, t_u))
            if decayed_edges:
                conn.executemany(
                    "DELETE FROM synapses WHERE source_uri = ? AND target_uri = ?",
                    decayed_edges,
                )
                conn.executemany(
                    "DELETE FROM synapse_sessions WHERE uri_a = ? AND uri_b = ?",
                    list(decayed_pairs),
                )
                pruned_synapses += len(decayed_edges)

            if valid_uris is not None:
                cand_rows = conn.execute(
                    "SELECT source_uri, target_uri FROM synapses WHERE kind NOT IN ('antibody', 'candidate_antibody')"
                ).fetchall()
                orphan_edges: List[tuple[str, str]] = []
                orphan_pairs: Set[tuple[str, str]] = set()
                for r in cand_rows:
                    s_u = str(r["source_uri"])
                    t_u = str(r["target_uri"])
                    if not _uri_exists_in_set(s_u, valid_uris) or not _uri_exists_in_set(t_u, valid_uris):
                        orphan_edges.append((s_u, t_u))
                        orphan_pairs.add(_canonical_pair(s_u, t_u))
                if orphan_edges:
                    conn.executemany(
                        "DELETE FROM synapses WHERE source_uri = ? AND target_uri = ?",
                        orphan_edges,
                    )
                    conn.executemany(
                        "DELETE FROM synapse_sessions WHERE uri_a = ? AND uri_b = ?",
                        list(orphan_pairs),
                    )
                    pruned_orphans += len(orphan_edges)
                    pruned_synapses += len(orphan_edges)

            row_rem = conn.execute("SELECT COUNT(*) AS cnt FROM synapses WHERE COALESCE(invalid_at, 0) = 0").fetchone()
            remaining = int(row_rem["cnt"]) if row_rem else 0
            return {
                "pruned_synapses": pruned_synapses,
                "pruned_orphans": pruned_orphans,
                "pruned_activations": pruned_activations,
                "auto_promoted": len(promoted),
                "remaining_synapses": remaining,
            }

        stats: Dict[str, int] = self._run_write(_op)  # type: ignore[assignment]
        self.checkpoint_wal(mode="TRUNCATE")
        return stats

    def checkpoint_wal(self, mode: str = "PASSIVE") -> Tuple[int, int, int]:
        """Run a SQLite WAL checkpoint (`PASSIVE` or `TRUNCATE`) to keep `-wal` small on SSD."""
        safe_mode = mode.upper() if mode.upper() in ("PASSIVE", "FULL", "RESTART", "TRUNCATE") else "PASSIVE"
        try:
            with self._connect() as conn:
                row = conn.execute(f"PRAGMA wal_checkpoint({safe_mode})").fetchone()
                if row is not None:
                    return (int(row[0]), int(row[1]), int(row[2]))
        except (sqlite3.OperationalError, OSError):
            pass
        return (0, 0, 0)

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
            SELECT uri, fired_ts
            FROM activations
            WHERE session_id = ?
            ORDER BY fired_ts DESC, rowid DESC
            LIMIT 1
            """,
            (session_id,),
        ).fetchone()
        if (
            prev_row is not None
            and str(prev_row["uri"]) == uri
            and float(prev_row["fired_ts"]) >= cutoff
        ):
            conn.execute(
                "INSERT INTO activations (session_id, uri, fired_ts) VALUES (?, ?, ?)",
                (session_id, uri, ts),
            )
            return []

        wired: List[str] = []
        rows = conn.execute(
            """
            SELECT uri, MAX(fired_ts) AS last_ts
            FROM activations
            WHERE session_id = ? AND fired_ts >= ? AND uri != ?
            GROUP BY uri
            ORDER BY last_ts DESC
            LIMIT ?
            """,
            (session_id, cutoff, uri, MAX_RECENT_WINDOW),
        ).fetchall()

        for r in rows:
            prev_uri = str(r["uri"])
            ua, ub = _canonical_pair(prev_uri, uri)

            # Respect explicit manual unbind: do not silently resurrect an invalidated explicit edge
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
                sess_cnt = self._pair_distinct_sessions(conn, ua, ub)
                if sess_cnt >= AUTO_PROMOTE_MIN_SESSIONS:
                    promo_reason = f"auto-promoted ({pair_co}x across {sess_cnt} sessions)"
                    for src, dst in ((ua, ub), (ub, ua)):
                        conn.execute(
                            """
                            UPDATE synapses
                            SET kind = 'explicit',
                                base_weight = MAX(base_weight, 1.0),
                                last_fired_ts = ?,
                                reason = ?,
                                auto_promoted_at = ?,
                                invalid_at = 0,
                                invalid_reason = ''
                            WHERE source_uri = ? AND target_uri = ? AND kind = 'hebbian'
                            """,
                            (ts, promo_reason, ts, src, dst),
                        )

        conn.execute(
            "INSERT INTO activations (session_id, uri, fired_ts) VALUES (?, ?, ?)",
            (session_id, uri, ts),
        )
        return wired

    def record_activation(
        self,
        session_id: str,
        uri: str,
        now: Optional[float] = None,
        auto_promote: bool = True,
    ) -> List[str]:
        """Record leaf activation, strengthen bidirectional Hebbian synapses, and auto-promote durable cross-session pairs."""
        ts = float(now if now is not None else time.time())

        def _op(conn: sqlite3.Connection) -> List[str]:
            return self._record_activation_in_conn(conn, session_id, uri, ts=ts, auto_promote=auto_promote)

        return self._run_write(_op)  # type: ignore[return-value]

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
        """Atomically record both Hebbian activation and telemetry in one SQLite write transaction."""
        ts = float(now if now is not None else time.time())

        def _op(conn: sqlite3.Connection) -> List[str]:
            wired = self._record_activation_in_conn(conn, session_id, uri, ts=ts, auto_promote=auto_promote)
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
            return wired

        return self._run_write(_op)  # type: ignore[return-value]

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
        out: List[SynapseEdge] = []
        for r in rows:
            kind = str(r["kind"])
            decay = 1.0 if kind in ("antibody", "explicit") else _decay_factor(float(r["last_fired_ts"]), ts)
            decayed = float(r["base_weight"]) * decay
            out.append(
                SynapseEdge(
                    source_uri=str(r["source_uri"]),
                    target_uri=str(r["target_uri"]),
                    kind=kind,
                    weight=round(decayed, 3),
                    coactivations=int(r["coactivations"]),
                    reason=str(r["reason"]),
                )
            )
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
                    FROM synapses
                    WHERE source_uri = ? AND COALESCE(invalid_at, 0) = 0 AND kind != 'candidate_antibody'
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
                    placeholders = ",".join("?" for _ in dampen_targets)
                    deg_rows = conn.execute(
                        f"""
                        SELECT source_uri, COUNT(*) AS deg
                        FROM synapses
                        WHERE source_uri IN ({placeholders})
                          AND COALESCE(invalid_at, 0) = 0
                          AND kind != 'candidate_antibody'
                        GROUP BY source_uri
                        """,
                        dampen_targets,
                    ).fetchall()
                    deg_map = {str(dr["source_uri"]): int(dr["deg"]) for dr in deg_rows}
        except (sqlite3.OperationalError, OSError):
            return []
        out: List[SynapseEdge] = []
        for r in rows:
            kind = str(r["kind"])
            t_uri = str(r["target_uri"])
            auto_ts = float(r["auto_promoted_at"] or 0.0)
            decay = 1.0 if kind in ("antibody", "explicit") else _decay_factor(float(r["last_fired_ts"]), ts)
            eff_w = float(r["base_weight"]) * decay
            if kind == "hebbian" or (kind == "explicit" and auto_ts > 0.0):
                eff_w = _dampen_hub_weight(eff_w, deg_map.get(t_uri, 0))
            out.append(
                SynapseEdge(
                    source_uri=str(r["source_uri"]),
                    target_uri=t_uri,
                    kind=kind,
                    weight=round(eff_w, 3),
                    coactivations=int(r["coactivations"]),
                    reason=str(r["reason"]),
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
        innate_index: Optional[InnateSynapseIndex] = None,
    ) -> List[SynapseEdge]:
        """Combine decayed persisted synapses + innate structural synapses and return top-K."""
        combined: Dict[str, SynapseEdge] = {}

        for edge in self._stored_edges_for_spread(uri, now=now):
            combined[edge.target_uri] = edge

        if innate_index is not None:
            innate_edges = innate_index.extract(uri, content, source_tags=source_tags)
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
                )

        ranked = sorted(combined.values(), key=lambda e: e.weight, reverse=True)
        return ranked[:top_k]

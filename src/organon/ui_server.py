"""Zero-dependency local HTTP + SSE visualization server (`orgn ui`).

Serves the 3-tab Organon Context OS interface (Live Flow · Knowledge Map · Distill)
strictly on 127.0.0.1 and streams live SQLite WAL changes over Server-Sent Events.
"""

from __future__ import annotations

import gzip
import hashlib
import http.client
import json
import os
import pathlib
import plistlib
import queue
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from collections import OrderedDict
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from . import __version__
from .amh_bridge import amh_bridge_status, amh_list_corrections, amh_record, resolve_amh_dir
from .immune import GUARD_RE, _extract_retro_summary, iter_retro_candidates
from .models import LeafNode
from .mounts import load_mounts
from .roles import AutonomyPolicy, RoleProfile, _auto_detect_reflex_gates, load_roles
from .synapse import (
    AUTO_PROMOTE_MIN_COACTIVATIONS,
    AUTO_PROMOTE_MIN_SESSIONS,
    InnateSynapseIndex,
    extract_innate_synapses,
    is_auto_promote_excluded,
)
from .tree import OrganonTree

EDGE_PRIORITY = {"antibody": 4, "explicit": 3, "hebbian": 2, "innate": 1}
STATIC_CACHE_TTL_SEC = 10.0
STATIC_CACHE_MAX_ROOTS = 8
LAUNCHD_LABEL = "com.organon.ui"
DEFAULT_UI_LOG_PATH = pathlib.Path("/tmp/organon-ui.log")
_FS_SIG_SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", ".pytest_cache"}
_FS_SIG_MAX_FILES = 250


@dataclass
class _StaticRootSnapshot:
    built_at: float
    fs_sig: Tuple[Any, ...]
    leaves: List[LeafNode]
    by_uri: Dict[str, LeafNode]
    branches: Dict[str, int]
    mounts_count: int
    total_vault_bytes: int
    retro_map: Dict[str, Dict[str, Any]]
    guarded_retros: List[Dict[str, str]]
    unguarded_retros: List[Dict[str, str]]
    innate_edges: List[Dict[str, Any]]
    leaf_mtimes: Dict[str, float]
    leaf_scopes: Dict[str, Tuple[str, bool]]
    roles: Dict[str, RoleProfile]
    reflex_gates: List[str]
    amh_corrections: List[Dict[str, str]]
    amh_bridge: Dict[str, Any]


_STATIC_CACHE_LOCK = threading.Lock()
_STATIC_CACHE: "OrderedDict[Tuple[str, str, str, bool], _StaticRootSnapshot]" = OrderedDict()
_STATIC_KEY_LOCKS: Dict[Tuple[str, str, str, bool], threading.Lock] = {}


def _stat_sig(p: pathlib.Path) -> Tuple[int, int]:
    try:
        st = p.stat()
        return (int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return (0, 0)


def _walk_tree_sig(base_dir: pathlib.Path, max_files: int = _FS_SIG_MAX_FILES) -> Tuple[int, int, int]:
    """Bounded `(file_count, max_mtime_ns, sum_size)` signature for markdown/rule/skill files."""
    count = 0
    max_mtime = 0
    sum_size = 0
    if not base_dir.is_dir():
        return (0, 0, 0)
    try:
        for dirpath, dirnames, filenames in os.walk(base_dir):
            dirnames[:] = sorted(d for d in dirnames if d not in _FS_SIG_SKIP_DIRS)
            for fn in sorted(filenames):
                if not fn.endswith((".md", ".markdown", ".mdc", ".json")):
                    continue
                fp = os.path.join(dirpath, fn)
                try:
                    st = os.stat(fp)
                except OSError:
                    continue
                count += 1
                mt = int(st.st_mtime_ns)
                if mt > max_mtime:
                    max_mtime = mt
                sum_size += int(st.st_size)
                if count >= max_files:
                    return (count, max_mtime, sum_size)
    except OSError:
        pass
    return (count, max_mtime, sum_size)


def _compute_root_fs_sig(tree: OrganonTree, r: pathlib.Path) -> Tuple[Any, ...]:
    home_dir = _effective_home(tree)
    mounts_global = tree.mounts_path or (home_dir / ".config" / "organon" / "mounts.json")
    probe_paths = (
        mounts_global,
        _ui_allowed_roots_path(home_dir),
        r / ".agents" / "mounts.json",
        r,
        r / "docs",
        r / "Docs",
        r / ".agents" / "rules",
        r / ".agents" / "skills",
        home_dir / ".gemini",
        home_dir / ".claude" / "rules",
        resolve_amh_dir(tree.home) / "BOOTSTRAP.md",
    )
    top_count = 0
    top_max_mtime = 0
    top_sum_size = 0
    try:
        for entry in r.iterdir():
            if not entry.is_file():
                continue
            if not (
                entry.name.endswith((".md", ".markdown", ".mdc"))
                or entry.name in (".cursorrules", ".windsurfrules", ".clinerules")
            ):
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            top_count += 1
            mt = int(st.st_mtime_ns)
            if mt > top_max_mtime:
                top_max_mtime = mt
            top_sum_size += int(st.st_size)
    except OSError:
        pass
    nested_sigs = (
        (top_count, top_max_mtime, top_sum_size),
        _walk_tree_sig(r / "docs"),
        _walk_tree_sig(r / "Docs"),
        _walk_tree_sig(r / ".agents"),
    )
    return tuple(_stat_sig(p) for p in probe_paths) + nested_sigs


def _static_cache_key(tree: OrganonTree, r: pathlib.Path) -> Tuple[str, str, str, bool]:
    home_str = str(_effective_home(tree))
    mp_str = str(tree.mounts_path.resolve()) if tree.mounts_path else ""
    return (str(r), home_str, mp_str, bool(tree.include_global_mounts))


def invalidate_ui_static_cache(root: Optional[pathlib.Path] = None) -> None:
    with _STATIC_CACHE_LOCK:
        if root is None:
            _STATIC_CACHE.clear()
            return
        r_str = str(root.resolve())
        for k in [key for key in _STATIC_CACHE if key[0] == r_str]:
            _STATIC_CACHE.pop(k, None)


def _classify_leaf_scope(lf: LeafNode, r_resolved: pathlib.Path) -> Tuple[str, bool]:
    if lf.uri.startswith(("doc://mount/", "rule://mount/", "skill://mount/", "memory://mount/")):
        return ("mount", False)
    if lf.uri.startswith(("rule://global/", "rule://host/")):
        return ("global", False)
    if lf.branch in ("doc", "rule"):
        return ("repo", True)
    if lf.branch in ("mcp", "memory"):
        return ("global", True)
    if lf.path:
        cand = pathlib.Path(lf.path)
        if not cand.is_absolute():
            return ("repo", True)
        try:
            cand.resolve().relative_to(r_resolved)
            return ("repo", True)
        except (ValueError, OSError):
            return ("global", False)
    return ("global", False)


def _leaf_mtime_for_root(lf: LeafNode, r: pathlib.Path) -> float:
    if not lf.path:
        return 0.0
    cand = pathlib.Path(lf.path)
    if not cand.is_absolute():
        cand = r / lf.path
    try:
        return round(cand.stat().st_mtime, 2)
    except OSError:
        return 0.0


def _build_static_root_data(tree: OrganonTree, r: pathlib.Path, fs_sig: Tuple[Any, ...]) -> _StaticRootSnapshot:
    leaves: List[LeafNode] = []
    branches: Dict[str, int] = {}
    for br_name, prov in tree.providers.items():
        br_leaves = prov.list_leaves(r)  # type: ignore[attr-defined]
        branches[br_name] = len(br_leaves)
        leaves.extend(br_leaves)
    by_uri: Dict[str, LeafNode] = {lf.uri: lf for lf in leaves}
    mounts = load_mounts(
        root=r,
        home=tree.home,
        mounts_path=tree.mounts_path,
        include_global=tree.include_global_mounts,
    )
    total_vault_bytes = _estimate_total_vault_bytes(tree, r, leaves)

    retro_candidates = iter_retro_candidates(
        r,
        home=tree.home,
        mounts_path=tree.mounts_path,
        include_global_mounts=tree.include_global_mounts,
    )
    retro_map: Dict[str, Dict[str, Any]] = {}
    guarded_retros: List[Dict[str, str]] = []
    unguarded_retros: List[Dict[str, str]] = []
    for doc_uri, fp, txt in retro_candidates:
        title, guards, hazard = _extract_retro_summary(txt, fp.stem)
        try:
            r_mtime = round(fp.stat().st_mtime, 2)
        except OSError:
            r_mtime = 0.0
        retro_map[doc_uri] = {
            "uri": doc_uri,
            "short_name": _short_uri_label(doc_uri),
            "title": title,
            "hazard": hazard or title,
            "guards": guards,
            "mtime": r_mtime,
        }
        entry = {
            "uri": doc_uri,
            "title": title,
            "hazard": hazard,
            "guards": ", ".join(guards),
        }
        if GUARD_RE.findall(txt):
            guarded_retros.append(entry)
        else:
            unguarded_retros.append(entry)

    innate_pair_map: Dict[Tuple[str, str], Dict[str, Any]] = {}

    def _add_innate(s_u: str, t_u: str, kind: str, weight: float, reason: str) -> None:
        s_base = s_u.split("#", 1)[0] if s_u not in by_uri and s_u.split("#", 1)[0] in by_uri else s_u
        t_base = t_u.split("#", 1)[0] if t_u not in by_uri and t_u.split("#", 1)[0] in by_uri else t_u
        if s_base == t_base:
            return
        pair = (s_base, t_base) if s_base <= t_base else (t_base, s_base)
        prio = EDGE_PRIORITY.get(kind, 1)
        prev = innate_pair_map.get(pair)
        if prev is None or prio > EDGE_PRIORITY.get(prev["kind"], 0) or (prio == EDGE_PRIORITY.get(prev["kind"], 0) and weight > prev["weight"]):
            innate_pair_map[pair] = {
                "source": s_base,
                "target": t_base,
                "kind": kind,
                "weight": round(weight, 3),
                "reason": reason[:140],
            }

    innate_index = InnateSynapseIndex.from_leaves(leaves)

    doc_prov = tree.providers.get("doc")
    sampled = 0
    if doc_prov is not None and hasattr(doc_prov, "_iter_entries"):
        for rel_key, fp in doc_prov._iter_entries(r):  # type: ignore[attr-defined]
            if sampled >= 180:
                break
            sampled += 1
            src_uri = f"doc://{rel_key}"
            try:
                content = fp.read_text(encoding="utf-8", errors="replace")[:3500]
            except OSError:
                continue
            for ie in extract_innate_synapses(src_uri, content, leaves, index=innate_index):
                _add_innate(src_uri, ie.target_uri, "innate", ie.weight, ie.reason)
            for ab in retro_candidates[:40]:
                ab_uri, _, ab_txt = ab
                if ab_uri != src_uri and fp.name.lower() in ab_txt.lower():
                    _add_innate(src_uri, ab_uri, "antibody", 1.35, f"🛡️ {retro_map[ab_uri]['hazard']}")

    rule_prov = tree.providers.get("rule")
    if rule_prov is not None and hasattr(rule_prov, "_collect"):
        for _, (rnode, fp) in list(rule_prov._collect(r).items())[:60]:  # type: ignore[attr-defined]
            try:
                content = fp.read_text(encoding="utf-8", errors="replace")[:3500]
            except OSError:
                continue
            for ie in extract_innate_synapses(rnode.uri, content, leaves, index=innate_index):
                _add_innate(rnode.uri, ie.target_uri, "innate", ie.weight, ie.reason)

    skill_sampled = 0
    for lf in leaves:
        if lf.branch != "skill" or not lf.path or skill_sampled >= 60:
            continue
        sp = pathlib.Path(lf.path)
        if not sp.is_absolute():
            sp = r / lf.path
        if not sp.is_file():
            continue
        skill_sampled += 1
        try:
            content = sp.read_text(encoding="utf-8", errors="replace")[:2500]
        except OSError:
            continue
        for ie in extract_innate_synapses(lf.uri, content, leaves, index=innate_index):
            _add_innate(lf.uri, ie.target_uri, "innate", ie.weight, ie.reason)

    r_resolved = r.resolve()
    leaf_mtimes = {lf.uri: _leaf_mtime_for_root(lf, r) for lf in leaves}
    leaf_scopes = {lf.uri: _classify_leaf_scope(lf, r_resolved) for lf in leaves}
    roles = load_roles(r)
    reflex_gates = _auto_detect_reflex_gates(r, "verifier")
    amh_corr = list(amh_list_corrections(limit=30, home=tree.home)["items"])
    amh_bridge = amh_bridge_status(home=tree.home)

    return _StaticRootSnapshot(
        built_at=time.monotonic(),
        fs_sig=fs_sig,
        leaves=leaves,
        by_uri=by_uri,
        branches=branches,
        mounts_count=len(mounts),
        total_vault_bytes=total_vault_bytes,
        retro_map=retro_map,
        guarded_retros=guarded_retros,
        unguarded_retros=unguarded_retros,
        innate_edges=list(innate_pair_map.values()),
        leaf_mtimes=leaf_mtimes,
        leaf_scopes=leaf_scopes,
        roles=roles,
        reflex_gates=reflex_gates,
        amh_corrections=amh_corr,
        amh_bridge=amh_bridge,
    )


def _get_static_root_data(
    tree: OrganonTree,
    r: pathlib.Path,
    *,
    fresh: bool = False,
    ttl_sec: float = STATIC_CACHE_TTL_SEC,
) -> _StaticRootSnapshot:
    key = _static_cache_key(tree, r)
    fs_sig = _compute_root_fs_sig(tree, r)
    now_mono = time.monotonic()

    with _STATIC_CACHE_LOCK:
        cached = _STATIC_CACHE.get(key)
        if (
            not fresh
            and cached is not None
            and cached.fs_sig == fs_sig
            and (now_mono - cached.built_at) <= ttl_sec
        ):
            _STATIC_CACHE.move_to_end(key)
            return cached
        key_lock = _STATIC_KEY_LOCKS.setdefault(key, threading.Lock())

    # Single-flight build per root: concurrent SSE/snapshot bursts share one filesystem scan
    with key_lock:
        now_mono = time.monotonic()
        with _STATIC_CACHE_LOCK:
            cached = _STATIC_CACHE.get(key)
            if (
                not fresh
                and cached is not None
                and cached.fs_sig == fs_sig
                and (now_mono - cached.built_at) <= ttl_sec
            ):
                _STATIC_CACHE.move_to_end(key)
                return cached
        built = _build_static_root_data(tree, r, fs_sig)
        with _STATIC_CACHE_LOCK:
            _STATIC_CACHE[key] = built
            _STATIC_CACHE.move_to_end(key)
            while len(_STATIC_CACHE) > STATIC_CACHE_MAX_ROOTS:
                evicted_key, _ = _STATIC_CACHE.popitem(last=False)
                _STATIC_KEY_LOCKS.pop(evicted_key, None)
        return built


def _short_uri_label(uri: str) -> str:
    if "://" not in uri:
        return uri
    branch, rest = uri.split("://", 1)
    if rest.startswith("mount/"):
        rest = rest[len("mount/") :]
    elif rest.startswith("host/"):
        parts = rest.split("/")
        rest = "/".join(parts[1:]) if len(parts) > 1 else rest
    elif rest.startswith("global/"):
        rest = "global:" + rest[len("global/") :]
    for pref in ("docs/", "Docs/", ".agents/rules/", ".claude/rules/", ".cursor/rules/"):
        if rest.startswith(pref):
            rest = rest[len(pref) :]
            break
    if branch == "mcp":
        return f"mcp://{rest}"
    return rest


def _parse_antibody_reason(reason: str) -> Tuple[str, List[str]]:
    cleaned = reason.replace("🛡️", "").strip()
    parts = [p.strip() for p in cleaned.split("|")]
    guards: List[str] = []
    hazard_bits: List[str] = []
    for p in parts:
        if p.lower().startswith("guard:"):
            g_str = p.split(":", 1)[1].strip()
            if g_str and g_str != "retro-backfill":
                guards.extend([x.strip() for x in g_str.split(",") if x.strip()])
        else:
            hazard_bits.append(p)
    hazard = " — ".join(hazard_bits) if hazard_bits else cleaned
    return hazard[:320], guards


def _estimate_total_vault_bytes(tree: OrganonTree, root: pathlib.Path, leaves: List[LeafNode]) -> int:
    seen_paths: Set[str] = set()
    total = 0
    doc_prov = tree.providers.get("doc")
    if doc_prov is not None and hasattr(doc_prov, "_iter_entries"):
        for _, fp in doc_prov._iter_entries(root):  # type: ignore[attr-defined]
            sp = str(fp)
            if sp not in seen_paths:
                seen_paths.add(sp)
                try:
                    total += fp.stat().st_size
                except OSError:
                    pass
    for lf in leaves:
        if lf.path:
            cand = pathlib.Path(lf.path)
            if not cand.is_absolute():
                cand = root / lf.path
            sp = str(cand)
            if sp not in seen_paths and cand.is_file():
                seen_paths.add(sp)
                try:
                    total += cand.stat().st_size
                except OSError:
                    pass
        elif lf.branch == "mcp":
            total += 2400
    return max(total, 4096)


def _effective_home(tree: OrganonTree) -> pathlib.Path:
    return (tree.home or pathlib.Path.home()).resolve()


def build_flow_for_uri(
    tree: OrganonTree,
    uri: str,
    root: pathlib.Path,
    total_vault_bytes: int,
    total_leaves: int,
    by_uri: Dict[str, LeafNode],
    mode: str = "inspect",
    event_row: Optional[Dict[str, Any]] = None,
    reflex_gates: Optional[List[str]] = None,
    activation_result: Optional[Tuple[Optional[LeafNode], str, List[Any]]] = None,
) -> Optional[Dict[str, Any]]:
    if reflex_gates is None:
        reflex_gates = _auto_detect_reflex_gates(root, "verifier")

    ev_kind = "inspect"
    src_root_str = str(root)
    if event_row is not None:
        ev_payload = event_row.get("payload") or {}
        src_uri = str(event_row["uri"])
        src_leaf = by_uri.get(src_uri) or by_uri.get(src_uri.split("#", 1)[0])
        active_bytes = int(event_row.get("bytes_read") or 512)
        lines_read = int(event_row.get("lines_read") or 20)
        raw_recalled = list(ev_payload.get("recalled") or [])
        raw_ab = list(ev_payload.get("antibodies") or [])
        retrieval_trace = list(ev_payload.get("retrieval_trace") or [])
        snippet = str(ev_payload.get("snippet") or "")
        subtitle = str(ev_payload.get("summary") or (src_leaf.summary if src_leaf else ""))
        ts = float(event_row.get("ts") or time.time())
        session_id = str(event_row.get("session_id") or "live")
        ev_kind = str(event_row.get("kind") or "activate")
        raw_ev_root = str(event_row.get("root") or "").strip()
        if raw_ev_root:
            try:
                cand_r = pathlib.Path(raw_ev_root).resolve()
                if cand_r.is_dir() and cand_r != cand_r.parent:
                    src_root_str = str(cand_r)
            except OSError:
                pass
    else:
        ev_kind = mode
        if activation_result is not None:
            node, rendered, edges = activation_result
        else:
            node, rendered, edges = tree.activate(uri, root=root, record_hebbian=False)
        if node is None:
            return None
        src_uri = node.uri
        raw_lines = rendered.splitlines()
        body_lines = []
        for ln in raw_lines:
            if ln.strip() == "---" or ln.startswith("[⚡") or ln.startswith("[🛡️"):
                break
            body_lines.append(ln)
        body_txt = "\n".join(body_lines)
        active_bytes = len(body_txt.encode("utf-8"))
        lines_read = len(body_lines)
        snippet_lines = [
            ln.strip()
            for ln in body_lines[1:]
            if ln.strip() and not ln.strip().startswith("Path:")
        ][:4]
        snippet = "\n".join(snippet_lines)[:260]
        subtitle = node.summary
        ts = time.time()
        session_id = mode
        raw_recalled = [
            {
                "uri": e.target_uri,
                "kind": e.kind,
                "weight": e.weight,
                "coactivations": e.coactivations,
                "reason": e.reason,
            }
            for e in edges
            if e.kind != "antibody"
        ]
        raw_ab = [
            {
                "uri": e.target_uri,
                "weight": e.weight,
                "reason": e.reason,
            }
            for e in edges
            if e.kind == "antibody"
        ]
        retrieval_trace = [
            {
                "uri": e.target_uri,
                "channel": e.kind,
                "weight": e.weight,
                "reason": e.reason,
            }
            for e in edges[:6]
        ]

    recalled_cards: List[Dict[str, Any]] = []
    for item in raw_recalled[:6]:
        if isinstance(item, str):
            t_uri = item.strip()
            item_dict: Dict[str, Any] = {"uri": t_uri}
        elif isinstance(item, dict):
            t_uri = str(item.get("uri") or "").strip()
            item_dict = item
        else:
            continue
        if not t_uri:
            continue
        lf = by_uri.get(t_uri) or by_uri.get(t_uri.split("#", 1)[0])
        br = t_uri.split("://", 1)[0] if "://" in t_uri else "doc"
        recalled_cards.append(
            {
                "uri": t_uri,
                "short_name": _short_uri_label(t_uri),
                "branch": br,
                "kind": str(item_dict.get("kind") or "innate"),
                "coactivations": int(item_dict.get("coactivations") or 0),
                "weight": float(item_dict.get("weight") or 0.7),
                "reason": str(item_dict.get("reason") or ""),
                "summary": _clean_excerpt(lf.summary if lf else str(item_dict.get("reason") or ""), 280),
            }
        )

    shield_cards: List[Dict[str, Any]] = []
    ab_guards: List[str] = []
    for ab in raw_ab[:6]:
        if isinstance(ab, str):
            a_uri = ab.strip()
            ab_dict: Dict[str, Any] = {"uri": a_uri}
        elif isinstance(ab, dict):
            a_uri = str(ab.get("uri") or "").strip()
            ab_dict = ab
        else:
            continue
        if not a_uri:
            continue
        hazard, guards = _parse_antibody_reason(str(ab_dict.get("reason") or ""))
        for g in guards:
            if g not in ab_guards:
                ab_guards.append(g)
        shield_cards.append(
            {
                "uri": a_uri,
                "short_name": _short_uri_label(a_uri),
                "hazard": hazard,
                "guards": guards,
                "weight": float(ab_dict.get("weight") or 1.2),
            }
        )

    gate_cards: List[Dict[str, str]] = []
    for g in ab_guards:
        gate_cards.append({"cmd": g, "origin": "antibody"})
    for rg in reflex_gates:
        if rg not in ab_guards and len(gate_cards) < 3:
            gate_cards.append({"cmd": rg, "origin": "reflex"})

    eff_total = max(total_vault_bytes, active_bytes)
    saved_pct = round(max(0.0, 100.0 * (1.0 - active_bytes / eff_total)), 1) if eff_total > 0 else 0.0

    src_root_path = pathlib.Path(src_root_str)
    home_resolved = _effective_home(tree)
    try:
        is_home_src = src_root_path.resolve() == home_resolved
    except OSError:
        is_home_src = False
    root_name = "~ (Global)" if is_home_src else (src_root_path.name or src_root_str)

    return {
        "mode": mode,
        "event_kind": ev_kind,
        "repeat_count": 1,
        "ts": ts,
        "session_id": session_id,
        "source_root": src_root_str,
        "root_name": root_name,
        "source": {
            "uri": src_uri,
            "short_name": _short_uri_label(src_uri),
            "branch": src_uri.split("://", 1)[0] if "://" in src_uri else "doc",
            "subtitle": _clean_excerpt(subtitle, 280),
            "lines_read": lines_read,
            "bytes_read": active_bytes,
            "snippet": snippet,
        },
        "recalled": recalled_cards,
        "shields": shield_cards,
        "gates": gate_cards,
        "retrieval_trace": retrieval_trace[:6],
        "metrics": {
            "active_bytes": active_bytes,
            "total_bytes": eff_total,
            "saved_pct": saved_pct,
            "loaded_count": 1 + len(recalled_cards) + len(shield_cards),
            "total_leaves": total_leaves,
        },
    }


def build_replay_timeline(
    tree: OrganonTree,
    root: Optional[str | pathlib.Path] = None,
    minutes: float = 30.0,
    limit: int = 300,
    session: str = "",
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Return real recorded activation events in chronological order for firing replay."""
    r = tree.resolve_root(root)
    syn = tree.synapses_for_root(r)
    now_ts = float(now if now is not None else time.time())
    clamped_limit = max(1, min(int(limit), 1000))
    clamped_minutes = max(0.0, min(float(minutes), 60.0 * 24.0 * 30.0))
    session_filter = session.strip().lower()

    with syn.read_session():
        if clamped_minutes > 0:
            since_ts = now_ts - clamped_minutes * 60.0
            telem_rows = syn.telemetry_events_since(since_ts=since_ts, kind="activate", limit=clamped_limit)
            act_rows = syn.activations_since(since_ts=since_ts, limit=clamped_limit)
            all_telem_cnt = len(
                [ev for ev in syn.recent_telemetry_events(limit=clamped_limit) if ev.get("kind") == "activate"]
            )
            all_act_cnt = len(syn.activations_since(since_ts=0.0, limit=clamped_limit))
        else:
            since_ts = 0.0
            recent = [
                ev
                for ev in syn.recent_telemetry_events(limit=clamped_limit)
                if ev.get("kind") == "activate"
            ]
            telem_rows = sorted(recent, key=lambda e: (float(e.get("ts") or 0.0), int(e.get("id") or 0)))
            act_rows = syn.activations_since(since_ts=0.0, limit=clamped_limit)
            all_telem_cnt = len(telem_rows)
            all_act_cnt = len(act_rows)

    # Merge raw activations not already represented by a richer telemetry_event (within 2s)
    rows: List[Dict[str, Any]] = list(telem_rows)
    for ar in act_rows:
        ar_uri = str(ar.get("uri") or "")
        ar_ts = float(ar.get("ts") or 0.0)
        ar_sid = str(ar.get("session_id") or "")
        if any(
            str(tr.get("uri") or "") == ar_uri
            and str(tr.get("session_id") or "") == ar_sid
            and abs(float(tr.get("ts") or 0.0) - ar_ts) <= 2.0
            for tr in telem_rows
        ):
            continue
        rows.append(ar)
    rows.sort(key=lambda e: (float(e.get("ts") or 0.0), int(e.get("id") or 0)))
    if len(rows) > clamped_limit:
        rows = rows[-clamped_limit:]

    events: List[Dict[str, Any]] = []
    sessions: List[str] = []
    seen_sessions: Set[str] = set()
    for ev in rows:
        payload = ev.get("payload") or {}
        src_uri = str(ev.get("uri") or "")
        branch = src_uri.split("://", 1)[0] if "://" in src_uri else "doc"
        sid = str(ev.get("session_id") or "live")
        sid_prefix = sid.split(":", 1)[0]
        if sid_prefix not in seen_sessions:
            seen_sessions.add(sid_prefix)
            sessions.append(sid_prefix)
        if session_filter and not (sid.lower() == session_filter or sid_prefix.lower() == session_filter):
            continue

        recalled_out = [
            {
                "uri": str(item.get("uri") or ""),
                "short_name": _short_uri_label(str(item.get("uri") or "")),
                "kind": str(item.get("kind") or "innate"),
            }
            for item in (payload.get("recalled") or [])
            if item.get("uri")
        ]
        shields_out = [
            {
                "uri": str(item.get("uri") or ""),
                "short_name": _short_uri_label(str(item.get("uri") or "")),
            }
            for item in (payload.get("antibodies") or [])
            if item.get("uri")
        ]
        events.append(
            {
                "id": int(ev.get("id") or 0),
                "ts": float(ev.get("ts") or now_ts),
                "session_id": sid,
                "uri": src_uri,
                "short_name": _short_uri_label(src_uri),
                "branch": branch,
                "title": str(payload.get("title") or _short_uri_label(src_uri))[:140],
                "bytes_read": int(ev.get("bytes_read") or 0),
                "lines_read": int(ev.get("lines_read") or 0),
                "recalled": recalled_out[:8],
                "shields": shields_out[:4],
            }
        )

    span_seconds = round(events[-1]["ts"] - events[0]["ts"], 2) if len(events) >= 2 else 0.0
    total_all_recorded = max(all_telem_cnt, all_act_cnt, len(events))
    return {
        "window_minutes": clamped_minutes,
        "since_ts": since_ts,
        "now_ts": now_ts,
        "session_filter": session.strip(),
        "total_count": len(events),
        "total_recorded": total_all_recorded,
        "span_seconds": span_seconds,
        "sessions": sessions,
        "events": events,
    }


_UI_WORKSPACES_LOCK = threading.Lock()
_UI_WORKSPACES_MAX = 32


def _ui_allowed_roots_path(home: pathlib.Path) -> pathlib.Path:
    return home / ".config" / "organon" / "ui_workspaces.json"


def _load_registered_ui_workspaces(home: pathlib.Path) -> List[pathlib.Path]:
    path = _ui_allowed_roots_path(home)
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    out: List[pathlib.Path] = []
    seen: Set[str] = set()
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            continue
        try:
            rp = pathlib.Path(item).expanduser().resolve()
        except (OSError, ValueError):
            continue
        sp = str(rp)
        if rp == rp.parent or sp in seen or not rp.is_dir():
            continue
        seen.add(sp)
        out.append(rp)
    return out


def register_ui_workspace(
    root: str | pathlib.Path,
    *,
    home: Optional[pathlib.Path] = None,
) -> pathlib.Path:
    """Persist a CLI-opened workspace root to the local UI allowlist."""
    resolved = OrganonTree.resolve_root(root)
    eff_home = (home or pathlib.Path.home()).resolve()
    path = _ui_allowed_roots_path(eff_home)
    with _UI_WORKSPACES_LOCK:
        existing = _load_registered_ui_workspaces(eff_home)
        ordered = [resolved] + [p for p in existing if p != resolved]
        trimmed = [str(p) for p in ordered[:_UI_WORKSPACES_MAX]]
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = path.with_suffix(".json.tmp")
            tmp_path.write_text(json.dumps(trimmed, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            tmp_path.replace(path)
        except OSError:
            pass
    return resolved


def _clean_excerpt(text: str, limit: int = 280) -> str:
    """Trim long text without slicing ASCII words mid-token so CSS line-clamp truncates cleanly."""
    clean = " ".join(str(text or "").split())
    if len(clean) <= limit:
        return clean
    cut = clean[:limit].rstrip()
    # Avoid chopping an ASCII word in half (e.g. "drafts fr")
    if limit < len(clean) and clean[limit].isalnum() and cut and cut[-1].isalnum():
        sp = cut.rfind(" ")
        if sp >= int(limit * 0.65):
            cut = cut[:sp].rstrip(" ,;:-")
    return cut + "…"


def list_known_workspaces(tree: OrganonTree, default_root: pathlib.Path) -> List[Dict[str, str]]:
    """Return selectable repository roots (current root + CLI-registered + recent telemetry roots)."""
    seen: Set[str] = set()
    entries: List[Tuple[pathlib.Path, str]] = []
    excluded_sys_dirs = {"/tmp", "/private/tmp", "/var", "/private/var"}
    home_resolved = _effective_home(tree)
    default_resolved = default_root.resolve() if default_root.exists() else default_root

    def _is_transient_scratch(rp: pathlib.Path) -> bool:
        if rp == default_resolved:
            return False
        parts = rp.parts
        for idx, part in enumerate(parts):
            if part == ".system_generated":
                return True
            if part == "brain" and idx + 2 < len(parts) and parts[idx + 2] == "scratch":
                return True
        sp = str(rp)
        if sp.startswith("/tmp/") or sp.startswith("/private/tmp/"):
            return True
        return False

    def _add(p: pathlib.Path) -> None:
        try:
            rp = p.resolve()
        except OSError:
            return
        sp = str(rp)
        # Never expose filesystem root (e.g. "/") or transient system/scratch directories
        if rp == rp.parent or sp in excluded_sys_dirs or _is_transient_scratch(rp):
            return
        if sp in seen or not rp.is_dir():
            return
        seen.add(sp)
        label = "~ (Global)" if rp == home_resolved else (rp.name or sp)
        entries.append((rp, label))

    _add(default_root)
    for reg_root in _load_registered_ui_workspaces(home_resolved):
        _add(reg_root)
    try:
        syn = tree.synapses_for_root(default_root)
        for ev in syn.recent_telemetry_events(limit=200):
            r_str = str(ev.get("root") or "").strip()
            if r_str:
                cand = pathlib.Path(r_str)
                if cand.is_dir():
                    _add(cand)
    except Exception:
        pass

    # Disambiguate duplicate directory basenames using parent/name
    name_counts: Dict[str, int] = {}
    for _, lbl in entries:
        name_counts[lbl] = name_counts.get(lbl, 0) + 1
    out: List[Dict[str, str]] = []
    for rp, lbl in entries:
        if name_counts.get(lbl, 0) > 1 and lbl != "~ (Global)" and rp.parent.name:
            lbl = f"{rp.parent.name}/{rp.name}"
        out.append({"root": str(rp), "name": lbl})
    return out[:12]


def build_ui_snapshot(
    tree: OrganonTree,
    root: Optional[str | pathlib.Path] = None,
    *,
    fresh: bool = False,
) -> Dict[str, Any]:
    r = tree.resolve_root(root)
    syn = tree.synapses_for_root(r)
    static = _get_static_root_data(tree, r, fresh=fresh)
    leaves = static.leaves
    by_uri = static.by_uri
    total_vault_bytes = static.total_vault_bytes
    retro_map = static.retro_map

    # Combine cached innate structural links + fresh persisted synapses from SQLite
    pair_map: Dict[Tuple[str, str], Dict[str, Any]] = {}

    def _merge_edge(
        s_u: str,
        t_u: str,
        kind: str,
        weight: float,
        coact: int,
        days_left: Optional[float],
        reason: str,
        distinct_sessions: int = 0,
        auto_promoted: bool = False,
    ) -> None:
        s_base = s_u.split("#", 1)[0] if s_u not in by_uri and s_u.split("#", 1)[0] in by_uri else s_u
        t_base = t_u.split("#", 1)[0] if t_u not in by_uri and t_u.split("#", 1)[0] in by_uri else t_u
        if s_base == t_base:
            return
        pair = (s_base, t_base) if s_base <= t_base else (t_base, s_base)
        base_kind = kind.split("+", 1)[0]
        prio = EDGE_PRIORITY.get(base_kind, 1)
        prev = pair_map.get(pair)
        if prev is None or prio > EDGE_PRIORITY.get(prev["kind"], 0) or (prio == EDGE_PRIORITY.get(prev["kind"], 0) and weight > prev["weight"]):
            pair_map[pair] = {
                "source": s_base,
                "target": t_base,
                "kind": base_kind,
                "weight": round(weight, 3),
                "coactivations": coact,
                "distinct_sessions": int(distinct_sessions or 0),
                "auto_promoted": bool(auto_promoted),
                "days_left": days_left,
                "reason": reason[:140],
            }

    for ie in static.innate_edges:
        pair_map[(ie["source"], ie["target"])] = {
            "source": ie["source"],
            "target": ie["target"],
            "kind": ie["kind"],
            "weight": ie["weight"],
            "coactivations": 0,
            "distinct_sessions": 0,
            "auto_promoted": False,
            "days_left": None,
            "reason": ie["reason"],
        }

    def _uri_in_current_workspace(uri: str) -> bool:
        u = str(uri or "").strip()
        if not u:
            return False
        if u.startswith(("doc://", "rule://")) and not u.startswith(
            ("doc://mount/", "rule://mount/", "rule://global/", "rule://host/")
        ):
            return u.split("#", 1)[0] in by_uri
        return True

    with syn.read_session():
        stored_edges = [
            row
            for row in syn.all_stored_edges()
            if _uri_in_current_workspace(str(row["source_uri"]))
            and _uri_in_current_workspace(str(row["target_uri"]))
        ]
        recent_telem_80 = syn.recent_telemetry_events(limit=80)
        recent_act_rows = syn.activations_since(since_ts=0.0, limit=80)
        act_counts_by_uri = syn.activation_counts_by_uri()
        promo_edges = [
            pe
            for pe in syn.top_hebbian_edges(min_coactivations=2, limit=6)
            if _uri_in_current_workspace(pe.source_uri)
            and _uri_in_current_workspace(pe.target_uri)
        ]
        if not promo_edges:
            promo_edges = [
                pe
                for pe in syn.top_hebbian_edges(min_coactivations=1, limit=4)
                if _uri_in_current_workspace(pe.source_uri)
                and _uri_in_current_workspace(pe.target_uri)
            ]
        recent_auto_promos = [
            ap
            for ap in syn.recent_auto_promotions(limit=8)
            if _uri_in_current_workspace(str(ap["source_uri"]))
            and _uri_in_current_workspace(str(ap["target_uri"]))
        ]

        active_antibodies: List[Dict[str, Any]] = []
        seen_ab_pairs: Set[Tuple[str, str]] = set()
        for row in stored_edges:
            if row["kind"] == "antibody":
                src_u = str(row["source_uri"])
                dst_u = str(row["target_uri"])
                if (src_u, dst_u) not in seen_ab_pairs:
                    seen_ab_pairs.add((src_u, dst_u))
                    hz, gds = _parse_antibody_reason(str(row.get("reason") or ""))
                    active_antibodies.append(
                        {
                            "id": f"{src_u}->{dst_u}",
                            "source_uri": src_u,
                            "target_uri": dst_u,
                            "source_short": _short_uri_label(src_u),
                            "target_short": _short_uri_label(dst_u),
                            "hazard": hz,
                            "guards": gds,
                            "reason": str(row.get("reason") or ""),
                            "weight": round(float(row.get("weight") or 1.3), 3),
                        }
                    )
            _merge_edge(
                row["source_uri"],
                row["target_uri"],
                row["kind"],
                row["weight"],
                row["coactivations"],
                row["days_left"],
                row["reason"],
                distinct_sessions=int(row.get("distinct_sessions") or 0),
                auto_promoted=bool(row.get("auto_promoted")),
            )

        edges_list = list(pair_map.values())

        # Compute per-URI degree, coactivations, and decay health
        degree_by_uri: Dict[str, int] = {}
        max_co_by_uri: Dict[str, int] = {}
        hebbian_days_by_uri: Dict[str, List[float]] = {}
        has_perm_edge: Set[str] = set()

        for e in edges_list:
            for u in (e["source"], e["target"]):
                degree_by_uri[u] = degree_by_uri.get(u, 0) + 1
                max_co_by_uri[u] = max(max_co_by_uri.get(u, 0), int(e["coactivations"]))
                if e["kind"] == "hebbian" and e["days_left"] is not None:
                    hebbian_days_by_uri.setdefault(u, []).append(float(e["days_left"]))
                else:
                    has_perm_edge.add(u)

        columns: Dict[str, List[Dict[str, Any]]] = {
            "docs": [],
            "rules": [],
            "skills": [],
            "shields": [],
            "mem_mcp": [],
        }
        seen_card_uris: Set[str] = set()

        def _card_status(u: str) -> Tuple[str, Optional[float]]:
            deg = degree_by_uri.get(u, 0)
            if deg == 0:
                return "orphan", None
            h_days = hebbian_days_by_uri.get(u)
            if h_days and u not in has_perm_edge:
                min_d = min(h_days)
                if min_d <= 4.5 or max_co_by_uri.get(u, 0) <= 1 and min_d <= 8.0:
                    return "fading", min_d
            return "active", (min(h_days) if h_days else None)

        recent_act_uris: Set[str] = set()
        for ev in recent_telem_80:
            u = str(ev.get("uri") or "").split("#", 1)[0]
            if u:
                recent_act_uris.add(u)
        for ar in recent_act_rows:
            u = str(ar.get("uri") or "").split("#", 1)[0]
            if u:
                recent_act_uris.add(u)

        for r_uri, r_info in retro_map.items():
            seen_card_uris.add(r_uri)
            st, d_left = _card_status(r_uri)
            eff_status = "active" if st == "orphan" and r_info["guards"] else st
            is_mount_retro = r_uri.startswith("doc://mount/")
            columns["shields"].append(
                {
                    "uri": r_uri,
                    "short_name": r_info["short_name"],
                    "title": r_info["title"],
                    "subtitle": _clean_excerpt(r_info["hazard"], 240),
                    "branch": "shield",
                    "status": eff_status,
                    "days_left": d_left,
                    "degree": degree_by_uri.get(r_uri, 0),
                    "coactivations": max_co_by_uri.get(r_uri, 0),
                    "activation_count": int(act_counts_by_uri.get(r_uri, 0)),
                    "guards": r_info["guards"],
                    "mtime": r_info["mtime"],
                    "scope": "mount" if is_mount_retro else "repo",
                    "repo_local": not is_mount_retro,
                    "recently_active": r_uri in recent_act_uris,
                }
            )

        for lf in leaves:
            if lf.uri in seen_card_uris:
                continue
            seen_card_uris.add(lf.uri)
            st, d_left = _card_status(lf.uri)
            col_key = (
                "docs" if lf.branch == "doc"
                else "rules" if lf.branch == "rule"
                else "skills" if lf.branch == "skill"
                else "mem_mcp"
            )
            scope, repo_local = static.leaf_scopes.get(lf.uri, ("global", False))
            columns[col_key].append(
                {
                    "uri": lf.uri,
                    "short_name": _short_uri_label(lf.uri),
                    "title": lf.title,
                    "subtitle": _clean_excerpt(lf.summary, 240),
                    "branch": lf.branch,
                    "status": st,
                    "days_left": d_left,
                    "degree": degree_by_uri.get(lf.uri, 0),
                    "coactivations": max_co_by_uri.get(lf.uri, 0),
                    "activation_count": int(act_counts_by_uri.get(lf.uri, 0)),
                    "guards": [],
                    "mtime": static.leaf_mtimes.get(lf.uri, 0.0),
                    "scope": scope,
                    "repo_local": repo_local,
                    "recently_active": lf.uri in recent_act_uris,
                }
            )

        # Also ensure any persisted antibody target not in retro_map appears in shields
        for e in edges_list:
            if e["kind"] == "antibody":
                for cand_u in (e["target"], e["source"]):
                    if cand_u not in seen_card_uris:
                        seen_card_uris.add(cand_u)
                        hz, gds = _parse_antibody_reason(e["reason"])
                        columns["shields"].append(
                            {
                                "uri": cand_u,
                                "short_name": _short_uri_label(cand_u),
                                "title": _short_uri_label(cand_u),
                                "subtitle": _clean_excerpt(hz, 240),
                                "branch": "shield",
                                "status": "active",
                                "days_left": None,
                                "degree": degree_by_uri.get(cand_u, 1),
                                "coactivations": 0,
                                "activation_count": int(act_counts_by_uri.get(cand_u, 0)),
                                "guards": gds,
                                "mtime": 0.0,
                                "scope": "global",
                                "repo_local": False,
                                "recently_active": cand_u in recent_act_uris,
                            }
                        )

        for col_items in columns.values():
            col_items.sort(
                key=lambda c: (
                    -int(c["degree"]),
                    -int(c["activation_count"]),
                    -int(c["coactivations"]),
                    str(c["short_name"]),
                )
            )

        all_cards = [c for lst in columns.values() for c in lst]
        health_counts = {
            "total": len(all_cards),
            "active": sum(1 for c in all_cards if c["status"] == "active"),
            "fading": sum(1 for c in all_cards if c["status"] == "fading"),
            "orphan": sum(1 for c in all_cards if c["status"] == "orphan"),
        }

        # Build Live Flow from recent telemetry events (activate + recall + checkpoint), collapsing consecutive duplicates
        recent_rows = recent_telem_80[:40]
        live_events: List[Dict[str, Any]] = []
        for ev in recent_rows:
            ev_kind = str(ev.get("kind") or "")
            if ev_kind not in ("activate", "recall", "checkpoint"):
                continue
            ev_uri = str(ev.get("uri") or "")
            ev_sess = str(ev.get("session_id") or "live")
            if (
                live_events
                and live_events[-1]["source"]["uri"] == ev_uri
                and live_events[-1]["session_id"] == ev_sess
                and live_events[-1]["event_kind"] == ev_kind
            ):
                live_events[-1]["repeat_count"] = int(live_events[-1].get("repeat_count") or 1) + 1
                continue
            flow_obj = build_flow_for_uri(
                tree,
                ev_uri,
                r,
                total_vault_bytes,
                len(all_cards),
                by_uri,
                mode="live",
                event_row=ev,
                reflex_gates=static.reflex_gates,
            )
            if flow_obj is not None:
                live_events.append(flow_obj)
                if len(live_events) >= 30:
                    break

        active_flow: Optional[Dict[str, Any]] = live_events[0] if live_events else None
        if active_flow is None:
            seed_candidates = columns["docs"] + columns["rules"] + columns["skills"]
            if seed_candidates:
                active_flow = build_flow_for_uri(
                    tree,
                    seed_candidates[0]["uri"],
                    r,
                    total_vault_bytes,
                    len(all_cards),
                    by_uri,
                    mode="preview",
                    reflex_gates=static.reflex_gates,
                )

    # Distill & Governance view (static retros/AMH + fresh SQLite promotions)
    guarded_retros = static.guarded_retros
    unguarded_retros = static.unguarded_retros
    amh_corr = static.amh_corrections

    promotions = [
        {
            "source_uri": pe.source_uri,
            "target_uri": pe.target_uri,
            "source_short": _short_uri_label(pe.source_uri),
            "target_short": _short_uri_label(pe.target_uri),
            "coactivations": pe.coactivations,
            "distinct_sessions": pe.distinct_sessions,
            "weight": pe.weight,
            "auto_eligible": (
                not is_auto_promote_excluded(pe.source_uri)
                and not is_auto_promote_excluded(pe.target_uri)
            ),
            "min_coactivations": AUTO_PROMOTE_MIN_COACTIVATIONS,
            "min_sessions": AUTO_PROMOTE_MIN_SESSIONS,
        }
        for pe in promo_edges
    ]
    auto_promoted_rows = [
        {
            "source_uri": ap["source_uri"],
            "target_uri": ap["target_uri"],
            "source_short": _short_uri_label(str(ap["source_uri"])),
            "target_short": _short_uri_label(str(ap["target_uri"])),
            "coactivations": int(ap["coactivations"]),
            "distinct_sessions": int(ap["distinct_sessions"]),
            "weight": float(ap["weight"]),
            "reason": str(ap["reason"]),
            "auto_promoted_at": float(ap["auto_promoted_at"]),
        }
        for ap in recent_auto_promos
    ]

    roles = static.roles
    reflex_gates = static.reflex_gates
    default_autonomy = AutonomyPolicy()

    default_selected_uri = (
        active_flow["source"]["uri"].split("#", 1)[0]
        if active_flow and active_flow["source"]["uri"].split("#", 1)[0] in seen_card_uris
        else (columns["docs"][0]["uri"] if columns["docs"] else (all_cards[0]["uri"] if all_cards else ""))
    )

    covered_retro_targets = {ab["target_uri"] for ab in active_antibodies}
    uncovered_retro_shields = sum(1 for r_u in retro_map if r_u not in covered_retro_targets)
    shields_total_count = len(active_antibodies) + uncovered_retro_shields

    return {
        "meta": {
            "version": __version__,
            "ui_build_id": _current_ui_build_id(),
            "root": str(r),
            "repo_name": r.name,
            "is_home_root": r.resolve() == _effective_home(tree),
            "total_leaves": len(all_cards),
            "total_vault_bytes": total_vault_bytes,
            "mounts": static.mounts_count,
            "synapse_edges": len(stored_edges),
            "probe_isolated": syn is not tree.synapses,
            "branches": static.branches,
            "amh_bridge": static.amh_bridge,
        },
        "live_flow": {
            "active": active_flow,
            "recent": live_events,
        },
        "knowledge_map": {
            "default_selected_uri": default_selected_uri,
            "columns": columns,
            "antibodies": active_antibodies,
            "edges": edges_list,
            "counts": health_counts,
            "shields_total": shields_total_count,
        },
        "distill": {
            "ladder": {
                "raw_turns": len(recent_rows) + len(amh_corr),
                "docs_count": len(columns["docs"]) + len(columns["shields"]),
                "skills_count": len(columns["skills"]),
                "guarded_retros_count": len(guarded_retros),
                "rules_count": len(columns["rules"]),
                "shields_count": shields_total_count,
                "roles_count": len(roles),
            },
            "antibodies": active_antibodies,
            "promotions": promotions,
            "auto_promoted": auto_promoted_rows,
            "auto_promote_policy": {
                "min_coactivations": AUTO_PROMOTE_MIN_COACTIVATIONS,
                "min_sessions": AUTO_PROMOTE_MIN_SESSIONS,
            },
            "amh_bridge": static.amh_bridge,
            "amh_corrections": amh_corr[:15],
            "retros": {
                "guarded_count": len(guarded_retros),
                "unguarded_count": len(unguarded_retros),
                "unguarded": unguarded_retros[:12],
                "guarded": guarded_retros[:8],
            },
            "governance": {
                "reflex_gates": reflex_gates,
                "roles": [
                    {
                        "name": prof.name,
                        "title": prof.title,
                        "authority": prof.authority,
                        "separation": prof.separation_of_powers,
                    }
                    for prof in roles.values()
                ],
                "sleep_policy": {
                    "on_ambiguity": default_autonomy.on_ambiguity,
                    "on_failure": default_autonomy.on_failure,
                    "on_blocked": default_autonomy.on_blocked,
                },
            },
        },
    }


class _SSEBroadcaster:
    """Polls SQLite `PRAGMA data_version` on a separate read connection every 350ms when clients are attached.

    Skips table queries completely when `data_version` is unchanged and closes its connection
    immediately when zero browser tabs are open so SQLite WAL checkpoints are never starved.
    """

    POLL_INTERVAL_SEC = 0.35
    FS_POLL_EVERY_TICKS = 5  # ~1.75s when browser tabs are connected
    IDLE_WAL_CHECKPOINT_BYTES = 1024 * 1024  # 1 MiB

    def __init__(
        self,
        db_path: pathlib.Path,
        fs_poll_fn: Optional[Callable[[], Tuple[Any, ...]]] = None,
    ) -> None:
        self.db_path = db_path
        self._fs_poll_fn = fs_poll_fn
        self._lock = threading.Lock()
        self._clients: List[queue.Queue[str]] = []
        self._stop = threading.Event()
        self._seq = 0
        self._last_data_sig: Optional[Tuple[int, int, int, int, int, int]] = self._snapshot_data_sig_once()
        self._last_fs_sig: Optional[Tuple[Any, ...]] = None
        self._thread = threading.Thread(target=self._poll_loop, name="organon-ui-sse", daemon=True)
        self._thread.start()

    def client_count(self) -> int:
        with self._lock:
            return len(self._clients)

    def _read_data_sig(self, conn: sqlite3.Connection) -> Tuple[int, int, int, int, int, int]:
        max_tid = 0
        max_aid = 0
        syn_cnt = 0
        syn_co_sum = 0
        syn_last_fired = 0
        syn_last_inv = 0
        try:
            t_row = conn.execute("SELECT COALESCE(MAX(id), 0) FROM telemetry_events").fetchone()
            max_tid = int(t_row[0]) if t_row else 0
        except sqlite3.Error:
            pass
        try:
            a_row = conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM activations").fetchone()
            max_aid = int(a_row[0]) if a_row else 0
        except sqlite3.Error:
            pass
        try:
            s_row = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(coactivations), 0), "
                "COALESCE(MAX(CAST(last_fired_ts * 1000 AS INTEGER)), 0), "
                "COALESCE(MAX(CAST(invalid_at * 1000 AS INTEGER)), 0) "
                "FROM synapses"
            ).fetchone()
            if s_row:
                syn_cnt = int(s_row[0] or 0)
                syn_co_sum = int(s_row[1] or 0)
                syn_last_fired = int(s_row[2] or 0)
                syn_last_inv = int(s_row[3] or 0)
        except sqlite3.Error:
            pass
        return (max_tid, max_aid, syn_cnt, syn_co_sum, syn_last_fired, syn_last_inv)

    def _snapshot_data_sig_once(self) -> Optional[Tuple[int, int, int, int, int, int]]:
        if not self.db_path.is_file():
            return None
        try:
            with sqlite3.connect(str(self.db_path), timeout=2.0) as conn:
                return self._read_data_sig(conn)
        except sqlite3.Error:
            return None

    def _snapshot_fs_sig_once(self) -> Optional[Tuple[Any, ...]]:
        if self._fs_poll_fn is None:
            return None
        try:
            return self._fs_poll_fn()
        except Exception:
            return None

    def _maybe_passive_checkpoint_wal(self) -> None:
        wal_path = pathlib.Path(f"{self.db_path}-wal")
        try:
            if not wal_path.is_file() or wal_path.stat().st_size < self.IDLE_WAL_CHECKPOINT_BYTES:
                return
            with sqlite3.connect(str(self.db_path), timeout=1.0) as conn:
                conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
        except (sqlite3.Error, OSError):
            pass

    def subscribe(self) -> queue.Queue[str]:
        q: queue.Queue[str] = queue.Queue(maxsize=32)
        with self._lock:
            was_empty = not self._clients
            self._clients.append(q)
        if was_empty:
            sig = self._snapshot_data_sig_once()
            fs_sig = self._snapshot_fs_sig_once()
            with self._lock:
                if sig is not None:
                    self._last_data_sig = sig
                if fs_sig is not None:
                    self._last_fs_sig = fs_sig
        return q

    def unsubscribe(self, q: queue.Queue[str]) -> None:
        with self._lock:
            if q in self._clients:
                self._clients.remove(q)

    def notify_now(self, kind: str = "mutation") -> None:
        self._seq += 1
        msg = json.dumps({"seq": self._seq, "kind": kind, "ts": time.time()})
        with self._lock:
            targets = list(self._clients)
        for q in targets:
            try:
                q.put_nowait(msg)
            except queue.Full:
                pass

    def _poll_loop(self) -> None:
        conn: Optional[sqlite3.Connection] = None
        conn_dv: Optional[int] = None
        tick = 0
        try:
            while not self._stop.wait(self.POLL_INTERVAL_SEC):
                with self._lock:
                    has_clients = bool(self._clients)
                if not has_clients:
                    if conn is not None:
                        try:
                            conn.close()
                        except sqlite3.Error:
                            pass
                        conn = None
                        conn_dv = None
                        self._maybe_passive_checkpoint_wal()
                    tick = 0
                    continue

                tick += 1
                if self._fs_poll_fn is not None and tick % self.FS_POLL_EVERY_TICKS == 0:
                    fs_sig = self._snapshot_fs_sig_once()
                    if fs_sig is not None:
                        with self._lock:
                            prev_fs = self._last_fs_sig
                            self._last_fs_sig = fs_sig
                        if prev_fs is not None and fs_sig != prev_fs:
                            invalidate_ui_static_cache()
                            self.notify_now("fs_change")

                if not self.db_path.is_file():
                    continue
                try:
                    if conn is None:
                        conn = sqlite3.connect(str(self.db_path), timeout=2.0, check_same_thread=False)
                        conn.execute("PRAGMA busy_timeout=2000")
                        dv_row = conn.execute("PRAGMA data_version").fetchone()
                        conn_dv = int(dv_row[0]) if dv_row else 0
                        data_sig = self._read_data_sig(conn)
                        with self._lock:
                            prev = self._last_data_sig
                            self._last_data_sig = data_sig
                        if prev is not None and data_sig != prev:
                            self.notify_now("sqlite_change")
                        continue

                    dv_row = conn.execute("PRAGMA data_version").fetchone()
                    dv = int(dv_row[0]) if dv_row else 0
                    if dv == conn_dv:
                        # Zero writes from any other connection since last poll — skip all table queries
                        continue
                    conn_dv = dv
                    data_sig = self._read_data_sig(conn)
                    with self._lock:
                        prev = self._last_data_sig
                        self._last_data_sig = data_sig
                    if prev is not None and data_sig != prev:
                        self.notify_now("sqlite_change")
                except sqlite3.Error:
                    if conn is not None:
                        try:
                            conn.close()
                        except sqlite3.Error:
                            pass
                        conn = None
                        conn_dv = None
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=1.5)


_STATIC_ASSETS: Dict[str, str] = {
    "three.organon.min.js": "application/javascript; charset=utf-8",
}
_STATIC_ASSET_CACHE: Dict[str, Tuple[float, bytes, bytes]] = {}
_UI_HTML_CACHE: Optional[Tuple[Tuple[Tuple[str, int, int], ...], bytes, bytes, str]] = None
_UI_INCLUDE_RE = re.compile(
    r"^[ \t]*(?:/\*\s*@include\s+([^\s*]+)\s*\*/|//\s*@include\s+(\S+)|<!--\s*@include\s+(\S+)\s*-->)[ \t]*$",
    re.MULTILINE,
)


def _ui_assets_dir() -> pathlib.Path:
    return (pathlib.Path(__file__).resolve().parent / "ui_assets").resolve()


def _resolve_ui_include(assets_dir: pathlib.Path, rel_path: str) -> pathlib.Path:
    assets_root = assets_dir.resolve()
    candidate = (assets_root / rel_path).resolve()
    try:
        candidate.relative_to(assets_root)
    except ValueError as exc:
        raise ValueError(f"Unsafe UI asset include path: {rel_path}") from exc
    if not candidate.is_file():
        raise FileNotFoundError(f"Missing UI asset include: {rel_path}")
    return candidate


def _ui_html_fingerprint(assets_dir: pathlib.Path) -> Tuple[Tuple[str, int, int], ...]:
    files: List[pathlib.Path] = [assets_dir / "index.html"]
    for subdir in ("styles", "js"):
        d = assets_dir / subdir
        if d.is_dir():
            files.extend(sorted(p for p in d.iterdir() if p.is_file()))
    fp: List[Tuple[str, int, int]] = []
    for p in files:
        st = p.stat()
        fp.append((str(p.relative_to(assets_dir)), st.st_mtime_ns, st.st_size))
    return tuple(fp)


def _assemble_ui_html(assets_dir: pathlib.Path) -> bytes:
    template = (assets_dir / "index.html").read_text(encoding="utf-8")

    def _replace(match: re.Match[str]) -> str:
        rel = match.group(1) or match.group(2) or match.group(3) or ""
        inc_path = _resolve_ui_include(assets_dir, rel)
        return inc_path.read_text(encoding="utf-8")

    assembled = _UI_INCLUDE_RE.sub(_replace, template)
    return assembled.encode("utf-8")


def _load_ui_html_cached() -> Tuple[bytes, bytes]:
    global _UI_HTML_CACHE
    assets_dir = _ui_assets_dir()
    fingerprint = _ui_html_fingerprint(assets_dir)
    if _UI_HTML_CACHE is not None and _UI_HTML_CACHE[0] == fingerprint:
        return (_UI_HTML_CACHE[1], _UI_HTML_CACHE[2])
    raw = _assemble_ui_html(assets_dir)
    gz = gzip.compress(raw, compresslevel=6)
    h = hashlib.sha1()
    h.update(__version__.encode("utf-8"))
    h.update(b":")
    h.update(raw)
    build_id = h.hexdigest()[:12]
    _UI_HTML_CACHE = (fingerprint, raw, gz, build_id)
    return (raw, gz)


def _current_ui_build_id() -> str:
    try:
        _load_ui_html_cached()
        if _UI_HTML_CACHE is not None:
            return _UI_HTML_CACHE[3]
    except OSError:
        pass
    return hashlib.sha1(__version__.encode("utf-8")).hexdigest()[:12]


def _load_ui_html() -> bytes:
    raw, _ = _load_ui_html_cached()
    return raw


def _load_static_asset(name: str) -> Optional[Tuple[str, bytes, bytes]]:
    content_type = _STATIC_ASSETS.get(name)
    if content_type is None:
        return None
    asset_path = pathlib.Path(__file__).resolve().parent / "ui_assets" / name
    if not asset_path.is_file():
        return None
    mtime = asset_path.stat().st_mtime
    cached = _STATIC_ASSET_CACHE.get(name)
    if cached is not None and cached[0] == mtime:
        return (content_type, cached[1], cached[2])
    raw = asset_path.read_bytes()
    gz = gzip.compress(raw, compresslevel=6)
    _STATIC_ASSET_CACHE[name] = (mtime, raw, gz)
    return (content_type, raw, gz)


class OrganonUIHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: Tuple[str, int],
        tree: OrganonTree,
        default_root: pathlib.Path,
        bind_and_activate: bool = True,
        allowed_roots: Optional[Iterable[str | pathlib.Path]] = None,
    ) -> None:
        self.tree = tree
        self.default_root = default_root.resolve()
        self.allowed_roots: Set[pathlib.Path] = {self.default_root}
        if allowed_roots is not None:
            for extra in allowed_roots:
                self.register_allowed_root(extra)
        self.started_at = time.time()
        self.last_activity_at = self.started_at
        self._bound_tcp = False
        self._roots_lock = threading.Lock()
        self._active_roots: Set[pathlib.Path] = {self.default_root}
        syn = tree.synapses_for_root(self.default_root)
        self.broadcaster = _SSEBroadcaster(syn.db_path, fs_poll_fn=self._poll_active_roots_fs_sig)
        if bind_and_activate:
            try:
                super().__init__(server_address, _OrganonUIHandler, bind_and_activate=True)
                self._bound_tcp = True
            except Exception:
                sock = getattr(self, "socket", None)
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass
                self.broadcaster.close()
                raise
        else:
            self.server_address = server_address
            self.RequestHandlerClass = _OrganonUIHandler

    def track_active_root(self, root: pathlib.Path) -> None:
        resolved = root.resolve()
        with self._roots_lock:
            self._active_roots.add(resolved)

    def _poll_active_roots_fs_sig(self) -> Tuple[Any, ...]:
        with self._roots_lock:
            roots = sorted(self._active_roots, key=lambda p: str(p))[:4]
        return tuple((str(rt), _compute_root_fs_sig(self.tree, rt)) for rt in roots)

    def register_allowed_root(self, root: str | pathlib.Path) -> pathlib.Path:
        resolved = self.tree.resolve_root(root)
        self.allowed_roots.add(resolved)
        return resolved

    def is_root_allowed(self, candidate: pathlib.Path) -> bool:
        try:
            resolved = candidate.resolve()
        except (OSError, ValueError):
            return False
        if resolved == self.default_root or resolved in self.allowed_roots:
            return True
        if resolved in _load_registered_ui_workspaces(_effective_home(self.tree)):
            return True
        known = list_known_workspaces(self.tree, self.default_root)
        return str(resolved) in {w["root"] for w in known}

    def dispatch_socket(self, conn_sock: socket.socket) -> None:
        try:
            _OrganonUIHandler(conn_sock, ("local", 0), self)
        finally:
            try:
                conn_sock.close()
            except OSError:
                pass

    def server_close(self) -> None:
        self.broadcaster.close()
        if self._bound_tcp:
            super().server_close()


class _OrganonUIHandler(BaseHTTPRequestHandler):
    server: OrganonUIHTTPServer  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(self, payload: Dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        accept_enc = str(self.headers.get("Accept-Encoding") or "").lower()
        use_gzip = "gzip" in accept_enc and len(body) >= 1024
        out_bytes = gzip.compress(body, compresslevel=5) if use_gzip else body
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        if use_gzip:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(out_bytes)))
        self.end_headers()
        self.wfile.write(out_bytes)

    def _bound_port(self) -> int:
        return int(getattr(self.server, "server_port", self.server.server_address[1]))

    def _is_valid_loopback_host(self, raw_host: str) -> bool:
        value = raw_host.strip().lower()
        if not value:
            return False
        port_str: Optional[str] = None
        if value.startswith("["):
            end_bracket = value.find("]")
            if end_bracket == -1:
                return False
            host_part = value[: end_bracket + 1]
            rest = value[end_bracket + 1 :]
            if rest:
                if not rest.startswith(":"):
                    return False
                port_str = rest[1:]
        elif ":" in value:
            parts = value.split(":")
            if len(parts) != 2:
                return False
            host_part, port_str = parts[0], parts[1]
        else:
            host_part = value

        if host_part not in ("127.0.0.1", "localhost", "[::1]"):
            return False
        if port_str is not None and not port_str.isdigit():
            return False

        bound_port = self._bound_port()
        if bound_port in (0, 80):
            return port_str is None or port_str == "80"
        return port_str == str(bound_port)

    def _is_valid_origin(self, raw_origin: str) -> bool:
        origin = raw_origin.strip()
        if not origin:
            return False
        try:
            parsed = urllib.parse.urlsplit(origin)
        except ValueError:
            return False
        if parsed.scheme.lower() != "http":
            return False
        if parsed.path or parsed.query or parsed.fragment:
            return False
        if parsed.username is not None or parsed.password is not None:
            return False
        return self._is_valid_loopback_host(parsed.netloc)

    def _check_request_guards(self, *, require_json: bool = False) -> bool:
        host_header = self.headers.get("Host")
        if host_header is None or not self._is_valid_loopback_host(str(host_header)):
            self._send_json({"error": "Forbidden: invalid Host header"}, status=HTTPStatus.FORBIDDEN)
            return False

        origin_header = self.headers.get("Origin")
        if origin_header is not None and not self._is_valid_origin(str(origin_header)):
            self._send_json({"error": "Forbidden: cross-origin request"}, status=HTTPStatus.FORBIDDEN)
            return False

        fetch_site = self.headers.get("Sec-Fetch-Site")
        if fetch_site is not None and str(fetch_site).strip().lower() not in ("same-origin", "none"):
            self._send_json({"error": "Forbidden: cross-site request"}, status=HTTPStatus.FORBIDDEN)
            return False

        if require_json:
            raw_ct = str(self.headers.get("Content-Type") or "")
            media_type = raw_ct.split(";", 1)[0].strip().lower()
            if media_type != "application/json":
                self._send_json(
                    {"error": "Unsupported Media Type: Content-Type must be application/json"},
                    status=HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                )
                return False

        return True

    def _resolve_allowed_root(self, root_param: Any) -> Optional[pathlib.Path]:
        if root_param is None or root_param == "":
            return self.server.default_root
        if not isinstance(root_param, str):
            self._send_json({"error": "Forbidden: invalid workspace root"}, status=HTTPStatus.FORBIDDEN)
            return None
        try:
            candidate = self.server.tree.resolve_root(root_param)
        except (OSError, ValueError):
            self._send_json({"error": "Forbidden: invalid workspace root"}, status=HTTPStatus.FORBIDDEN)
            return None
        if not self.server.is_root_allowed(candidate):
            self._send_json({"error": "Forbidden: workspace root not in allowlist"}, status=HTTPStatus.FORBIDDEN)
            return None
        return candidate

    def _read_json_body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 1024 * 1024:
            return {}
        raw = self.rfile.read(length)
        try:
            obj = json.loads(raw.decode("utf-8", errors="replace"))
            return obj if isinstance(obj, dict) else {}
        except json.JSONDecodeError:
            return {}

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.server.last_activity_at = time.time()
        if not self._check_request_guards():
            return
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Allow", "GET, POST, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        self.server.last_activity_at = time.time()
        if not self._check_request_guards():
            return
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        root_param = qs.get("root", [None])[0]
        target_root = self._resolve_allowed_root(root_param)
        if target_root is None:
            return

        if parsed.path == "/api/health":
            with _STATIC_CACHE_LOCK:
                cache_entries = len(_STATIC_CACHE)
            self._send_json(
                {
                    "ok": True,
                    "service": "organon-ui",
                    "version": __version__,
                    "ui_build_id": _current_ui_build_id(),
                    "pid": os.getpid(),
                    "port": int(getattr(self.server, "server_port", self.server.server_address[1])),
                    "default_root": str(self.server.default_root),
                    "uptime_sec": round(max(0.0, time.time() - self.server.started_at), 1),
                    "sse_clients": self.server.broadcaster.client_count(),
                    "static_cache_entries": cache_entries,
                }
            )
            return

        if parsed.path in ("/", "/index.html"):
            try:
                raw_html, gz_html = _load_ui_html_cached()
            except OSError as exc:
                self._send_json({"error": f"UI asset missing: {exc}"}, status=500)
                return
            accept_enc = str(self.headers.get("Accept-Encoding") or "").lower()
            use_gzip = "gzip" in accept_enc
            payload_bytes = gz_html if use_gzip else raw_html
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Vary", "Accept-Encoding")
            if use_gzip:
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(payload_bytes)))
            self.end_headers()
            self.wfile.write(payload_bytes)
            return

        if parsed.path.startswith("/assets/"):
            asset_name = parsed.path[len("/assets/") :]
            loaded = _load_static_asset(asset_name)
            if loaded is None:
                self._send_json({"error": f"Asset not found: {parsed.path}"}, status=404)
                return
            ctype, raw_bytes, gz_bytes = loaded
            accept_enc = str(self.headers.get("Accept-Encoding") or "").lower()
            use_gzip = "gzip" in accept_enc
            payload_bytes = gz_bytes if use_gzip else raw_bytes
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "public, max-age=86400")
            self.send_header("Vary", "Accept-Encoding")
            if use_gzip:
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(payload_bytes)))
            self.end_headers()
            self.wfile.write(payload_bytes)
            return

        if parsed.path == "/api/snapshot":
            self.server.track_active_root(target_root)
            fresh_flag = str(qs.get("fresh", [""])[0]).lower() in ("1", "true", "yes")
            snap = build_ui_snapshot(self.server.tree, root=target_root, fresh=fresh_flag)
            self._send_json(snap)
            return

        if parsed.path == "/api/replay":
            raw_min = qs.get("minutes", ["30"])[0]
            raw_lim = qs.get("limit", ["300"])[0]
            raw_sess = qs.get("session", [""])[0]
            try:
                minutes_val = float(raw_min)
            except ValueError:
                minutes_val = 30.0
            try:
                limit_val = int(raw_lim)
            except ValueError:
                limit_val = 300
            payload = build_replay_timeline(
                self.server.tree,
                root=target_root,
                minutes=minutes_val,
                limit=limit_val,
                session=raw_sess,
            )
            self._send_json(payload)
            return

        if parsed.path == "/api/workspaces":
            self._send_json(
                {
                    "current_root": str(target_root),
                    "workspaces": list_known_workspaces(self.server.tree, self.server.default_root),
                }
            )
            return

        if parsed.path == "/api/inspect":
            uri = qs.get("uri", [""])[0]
            if not uri:
                self._send_json({"error": "Missing uri parameter"}, status=400)
                return
            static = _get_static_root_data(self.server.tree, target_root)
            node, rendered, edges = self.server.tree.activate(uri, root=target_root, record_hebbian=False)
            if node is None:
                self._send_json({"error": rendered}, status=404)
                return
            flow = build_flow_for_uri(
                self.server.tree,
                uri,
                target_root,
                static.total_vault_bytes,
                len(static.leaves),
                static.by_uri,
                mode="inspect",
                reflex_gates=static.reflex_gates,
                activation_result=(node, rendered, edges),
            )
            self._send_json({"uri": node.uri, "title": node.title, "rendered": rendered, "flow": flow})
            return

        if parsed.path == "/api/events":
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.close_connection = True

            sub_q = self.server.broadcaster.subscribe()
            try:
                self.wfile.write(b": connected\n\n")
                hello = json.dumps({"build_id": _current_ui_build_id(), "ts": time.time()})
                self.wfile.write(f"event: hello\ndata: {hello}\n\n".encode("utf-8"))
                self.wfile.flush()
                while True:
                    try:
                        data = sub_q.get(timeout=15.0)
                        frame = f"event: update\ndata: {data}\n\n".encode("utf-8")
                        self.wfile.write(frame)
                        self.wfile.flush()
                    except queue.Empty:
                        ping = json.dumps({"build_id": _current_ui_build_id(), "ts": time.time()})
                        self.wfile.write(f"event: ping\ndata: {ping}\n\n".encode("utf-8"))
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                self.server.broadcaster.unsubscribe(sub_q)
            return

        self._send_json({"error": f"Not found: {parsed.path}"}, status=404)

    def do_POST(self) -> None:  # noqa: N802
        self.server.last_activity_at = time.time()
        if not self._check_request_guards(require_json=True):
            return
        parsed = urllib.parse.urlparse(self.path)
        body = self._read_json_body()
        root_param = body.get("root")
        target_root = self._resolve_allowed_root(root_param)
        if target_root is None:
            return
        syn = self.server.tree.synapses_for_root(target_root)

        if parsed.path == "/api/prune":
            min_w = float(body.get("min_weight") if body.get("min_weight") is not None else 0.15)
            prune_orphans = bool(body.get("prune_orphans", True))
            stats = self.server.tree.prune_with_context(
                min_weight=min_w,
                prune_orphans=prune_orphans,
                root=target_root,
            )
            self.server.broadcaster.notify_now("prune")
            self._send_json({"status": "ok", "stats": stats})
            return

        if parsed.path == "/api/promote":
            src_u = str(body.get("source_uri") or "").strip()
            dst_u = str(body.get("target_uri") or "").strip()
            reason = str(body.get("reason") or "").strip() or "Promoted to permanent explicit synapse in Organon UI"
            if not src_u or not dst_u:
                self._send_json({"error": "source_uri and target_uri are required"}, status=400)
                return
            syn.connect(src_u, dst_u, reason=reason)
            self.server.broadcaster.notify_now("promote")
            self._send_json({"status": "ok", "source_uri": src_u, "target_uri": dst_u})
            return

        if parsed.path == "/api/antibody":
            src_u = str(body.get("source_uri") or "").strip()
            dst_u = str(body.get("target_uri") or "").strip()
            hazard = str(body.get("hazard") or "Historical pitfall registered via Organon UI").strip()
            guard = str(body.get("guard") or "").strip()
            sync_amh = bool(body.get("sync_amh", False))
            if not src_u or not dst_u:
                self._send_json({"error": "source_uri and target_uri are required"}, status=400)
                return
            syn.add_antibody(src_u, dst_u, hazard=hazard, guard=guard)
            amh_sync: Optional[Dict[str, Any]] = None
            if sync_amh:
                guard_part = f" | Guard: {guard}" if guard else ""
                amh_sync = amh_record(
                    f"[Organon Antibody] {src_u} -> {dst_u}: {hazard}{guard_part}",
                    kind="correction",
                    project=str(body.get("project") or target_root.name),
                    tags=["organon", "antibody"],
                    source="organon",
                    home=self.server.tree.home,
                )
                invalidate_ui_static_cache(target_root)
            self.server.broadcaster.notify_now("antibody")
            self._send_json(
                {
                    "status": "ok",
                    "source_uri": src_u,
                    "target_uri": dst_u,
                    "guard": guard,
                    "amh_sync": amh_sync,
                }
            )
            return

        if parsed.path == "/api/disconnect":
            src_u = str(body.get("source_uri") or "").strip()
            dst_u = str(body.get("target_uri") or "").strip()
            kind = str(body.get("kind") or "").strip() or None
            bidirectional = bool(body.get("bidirectional", False))
            reason = str(body.get("reason") or "Unbound via Organon UI").strip()
            if not src_u or not dst_u:
                self._send_json({"error": "source_uri and target_uri are required"}, status=400)
                return
            removed = syn.disconnect(
                src_u,
                dst_u,
                bidirectional=bidirectional,
                kind=kind,
                reason=reason,
            )
            self.server.broadcaster.notify_now("disconnect")
            self._send_json(
                {
                    "status": "ok",
                    "removed": removed,
                    "source_uri": src_u,
                    "target_uri": dst_u,
                    "kind": kind,
                }
            )
            return

        if parsed.path == "/api/amh/record":
            text = str(body.get("text") or "").strip()
            if not text:
                self._send_json({"error": "text is required"}, status=400)
                return
            kind = str(body.get("kind") or "correction").strip()
            project = str(body.get("project") or target_root.name).strip()
            raw_tags = body.get("tags")
            tags = (
                [str(t).strip() for t in raw_tags if str(t).strip()]
                if isinstance(raw_tags, list)
                else ["organon", "distill"]
            )
            res = amh_record(
                text,
                kind=kind,
                project=project,
                tags=tags,
                source=str(body.get("source") or "organon"),
                home=self.server.tree.home,
            )
            invalidate_ui_static_cache(target_root)
            status_code = 200 if res.get("ok") else 503
            self._send_json(res, status=status_code)
            return

        self._send_json({"error": f"Unknown endpoint: {parsed.path}"}, status=404)


def probe_running_ui(host: str, port: int, timeout: float = 0.4) -> Optional[Dict[str, Any]]:
    """Return health payload if an Organon UI server is already listening on `host:port`."""
    if port <= 0:
        return None
    conn: Optional[http.client.HTTPConnection] = None
    try:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
        conn.request("GET", "/api/health")
        resp = conn.getresponse()
        if resp.status != 200:
            return None
        raw = resp.read()
        data = json.loads(raw.decode("utf-8", errors="replace"))
        if isinstance(data, dict) and data.get("ok") is True and data.get("service") == "organon-ui":
            return data
    except (OSError, http.client.HTTPException, json.JSONDecodeError, ValueError):
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass
    return None


def _pick_bind_port(host: str, preferred_port: int) -> int:
    if preferred_port == 0:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind((host, 0))
            return int(s.getsockname()[1])
    for candidate in range(preferred_port, preferred_port + 15):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((host, candidate))
                return candidate
            except OSError:
                continue
    return preferred_port


def _ui_url_for_root(host: str, port: int, target_root: pathlib.Path, default_root: Optional[str] = None) -> str:
    base = f"http://{host}:{port}"
    if default_root and str(target_root) == str(default_root):
        return base
    return f"{base}/?root={urllib.parse.quote(str(target_root), safe='')}"


def run_ui_server(
    root: Optional[str | pathlib.Path] = None,
    port: int = 8765,
    open_browser: bool = True,
    tree: Optional[OrganonTree] = None,
    *,
    reuse_running: bool = True,
    strict_port: bool = False,
    idle_timeout: float = 0.0,
) -> int:
    resolved_root = OrganonTree.resolve_root(root)
    host = "127.0.0.1"

    if reuse_running and 0 < port <= 65535:
        running = probe_running_ui(host, port)
        if running is not None:
            register_ui_workspace(
                resolved_root,
                home=_effective_home(tree) if tree is not None else None,
            )
            target_url = _ui_url_for_root(host, port, resolved_root, running.get("default_root"))
            print(
                f"Organon UI already running at http://{host}:{port} "
                f"(pid={running.get('pid')}, uptime={running.get('uptime_sec')}s) — reusing for {resolved_root}"
            )
            if open_browser:
                webbrowser.open(target_url)
            else:
                print(f"URL: {target_url}")
            return 0

    engine = tree or OrganonTree()

    chosen_port = port
    try:
        chosen_port = port if strict_port else _pick_bind_port(host, port)
        srv = OrganonUIHTTPServer((host, chosen_port), engine, resolved_root)
    except (OSError, OverflowError, ValueError) as exc:
        print(f"Error: failed to bind Organon UI on {host}:{chosen_port}: {exc}", file=sys.stderr)
        return 1

    url = f"http://{host}:{srv.server_port}"
    print(f"Organon UI running at {url} (root: {resolved_root})", flush=True)
    if idle_timeout > 0:
        print(f"Auto-exit after {int(idle_timeout)}s idle with zero browser tabs.", flush=True)
    else:
        print("Press Ctrl+C to stop.", flush=True)

    stop_idle = threading.Event()
    if idle_timeout > 0:
        def _idle_watchdog() -> None:
            poll_step = max(1.0, min(10.0, idle_timeout / 4.0))
            while not stop_idle.wait(poll_step):
                if (
                    srv.broadcaster.client_count() == 0
                    and (time.time() - srv.last_activity_at) >= idle_timeout
                ):
                    print(f"\nOrganon UI idle for {int(idle_timeout)}s — shutting down.", flush=True)
                    threading.Thread(target=srv.shutdown, daemon=True).start()
                    return

        threading.Thread(target=_idle_watchdog, name="organon-ui-idle", daemon=True).start()

    prev_sigterm = None
    if threading.current_thread() is threading.main_thread() and hasattr(signal, "SIGTERM"):
        def _handle_sigterm(_signum: int, _frame: Any) -> None:
            threading.Thread(target=srv.shutdown, daemon=True).start()

        prev_sigterm = signal.signal(signal.SIGTERM, _handle_sigterm)

    if open_browser:
        threading.Timer(0.25, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Organon UI...", flush=True)
    finally:
        stop_idle.set()
        if prev_sigterm is not None:
            try:
                signal.signal(signal.SIGTERM, prev_sigterm)
            except ValueError:
                pass
        srv.server_close()
    return 0


def _resolve_service_program_args(
    *,
    port: int,
    root: pathlib.Path,
    idle_timeout: float = 0.0,
) -> List[str]:
    orgn_bin = shutil.which("orgn") or shutil.which("organon")
    if orgn_bin and pathlib.Path(orgn_bin).is_file():
        cmd = [str(pathlib.Path(orgn_bin)), "ui"]
    else:
        cmd = [sys.executable, "-m", "organon.cli", "ui"]
    cmd.extend(["--no-open", "--no-reuse", "--strict-port", "--port", str(int(port)), "--root", str(root)])
    if idle_timeout > 0:
        cmd.extend(["--idle-timeout", str(int(idle_timeout))])
    return cmd


def launchd_plist_path(home: Optional[pathlib.Path] = None) -> pathlib.Path:
    base = (home or pathlib.Path.home()).resolve()
    return base / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"


def build_launchd_plist(
    *,
    port: int = 8765,
    root: Optional[pathlib.Path] = None,
    idle_timeout: float = 0.0,
    home: Optional[pathlib.Path] = None,
    log_path: Optional[pathlib.Path] = None,
    program_args: Optional[List[str]] = None,
) -> bytes:
    home_dir = (home or pathlib.Path.home()).resolve()
    eff_root = (root or home_dir).resolve()
    eff_log = str(log_path or DEFAULT_UI_LOG_PATH)
    args = program_args or _resolve_service_program_args(port=port, root=eff_root, idle_timeout=idle_timeout)
    path_env = ":".join(
        [
            str(home_dir / ".local" / "bin"),
            "/opt/homebrew/bin",
            "/usr/local/bin",
            "/usr/bin",
            "/bin",
            "/usr/sbin",
            "/sbin",
        ]
    )
    payload: Dict[str, Any] = {
        "Label": LAUNCHD_LABEL,
        "ProgramArguments": args,
        "RunAtLoad": True,
        "KeepAlive": idle_timeout <= 0,
        "ThrottleInterval": 5,
        "ProcessType": "Standard",
        "WorkingDirectory": str(eff_root),
        "EnvironmentVariables": {
            "PATH": path_env,
            "HOME": str(home_dir),
            "PYTHONUNBUFFERED": "1",
        },
        "StandardOutPath": eff_log,
        "StandardErrorPath": eff_log,
    }
    return plistlib.dumps(payload, fmt=plistlib.FMT_XML, sort_keys=False)


def _run_launchctl(args: List[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["launchctl", *args],
        capture_output=True,
        text=True,
        check=False,
    )


def manage_ui_service(
    action: str,
    *,
    port: int = 8765,
    root: Optional[str | pathlib.Path] = None,
    idle_timeout: float = 0.0,
    home: Optional[pathlib.Path] = None,
    log_path: Optional[pathlib.Path] = None,
) -> Tuple[int, str]:
    """Install, uninstall, restart, or inspect the macOS LaunchAgent for `orgn ui`."""
    act = action.strip().lower()
    if act not in ("install", "uninstall", "status", "restart"):
        return 1, f"Unknown service action '{action}'. Expected: install | uninstall | status | restart."

    if sys.platform != "darwin":
        return (
            1,
            f"`orgn ui service {act}` currently automates macOS launchd only. "
            "On Linux/Windows, run `orgn ui --no-open --no-reuse --strict-port` under systemd or your supervisor.",
        )

    home_dir = (home or pathlib.Path.home()).resolve()
    plist_file = launchd_plist_path(home=home_dir)
    uid = os.getuid()
    domain = f"gui/{uid}"
    service_target = f"{domain}/{LAUNCHD_LABEL}"
    eff_log = log_path or DEFAULT_UI_LOG_PATH

    if act == "status":
        installed = plist_file.is_file()
        health = probe_running_ui("127.0.0.1", port)
        lines = [
            f"LaunchAgent plist : {plist_file} ({'installed' if installed else 'not installed'})",
            f"Log file          : {eff_log}",
        ]
        if health is not None:
            lines.append(
                f"Live server       : RUNNING http://127.0.0.1:{port} "
                f"(pid={health.get('pid')}, uptime={health.get('uptime_sec')}s, "
                f"sse_clients={health.get('sse_clients')}, root={health.get('default_root')})"
            )
        else:
            lines.append(f"Live server       : NOT REACHABLE on http://127.0.0.1:{port}")
        if eff_log.is_file():
            try:
                lines.append(f"Log size          : {eff_log.stat().st_size} bytes")
            except OSError:
                pass
        return 0, "\n".join(lines)

    if act == "uninstall":
        _run_launchctl(["bootout", domain, str(plist_file)])
        removed = False
        if plist_file.is_file():
            plist_file.unlink()
            removed = True
        return 0, (
            f"Uninstalled {LAUNCHD_LABEL} ({'removed ' + str(plist_file) if removed else 'plist was already absent'})."
        )

    if act == "restart":
        if not plist_file.is_file():
            return 1, f"Service plist not found at {plist_file}. Run `orgn ui service install` first."
        kick = _run_launchctl(["kickstart", "-k", service_target])
        if kick.returncode != 0:
            _run_launchctl(["bootout", domain, str(plist_file)])
            boot = _run_launchctl(["bootstrap", domain, str(plist_file)])
            if boot.returncode != 0:
                return 1, f"Failed to restart {LAUNCHD_LABEL}: {(boot.stderr or kick.stderr).strip()}"
        for _ in range(15):
            health = probe_running_ui("127.0.0.1", port, timeout=0.3)
            if health is not None:
                return 0, f"Restarted {LAUNCHD_LABEL} -> http://127.0.0.1:{port} (pid={health.get('pid')})"
            time.sleep(0.2)
        return 1, f"Restarted {LAUNCHD_LABEL}, but http://127.0.0.1:{port}/api/health did not respond. Check {eff_log}."

    # act == "install"
    eff_root = OrganonTree.resolve_root(root) if root else home_dir
    plist_file.parent.mkdir(parents=True, exist_ok=True)
    plist_bytes = build_launchd_plist(
        port=port,
        root=eff_root,
        idle_timeout=idle_timeout,
        home=home_dir,
        log_path=eff_log,
    )
    plist_file.write_bytes(plist_bytes)

    _run_launchctl(["bootout", domain, str(plist_file)])
    boot = _run_launchctl(["bootstrap", domain, str(plist_file)])
    if boot.returncode != 0:
        return 1, f"Wrote {plist_file}, but `launchctl bootstrap` failed: {boot.stderr.strip()}"
    _run_launchctl(["kickstart", "-k", service_target])

    for _ in range(15):
        health = probe_running_ui("127.0.0.1", port, timeout=0.3)
        if health is not None:
            return 0, (
                f"Installed & started {LAUNCHD_LABEL} -> http://127.0.0.1:{port} "
                f"(pid={health.get('pid')}, default_root={eff_root}, log={eff_log})\n"
                f"Tip: run `orgn ui` in any repo to instantly open that repo in the running background UI."
            )
        time.sleep(0.2)
    return 1, (
        f"Installed {plist_file}, but http://127.0.0.1:{port}/api/health is not responding yet. "
        f"If another foreground `orgn ui` holds port {port}, stop it and run `orgn ui service restart`. "
        f"Logs: {eff_log}"
    )

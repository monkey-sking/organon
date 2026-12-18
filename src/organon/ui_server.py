"""Zero-dependency local HTTP + SSE visualization server (`orgn ui`).

Serves the 3-tab Organon Context OS interface (Live Flow · Knowledge Map · Distill)
strictly on 127.0.0.1 and streams live SQLite WAL changes over Server-Sent Events.
"""

from __future__ import annotations

import gzip
import json
import pathlib
import queue
import socket
import sqlite3
import threading
import time
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Set, Tuple

from . import __version__
from .amh_bridge import amh_record
from .distill import analyze_distillation
from .immune import GUARD_RE, _extract_retro_summary, iter_retro_candidates
from .models import LeafNode
from .roles import AutonomyPolicy, _auto_detect_reflex_gates, load_roles
from .synapse import (
    AUTO_PROMOTE_MIN_COACTIVATIONS,
    AUTO_PROMOTE_MIN_SESSIONS,
    extract_innate_synapses,
    is_auto_promote_excluded,
)
from .tree import OrganonTree

EDGE_PRIORITY = {"antibody": 4, "explicit": 3, "hebbian": 2, "innate": 1}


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
) -> Optional[Dict[str, Any]]:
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
                "summary": (lf.summary if lf else str(item_dict.get("reason") or ""))[:140],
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
            "subtitle": subtitle[:140],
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

    if clamped_minutes > 0:
        since_ts = now_ts - clamped_minutes * 60.0
        telem_rows = syn.telemetry_events_since(since_ts=since_ts, kind="activate", limit=clamped_limit)
        act_rows = syn.activations_since(since_ts=since_ts, limit=clamped_limit)
    else:
        since_ts = 0.0
        recent = [
            ev
            for ev in syn.recent_telemetry_events(limit=clamped_limit)
            if ev.get("kind") == "activate"
        ]
        telem_rows = sorted(recent, key=lambda e: (float(e.get("ts") or 0.0), int(e.get("id") or 0)))
        act_rows = syn.activations_since(since_ts=0.0, limit=clamped_limit)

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
    all_telem_cnt = len(
        [ev for ev in syn.recent_telemetry_events(limit=clamped_limit) if ev.get("kind") == "activate"]
    )
    all_act_cnt = len(syn.activations_since(since_ts=0.0, limit=clamped_limit))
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


def list_known_workspaces(tree: OrganonTree, default_root: pathlib.Path) -> List[Dict[str, str]]:
    """Return selectable repository roots (current root + recent telemetry roots)."""
    seen: Set[str] = set()
    out: List[Dict[str, str]] = []
    excluded_sys_dirs = {"/tmp", "/private/tmp", "/var", "/private/var"}
    home_resolved = _effective_home(tree)

    def _add(p: pathlib.Path) -> None:
        try:
            rp = p.resolve()
        except OSError:
            return
        sp = str(rp)
        # Never expose filesystem root (e.g. "/") or transient system directories
        if rp == rp.parent or sp in excluded_sys_dirs:
            return
        if sp in seen or not rp.is_dir():
            return
        seen.add(sp)
        label = "~ (Global)" if rp == home_resolved else (rp.name or sp)
        out.append({"root": sp, "name": label})

    _add(default_root)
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
    return out[:12]


def build_ui_snapshot(
    tree: OrganonTree,
    root: Optional[str | pathlib.Path] = None,
) -> Dict[str, Any]:
    r = tree.resolve_root(root)
    syn = tree.synapses_for_root(r)
    ov = tree.overview(r)
    leaves = tree.all_known_leaves(r)
    by_uri: Dict[str, LeafNode] = {lf.uri: lf for lf in leaves}
    total_vault_bytes = _estimate_total_vault_bytes(tree, r, leaves)

    retro_candidates = iter_retro_candidates(
        r,
        home=tree.home,
        mounts_path=tree.mounts_path,
        include_global_mounts=tree.include_global_mounts,
    )
    retro_map: Dict[str, Dict[str, Any]] = {}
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

    # Combine persisted synapses + sampled innate structural links for rich Star Graph wiring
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

    stored_edges = syn.all_stored_edges()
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

    # Extract lightweight innate links across docs, rules, and skills for constellation clustering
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
            for ie in extract_innate_synapses(src_uri, content, leaves):
                _merge_edge(src_uri, ie.target_uri, "innate", ie.weight, 0, None, ie.reason)
            for ab in retro_candidates[:40]:
                ab_uri, _, ab_txt = ab
                if ab_uri != src_uri and fp.name.lower() in ab_txt.lower():
                    _merge_edge(src_uri, ab_uri, "antibody", 1.35, 0, None, f"🛡️ {retro_map[ab_uri]['hazard']}")

    rule_prov = tree.providers.get("rule")
    if rule_prov is not None and hasattr(rule_prov, "_collect"):
        for rel_key, (rnode, fp) in list(rule_prov._collect(r).items())[:60]:  # type: ignore[attr-defined]
            try:
                content = fp.read_text(encoding="utf-8", errors="replace")[:3500]
            except OSError:
                continue
            for ie in extract_innate_synapses(rnode.uri, content, leaves):
                _merge_edge(rnode.uri, ie.target_uri, "innate", ie.weight, 0, None, ie.reason)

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
        for ie in extract_innate_synapses(lf.uri, content, leaves):
            _merge_edge(lf.uri, ie.target_uri, "innate", ie.weight, 0, None, ie.reason)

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

    def _leaf_mtime(lf: LeafNode) -> float:
        if not lf.path:
            return 0.0
        cand = pathlib.Path(lf.path)
        if not cand.is_absolute():
            cand = r / lf.path
        try:
            return round(cand.stat().st_mtime, 2)
        except OSError:
            return 0.0

    def _classify_scope(lf: LeafNode) -> Tuple[str, bool]:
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
                cand.resolve().relative_to(r.resolve())
                return ("repo", True)
            except (ValueError, OSError):
                return ("global", False)
        return ("global", False)

    recent_act_uris: Set[str] = set()
    for ev in syn.recent_telemetry_events(limit=80):
        u = str(ev.get("uri") or "").split("#", 1)[0]
        if u:
            recent_act_uris.add(u)
    for ar in syn.activations_since(since_ts=0.0, limit=80):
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
                "subtitle": r_info["hazard"][:100],
                "branch": "shield",
                "status": eff_status,
                "days_left": d_left,
                "degree": degree_by_uri.get(r_uri, 0),
                "coactivations": max_co_by_uri.get(r_uri, 0),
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
        scope, repo_local = _classify_scope(lf)
        columns[col_key].append(
            {
                "uri": lf.uri,
                "short_name": _short_uri_label(lf.uri),
                "title": lf.title,
                "subtitle": lf.summary[:100],
                "branch": lf.branch,
                "status": st,
                "days_left": d_left,
                "degree": degree_by_uri.get(lf.uri, 0),
                "coactivations": max_co_by_uri.get(lf.uri, 0),
                "guards": [],
                "mtime": _leaf_mtime(lf),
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
                            "subtitle": hz[:100],
                            "branch": "shield",
                            "status": "active",
                            "days_left": None,
                            "degree": degree_by_uri.get(cand_u, 1),
                            "coactivations": 0,
                            "guards": gds,
                            "mtime": 0.0,
                            "scope": "global",
                            "repo_local": False,
                            "recently_active": cand_u in recent_act_uris,
                        }
                    )

    for col_items in columns.values():
        col_items.sort(key=lambda c: (-int(c["degree"]), -int(c["coactivations"]), str(c["short_name"])))

    all_cards = [c for lst in columns.values() for c in lst]
    health_counts = {
        "total": len(all_cards),
        "active": sum(1 for c in all_cards if c["status"] == "active"),
        "fading": sum(1 for c in all_cards if c["status"] == "fading"),
        "orphan": sum(1 for c in all_cards if c["status"] == "orphan"),
    }

    # Build Live Flow from recent telemetry events (activate + recall + checkpoint), collapsing consecutive duplicates
    recent_rows = syn.recent_telemetry_events(limit=40)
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
            )

    # Build Distill & Governance view
    dist_raw = analyze_distillation(tree, root=r)
    guarded_retros: List[Dict[str, str]] = dist_raw["guarded_retros"]  # type: ignore[assignment]
    unguarded_retros: List[Dict[str, str]] = dist_raw["unguarded_retros"]  # type: ignore[assignment]
    amh_corr: List[Dict[str, str]] = dist_raw["amh_corrections"]  # type: ignore[assignment]

    promo_edges = syn.top_hebbian_edges(min_coactivations=2, limit=6)
    if not promo_edges:
        promo_edges = syn.top_hebbian_edges(min_coactivations=1, limit=4)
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
        for ap in syn.recent_auto_promotions(limit=8)
    ]

    roles = load_roles(r)
    reflex_gates = _auto_detect_reflex_gates(r, "verifier")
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
            "root": str(r),
            "repo_name": r.name,
            "is_home_root": r.resolve() == _effective_home(tree),
            "total_leaves": len(all_cards),
            "total_vault_bytes": total_vault_bytes,
            "mounts": ov["mounts"],
            "synapse_edges": ov["synapse_edges"],
            "probe_isolated": ov["probe_isolated"],
            "branches": ov["branches"],
            "amh_bridge": dist_raw.get("amh_bridge") or {},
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
            "amh_bridge": dist_raw.get("amh_bridge") or {},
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
    """Polls SQLite `PRAGMA data_version` on a separate read connection every 150ms."""

    def __init__(self, db_path: pathlib.Path) -> None:
        self.db_path = db_path
        self._lock = threading.Lock()
        self._clients: List[queue.Queue[str]] = []
        self._stop = threading.Event()
        self._seq = 0
        self._last_sig: Optional[Tuple[int, int, int]] = self._snapshot_sig_once()
        self._thread = threading.Thread(target=self._poll_loop, name="organon-ui-sse", daemon=True)
        self._thread.start()

    def _snapshot_sig_once(self) -> Optional[Tuple[int, int, int]]:
        if not self.db_path.is_file():
            return None
        try:
            with sqlite3.connect(str(self.db_path), timeout=2.0) as conn:
                return self._read_signature(conn)
        except sqlite3.Error:
            return None

    def subscribe(self) -> queue.Queue[str]:
        q: queue.Queue[str] = queue.Queue(maxsize=32)
        with self._lock:
            if not self._clients:
                sig = self._snapshot_sig_once()
                if sig is not None:
                    self._last_sig = sig
            self._clients.append(q)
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

    def _read_signature(self, conn: sqlite3.Connection) -> Tuple[int, int, int]:
        dv_row = conn.execute("PRAGMA data_version").fetchone()
        dv = int(dv_row[0]) if dv_row else 0
        t_row = conn.execute("SELECT COALESCE(MAX(id), 0) FROM telemetry_events").fetchone()
        max_tid = int(t_row[0]) if t_row else 0
        s_row = conn.execute("SELECT COUNT(*) FROM synapses").fetchone()
        syn_cnt = int(s_row[0]) if s_row else 0
        conn.commit()
        return (dv, max_tid, syn_cnt)

    def _poll_loop(self) -> None:
        conn: Optional[sqlite3.Connection] = None
        try:
            while not self._stop.wait(0.15):
                with self._lock:
                    has_clients = bool(self._clients)
                if not has_clients:
                    if conn is not None:
                        conn.close()
                        conn = None
                    continue
                if not self.db_path.is_file():
                    continue
                try:
                    if conn is None:
                        conn = sqlite3.connect(str(self.db_path), timeout=2.0, check_same_thread=False)
                    sig = self._read_signature(conn)
                    with self._lock:
                        prev = self._last_sig
                        self._last_sig = sig
                    if prev is not None and sig != prev:
                        self.notify_now("sqlite_change")
                except sqlite3.Error:
                    if conn is not None:
                        try:
                            conn.close()
                        except sqlite3.Error:
                            pass
                        conn = None
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=1.0)


_STATIC_ASSETS: Dict[str, str] = {
    "three.organon.min.js": "application/javascript; charset=utf-8",
}
_STATIC_ASSET_CACHE: Dict[str, Tuple[float, bytes, bytes]] = {}


def _load_ui_html() -> bytes:
    asset_path = pathlib.Path(__file__).resolve().parent / "ui_assets" / "index.html"
    return asset_path.read_bytes()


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
    ) -> None:
        self.tree = tree
        self.default_root = default_root
        self._bound_tcp = False
        syn = tree.synapses_for_root(default_root)
        self.broadcaster = _SSEBroadcaster(syn.db_path)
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
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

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

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        root_param = qs.get("root", [None])[0]
        target_root = self.server.tree.resolve_root(root_param) if root_param else self.server.default_root

        if parsed.path in ("/", "/index.html"):
            try:
                html_bytes = _load_ui_html()
            except OSError as exc:
                self._send_json({"error": f"UI asset missing: {exc}"}, status=500)
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(html_bytes)))
            self.end_headers()
            self.wfile.write(html_bytes)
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
            snap = build_ui_snapshot(self.server.tree, root=target_root)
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
            leaves = self.server.tree.all_known_leaves(target_root)
            by_uri = {lf.uri: lf for lf in leaves}
            tot_bytes = _estimate_total_vault_bytes(self.server.tree, target_root, leaves)
            node, rendered, _ = self.server.tree.activate(uri, root=target_root, record_hebbian=False)
            if node is None:
                self._send_json({"error": rendered}, status=404)
                return
            flow = build_flow_for_uri(
                self.server.tree,
                uri,
                target_root,
                tot_bytes,
                len(leaves),
                by_uri,
                mode="inspect",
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
                self.wfile.flush()
                while True:
                    try:
                        data = sub_q.get(timeout=15.0)
                        frame = f"event: update\ndata: {data}\n\n".encode("utf-8")
                        self.wfile.write(frame)
                        self.wfile.flush()
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                self.server.broadcaster.unsubscribe(sub_q)
            return

        self._send_json({"error": f"Not found: {parsed.path}"}, status=404)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        body = self._read_json_body()
        root_param = body.get("root")
        target_root = self.server.tree.resolve_root(str(root_param)) if root_param else self.server.default_root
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
            if not src_u or not dst_u:
                self._send_json({"error": "source_uri and target_uri are required"}, status=400)
                return
            syn.connect(src_u, dst_u, reason="Promoted to permanent explicit synapse in Organon UI")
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
            status_code = 200 if res.get("ok") else 503
            self._send_json(res, status=status_code)
            return

        self._send_json({"error": f"Unknown endpoint: {parsed.path}"}, status=404)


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


def run_ui_server(
    root: Optional[str | pathlib.Path] = None,
    port: int = 8765,
    open_browser: bool = True,
    tree: Optional[OrganonTree] = None,
) -> int:
    engine = tree or OrganonTree()
    resolved_root = engine.resolve_root(root)
    host = "127.0.0.1"
    chosen_port = _pick_bind_port(host, port)
    srv = OrganonUIHTTPServer((host, chosen_port), engine, resolved_root)
    url = f"http://{host}:{srv.server_port}"
    print(f"Organon UI running at {url} (root: {resolved_root})")
    print("Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.25, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Organon UI...")
    finally:
        srv.server_close()
    return 0

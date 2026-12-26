"""Unit tests for v0.6.0 `orgn ui` local HTTP + SSE server, snapshot builder, and actions."""

from __future__ import annotations

import gzip
import http.client
import json
import pathlib
import plistlib
import re
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from organon.cli import build_parser
from organon.hosts import inspect_host_hooks, install_host_hooks
from organon.mounts import add_mount
from organon.roles import filter_mcp_servers_for_role
from organon.tap import infer_uri_from_hook_event, run_hook_recall, run_tap_from_stdin
from organon.tree import OrganonTree
from organon.ui_server import (
    LAUNCHD_LABEL,
    OrganonUIHTTPServer,
    build_launchd_plist,
    invalidate_ui_static_cache,
    probe_running_ui,
    register_ui_workspace,
)


def _seed_skill(folder: pathlib.Path, desc: str, body: str = "Skill steps.") -> pathlib.Path:
    folder.mkdir(parents=True, exist_ok=True)
    doc = folder / ("SKILL" + ".md")
    doc.write_text("\n".join(["---", f"description: {desc}", "---", body, ""]), encoding="utf-8")
    return doc


class _SocketPairHTTPConnection(http.client.HTTPConnection):
    """HTTP/1.1 client connection backed by an pre-connected socketpair fd."""

    def __init__(self, sock: socket.socket, timeout: float = 5.0) -> None:
        super().__init__("localhost", 80, timeout=timeout)
        self._pre_sock = sock

    def connect(self) -> None:
        self.sock = self._pre_sock
        if self.timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:  # type: ignore[attr-defined]
            self.sock.settimeout(self.timeout)


class OrganonUIServerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.home = self.base / "fake-home"
        self.home.mkdir(parents=True)
        self.repo = self.base / "demo-repo"
        (self.repo / "docs" / "retro").mkdir(parents=True)
        (self.repo / ".agents" / "rules").mkdir(parents=True)
        (self.repo / "scripts").mkdir(parents=True)

        gate_sh = self.repo / "scripts" / "gate-sync.sh"
        gate_sh.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        gate_sh.chmod(0o755)

        (self.repo / "docs" / "sync-engine.md").write_text(
            "# Sync Engine\n\n## CRDT Loop\nCoordinates state with `.agents/rules/sqlite-wal.md`.\n",
            encoding="utf-8",
        )
        (self.repo / ".agents" / "rules" / "sqlite-wal.md").write_text(
            "---\ntrigger: on_demand\ndescription: SQLite WAL concurrency rule\n---\n"
            "# SQLite WAL Rule\nNever hold write locks across async awaits.\n",
            encoding="utf-8",
        )
        (self.repo / "docs" / "retro" / "2026-11-20-wal-lock.md").write_text(
            "# WAL Lock Contention\n"
            "- Root Cause: Uncommitted read transaction in `sync-engine.md` starved WAL checkpoint.\n"
            "- Guard: `scripts/gate-sync.sh`\n",
            encoding="utf-8",
        )
        (self.repo / "docs" / "retro" / "2026-11-25-bare-retro.md").write_text(
            "# Retry Backoff Drift\n"
            "- Root Cause: Missing jitter on reconnect timer.\n",
            encoding="utf-8",
        )
        _seed_skill(self.repo / ".agents" / "skills" / "wal-doctor", "Inspect WAL checkpoints")

        self.db_path = self.base / "ui-synapses.db"
        self.tree = OrganonTree(db_path=self.db_path, home=self.home)

        loopback = ".".join(["127", "0", "0", "1"])
        self._tcp_mode = False
        self.srv_thread: threading.Thread | None = None
        try:
            self.srv = OrganonUIHTTPServer((loopback, 0), self.tree, self.repo, bind_and_activate=True)
            self.host, self.port = self.srv.server_address[0], int(self.srv.server_address[1])
            self._tcp_mode = True
            self.srv_thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
            self.srv_thread.start()
        except PermissionError:
            # Restricted zero-network sandbox fallback: run full HTTP/1.1 wire protocol over AF_UNIX socketpair
            self.srv = OrganonUIHTTPServer((loopback, 0), self.tree, self.repo, bind_and_activate=False)
            self.host, self.port = loopback, 0

    def tearDown(self) -> None:
        if self._tcp_mode:
            self.srv.shutdown()
        self.srv.server_close()
        if self.srv_thread is not None:
            self.srv_thread.join(timeout=2.0)
        self.tmp.cleanup()

    def _open_conn(self, timeout: float = 5.0) -> http.client.HTTPConnection:
        if self._tcp_mode:
            return http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        client_sock, server_sock = socket.socketpair()
        t = threading.Thread(target=self.srv.dispatch_socket, args=(server_sock,), daemon=True)
        t.start()
        return _SocketPairHTTPConnection(client_sock, timeout=timeout)

    def _request_raw(self, method: str, path: str, body: bytes | None = None, headers: dict | None = None) -> tuple[int, bytes]:
        status, _resp_headers, data = self._request_full(method, path, body=body, headers=headers)
        return status, data

    def _request_full(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: dict | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        conn = self._open_conn()
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            data = resp.read()
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, resp_headers, data
        finally:
            conn.close()

    def _get_json(self, path: str) -> dict:
        status, raw = self._request_raw("GET", path)
        self.assertEqual(status, 200)
        return json.loads(raw.decode("utf-8"))

    def _post_json(self, path: str, payload: dict) -> dict:
        raw_req = json.dumps(payload).encode("utf-8")
        status, raw_resp = self._request_raw(
            "POST",
            path,
            body=raw_req,
            headers={"Content-Type": "application/json", "Content-Length": str(len(raw_req))},
        )
        self.assertEqual(status, 200)
        return json.loads(raw_resp.decode("utf-8"))

    def test_cli_ui_subparser_flags(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["ui", "--root", "/tmp/x", "--port", "9123", "--no-open"])
        self.assertEqual(args.command, "ui")
        self.assertEqual(args.root, "/tmp/x")
        self.assertEqual(args.port, 9123)
        self.assertTrue(args.no_open)

    def test_html_contains_bilingual_3tab_ui_and_zero_external_cdns(self) -> None:
        status, raw = self._request_raw("GET", "/")
        self.assertEqual(status, 200)
        html = raw.decode("utf-8")

        for token in (
            "Live Flow",
            "实时回路",
            "Knowledge Map",
            "知识地图",
            "Distill",
            "向上蒸馏",
            "cosmosCanvas3d",
            "cosmosLabelCanvas",
            "webglFallback",
            "strataToggleBtn",
            "autoRotateToggle",
            "/assets/three.organon.min.js",
            "cosmos3D",
            "edgeTubeInst",
            "createUnitCylinderGeometry",
            "initCosmos3D",
            "fireNodeDischarge",
            "fireReplayEvent",
            "replayDock",
            "/api/replay",
            "回放放电",
            "Replay Firing",
            "startOrStopTimelapse",
            "data-theme",
            "prefers-color-scheme",
            "mapSidebar",
            "dirToggleBtn",
            "flowTimelineList",
            "antibodiesCard",
            "amhCard",
            "/api/disconnect",
        ):
            self.assertIn(token, html)
        self.assertNotIn("autoPulse", html)
        self.assertNotIn("Demo Pulse", html)
        self.assertNotIn('id="dimToggle"', html)
        self.assertNotIn('id="dim2dBtn"', html)
        self.assertNotIn("function drawStarGraph(", html)

        ext_refs = re.findall(r'<(?:script|link)\b[^>]*(?:src|href)=["\']https?://', html, flags=re.IGNORECASE)
        self.assertEqual(ext_refs, [])

    def test_html_includes_accessibility_error_guards_and_mobile_breakpoints(self) -> None:
        status, raw = self._request_raw("GET", "/")
        self.assertEqual(status, 200)
        html = raw.decode("utf-8")

        for token in (
            'class="skip-link"',
            '<h1 class="brand-title">',
            'role="tab"',
            'aria-selected=',
            'role="tabpanel"',
            'role="dialog"',
            'aria-modal="true"',
            'aria-labelledby="drawerUri"',
            'role="status"',
            'aria-live="polite"',
            'id="sseLiveRegion"',
            'id="statusBanner"',
            'id="sseReconnectBtn"',
            'function apiRequest(',
            'function armInlineConfirm(',
            'function runGuardedMutation(',
            'retro-row-trigger',
            '@media (max-width: 768px)',
            '@media (max-width: 480px)',
            '100dvh',
            'var(--bg-subtle)',
        ):
            self.assertIn(token, html)
        self.assertNotIn("var(--bg-soft)", html)

    def test_offline_threejs_static_asset_serving_gzip_and_traversal_guard(self) -> None:
        status, raw = self._request_raw("GET", "/assets/three.organon.min.js")
        self.assertEqual(status, 200)
        text = raw.decode("utf-8")
        self.assertIn("MIT License", text)
        self.assertIn("ORGANON_THREE", text)
        self.assertIn("OrbitControls", text)
        self.assertGreater(len(raw), 100_000)

        gz_status, gz_raw = self._request_raw(
            "GET",
            "/assets/three.organon.min.js",
            headers={"Accept-Encoding": "gzip"},
        )
        self.assertEqual(gz_status, 200)
        self.assertEqual(gzip.decompress(gz_raw), raw)
        self.assertLess(len(gz_raw), len(raw) // 2)

        for bad_path in ("/assets/../ui_server.py", "/assets/index.html", "/assets/missing.js"):
            bad_status, _ = self._request_raw("GET", bad_path)
            self.assertEqual(bad_status, 404)

    def test_snapshot_inspect_promote_and_prune_lifecycle(self) -> None:
        self.tree.activate("doc://docs/sync-engine.md#CRDT Loop", root=self.repo, session_id="s1")
        self.tree.activate("skill://wal-doctor", root=self.repo, session_id="s1")
        self.tree.activate("doc://docs/sync-engine.md#CRDT Loop", root=self.repo, session_id="s2")
        self.tree.activate("skill://wal-doctor", root=self.repo, session_id="s2")

        snap = self._get_json("/api/snapshot")
        self.assertEqual(snap["meta"]["repo_name"], "demo-repo")
        cols = snap["knowledge_map"]["columns"]
        for expected_col in ("docs", "rules", "skills", "shields", "mem_mcp"):
            self.assertIn(expected_col, cols)
        self.assertGreaterEqual(len(cols["docs"]), 1)
        self.assertGreater(cols["docs"][0]["mtime"], 0.0)
        self.assertGreaterEqual(len(cols["rules"]), 1)
        self.assertGreaterEqual(len(cols["skills"]), 1)
        self.assertEqual(len(cols["shields"]), 2)

        self.assertEqual(snap["distill"]["retros"]["guarded_count"], 1)
        self.assertEqual(snap["distill"]["retros"]["unguarded_count"], 1)
        self.assertGreaterEqual(len(snap["distill"]["promotions"]), 1)

        active = snap["live_flow"]["active"]
        self.assertIsNotNone(active)
        self.assertEqual(active["mode"], "live")
        self.assertGreaterEqual(len(snap["live_flow"]["recent"]), 2)

        before_events = len(self.tree.synapses_for_root(self.repo).recent_telemetry_events(limit=50))
        q_uri = urllib.parse.quote("doc://docs/sync-engine.md#CRDT Loop", safe="")
        inspected = self._get_json(f"/api/inspect?uri={q_uri}")
        self.assertIn("CRDT Loop", inspected["rendered"])
        self.assertTrue(any(s["uri"].endswith("2026-11-20-wal-lock.md") for s in inspected["flow"]["shields"]))
        after_events = len(self.tree.synapses_for_root(self.repo).recent_telemetry_events(limit=50))
        self.assertEqual(before_events, after_events)

        promo = snap["distill"]["promotions"][0]
        res_promo = self._post_json(
            "/api/promote",
            {"source_uri": promo["source_uri"], "target_uri": promo["target_uri"]},
        )
        self.assertEqual(res_promo["status"], "ok")
        edges_after = self.tree.synapses_for_root(self.repo).stored_edges_for(promo["source_uri"])
        self.assertTrue(any(e.target_uri == promo["target_uri"] and e.kind == "explicit" for e in edges_after))

        syn = self.tree.synapses_for_root(self.repo)
        syn.connect("doc://docs/deleted-ghost.md", "skill://wal-doctor", reason="stale")
        syn.add_antibody("skill://wal-doctor", "doc://docs/retro/deleted-incident.md", hazard="Keep forever")
        res_prune = self._post_json("/api/prune", {"prune_orphans": True})
        self.assertEqual(res_prune["status"], "ok")
        self.assertGreaterEqual(res_prune["stats"]["pruned_orphans"], 2)
        kept = syn.stored_edges_for("skill://wal-doctor")
        self.assertTrue(any(e.kind == "antibody" for e in kept))

    def test_replay_endpoint_time_window_and_chronological_order(self) -> None:
        syn = self.tree.synapses_for_root(self.repo)
        now = time.time()
        # Seed 1 old activation (2 hours ago) and 2 recent activations (15m ago & 2m ago)
        syn.record_telemetry_event(
            kind="activate",
            session_id="s-old",
            uri="doc://docs/sync-engine.md",
            root=str(self.repo),
            bytes_read=600,
            lines_read=20,
            payload={"title": "Old Sync", "recalled": [{"uri": "skill://wal-doctor", "kind": "hebbian"}]},
            now=now - 7200.0,
        )
        syn.record_telemetry_event(
            kind="activate",
            session_id="s-recent",
            uri="rule://.agents/rules/sqlite-wal.md",
            root=str(self.repo),
            bytes_read=420,
            lines_read=12,
            payload={
                "title": "SQLite WAL",
                "recalled": [{"uri": "doc://docs/sync-engine.md", "kind": "innate"}],
                "antibodies": [{"uri": "doc://docs/retro/2026-11-20-wal-lock.md"}],
            },
            now=now - 900.0,
        )
        syn.record_telemetry_event(
            kind="activate",
            session_id="s-recent",
            uri="skill://wal-doctor",
            root=str(self.repo),
            bytes_read=300,
            lines_read=9,
            payload={"title": "WAL Doctor", "recalled": [{"uri": "rule://.agents/rules/sqlite-wal.md", "kind": "hebbian"}]},
            now=now - 120.0,
        )

        # Last 30 minutes should include only the 2 recent events in chronological order (oldest -> newest)
        r30 = self._get_json("/api/replay?minutes=30")
        self.assertEqual(r30["window_minutes"], 30.0)
        self.assertEqual(r30["total_count"], 2)
        self.assertEqual(r30["total_recorded"], 3)
        self.assertEqual(
            [ev["uri"] for ev in r30["events"]],
            ["rule://.agents/rules/sqlite-wal.md", "skill://wal-doctor"],
        )
        self.assertGreater(r30["events"][1]["ts"], r30["events"][0]["ts"])
        self.assertEqual(len(r30["events"][0]["shields"]), 1)
        self.assertGreater(r30["span_seconds"], 700.0)

        # minutes=0 ("All") should include all 3 events in chronological order
        r_all = self._get_json("/api/replay?minutes=0")
        self.assertEqual(r_all["total_count"], 3)
        self.assertEqual(r_all["events"][0]["session_id"], "s-old")
        self.assertEqual(r_all["events"][-1]["uri"], "skill://wal-doctor")

        # Raw activations (e.g. from mcp-proxy) should also appear in replay and deduplicate with telemetry_events
        syn.record_activation("mcp-proxy", "mcp://exa", now=now - 60.0)
        r30_after = self._get_json("/api/replay?minutes=30")
        self.assertEqual(r30_after["total_count"], 3)
        self.assertEqual(r30_after["events"][-1]["uri"], "mcp://exa")
        self.assertEqual(r30_after["events"][-1]["session_id"], "mcp-proxy")

    def test_orgn_tap_hook_collector_maps_reads_and_mcp_calls(self) -> None:
        skill_ev = {
            "tool_name": "read_file",
            "tool_input": {"Path": str(self.repo / ".agents" / "skills" / "wal-doctor" / "SKILL.md")},
            "cwd": str(self.repo),
            "session_id": "s1",
        }
        inferred = infer_uri_from_hook_event(skill_ev, home=self.home)
        self.assertIsNotNone(inferred)
        self.assertEqual(inferred[0], "skill://wal-doctor")

        mcp_ev = {
            "tool_name": "call_mcp_tool",
            "tool_input": {"ServerName": "magpie", "ToolName": "mcp-meta__mcp_call", "Arguments": {"server": "exa", "tool": "search"}},
            "cwd": str(self.repo),
        }
        inferred_mcp = infer_uri_from_hook_event(mcp_ev, home=self.home)
        self.assertIsNotNone(inferred_mcp)
        self.assertEqual(inferred_mcp[0], "mcp://exa")

        rc = run_tap_from_stdin(source="antigravity", db_path=self.db_path, raw_stdin=json.dumps(skill_ev))
        self.assertEqual(rc, 0)
        evs = self.tree.synapses_for_root(self.repo).recent_telemetry_events(limit=5)
        self.assertTrue(any(e["uri"] == "skill://wal-doctor" and e["session_id"] == "antigravity:s1" for e in evs))

        # Antigravity protojson camelCase toolCall payload + global rule + bootstrap + prefixed MCP
        ag_gemini_rule = self.home / ".gemini" / "GEMINI.md"
        ag_gemini_rule.parent.mkdir(parents=True, exist_ok=True)
        ag_gemini_rule.write_text("# Global Rules\n", encoding="utf-8")
        ag_rule_ev = {
            "hookEventName": "PostToolUse",
            "conversationId": "conv-ag-42",
            "workspacePaths": [str(self.repo)],
            "toolCall": {"id": "t1", "name": "edit_file", "args": {"Path": str(ag_gemini_rule)}},
        }
        inferred_rule = infer_uri_from_hook_event(ag_rule_ev, home=self.home)
        self.assertIsNotNone(inferred_rule)
        self.assertEqual(inferred_rule[0], "rule://global/GEMINI.md")

        ag_boot = self.home / ".ai-memory" / "BOOTSTRAP.md"
        ag_boot.parent.mkdir(parents=True, exist_ok=True)
        ag_boot.write_text("# Bootstrap\n", encoding="utf-8")
        ag_boot_ev = {
            "conversationId": "conv-ag-42",
            "cwd": str(self.repo),
            "toolCall": {"id": "t2", "name": "read_file", "args": {"Path": str(ag_boot)}},
        }
        inferred_boot = infer_uri_from_hook_event(ag_boot_ev, home=self.home)
        self.assertIsNotNone(inferred_boot)
        self.assertEqual(inferred_boot[0], "memory://bootstrap")

        ag_mcp_ev = {
            "conversationId": "conv-ag-42",
            "cwd": str(self.repo),
            "toolCall": {
                "id": "t3",
                "name": "call_mcp_tool",
                "args": {"ServerName": "magpie", "ToolName": "mailflare__list_emails", "Arguments": {}},
            },
        }
        inferred_ag_mcp = infer_uri_from_hook_event(ag_mcp_ev, home=self.home)
        self.assertIsNotNone(inferred_ag_mcp)
        self.assertEqual(inferred_ag_mcp[0], "mcp://mailflare")

        rc2 = run_tap_from_stdin(source="antigravity", db_path=self.db_path, raw_stdin=json.dumps(ag_boot_ev), home=self.home)
        self.assertEqual(rc2, 0)
        evs2 = self.tree.synapses_for_root(self.repo).recent_telemetry_events(limit=5)
        self.assertTrue(any(e["uri"] == "memory://bootstrap" and e["session_id"] == "antigravity:conv-ag-42" for e in evs2))

    def test_fts5_bitemporal_hooks_roles_workspaces_and_antibody_api(self) -> None:
        # 1. FTS5 BM25 hybrid search works on English + CJK
        syn = self.tree.synapses_for_root(self.repo)
        known = self.tree.all_known_leaves(self.repo)
        syn.sync_fts_leaves(known)
        fts_hits = syn.search_fts("SQLite WAL concurrency")
        self.assertTrue(any("sqlite-wal" in u for u in fts_hits))

        # 2. Bi-temporal soft invalidation hides edge from active list but keeps audit history
        syn.connect("doc://docs/sync-engine.md", "skill://wal-doctor", reason="initial")
        removed = syn.disconnect("doc://docs/sync-engine.md", "skill://wal-doctor", reason="migrated")
        self.assertEqual(removed, 2)
        self.assertEqual(syn.stored_edges_for("doc://docs/sync-engine.md"), [])
        all_with_hist = syn.all_stored_edges(include_invalid=True)
        self.assertTrue(any(e["invalid_at"] > 0 and e["invalid_reason"] == "migrated" for e in all_with_hist))

        # 3. Host hook installer (isolated temp home)
        (self.home / ".gemini").mkdir(exist_ok=True)
        (self.home / ".claude").mkdir(exist_ok=True)
        install_host_hooks(home=self.home)
        h_status = inspect_host_hooks(home=self.home)
        self.assertTrue(h_status["antigravity"])
        self.assertTrue(h_status["claude"])
        ag_hooks_obj = json.loads((self.home / ".gemini" / "config" / "plugins" / "organon-tap" / "hooks.json").read_text(encoding="utf-8"))
        self.assertIn("PreInvocation", ag_hooks_obj["organon-tap"])
        self.assertNotIn("UserPromptSubmit", ag_hooks_obj["organon-tap"])

        # 4. UserPromptSubmit & Antigravity PreInvocation hook recall (including persisted antibodies)
        syn.add_antibody("doc://docs/sync-engine.md", "doc://docs/retro/retro-sqlite-wal.md", hazard="Check WAL lock before write")
        rc, recall_txt = run_hook_recall(
            source="claude",
            root=self.repo,
            db_path=self.db_path,
            raw_stdin=json.dumps({"prompt": "How should I handle SQLite WAL lock in sync-engine?", "cwd": str(self.repo)}),
            home=self.home,
        )
        self.assertEqual(rc, 0)
        self.assertIn("[Organon Auto-Recall]", recall_txt)
        self.assertIn("Check WAL lock before write", recall_txt)

        rc_ag1, recall_ag1 = run_hook_recall(
            source="antigravity",
            root=self.repo,
            db_path=self.db_path,
            raw_stdin=json.dumps(
                {
                    "hookEventName": "PreInvocation",
                    "invocationNum": 1,
                    "conversationId": "conv-ag-99",
                    "lastUserInput": "How should I handle SQLite WAL lock in sync-engine?",
                    "cwd": str(self.repo),
                }
            ),
            home=self.home,
        )
        self.assertEqual(rc_ag1, 0)
        ag_json = json.loads(recall_ag1)
        self.assertIn("injectSteps", ag_json)
        self.assertIn("[Organon Auto-Recall]", ag_json["injectSteps"][0]["systemMessage"]["systemMessage"])
        self.assertIn("Check WAL lock before write", ag_json["injectSteps"][0]["systemMessage"]["systemMessage"])

        rc_ag2, recall_ag2 = run_hook_recall(
            source="antigravity",
            root=self.repo,
            db_path=self.db_path,
            raw_stdin=json.dumps(
                {
                    "hookEventName": "PreInvocation",
                    "invocationNum": 2,
                    "conversationId": "conv-ag-99",
                    "lastUserInput": "How should I handle SQLite WAL lock in sync-engine?",
                    "cwd": str(self.repo),
                }
            ),
            home=self.home,
        )
        self.assertEqual(rc_ag2, 0)
        self.assertEqual(recall_ag2, "{}")

        # Same prompt re-invoked even with invocationNum=1 must be deduplicated by prompt_hash
        rc_ag_dup, recall_ag_dup = run_hook_recall(
            source="antigravity",
            root=self.repo,
            db_path=self.db_path,
            raw_stdin=json.dumps(
                {
                    "hookEventName": "PreInvocation",
                    "invocationNum": 1,
                    "conversationId": "conv-ag-99",
                    "lastUserInput": "How should I handle SQLite WAL lock in sync-engine?",
                    "cwd": str(self.repo),
                }
            ),
            home=self.home,
        )
        self.assertEqual(rc_ag_dup, 0)
        self.assertEqual(recall_ag_dup, "{}")

        # Generic stopword-only prompt must return {} (zero false-positive recall)
        rc_ag_noise, recall_ag_noise = run_hook_recall(
            source="antigravity",
            root=self.repo,
            db_path=self.db_path,
            raw_stdin=json.dumps(
                {
                    "hookEventName": "PreInvocation",
                    "invocationNum": 1,
                    "conversationId": "conv-ag-100",
                    "lastUserInput": "后续新的 MCP skill rule doc 等等这些会通过 orgn 吗？",
                    "cwd": str(self.repo),
                }
            ),
            home=self.home,
        )
        self.assertEqual(rc_ag_noise, 0)
        self.assertEqual(recall_ag_noise, "{}")

        # 5. Role-scoped MCP tool groups
        scoped = filter_mcp_servers_for_role("verifier", ["organon", "chrome-devtools", "gmail", "lark", "git"], root=self.repo)
        self.assertIn("chrome-devtools", scoped)
        self.assertNotIn("gmail", scoped)

        # 6. /api/workspaces, /api/replay?session=..., and /api/antibody
        ws = self._get_json("/api/workspaces")
        self.assertGreaterEqual(len(ws["workspaces"]), 1)

        syn.record_activation("claude:abc", "skill://wal-doctor")
        r_sess = self._get_json("/api/replay?minutes=30&session=claude")
        self.assertEqual(r_sess["total_count"], 1)
        self.assertEqual(r_sess["events"][0]["uri"], "skill://wal-doctor")

        ab_res = self._post_json(
            "/api/antibody",
            {
                "source_uri": "rule://.agents/rules/sqlite-wal.md",
                "target_uri": "doc://docs/retro/2026-11-25-bare-retro.md",
                "hazard": "Missing reconnect jitter",
                "guard": "scripts/gate-sync.sh",
            },
        )
        self.assertEqual(ab_res["status"], "ok")
        self.assertTrue(any(e.kind == "antibody" for e in syn.stored_edges_for("rule://.agents/rules/sqlite-wal.md")))

    def test_sse_streams_cross_connection_wal_activation_under_two_seconds(self) -> None:
        conn = self._open_conn(timeout=3.0)
        try:
            conn.request("GET", "/api/events")
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            first_line = resp.fp.readline().decode("utf-8")
            self.assertIn(": connected", first_line)

            external_tree = OrganonTree(db_path=self.db_path, home=self.home)
            external_tree.activate("rule://.agents/rules/sqlite-wal.md", root=self.repo, session_id="mcp-live")

            lines = []
            seen_update = False
            for _ in range(12):
                ln = resp.fp.readline().decode("utf-8")
                lines.append(ln)
                if ln.startswith("event: update"):
                    seen_update = True
                if seen_update and ln.startswith("data:"):
                    break
            joined = "".join(lines)
            self.assertIn("event: hello", joined)
            self.assertIn("event: update", joined)
            self.assertIn("data:", joined)
        finally:
            conn.close()

    def test_redesign_scope_antibodies_workspaces_and_live_flow_dedup(self) -> None:
        # 1. Seed a global rule and an external mounted doc vault
        g_rule = self.home / ".gemini" / "GEMINI.md"
        g_rule.parent.mkdir(parents=True, exist_ok=True)
        g_rule.write_text("# Global Gemini Rule\nAlways verify before claiming done.\n", encoding="utf-8")

        ext_vault = self.base / "ext-vault"
        ext_vault.mkdir(parents=True, exist_ok=True)
        (ext_vault / "mounted-note.md").write_text("# Mounted Note\nExternal knowledge.\n", encoding="utf-8")
        add_mount("doc", "extkb", ext_vault, home=self.home)

        # 2. Register 3 distinct antibodies pointing to the SAME target URI
        syn = self.tree.synapses_for_root(self.repo)
        syn.add_antibody("doc://docs/sync-engine.md", "skill://wal-doctor", hazard="Check WAL before sync")
        syn.add_antibody("rule://.agents/rules/sqlite-wal.md", "skill://wal-doctor", hazard="Rule guard on WAL")
        syn.add_antibody("mcp://mailflare", "skill://wal-doctor", hazard="Mail alias guard")

        # 3. Record mixed telemetry events: "/" root (must be filtered), recall + consecutive duplicate activates
        now = time.time()
        syn.record_telemetry_event(
            kind="recall",
            session_id="antigravity:s1",
            uri="doc://docs/sync-engine.md",
            root="/",
            payload={
                "summary": "Recalled sync doc",
                "recalled": ["rule://.agents/rules/sqlite-wal.md"],
                "antibodies": ["skill://wal-doctor"],
            },
            now=now - 30.0,
        )
        syn.record_telemetry_event(
            kind="activate",
            session_id="antigravity:s1",
            uri="rule://.agents/rules/sqlite-wal.md",
            root=str(self.repo),
            payload={"summary": "WAL rule"},
            now=now - 20.0,
        )
        syn.record_telemetry_event(
            kind="activate",
            session_id="antigravity:s1",
            uri="rule://.agents/rules/sqlite-wal.md",
            root=str(self.repo),
            payload={"summary": "WAL rule"},
            now=now - 10.0,
        )

        snap = self._get_json("/api/snapshot")
        cols = snap["knowledge_map"]["columns"]

        # Verify scope & repo_local semantics
        mount_doc = next((d for d in cols["docs"] if d["uri"] == "doc://mount/extkb/mounted-note.md"), None)
        self.assertIsNotNone(mount_doc)
        self.assertEqual(mount_doc["scope"], "mount")
        self.assertFalse(mount_doc["repo_local"])

        repo_doc = next((d for d in cols["docs"] if d["uri"] == "doc://docs/sync-engine.md"), None)
        self.assertIsNotNone(repo_doc)
        self.assertEqual(repo_doc["scope"], "repo")
        self.assertTrue(repo_doc["repo_local"])

        global_rule = next((r for r in cols["rules"] if r["uri"] == "rule://global/GEMINI.md"), None)
        self.assertIsNotNone(global_rule)
        self.assertEqual(global_rule["scope"], "global")
        self.assertFalse(global_rule["repo_local"])

        # Verify all 3 persisted antibodies pointing to same target are preserved without collapsing
        ab_list = snap["distill"]["antibodies"]
        self.assertEqual(len(ab_list), 3)
        self.assertEqual(len(snap["knowledge_map"]["antibodies"]), 3)
        self.assertEqual(
            {(a["source_uri"], a["target_uri"]) for a in ab_list},
            {
                ("doc://docs/sync-engine.md", "skill://wal-doctor"),
                ("rule://.agents/rules/sqlite-wal.md", "skill://wal-doctor"),
                ("mcp://mailflare", "skill://wal-doctor"),
            },
        )
        # 3 persisted antibodies + 2 uncovered retros = 5 distinct shields
        self.assertEqual(snap["distill"]["ladder"]["shields_count"], 5)

        # Verify /api/disconnect unbinds a single antibody cleanly
        disc_res = self._post_json(
            "/api/disconnect",
            {
                "source_uri": "mcp://mailflare",
                "target_uri": "skill://wal-doctor",
                "kind": "antibody",
            },
        )
        self.assertEqual(disc_res["status"], "ok")
        self.assertGreaterEqual(disc_res["removed"], 1)
        snap_after = self._get_json("/api/snapshot")
        self.assertEqual(len(snap_after["distill"]["antibodies"]), 2)

        # Verify /api/workspaces filters out "/"
        ws = self._get_json("/api/workspaces")
        self.assertTrue(all(w["root"] != "/" for w in ws["workspaces"]))

        # Verify live_flow includes both recall and activate, collapsing consecutive duplicates
        recent = snap["live_flow"]["recent"]
        self.assertEqual(len(recent), 2)
        self.assertEqual(recent[0]["event_kind"], "activate")
        self.assertEqual(recent[0]["repeat_count"], 2)
        self.assertEqual(recent[1]["event_kind"], "recall")
        self.assertEqual(recent[1]["repeat_count"], 1)

    def test_ui_snapshot_auto_promotion_and_closeness_metadata(self) -> None:
        status, raw = self._request_raw("GET", "/")
        self.assertEqual(status, 200)
        html = raw.decode("utf-8")
        for token in (
            "computeEdgeCloseness",
            "starCardLinks",
            "undo-auto-btn",
            "autoPromotedHeader",
            "focusedEdgeBadges",
        ):
            self.assertIn(token, html)

        syn = self.tree.synapses_for_root(self.repo)
        a = "doc://docs/sync-engine.md"
        b = "skill://wal-doctor"
        now = time.time()

        # 2 co-activations across 2 sessions -> stays in promotions with session progress
        syn.record_activation("ui-s1", a, now=now - 120)
        syn.record_activation("ui-s1", b, now=now - 118)
        syn.record_activation("ui-s2", a, now=now - 90)
        syn.record_activation("ui-s2", b, now=now - 88)

        snap1 = self._get_json("/api/snapshot")
        promos = snap1["distill"]["promotions"]
        match = next((p for p in promos if {p["source_uri"], p["target_uri"]} == {a, b}), None)
        self.assertIsNotNone(match)
        self.assertEqual(match["distinct_sessions"], 2)
        self.assertTrue(match["auto_eligible"])
        self.assertEqual(match["min_coactivations"], 5)
        self.assertEqual(match["min_sessions"], 3)
        self.assertEqual(snap1["distill"]["auto_promoted"], [])

        km_edge1 = next((e for e in snap1["knowledge_map"]["edges"] if {e["source"], e["target"]} == {a, b}), None)
        self.assertIsNotNone(km_edge1)
        self.assertEqual(km_edge1["kind"], "hebbian")
        self.assertEqual(km_edge1["distinct_sessions"], 2)
        self.assertFalse(km_edge1["auto_promoted"])

        # Cross >= 5 co-activations and >= 3 sessions -> automatically promoted to permanent explicit
        syn.record_activation("ui-s2", a, now=now - 80)
        syn.record_activation("ui-s2", b, now=now - 78)
        syn.record_activation("ui-s3", a, now=now - 50)
        syn.record_activation("ui-s3", b, now=now - 48)
        syn.record_activation("ui-s3", a, now=now - 40)
        syn.record_activation("ui-s3", b, now=now - 38)

        snap2 = self._get_json("/api/snapshot")
        auto_list = snap2["distill"]["auto_promoted"]
        self.assertEqual(len(auto_list), 1)
        self.assertEqual({auto_list[0]["source_uri"], auto_list[0]["target_uri"]}, {a, b})
        self.assertGreaterEqual(auto_list[0]["distinct_sessions"], 3)
        km_edge2 = next((e for e in snap2["knowledge_map"]["edges"] if {e["source"], e["target"]} == {a, b}), None)
        self.assertIsNotNone(km_edge2)
        self.assertEqual(km_edge2["kind"], "explicit")
        self.assertTrue(km_edge2["auto_promoted"])

        # Undo auto-promotion via /api/disconnect
        undo_res = self._post_json(
            "/api/disconnect",
            {"source_uri": a, "target_uri": b, "kind": "explicit", "bidirectional": True},
        )
        self.assertEqual(undo_res["status"], "ok")
        self.assertEqual(undo_res["removed"], 2)
        snap3 = self._get_json("/api/snapshot")
        self.assertEqual(snap3["distill"]["auto_promoted"], [])

    def test_health_gzip_json_frontend_debounce_and_service_plist(self) -> None:
        health = self._get_json("/api/health")
        self.assertTrue(health["ok"])
        self.assertEqual(health["service"], "organon-ui")
        self.assertGreater(health["pid"], 0)
        self.assertGreaterEqual(health["sse_clients"], 0)

        if self._tcp_mode:
            probed = probe_running_ui(self.host, self.port)
            self.assertIsNotNone(probed)
            self.assertEqual(probed["pid"], health["pid"])

        # Gzip JSON response on /api/snapshot
        raw_status, raw_bytes = self._request_raw("GET", "/api/snapshot")
        self.assertEqual(raw_status, 200)
        gz_status, gz_bytes = self._request_raw(
            "GET",
            "/api/snapshot",
            headers={"Accept-Encoding": "gzip"},
        )
        self.assertEqual(gz_status, 200)
        self.assertEqual(json.loads(gzip.decompress(gz_bytes).decode("utf-8"))["meta"]["repo_name"], "demo-repo")
        self.assertLess(len(gz_bytes), len(raw_bytes))

        # Gzip HTML response + URL ?root= + SSE debounce & visibility pause tokens
        h_status, h_gz = self._request_raw("GET", "/", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(h_status, 200)
        html = gzip.decompress(h_gz).decode("utf-8")
        for token in ("URLSearchParams", "scheduleSnapshotRefresh", "visibilitychange", "_snapshotInFlight"):
            self.assertIn(token, html)

        # CLI parser supports service subcommands and lifecycle flags
        parser = build_parser()
        s_args = parser.parse_args(["ui", "service", "install", "--port", "8765", "--root", "/tmp/demo"])
        self.assertEqual(s_args.ui_args, ["service", "install"])
        self.assertEqual(s_args.port, 8765)
        self.assertEqual(s_args.root, "/tmp/demo")
        f_args = parser.parse_args(["ui", "--no-reuse", "--strict-port", "--idle-timeout", "1800"])
        self.assertTrue(f_args.no_reuse)
        self.assertTrue(f_args.strict_port)
        self.assertEqual(f_args.idle_timeout, 1800.0)

        # LaunchAgent plist XML structure
        plist_bytes = build_launchd_plist(port=8765, root=self.repo, home=self.home)
        plist_obj = plistlib.loads(plist_bytes)
        self.assertEqual(plist_obj["Label"], LAUNCHD_LABEL)
        self.assertTrue(plist_obj["RunAtLoad"])
        self.assertTrue(plist_obj["KeepAlive"])
        self.assertEqual(plist_obj["ProcessType"], "Standard")
        self.assertIn("--no-open", plist_obj["ProgramArguments"])
        self.assertIn("--no-reuse", plist_obj["ProgramArguments"])
        self.assertIn("--strict-port", plist_obj["ProgramArguments"])
        self.assertEqual(plist_obj["StandardOutPath"], "/tmp/organon-ui.log")

    def test_zero_write_fts_skip_and_atomic_tap_transaction(self) -> None:
        syn = self.tree.synapses_for_root(self.repo)
        known = self.tree.all_known_leaves(self.repo)

        # First FTS sync writes; second sync with identical leaves performs ZERO SQLite writes
        self.assertTrue(syn.sync_fts_leaves(known))
        observer = sqlite3.connect(str(self.db_path), timeout=2.0)
        try:
            dv_before = int(observer.execute("PRAGMA data_version").fetchone()[0])
            self.assertFalse(syn.sync_fts_leaves(known))
            dv_after = int(observer.execute("PRAGMA data_version").fetchone()[0])
            self.assertEqual(dv_before, dv_after)
        finally:
            observer.close()

        # Adding a new doc invalidates both FTS digest and UI static cache
        new_doc = self.repo / "docs" / "fresh-cache-check.md"
        new_doc.write_text("# Fresh Cache Check\nVerifies mtime cache invalidation.\n", encoding="utf-8")
        known_after = self.tree.all_known_leaves(self.repo)
        self.assertTrue(syn.sync_fts_leaves(known_after))

        # Static cache invalidates cleanly when file added or ?fresh=1 requested
        invalidate_ui_static_cache(self.repo)
        snap = self._get_json("/api/snapshot?fresh=1")
        self.assertTrue(any("fresh-cache-check.md" in d["uri"] for d in snap["knowledge_map"]["columns"]["docs"]))

        # Atomic record_activation_and_telemetry writes both tables in one transaction
        syn.record_activation_and_telemetry(
            "atomic-s1",
            "doc://docs/fresh-cache-check.md",
            root=str(self.repo),
            payload={"title": "Fresh Cache Check"},
        )
        evs = syn.recent_telemetry_events(limit=5)
        self.assertTrue(any(e["session_id"] == "atomic-s1" and e["uri"] == "doc://docs/fresh-cache-check.md" for e in evs))
        acts = syn.activations_since(since_ts=0.0, limit=20)
        self.assertTrue(any(a["session_id"] == "atomic-s1" and a["uri"] == "doc://docs/fresh-cache-check.md" for a in acts))

    def test_security_guards_host_origin_fetch_site_content_type_and_options(self) -> None:
        syn = self.tree.synapses_for_root(self.repo)
        port_suffix = f":{self.port}" if self._tcp_mode else ""
        valid_origin = f"http://127.0.0.1{port_suffix}"

        # 1. Valid loopback Hosts + same-origin Origin + Sec-Fetch-Site succeed
        for valid_host in (f"127.0.0.1{port_suffix}", f"localhost{port_suffix}", f"[::1]{port_suffix}"):
            status, _ = self._request_raw(
                "GET",
                "/api/health",
                headers={
                    "Host": valid_host,
                    "Origin": f"http://{valid_host}",
                    "Sec-Fetch-Site": "same-origin",
                },
            )
            self.assertEqual(status, 200, f"Expected 200 for valid loopback Host={valid_host}")

        status_none, _ = self._request_raw(
            "GET",
            "/api/snapshot",
            headers={"Host": f"127.0.0.1{port_suffix}", "Sec-Fetch-Site": "none"},
        )
        self.assertEqual(status_none, 200)

        # 2. Spoofed Host rejected with 403 on GET and POST
        rebind_host = f"rebind.example.invalid{port_suffix}"
        st_get, _ = self._request_raw("GET", "/api/snapshot", headers={"Host": rebind_host})
        self.assertEqual(st_get, 403)
        st_health, _ = self._request_raw("GET", "/api/health", headers={"Host": rebind_host})
        self.assertEqual(st_health, 403)

        if self._tcp_mode:
            st_wrong_port, _ = self._request_raw("GET", "/api/snapshot", headers={"Host": f"127.0.0.1:{self.port + 1}"})
            self.assertEqual(st_wrong_port, 403)
            st_no_port, _ = self._request_raw("GET", "/api/snapshot", headers={"Host": "127.0.0.1"})
            self.assertEqual(st_no_port, 403)

        # 3. Cross-origin Origin and Sec-Fetch-Site rejected with 403 (and no permissive CORS)
        for bad_origin in ("https://example.invalid", "null", "http://127.0.0.1:9999", f"https://127.0.0.1{port_suffix}"):
            st_orig, hdrs_orig, _ = self._request_full(
                "GET",
                "/api/snapshot",
                headers={"Host": f"127.0.0.1{port_suffix}", "Origin": bad_origin},
            )
            self.assertEqual(st_orig, 403, f"Expected 403 for Origin={bad_origin}")
            self.assertNotIn("access-control-allow-origin", hdrs_orig)

        for bad_site in ("cross-site", "same-site"):
            st_site, _ = self._request_raw(
                "GET",
                "/api/snapshot",
                headers={"Host": f"127.0.0.1{port_suffix}", "Sec-Fetch-Site": bad_site},
            )
            self.assertEqual(st_site, 403, f"Expected 403 for Sec-Fetch-Site={bad_site}")

        # 4. OPTIONS preflight: cross-origin rejected (403), same-origin returns 204 without CORS headers
        st_opt_bad, hdrs_opt_bad, _ = self._request_full(
            "OPTIONS",
            "/api/antibody",
            headers={"Host": f"127.0.0.1{port_suffix}", "Origin": "https://example.invalid"},
        )
        self.assertEqual(st_opt_bad, 403)
        self.assertNotIn("access-control-allow-origin", hdrs_opt_bad)

        st_opt_ok, hdrs_opt_ok, _ = self._request_full(
            "OPTIONS",
            "/api/antibody",
            headers={"Host": f"127.0.0.1{port_suffix}", "Origin": valid_origin},
        )
        self.assertEqual(st_opt_ok, 204)
        self.assertNotIn("access-control-allow-origin", hdrs_opt_ok)

        # 5. Cross-origin text/plain POST with spoofed Host rejected with 403/415 and zero DB mutation
        ab_body = json.dumps(
            {
                "source_uri": "doc://docs/sync-engine.md",
                "target_uri": "skill://wal-doctor",
                "hazard": "CSRF injected hazard",
            }
        ).encode("utf-8")
        st_csrf, _ = self._request_raw(
            "POST",
            "/api/antibody",
            body=ab_body,
            headers={
                "Host": rebind_host,
                "Origin": "https://example.invalid",
                "Content-Type": "text/plain",
                "Content-Length": str(len(ab_body)),
            },
        )
        self.assertIn(st_csrf, (403, 415))
        self.assertEqual(syn.all_stored_edges(), [])

        # 6. Non-JSON Content-Type rejected with 415 across all POST endpoints with zero DB mutation
        post_cases = [
            ("/api/antibody", ab_body),
            ("/api/promote", json.dumps({"source_uri": "doc://docs/sync-engine.md", "target_uri": "skill://wal-doctor"}).encode("utf-8")),
            ("/api/prune", json.dumps({"prune_orphans": True}).encode("utf-8")),
            ("/api/disconnect", json.dumps({"source_uri": "doc://docs/sync-engine.md", "target_uri": "skill://wal-doctor"}).encode("utf-8")),
            ("/api/amh/record", json.dumps({"text": "untrusted memory"}).encode("utf-8")),
        ]
        for endpoint, payload in post_cases:
            for bad_ct in ("text/plain", "text/plain; charset=utf-8", "application/x-www-form-urlencoded"):
                st_ct, _ = self._request_raw(
                    "POST",
                    endpoint,
                    body=payload,
                    headers={
                        "Host": f"127.0.0.1{port_suffix}",
                        "Origin": valid_origin,
                        "Content-Type": bad_ct,
                        "Content-Length": str(len(payload)),
                    },
                )
                self.assertEqual(st_ct, 415, f"Expected 415 for {endpoint} with Content-Type={bad_ct}")
            # Missing Content-Type also returns 415
            st_no_ct, _ = self._request_raw(
                "POST",
                endpoint,
                body=payload,
                headers={
                    "Host": f"127.0.0.1{port_suffix}",
                    "Origin": valid_origin,
                    "Content-Length": str(len(payload)),
                },
            )
            self.assertEqual(st_no_ct, 415, f"Expected 415 for {endpoint} with missing Content-Type")

        self.assertEqual(syn.all_stored_edges(), [])

    def test_security_workspace_root_allowlist_and_cli_reuse(self) -> None:
        outside_repo = self.base / "outside-secret-repo"
        outside_repo.mkdir(parents=True)
        secret_marker = "OUTSIDE_SECRET_MARKER_99123"
        (outside_repo / "README.md").write_text(f"# Secret\n{secret_marker}\n", encoding="utf-8")

        q_root = urllib.parse.quote(str(outside_repo), safe="")
        port_suffix = f":{self.port}" if self._tcp_mode else ""

        # Spoofed Host + outside root -> 403, no secret leaked
        st_rebind, raw_rebind = self._request_raw(
            "GET",
            f"/api/inspect?uri=doc%3A%2F%2FREADME.md&root={q_root}",
            headers={
                "Host": f"rebind.example.invalid{port_suffix}",
                "Origin": "https://example.invalid",
            },
        )
        self.assertEqual(st_rebind, 403)
        self.assertNotIn(secret_marker, raw_rebind.decode("utf-8", errors="replace"))

        # Valid loopback Host + unapproved outside root -> 403, no secret leaked
        st_unapproved, raw_unapproved = self._request_raw(
            "GET",
            f"/api/inspect?uri=doc%3A%2F%2FREADME.md&root={q_root}",
        )
        self.assertEqual(st_unapproved, 403)
        self.assertNotIn(secret_marker, raw_unapproved.decode("utf-8", errors="replace"))

        st_snap_unapproved, _ = self._request_raw("GET", f"/api/snapshot?root={q_root}")
        self.assertEqual(st_snap_unapproved, 403)

        # POST with unapproved root -> 403 and zero edges inserted
        post_body = json.dumps(
            {
                "root": str(outside_repo),
                "source_uri": "doc://README.md",
                "target_uri": "skill://wal-doctor",
                "hazard": "outside mutation",
            }
        ).encode("utf-8")
        st_post_unapproved, _ = self._request_raw(
            "POST",
            "/api/antibody",
            body=post_body,
            headers={"Content-Type": "application/json", "Content-Length": str(len(post_body))},
        )
        self.assertEqual(st_post_unapproved, 403)
        self.assertEqual(self.tree.synapses_for_root(outside_repo).all_stored_edges(), [])

        # CLI reuse registers workspace root -> now inspect & workspaces allow it
        register_ui_workspace(outside_repo, home=self.home)
        inspected = self._get_json(f"/api/inspect?uri=doc%3A%2F%2FREADME.md&root={q_root}")
        self.assertIn(secret_marker, inspected["rendered"])

        ws = self._get_json("/api/workspaces")
        ws_roots = {w["root"] for w in ws["workspaces"]}
        self.assertIn(str(outside_repo.resolve()), ws_roots)

    def test_ui_html_esc_escapes_quotes_and_prevents_attribute_breakout(self) -> None:
        status, raw = self._request_raw("GET", "/")
        self.assertEqual(status, 200)
        html = raw.decode("utf-8")

        m = re.search(r"function esc\(str\)\s*\{(?P<body>[^}]*)\}", html)
        self.assertIsNotNone(m, "esc(str) helper not found in index.html")
        esc_body = m.group("body")
        self.assertNotIn("innerHTML", esc_body)
        for entity in ("&amp;", "&lt;", "&gt;", "&quot;", "&#39;"):
            self.assertIn(entity, esc_body)

        # Persist quote-breakout marker via POST /api/antibody and confirm snapshot returns it verbatim
        payload_hazard = 'INERT" data-injected="MARKER'
        res = self._post_json(
            "/api/antibody",
            {
                "source_uri": "doc://docs/sync-engine.md",
                "target_uri": "skill://wal-doctor",
                "hazard": payload_hazard,
            },
        )
        self.assertEqual(res["status"], "ok")
        snap = self._get_json("/api/snapshot")
        ab_hazards = [a["hazard"] for a in snap["distill"]["antibodies"]]
        self.assertIn(payload_hazard, ab_hazards)
    def test_amh_online_badge_uses_bridge_available_and_http_ok(self) -> None:
        status, raw = self._request_raw("GET", "/")
        self.assertEqual(status, 200)
        html = raw.decode("utf-8")
        self.assertIn("amhBridge.available || amhBridge.http_ok || amhCorr.length > 0", html)
        self.assertNotIn("amhBridge.online", html)
        self.assertNotIn("amhBridge.reachable", html)

    def test_promote_api_preserves_custom_reason_and_falls_back_when_empty(self) -> None:
        src = "doc://docs/sync-engine.md"
        dst_custom = "skill://wal-doctor"
        dst_blank = "rule://.agents/rules/sqlite-wal.md"

        res_custom = self._post_json(
            "/api/promote",
            {
                "source_uri": src,
                "target_uri": dst_custom,
                "reason": "  Promoted from AMH cross-AI bridge  ",
            },
        )
        self.assertEqual(res_custom["status"], "ok")

        res_blank = self._post_json(
            "/api/promote",
            {
                "source_uri": src,
                "target_uri": dst_blank,
                "reason": "   ",
            },
        )
        self.assertEqual(res_blank["status"], "ok")

        edges = self.tree.synapses_for_root(self.repo).stored_edges_for(src)
        custom_edge = next((e for e in edges if e.target_uri == dst_custom and e.kind == "explicit"), None)
        blank_edge = next((e for e in edges if e.target_uri == dst_blank and e.kind == "explicit"), None)
        self.assertIsNotNone(custom_edge)
        self.assertIsNotNone(blank_edge)
        assert custom_edge is not None and blank_edge is not None
        self.assertEqual(custom_edge.reason, "Promoted from AMH cross-AI bridge")
        self.assertEqual(blank_edge.reason, "Promoted to permanent explicit synapse in Organon UI")

    def test_sse_broadcaster_deduplicates_unchanged_data_sig(self) -> None:
        sub_q = self.srv.broadcaster.subscribe()
        try:
            # Ensure initial connection exists in SQLite
            syn = self.tree.synapses_for_root(self.repo)
            known = self.tree.all_known_leaves(self.repo)
            self.assertTrue(syn.sync_fts_leaves(known))

            # Wait >1 poll interval to verify an FTS-only write (data_version bump with same data_sig) emits NO event
            time.sleep(0.55)
            self.assertTrue(
                sub_q.empty(),
                f"Expected no SSE update for FTS-only write, got {sub_q.qsize()} event(s)",
            )

            # Force another unrelated SQLite write bumping PRAGMA data_version without touching telemetry_events/synapses
            ext = sqlite3.connect(str(self.db_path), timeout=2.0)
            try:
                ext.execute("CREATE TABLE IF NOT EXISTS _sse_noop_probe (id INTEGER PRIMARY KEY, val TEXT)")
                ext.execute("INSERT INTO _sse_noop_probe (val) VALUES ('bump')")
                ext.commit()
            finally:
                ext.close()
            time.sleep(0.55)
            self.assertTrue(
                sub_q.empty(),
                "Expected no SSE update when PRAGMA data_version bumps without changing (MAX(telemetry_events.id), COUNT(synapses))",
            )

            # Now perform a real telemetry write; SSE must notify within 2s
            ext_tree = OrganonTree(db_path=self.db_path, home=self.home)
            ext_tree.activate("doc://docs/sync-engine.md", root=self.repo, session_id="sse-real")
            msg = sub_q.get(timeout=2.0)
            payload = json.loads(msg)
            self.assertEqual(payload["kind"], "sqlite_change")
        finally:
            self.srv.broadcaster.unsubscribe(sub_q)

    def test_snapshot_filters_foreign_repo_relative_uris(self) -> None:
        # Seed a global rule and mounted external doc so we verify allowed prefixes stay visible
        g_rule = self.home / ".gemini" / "GEMINI.md"
        g_rule.parent.mkdir(parents=True, exist_ok=True)
        g_rule.write_text("# Global Gemini Rule\n", encoding="utf-8")

        ext_vault = self.base / "ext-scope-vault"
        ext_vault.mkdir(parents=True, exist_ok=True)
        (ext_vault / "shared-note.md").write_text("# Shared Note\n", encoding="utf-8")
        add_mount("doc", "sharedkb", ext_vault, home=self.home)

        syn = self.tree.synapses_for_root(self.repo)
        # Foreign repo-local URIs (not in demo-repo by_uri)
        foreign_doc = "doc://Docs/Pricing-and-Promotions.md"
        foreign_rule = "rule://.agents/rules/foreign-only.md"
        syn.connect(foreign_doc, "skill://wal-doctor", reason="foreign doc edge")
        syn.connect(foreign_rule, "skill://wal-doctor", reason="foreign rule edge")
        syn.add_antibody(foreign_doc, "skill://wal-doctor", hazard="Foreign antibody must not leak")

        # Foreign Hebbian co-activations + auto-promotion candidate
        now = time.time()
        for idx, sess in enumerate(("f-s1", "f-s2", "f-s3")):
            syn.record_activation(sess, foreign_doc, now=now - 120 + idx * 10)
            syn.record_activation(sess, "skill://wal-doctor", now=now - 119 + idx * 10)
            syn.record_activation(sess, foreign_doc, now=now - 60 + idx * 10)
            syn.record_activation(sess, "skill://wal-doctor", now=now - 59 + idx * 10)

        # Valid local (#anchor), mounted, and global edges
        syn.connect("doc://docs/sync-engine.md#CRDT Loop", "skill://wal-doctor", reason="local anchor edge")
        syn.connect("doc://mount/sharedkb/shared-note.md", "skill://wal-doctor", reason="mounted edge")
        syn.connect("rule://global/GEMINI.md", "skill://wal-doctor", reason="global rule edge")
        syn.connect("rule://host/custom.md", "skill://wal-doctor", reason="host rule edge")

        # Valid local Hebbian promotion candidate
        for sess in ("l-s1", "l-s2"):
            syn.record_activation(sess, "rule://.agents/rules/sqlite-wal.md", now=now - 40)
            syn.record_activation(sess, "skill://wal-doctor", now=now - 39)

        snap = self._get_json("/api/snapshot?fresh=1")
        km_edges = snap["knowledge_map"]["edges"]
        edge_uris = {e["source"] for e in km_edges} | {e["target"] for e in km_edges}
        self.assertNotIn(foreign_doc, edge_uris)
        self.assertNotIn(foreign_rule, edge_uris)
        self.assertIn("doc://docs/sync-engine.md", edge_uris)
        self.assertIn("doc://mount/sharedkb/shared-note.md", edge_uris)
        self.assertIn("rule://global/GEMINI.md", edge_uris)
        self.assertIn("rule://host/custom.md", edge_uris)

        ab_uris = {a["source_uri"] for a in snap["knowledge_map"]["antibodies"]} | {
            a["target_uri"] for a in snap["knowledge_map"]["antibodies"]
        }
        self.assertNotIn(foreign_doc, ab_uris)

        promo_uris = {p["source_uri"] for p in snap["distill"]["promotions"]} | {
            p["target_uri"] for p in snap["distill"]["promotions"]
        }
        self.assertNotIn(foreign_doc, promo_uris)
        self.assertIn("rule://.agents/rules/sqlite-wal.md", promo_uris)

        auto_uris = {a["source_uri"] for a in snap["distill"]["auto_promoted"]} | {
            a["target_uri"] for a in snap["distill"]["auto_promoted"]
        }
        self.assertNotIn(foreign_doc, auto_uris)

    def test_html_includes_physics_stability_pin_ego_hop_and_pathfinding(self) -> None:
        status, raw = self._request_raw("GET", "/")
        self.assertEqual(status, 200)
        html = raw.decode("utf-8")

        for token in (
            'id="pinLayoutBtn"',
            "state.layoutPinned",
            'aria-pressed="false"',
            'id="ego1Btn"',
            'id="ego2Btn"',
            'id="starPathBtn"',
            'id="starPathBox"',
            "computeEgoSubgraph",
            "computeShortestSynapsePath",
            "pathSourceUri",
            "pathHighlightUris",
            "pathHighlightEdges",
            "Math.min(1, alpha * 4)",
            "graphSim.draggingNode ? 0.35 : 0.0",
            "userFilter",
            "findExistingNeighborPos",
            "🔗 寻路",
            "🔗 Path",
        ):
            self.assertIn(token, html)

        # Ensure old equilibrium-breaking asymmetry & pointerdown reheat spikes are gone
        self.assertNotIn("Math.max(0.18, alpha)", html)
        self.assertNotIn("Math.max(0.25, alpha)", html)
        self.assertNotIn("floorAlpha = graphSim.draggingNode ? 0.35 : 0.003", html)
        self.assertNotIn("graphSim.alpha = Math.max(graphSim.alpha, 0.52)", html)

    def test_sse_auto_update_on_synapse_update_fs_change_and_build_id(self) -> None:
        # 1. Build ID consistency across /api/health, /api/snapshot, and /api/events hello frame
        health = self._get_json("/api/health")
        snap = self._get_json("/api/snapshot")
        build_id = health.get("ui_build_id")
        self.assertIsInstance(build_id, str)
        self.assertEqual(len(build_id), 12)
        self.assertEqual(snap["meta"]["ui_build_id"], build_id)

        conn = self._open_conn(timeout=3.0)
        try:
            conn.putrequest("GET", "/api/events")
            conn.putheader("Host", f"127.0.0.1:{self.port}" if self._tcp_mode else "localhost")
            conn.endheaders()
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            chunk = b""
            while b"event: hello" not in chunk or b"\n\n" not in chunk[chunk.find(b"event: hello") :]:
                part = resp.read1(1024)
                if not part:
                    break
                chunk += part
            sse_text = chunk.decode("utf-8", errors="replace")
            self.assertIn("event: hello", sse_text)
            m = re.search(r"event: hello\ndata: (\{[^\n]+\})", sse_text)
            self.assertIsNotNone(m)
            hello_payload = json.loads(m.group(1))
            self.assertEqual(hello_payload["build_id"], build_id)
        finally:
            conn.close()

        # 2. In-place synapse UPDATE & activation (without new telemetry_events row) emit sqlite_change
        syn = self.tree.synapses_for_root(self.repo)
        a = "doc://docs/sync-engine.md"
        b = "skill://wal-doctor"
        now = time.time()
        syn.record_activation("upd-s1", a, now=now - 20)
        syn.record_activation("upd-s1", b, now=now - 18)

        sub_q = self.srv.broadcaster.subscribe()
        try:
            # Reinforce existing edge in-place via an external connection (same row count, higher coactivations)
            ext_tree = OrganonTree(db_path=self.db_path, home=self.home)
            ext_syn = ext_tree.synapses_for_root(self.repo)
            ext_syn.record_activation("upd-s1", a, now=now - 10)
            msg1 = json.loads(sub_q.get(timeout=2.0))
            self.assertEqual(msg1["kind"], "sqlite_change")

            # Soft-disconnect existing edge (same row count, invalid_at changed)
            ext_syn.disconnect(a, b, bidirectional=True, reason="test soft unbind")
            msg2 = json.loads(sub_q.get(timeout=2.0))
            self.assertEqual(msg2["kind"], "sqlite_change")

            # 3. In-place Markdown doc edit triggers fs_change (active client only)
            time.sleep(0.02)
            doc_path = self.repo / "docs" / "sync-engine.md"
            doc_path.write_text(
                "# Sync Engine\n\n## CRDT Loop\nUpdated content triggers live fs_change SSE.\n",
                encoding="utf-8",
            )
            msg3 = json.loads(sub_q.get(timeout=3.5))
            self.assertEqual(msg3["kind"], "fs_change")
        finally:
            self.srv.broadcaster.unsubscribe(sub_q)

        # 4. Verify HTML includes hot-reload, ping watchdog, tab-wake, and replay auto-refresh hooks
        _, raw_html = self._request_raw("GET", "/")
        html = raw_html.decode("utf-8")
        for token in (
            "checkUiBuildId",
            'addEventListener("hello"',
            'addEventListener("ping"',
            "onTabWake",
            "isFs",
            "scheduleReplayRefresh",
            "replayEventKey",
            "lastFetchedAt",
            "sameDay ? clock",
        ):
            self.assertIn(token, html)

    def test_wave1_to_wave3_ui_polish_modular_assembly_and_workspace_dedup(self) -> None:
        from organon.ui_server import _clean_excerpt, _resolve_ui_include, _ui_assets_dir, list_known_workspaces

        # 1. Path traversal guard on @include directives
        with self.assertRaises(ValueError):
            _resolve_ui_include(_ui_assets_dir(), "../ui_server.py")

        # 2. Word-boundary safe excerpting never chops ASCII words mid-token
        sample = "Delegate heavy research and multi-file project file drafts cleanly without chopping"
        ex = _clean_excerpt(sample, limit=57)
        self.assertTrue(ex.endswith("…"))
        self.assertNotIn("drafts cl", ex)

        # 3. Workspace dropdown filters transient brain/*/scratch dirs and disambiguates duplicate basenames
        w1 = self.base / "projA" / "website"
        w2 = self.base / "projB" / "website"
        scratch = self.base / "brain" / "abc-123" / "scratch"
        for d in (w1, w2, scratch):
            d.mkdir(parents=True, exist_ok=True)
        syn = self.tree.synapses_for_root(self.repo)
        now = time.time()
        syn.record_telemetry_event("activate", "s1", "doc://a.md", root=str(w1), now=now - 3)
        syn.record_telemetry_event("activate", "s1", "doc://b.md", root=str(w2), now=now - 2)
        syn.record_telemetry_event("activate", "s1", "doc://c.md", root=str(scratch), now=now - 1)
        ws_list = list_known_workspaces(self.tree, self.repo)
        names = [item["name"] for item in ws_list]
        roots = [item["root"] for item in ws_list]
        self.assertNotIn(str(scratch.resolve()), roots)
        self.assertIn("projA/website", names)
        self.assertIn("projB/website", names)

        # 4. Cumulative activation_count aggregation (base-URI aligned, deduped across activations & telemetry_events)
        doc_uri = "doc://docs/sync-engine.md"
        for idx in range(4):
            syn.record_activation("sess-act", f"{doc_uri}#crdt-loop" if idx % 2 else doc_uri, now=now - 50 + idx)
        for idx in range(2):
            syn.record_telemetry_event("activate", "sess-act", doc_uri, root=str(self.repo), now=now - 10 + idx)
        rule_uri = "rule://.agents/rules/sqlite-wal.md"
        for idx in range(3):
            syn.record_telemetry_event("activate", "sess-tel", f"{rule_uri}#top", root=str(self.repo), now=now - 5 + idx)
        snap = self._get_json("/api/snapshot")
        all_nodes = {
            c["uri"]: c
            for col in snap["knowledge_map"]["columns"].values()
            for c in col
        }
        self.assertEqual(all_nodes[doc_uri]["activation_count"], 4)
        self.assertEqual(all_nodes[rule_uri]["activation_count"], 3)

        # 5. Assembled HTML includes sleek scrollbars, SVG icons, Markdown viewer, interactive pyramid, Cmd+K, 3D tubes, log1p sizing & split-screen breakpoints
        status, raw = self._request_raw("GET", "/")
        self.assertEqual(status, 200)
        html = raw.decode("utf-8")
        for token in (
            "--scroll-thumb",
            "function uiIcon(",
            "function renderRichMarkdown(",
            "id=\"cmdkModal\"",
            "bindGlobalKeyboardAndCmdk",
            "renderLadderDrilldown",
            "ladder-drilldown",
            "sphereBlockers",
            "Math.log1p(act)",
            "edgeTubeInst",
            "createUnitCylinderGeometry",
            "star-act-pill",
            "@media (max-width: 1024px)",
            "@media (max-width: 1280px)",
        ):
            self.assertIn(token, html)


if __name__ == "__main__":
    unittest.main()

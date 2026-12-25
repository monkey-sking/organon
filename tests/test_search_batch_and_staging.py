"""Tests for intent-aware search (qa/retrieval + filters), batch activate, staged antibodies, and AMH fleeting bridge."""

from __future__ import annotations

import io
import json
import os
import pathlib
import sqlite3
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
import threading

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from organon.amh_bridge import amh_list_fleeting, amh_record
from organon.cli import main as cli_main
from organon.mcp_server import handle_rpc_request
from organon.tree import OrganonTree


class SearchBatchAndStagingTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.repo = self.base / "repo"
        self.home = self.base / "home"
        (self.repo / "docs" / "guides").mkdir(parents=True)
        (self.repo / "docs" / "notes").mkdir(parents=True)
        (self.home / ".config" / "organon" / "skills").mkdir(parents=True)

        # High-signal recent doc with explicit #tag
        self.doc_auth = self.repo / "docs" / "guides" / "auth-gateway.md"
        self.doc_auth.write_text(
            "# Auth Gateway Cache\n\n"
            "#security #cache\n\n"
            "Auth gateway cache invalidation protocol and token refresh flow.\n",
            encoding="utf-8",
        )
        # Second recent doc for batch activation
        self.doc_retry = self.repo / "docs" / "guides" / "retry-policy.md"
        self.doc_retry.write_text(
            "# Retry Policy\n\n"
            "#reliability\n\n"
            "Exponential backoff retry guidelines for upstream API calls.\n",
            encoding="utf-8",
        )
        # Old low-signal doc mentioning "cache" once in passing
        self.doc_old = self.repo / "docs" / "notes" / "old-diary.md"
        self.doc_old.write_text(
            "# Misc Diary\n\n"
            "Random notes about lunch, weather, and a brief mention of cache.\n",
            encoding="utf-8",
        )
        old_ts = time.time() - 30 * 86400
        os.utime(self.doc_old, (old_ts, old_ts))

        self.db_path = self.base / "synapses.db"
        self.tree = OrganonTree(
            db_path=self.db_path,
            home=self.home,
            include_global_mounts=False,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_search_modes_and_structured_filters(self) -> None:
        broad = self.tree.search("cache", branch="doc", root=self.repo, mode="retrieval", limit=10)
        broad_uris = [n.uri for _, n in broad]
        self.assertTrue(any(u.startswith("doc://docs/guides/auth-gateway.md") for u in broad_uris))
        self.assertTrue(any(u.startswith("doc://docs/notes/old-diary.md") for u in broad_uris))

        # path_prefix filter isolates docs/guides/
        pref = self.tree.search("cache", branch="doc", root=self.repo, path_prefix="docs/guides/", limit=10)
        pref_uris = [n.uri for _, n in pref]
        self.assertTrue(any(u.startswith("doc://docs/guides/auth-gateway.md") for u in pref_uris))
        self.assertFalse(any("old-diary" in u for u in pref_uris))

        # since_days filter excludes 30-day-old diary
        recent = self.tree.search("cache", branch="doc", root=self.repo, since_days=7, limit=10)
        recent_uris = [n.uri for _, n in recent]
        self.assertTrue(any(u.startswith("doc://docs/guides/auth-gateway.md") for u in recent_uris))
        self.assertFalse(any("old-diary" in u for u in recent_uris))

        # tags filter matches inline #security
        tagged = self.tree.search("cache", branch="doc", root=self.repo, tags=["security"], limit=10)
        tagged_uris = [n.uri for _, n in tagged]
        self.assertTrue(any(u.startswith("doc://docs/guides/auth-gateway.md") for u in tagged_uris))
        self.assertFalse(any("old-diary" in u for u in tagged_uris))

        # qa mode via MCP RPC trims weak noise & accepts filters
        resp = handle_rpc_request(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "organon_search",
                    "arguments": {
                        "query": "auth gateway cache",
                        "branch": "doc",
                        "mode": "qa",
                        "tags": ["security"],
                        "root": str(self.repo),
                    },
                },
            },
            self.tree,
        )
        assert resp is not None
        txt = resp["result"]["content"][0]["text"]
        self.assertIn("[mode=qa]", txt)
        self.assertIn("doc://docs/guides/auth-gateway.md", txt)
        self.assertNotIn("doc://docs/notes/old-diary.md", txt)

    def test_activate_batch_dedup_partial_failure_and_mcp(self) -> None:
        # Wire an explicit synapse from auth -> retry, plus auth -> external target
        syn = self.tree.synapses_for_root(self.repo)
        syn.connect("doc://docs/guides/auth-gateway.md", "doc://docs/guides/retry-policy.md", reason="related")
        syn.add_antibody(
            "doc://docs/guides/auth-gateway.md",
            "rule://guard-auth",
            hazard="Never cache 401 tokens",
            guard="pytest tests/test_auth.py",
        )

        # Batch activate with duplicate URI + one missing URI
        nodes, rendered, edges = self.tree.activate_batch(
            [
                "doc://docs/guides/auth-gateway.md",
                "doc://docs/guides/retry-policy.md",
                "doc://docs/guides/auth-gateway.md",  # duplicate
                "doc://docs/nonexistent.md",
            ],
            root=self.repo,
            session_id="batch-sess-1",
        )
        self.assertEqual(len(nodes), 2)
        self.assertIn("# Organon Batch Activation (2/3 leaves)", rendered)
        self.assertIn("=== [1/3] doc://docs/guides/auth-gateway.md ===", rendered)
        self.assertIn("=== [2/3] doc://docs/guides/retry-policy.md ===", rendered)
        self.assertIn("[NOT FOUND]", rendered)
        # Merged antibody should appear once; retry-policy already in batch should NOT be echoed in synapses footer
        self.assertIn("rule://guard-auth", rendered)
        self.assertNotIn("- `doc://docs/guides/retry-policy.md`", rendered)

        # MCP organon_activate with `uris` array
        resp = handle_rpc_request(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "organon_activate",
                    "arguments": {
                        "uris": ["doc://docs/guides/auth-gateway.md", "doc://docs/guides/retry-policy.md"],
                        "root": str(self.repo),
                        "session_id": "mcp-batch",
                    },
                },
            },
            self.tree,
        )
        assert resp is not None
        mcp_txt = resp["result"]["content"][0]["text"]
        self.assertIn("# Organon Batch Activation (2/2 leaves)", mcp_txt)
        self.assertIn("Auth gateway cache invalidation", mcp_txt)
        self.assertIn("Exponential backoff retry", mcp_txt)

    def test_staged_candidate_antibody_lifecycle(self) -> None:
        syn = self.tree.synapses_for_root(self.repo)
        src = "doc://docs/guides/auth-gateway.md"
        dst = "doc://docs/notes/old-diary.md"

        # 1. Stage candidate antibody
        syn.add_antibody(src, dst, hazard="Tentative token race hazard", guard="check.sh", staging=True)

        # Must NOT fire during spread() or activate()
        _, rendered_before, edges_before = self.tree.activate(src, root=self.repo, record_hebbian=False)
        self.assertNotIn("Tentative token race hazard", rendered_before)
        self.assertFalse(any(e.target_uri == dst for e in edges_before))

        # Must appear in list_candidate_antibodies() and survive prune_orphans
        staged = syn.list_candidate_antibodies()
        self.assertEqual(len(staged), 1)
        self.assertEqual(staged[0].kind, "candidate_antibody")
        self.assertIn("🧪 [staged]", staged[0].reason)

        syn.prune(valid_uris={src})
        self.assertEqual(len(syn.list_candidate_antibodies()), 1)

        # MCP list_staged & promote
        list_resp = handle_rpc_request(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "organon_synapses",
                    "arguments": {"list_staged": True, "root": str(self.repo)},
                },
            },
            self.tree,
        )
        assert list_resp is not None
        self.assertIn("Staged candidate antibodies (1):", list_resp["result"]["content"][0]["text"])

        promo_resp = handle_rpc_request(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "organon_synapses",
                    "arguments": {"uri": src, "connect_to": dst, "promote": True, "root": str(self.repo)},
                },
            },
            self.tree,
        )
        assert promo_resp is not None
        self.assertIn("Promoted staged candidate antibody", promo_resp["result"]["content"][0]["text"])
        self.assertEqual(len(syn.list_candidate_antibodies()), 0)

        # Now MUST fire as active immune antibody!
        _, rendered_after, edges_after = self.tree.activate(src, root=self.repo, record_hebbian=False)
        self.assertIn("🛡️ Tentative token race hazard", rendered_after)
        self.assertTrue(any(e.target_uri == dst and e.kind == "antibody" for e in edges_after))

        # Re-staging an already-active antibody MUST NOT downgrade it
        syn.add_antibody(src, dst, hazard="Attempted downgrade", staging=True)
        self.assertEqual(len(syn.list_candidate_antibodies()), 0)
        _, rendered_still, _ = self.tree.activate(src, root=self.repo, record_hebbian=False)
        self.assertIn("🛡️ Tentative token race hazard", rendered_still)

        # Discard staged candidate cleanly
        syn.add_antibody(src, "rule://temp-discard", hazard="False alarm", staging=True)
        self.assertEqual(len(syn.list_candidate_antibodies()), 1)
        removed = syn.discard_candidate_antibody(src, "rule://temp-discard")
        self.assertEqual(removed, 1)
        self.assertEqual(len(syn.list_candidate_antibodies()), 0)

    def test_amh_fleeting_bridge_http_and_sqlite_fallback(self) -> None:
        recorded_payloads = []

        class MockAMHHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                return

            def do_GET(self):
                if self.path.startswith("/api/memory/fleeting"):
                    body = json.dumps(
                        {
                            "ok": True,
                            "total": 1,
                            "items": [
                                {
                                    "id": "fl-001",
                                    "kind": "note",
                                    "project": "demo",
                                    "source": "claude",
                                    "ts": "2026-12-18T10:00:00Z",
                                    "text": "Tentative retry timeout finding",
                                }
                            ],
                        }
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self):
                if self.path == "/api/record":
                    length = int(self.headers.get("Content-Length", "0"))
                    raw = self.rfile.read(length).decode("utf-8")
                    recorded_payloads.append(json.loads(raw))
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"ok": true, "fleeting": true}')
                    return
                self.send_response(404)
                self.end_headers()

        srv = HTTPServer(("127.0.0.1", 0), MockAMHHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            base_url = f"http://127.0.0.1:{port}"
            fl = amh_list_fleeting(limit=10, base_url=base_url)
            self.assertEqual(fl["mode"], "http")
            self.assertEqual(len(fl["items"]), 1)
            self.assertEqual(fl["items"][0]["id"], "fl-001")

            rec = amh_record("staged note", kind="correction", fleeting=True, base_url=base_url)
            self.assertTrue(rec["ok"])
            self.assertTrue(rec["fleeting"])
            self.assertEqual(recorded_payloads[0]["fleeting"], True)
        finally:
            srv.shutdown()
            srv.server_close()

        # Also test read-only SQLite fallback for memory://amh/fleeting
        amh_dir = self.home / ".ai-memory"
        amh_dir.mkdir(parents=True)
        (amh_dir / "BOOTSTRAP.md").write_text("# Bootstrap\n", encoding="utf-8")
        db_file = amh_dir / "search-index.db"
        with sqlite3.connect(str(db_file)) as conn:
            conn.execute(
                "CREATE VIRTUAL TABLE search_index USING fts5(entity_type, entity_id, title, content, kind, project, tags, ts)"
            )
            conn.execute(
                "INSERT INTO search_index VALUES ('fleeting', 'fl-sql-1', '', 'staged sql thought', 'note', 'organon', '', '2026-12-18T11:00:00Z')"
            )
            conn.commit()
        node, rendered, _ = self.tree.activate("memory://amh/fleeting", root=self.repo, record_hebbian=False)
        self.assertIsNotNone(node)
        self.assertIn("fl-sql-1", rendered)
        self.assertIn("staged sql thought", rendered)

        # Single fleeting item activation (`memory://amh/fleeting/<id>`)
        item_node, item_rendered, _ = self.tree.activate(
            "memory://amh/fleeting/fl-sql-1", root=self.repo, record_hebbian=False
        )
        self.assertIsNotNone(item_node)
        assert item_node is not None
        self.assertEqual(item_node.uri, "memory://amh/fleeting/fl-sql-1")
        self.assertIn("AMH Fleeting (fl-sql-1)", item_rendered)
        self.assertIn("staged sql thought", item_rendered)

        missing_node, _, _ = self.tree.activate(
            "memory://amh/fleeting/does-not-exist", root=self.repo, record_hebbian=False
        )
        self.assertIsNone(missing_node)

    def test_relative_memory_uri_activation_and_traversal_rejection(self) -> None:
        amh_dir = self.home / ".ai-memory"
        (amh_dir / "notes").mkdir(parents=True)
        (amh_dir / "MEMORY.md").write_text("# Shared Memory\nDurable cross-AI memory body.\n", encoding="utf-8")
        (amh_dir / "notes" / "daily.md").write_text("# Daily Note\nCaptured retro insight.\n", encoding="utf-8")

        # Valid relative URIs under AMH directory activate cleanly
        mem_node, mem_rendered, _ = self.tree.activate("memory://MEMORY.md", root=self.repo, record_hebbian=False)
        self.assertIsNotNone(mem_node)
        assert mem_node is not None
        self.assertEqual(mem_node.uri, "memory://MEMORY.md")
        self.assertIn("Durable cross-AI memory body.", mem_rendered)

        nested_node, nested_rendered, _ = self.tree.activate(
            "memory://notes/daily.md", root=self.repo, record_hebbian=False
        )
        self.assertIsNotNone(nested_node)
        assert nested_node is not None
        self.assertEqual(nested_node.uri, "memory://notes/daily.md")
        self.assertIn("Captured retro insight.", nested_rendered)

        # Path traversal via `..`, absolute path, and escaping symlinks must return None
        secret_file = self.base / "outside-secret.md"
        secret_file.write_text("TOP SECRET\n", encoding="utf-8")
        escape_link = amh_dir / "escape.md"
        escape_link.symlink_to(secret_file)

        for bad_uri in (
            "memory://../outside-secret.md",
            "memory://notes/../../outside-secret.md",
            "memory://escape.md",
            f"memory://{secret_file}",
            "memory://nonexistent.md",
        ):
            bad_node, _, _ = self.tree.activate(bad_uri, root=self.repo, record_hebbian=False)
            self.assertIsNone(bad_node, f"Expected traversal/invalid URI to be rejected: {bad_uri}")

    def test_cli_search_mode_and_batch_activate(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(
                [
                    "activate",
                    "doc://docs/guides/auth-gateway.md",
                    "doc://docs/guides/retry-policy.md",
                    "--root",
                    str(self.repo),
                    "--no-record",
                ]
            )
        self.assertEqual(rc, 0)
        self.assertIn("# Organon Batch Activation (2/2 leaves)", buf.getvalue())


if __name__ == "__main__":
    unittest.main()

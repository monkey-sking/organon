"""Tests for Organon <-> AMH protocol bridge, native memory dedup, and write-back."""

from __future__ import annotations

import json
import os
import pathlib
import sqlite3
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from organon.amh_bridge import (
    _bootstrap_path,
    _fts_db_path,
    amh_ingested_native_paths,
    amh_list_corrections,
    amh_record,
    amh_search,
    format_amh_results,
    resolve_amh_dir,
)
from organon.distill import analyze_distillation
from organon.hosts import default_host_targets
from organon.providers.memory import MemoryProvider
from organon.slim import audit_bloat
from organon.tap import infer_uri_from_hook_event
from organon.tree import OrganonTree


def _create_fake_fts_db(db_path: pathlib.Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            """
            CREATE VIRTUAL TABLE search_index USING fts5(
                entity_type, entity_id, title, content, kind, project, tags, ts,
                tokenize='unicode61'
            )
            """
        )
        conn.execute(
            """
            INSERT INTO search_index (entity_type, entity_id, title, content, kind, project, tags, ts)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "memory",
                "mem-corr-1",
                "",
                "禁 止 直 接 编 辑 inbox/events.jsonl，必 须 走 CLI record",
                "correction",
                "ai-memory-hub",
                "workflow safety",
                "2026-12-06T01:00:00Z",
            ),
        )
        conn.execute(
            """
            INSERT INTO search_index (entity_type, entity_id, title, content, kind, project, tags, ts)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "memory",
                "mem-turn-1",
                "",
                "Organon protocol bridge uses fast FTS5 endpoint",
                "turn",
                "organon",
                "auto-capture",
                "2026-12-06T01:10:00Z",
            ),
        )


class AmhBridgeTests(unittest.TestCase):
    def test_sqlite_readonly_search_and_corrections(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_home = pathlib.Path(td)
            _create_fake_fts_db(fake_home / ".ai-memory" / "search-index.db")

            res = amh_search("inbox", home=fake_home)
            self.assertEqual(res["mode"], "sqlite-ro")
            self.assertEqual(len(res["items"]), 1)
            # CJK detokenizer should collapse all spaces between Chinese characters
            self.assertIn("禁止直接编辑", res["items"][0]["content"])
            formatted = format_amh_results(res, "AMH Search: inbox")
            self.assertIn("via AMH sqlite-ro", formatted)

            recall = amh_search("protocol", recall_turns=True, home=fake_home)
            self.assertEqual(recall["mode"], "sqlite-ro")
            self.assertEqual(len(recall["items"]), 1)
            self.assertEqual(recall["items"][0]["kind"], "turn")

            corr = amh_list_corrections(home=fake_home)
            self.assertEqual(corr["mode"], "sqlite-ro")
            self.assertEqual(len(corr["items"]), 1)
            self.assertEqual(corr["items"][0]["uri"], "memory://amh/correction/mem-corr-1")

            # MemoryProvider activate works directly via FTS5 without any CLI binary
            prov = MemoryProvider(home=fake_home, include_global_mounts=False)
            node, text = prov.activate("amh/corrections")  # type: ignore[misc]
            self.assertIsNotNone(node)
            self.assertIn("禁止直接编辑", text)

            node2, text2 = prov.activate("search/inbox")  # type: ignore[misc]
            self.assertIsNotNone(node2)
            self.assertIn("via AMH sqlite-ro", text2)

    def test_http_fast_path_and_record_writeback(self) -> None:
        recorded: List[Dict[str, Any]] = []

        class MockAmhHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                if self.path.startswith("/api/fts"):
                    body = json.dumps(
                        {
                            "ok": True,
                            "elapsedMs": 2,
                            "results": [
                                {
                                    "entityType": "memory",
                                    "entityId": "http-corr-9",
                                    "title": "",
                                    "content": "Never edit ledger.jsonl directly",
                                    "kind": "correction",
                                    "project": "ai-memory-hub",
                                    "tags": "safety",
                                    "ts": "2026-12-06T02:00:00Z",
                                    "score": 1.5,
                                }
                            ],
                        }
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:  # noqa: N802
                if self.path == "/api/record":
                    length = int(self.headers.get("Content-Length", "0"))
                    raw = self.rfile.read(length).decode("utf-8")
                    recorded.append(json.loads(raw))
                    body = json.dumps({"ok": True}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), MockAmhHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            url = f"http://127.0.0.1:{srv.server_port}"
            with tempfile.TemporaryDirectory() as td:
                fake_home = pathlib.Path(td)
                res = amh_search("ledger", home=fake_home, base_url=url)
                self.assertEqual(res["mode"], "http")
                self.assertEqual(res["items"][0]["entityId"], "http-corr-9")

                write_res = amh_record(
                    "[Organon Antibody] rule://a -> doc://retro: avoid raw write",
                    kind="correction",
                    project="demo",
                    tags=["organon", "antibody"],
                    home=fake_home,
                    base_url=url,
                )
                self.assertTrue(write_res["ok"])
                self.assertEqual(write_res["mode"], "http")
                self.assertEqual(len(recorded), 1)
                self.assertEqual(recorded[0]["source"], "organon")
                self.assertEqual(recorded[0]["kind"], "correction")
                # Never creates ~/.ai-memory files directly
                self.assertFalse((fake_home / ".ai-memory").exists())
        finally:
            srv.shutdown()
            srv.server_close()

    def test_native_memory_dedup_skips_already_ingested_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_home = pathlib.Path(td)
            wb_dir = fake_home / ".workbuddy" / "memory"
            wb_dir.mkdir(parents=True)
            ingested_file = wb_dir / "already_merged_memory.md"
            ingested_file.write_text("# Old merged note\n", encoding="utf-8")
            fresh_file = wb_dir / "fresh_note.md"
            fresh_file.write_text("# Fresh unmerged note\n", encoding="utf-8")

            bp = fake_home / ".ai-memory" / "BOOTSTRAP.md"
            bp.parent.mkdir(parents=True)
            bp.write_text(
                f"# Bootstrap\n\n- [workbuddy/preference] Merged pref 来源文件：{ingested_file}\n",
                encoding="utf-8",
            )

            ingested = amh_ingested_native_paths(home=fake_home)
            self.assertIn(str(ingested_file.resolve()), ingested)

            prov = MemoryProvider(home=fake_home, include_global_mounts=False)
            uris = {leaf.uri for leaf in prov.list_leaves()}
            self.assertNotIn("memory://host/workbuddy/already_merged_memory.md", uris)
            self.assertIn("memory://host/workbuddy/fresh_note.md", uris)
            self.assertIn("memory://amh/corrections", uris)

    def test_distill_includes_fts_corrections_and_bridge_status(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_home = pathlib.Path(td)
            repo = fake_home / "demo-repo"
            repo.mkdir()
            (repo / "AGENTS.md").write_text("# Demo rules\n", encoding="utf-8")
            _create_fake_fts_db(fake_home / ".ai-memory" / "search-index.db")

            tree = OrganonTree(
                db_path=fake_home / "syn.db",
                home=fake_home,
                include_global_mounts=False,
            )
            data = analyze_distillation(tree, root=repo)
            self.assertEqual(data["amh_bridge"]["mode"], "sqlite-ro")  # type: ignore[index]
            self.assertEqual(len(data["amh_corrections"]), 1)  # type: ignore[arg-type]

    def test_resolve_amh_dir_env_override_and_synthetic_home_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            custom_amh = base / "custom-amh"
            custom_amh.mkdir()
            (custom_amh / "BOOTSTRAP.md").write_text("# Custom Bootstrap\n", encoding="utf-8")
            (custom_amh / "MEMORY.md").write_text("# Custom Full Memory\n" + ("x" * 200), encoding="utf-8")
            note_file = custom_amh / "notes" / "alpha.md"
            note_file.parent.mkdir(parents=True)
            note_file.write_text("# Alpha Note\n", encoding="utf-8")

            fake_home = base / "synthetic-home"
            fake_home.mkdir()
            repo = base / "repo"
            repo.mkdir()

            with mock.patch.dict(os.environ, {"AI_MEMORY_DIR": str(custom_amh)}, clear=False):
                # Default home=None and real Path.home() honor AI_MEMORY_DIR
                self.assertEqual(resolve_amh_dir(), custom_amh)
                self.assertEqual(resolve_amh_dir(pathlib.Path.home()), custom_amh)
                self.assertEqual(_fts_db_path(), custom_amh / "search-index.db")
                self.assertEqual(_bootstrap_path(), custom_amh / "BOOTSTRAP.md")
                self.assertEqual(MemoryProvider()._bootstrap_path(), custom_amh / "BOOTSTRAP.md")

                # Callers route through resolve_amh_dir()
                codex_target = next(t for t in default_host_targets() if t.name == "codex-app")
                self.assertEqual(codex_target.path, custom_amh / "tools" / "codex-app-shared-memory.md")

                inferred = infer_uri_from_hook_event(
                    {"tool_name": "Read", "tool_input": {"file_path": str(note_file)}, "cwd": str(repo)}
                )
                self.assertIsNotNone(inferred)
                assert inferred is not None
                self.assertEqual(inferred[0], "memory://notes/alpha.md")

                inferred_boot = infer_uri_from_hook_event(
                    {
                        "tool_name": "Read",
                        "tool_input": {"file_path": str(custom_amh / "BOOTSTRAP.md")},
                        "cwd": str(repo),
                    }
                )
                self.assertIsNotNone(inferred_boot)
                assert inferred_boot is not None
                self.assertEqual(inferred_boot[0], "memory://bootstrap")

                # Synthetic home stays isolated from host AI_MEMORY_DIR
                self.assertEqual(resolve_amh_dir(fake_home), fake_home / ".ai-memory")
                self.assertEqual(_fts_db_path(fake_home), fake_home / ".ai-memory" / "search-index.db")
                self.assertEqual(_bootstrap_path(fake_home), fake_home / ".ai-memory" / "BOOTSTRAP.md")
                self.assertEqual(
                    MemoryProvider(home=fake_home)._bootstrap_path(),
                    fake_home / ".ai-memory" / "BOOTSTRAP.md",
                )
                codex_iso = next(t for t in default_host_targets(fake_home) if t.name == "codex-app")
                self.assertEqual(codex_iso.path, fake_home / ".ai-memory" / "tools" / "codex-app-shared-memory.md")

                # audit_bloat honors AI_MEMORY_DIR for default home and isolates synthetic home
                bloat_env = audit_bloat(root=repo)
                self.assertGreater(bloat_env["memory"]["full_memory_bytes"], 200)
                self.assertGreater(bloat_env["memory"]["bootstrap_bytes"], 0)

                bloat_iso = audit_bloat(root=repo, home=fake_home)
                self.assertEqual(bloat_iso["memory"]["full_memory_bytes"], 0)
                self.assertEqual(bloat_iso["memory"]["bootstrap_bytes"], 0)

            with mock.patch.dict(os.environ, {"AI_MEMORY_DIR": "~/expanded-amh"}, clear=False):
                self.assertEqual(resolve_amh_dir(), pathlib.Path.home() / "expanded-amh")


if __name__ == "__main__":
    unittest.main()

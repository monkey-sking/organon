"""Unit tests for Organon P1 reliability fixes (host sync, startup markers, CLI contracts, AMH HTTP sync)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import pathlib
import shlex
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Tuple
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from organon.amh_bridge import amh_record
from organon.cli import main as cli_main
from organon.hosts import (
    _apply_to_text,
    has_full_memory_startup,
    inspect_host_hooks,
    inspect_hosts,
    install_host_hooks,
    install_hosts,
)
from organon.slim import apply_slim, audit_bloat
from organon.tree import OrganonTree
from organon.ui_server import run_ui_server


class HostSyncHardeningTests(unittest.TestCase):
    def test_invalid_claude_settings_json_fails_closed_and_preserves_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_home = pathlib.Path(td)
            claude_dir = fake_home / ".claude"
            claude_dir.mkdir(parents=True)
            settings_path = claude_dir / "settings.json"
            malformed = '{\n  "theme": "dark",\n  "hooks": {},\n}\n'
            settings_path.write_text(malformed, encoding="utf-8")

            outcomes = install_host_hooks(home=fake_home)
            claude_outcomes = [o for o in outcomes if o["host"] == "claude-hooks"]
            self.assertEqual(len(claude_outcomes), 1)
            self.assertEqual(claude_outcomes[0]["status"], "error")
            self.assertIn("Invalid JSON", str(claude_outcomes[0].get("error", "")))
            self.assertEqual(settings_path.read_text(encoding="utf-8"), malformed)

    def test_non_dict_claude_settings_json_fails_closed_and_preserves_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_home = pathlib.Path(td)
            claude_dir = fake_home / ".claude"
            claude_dir.mkdir(parents=True)
            settings_path = claude_dir / "settings.json"
            raw_list = '["not", "an", "object"]\n'
            settings_path.write_text(raw_list, encoding="utf-8")

            outcomes = install_host_hooks(home=fake_home)
            claude_outcomes = [o for o in outcomes if o["host"] == "claude-hooks"]
            self.assertEqual(len(claude_outcomes), 1)
            self.assertEqual(claude_outcomes[0]["status"], "error")
            self.assertIn("Expected JSON object", str(claude_outcomes[0].get("error", "")))
            self.assertEqual(settings_path.read_text(encoding="utf-8"), raw_list)

    def test_colocated_user_hooks_preserved_and_backup_created_and_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_home = pathlib.Path(td)
            claude_dir = fake_home / ".claude"
            claude_dir.mkdir(parents=True)
            settings_path = claude_dir / "settings.json"

            user_hook_post = {"type": "command", "command": "my-audit-logger --post", "timeout": 10}
            user_hook_prompt = {"type": "command", "command": "my-prompt-guard", "timeout": 3}
            initial = {
                "permissions": {"allow": ["Read"]},
                "hooks": {
                    "PostToolUse": [
                        {
                            "matcher": "Read|Edit|Write|mcp__.*",
                            "hooks": [
                                user_hook_post,
                                {"type": "command", "command": "/old/bin/orgn tap --source claude", "timeout": 2},
                            ],
                        }
                    ],
                    "UserPromptSubmit": [
                        {
                            "hooks": [user_hook_prompt],
                        }
                    ],
                },
            }
            original_raw = json.dumps(initial, indent=2) + "\n"
            settings_path.write_text(original_raw, encoding="utf-8")

            with mock.patch("organon.hosts.shutil.which", return_value="/usr/local/bin/orgn"):
                out1 = install_host_hooks(home=fake_home)
                out2 = install_host_hooks(home=fake_home)

            cl1 = [o for o in out1 if o["host"] == "claude-hooks"][0]
            cl2 = [o for o in out2 if o["host"] == "claude-hooks"][0]
            self.assertEqual(cl1["status"], "updated")
            self.assertIn("backup", cl1)
            self.assertEqual(cl2["status"], "unchanged")

            backup_path = pathlib.Path(str(cl1["backup"]))
            self.assertTrue(backup_path.is_file())
            self.assertEqual(backup_path.read_text(encoding="utf-8"), original_raw)

            updated = json.loads(settings_path.read_text(encoding="utf-8"))
            self.assertEqual(updated["permissions"], {"allow": ["Read"]})

            post_hooks = updated["hooks"]["PostToolUse"][0]["hooks"]
            self.assertEqual(len(post_hooks), 2)
            self.assertEqual(post_hooks[0], user_hook_post)
            self.assertEqual(post_hooks[1]["command"], "/usr/local/bin/orgn tap --source claude")
            self.assertEqual(post_hooks[1]["timeout"], 5)

            prompt_hooks = updated["hooks"]["UserPromptSubmit"][0]["hooks"]
            self.assertEqual(len(prompt_hooks), 2)
            self.assertEqual(prompt_hooks[0], user_hook_prompt)
            self.assertEqual(prompt_hooks[1]["command"], "/usr/local/bin/orgn hook recall --source claude")

    def test_shlex_quote_for_spaced_orgn_bin_across_antigravity_and_claude(self) -> None:
        spaced_bin = "/opt/my tools/organon bin/orgn"
        expected_quoted = shlex.quote(spaced_bin)

        with tempfile.TemporaryDirectory() as td:
            fake_home = pathlib.Path(td)
            (fake_home / ".gemini").mkdir(parents=True)
            (fake_home / ".claude").mkdir(parents=True)

            with mock.patch("organon.hosts.shutil.which", return_value=spaced_bin):
                outcomes = install_host_hooks(home=fake_home)

            statuses = {o["host"]: o["status"] for o in outcomes}
            self.assertEqual(statuses["antigravity-hooks"], "installed")
            self.assertEqual(statuses["claude-hooks"], "updated")

            ag_hooks = json.loads(
                (fake_home / ".gemini" / "config" / "plugins" / "organon-tap" / "hooks.json").read_text(encoding="utf-8")
            )
            ag_post_cmd = ag_hooks["organon-tap"]["PostToolUse"][0]["hooks"][0]["command"]
            ag_pre_cmd = ag_hooks["organon-tap"]["PreInvocation"][0]["command"]
            self.assertEqual(ag_post_cmd, f"{expected_quoted} tap --source antigravity")
            self.assertEqual(ag_pre_cmd, f"{expected_quoted} hook recall --source antigravity")

            cl_settings = json.loads((fake_home / ".claude" / "settings.json").read_text(encoding="utf-8"))
            cl_post_cmd = cl_settings["hooks"]["PostToolUse"][0]["hooks"][0]["command"]
            cl_prompt_cmd = cl_settings["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
            cl_compact_cmd = cl_settings["hooks"]["PreCompact"][0]["hooks"][0]["command"]
            self.assertEqual(cl_post_cmd, f"{expected_quoted} tap --source claude")
            self.assertEqual(cl_prompt_cmd, f"{expected_quoted} hook recall --source claude")
            self.assertEqual(cl_compact_cmd, f"{expected_quoted} tap --source claude --event pre-compact")

            # Verify inspect_host_hooks still detects quoted spaced binary paths
            hook_status = inspect_host_hooks(home=fake_home)
            self.assertTrue(hook_status["antigravity"])
            self.assertTrue(hook_status["claude"])

            # Verify second run is idempotent for both Antigravity and Claude Code
            with mock.patch("organon.hosts.shutil.which", return_value=spaced_bin):
                outcomes2 = install_host_hooks(home=fake_home)
            statuses2 = {o["host"]: o["status"] for o in outcomes2}
            self.assertEqual(statuses2["antigravity-hooks"], "unchanged")
            self.assertEqual(statuses2["claude-hooks"], "unchanged")

    def test_atomic_writes_use_same_directory_temp_file_and_os_replace(self) -> None:
        replace_calls: List[Tuple[pathlib.Path, pathlib.Path]] = []
        real_replace = os.replace

        def tracking_replace(src: Any, dst: Any) -> None:
            replace_calls.append((pathlib.Path(src), pathlib.Path(dst)))
            real_replace(src, dst)

        with tempfile.TemporaryDirectory() as td:
            fake_home = pathlib.Path(td)
            (fake_home / ".gemini").mkdir(parents=True)
            (fake_home / ".claude").mkdir(parents=True)
            codex_md = fake_home / ".codex" / "AGENTS.md"
            codex_md.parent.mkdir(parents=True)
            codex_md.write_text(
                "Read the shared memory snapshot at `~/.ai-memory/MEMORY.md` when available.\n",
                encoding="utf-8",
            )

            with mock.patch("organon.hosts.os.replace", side_effect=tracking_replace):
                install_hosts(home=fake_home, with_hooks=True)

            replaced_targets = {dst.name for _, dst in replace_calls}
            self.assertIn("AGENTS.md", replaced_targets)
            self.assertIn("plugin.json", replaced_targets)
            self.assertIn("hooks.json", replaced_targets)
            self.assertIn("settings.json", replaced_targets)

            for src, dst in replace_calls:
                self.assertEqual(src.parent, dst.parent)
                self.assertTrue(src.name.endswith(".tmp"))
                self.assertFalse(src.exists())


class StartupTemplateMatchingTests(unittest.TestCase):
    def test_amh_memory_startup_marker_block_rewrite_and_idempotency(self) -> None:
        doc = (
            "## Shared AI Memory\n\n"
            "<!-- AMH_MEMORY_STARTUP v1 -->\n"
            "Read `/var/tmp/my memory/.ai-memory/MEMORY.md` for durable cross-assistant context.\n"
            "<!-- /AMH_MEMORY_STARTUP -->\n\n"
            "Do not edit `/var/tmp/my memory/.ai-memory/memories/ledger.jsonl` or `/var/tmp/my memory/.ai-memory/MEMORY.md` directly.\n"
        )
        self.assertTrue(has_full_memory_startup(doc))

        once = _apply_to_text(doc)
        self.assertIn("<!-- AMH_MEMORY_STARTUP v1 -->", once)
        self.assertIn("<!-- /AMH_MEMORY_STARTUP -->", once)
        self.assertIn("`/var/tmp/my memory/.ai-memory/BOOTSTRAP.md`", once)
        self.assertIn(
            "Do not edit `/var/tmp/my memory/.ai-memory/memories/ledger.jsonl` or `/var/tmp/my memory/.ai-memory/MEMORY.md` directly.",
            once,
        )
        self.assertFalse(has_full_memory_startup(once))

        twice = _apply_to_text(once)
        self.assertEqual(once, twice)

    def test_all_four_current_amh_prose_templates_and_legacy_bullet_format(self) -> None:
        templates = {
            "AGENTS.md": (
                "## Shared AI Memory\n\n"
                "Read the shared memory snapshot at `~/.ai-memory/MEMORY.md` when available.\n\n"
                "Do not edit `~/.ai-memory/memories/ledger.jsonl` or `~/.ai-memory/MEMORY.md` directly.\n"
            ),
            "CLAUDE.md": (
                "## Shared AI Memory\n\n"
                "Read `~/.ai-memory/MEMORY.md` for durable cross-assistant context.\n\n"
                "Do not edit `~/.ai-memory/memories/ledger.jsonl` or `~/.ai-memory/MEMORY.md` directly.\n"
            ),
            "GEMINI.md": (
                "## Shared AI Memory\n\n"
                "Use `~/.ai-memory/MEMORY.md` as the shared durable memory snapshot.\n\n"
                "Do not edit `~/.ai-memory/memories/ledger.jsonl` or `~/.ai-memory/MEMORY.md` directly.\n"
            ),
            "shared-instructions.md": (
                "# Shared AI Memory\n\n"
                "At the start of a session, read `~/.ai-memory/MEMORY.md` if it exists and use it as durable user/project context.\n\n"
                "Do not edit `~/.ai-memory/memories/ledger.jsonl` or `~/.ai-memory/MEMORY.md` directly. After appending a durable memory event, run `ai-memory-hub sync`.\n"
            ),
            "legacy-bullet": (
                "- At session start, read `~/.ai-memory/MEMORY.md` when available before making project or workflow assumptions.\n"
                "Do not edit `~/.ai-memory/MEMORY.md` directly.\n"
            ),
        }

        for name, content in templates.items():
            with self.subTest(template=name):
                self.assertTrue(has_full_memory_startup(content))
                rewritten = _apply_to_text(content)
                self.assertIn("`~/.ai-memory/BOOTSTRAP.md`", rewritten)
                self.assertIn("Do not edit", rewritten)
                self.assertIn("MEMORY.md` directly", rewritten)
                self.assertFalse(has_full_memory_startup(rewritten))
                self.assertEqual(rewritten, _apply_to_text(rewritten))

    def test_inspect_hosts_and_slim_audit_on_all_four_templates(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_home = pathlib.Path(td)
            repo = fake_home / "repo"
            repo.mkdir()

            files = {
                fake_home / ".codex" / "AGENTS.md": "Read the shared memory snapshot at `~/.ai-memory/MEMORY.md` when available.\n",
                fake_home / ".claude" / "CLAUDE.md": "Read `~/.ai-memory/MEMORY.md` for durable cross-assistant context.\n",
                fake_home / ".gemini" / "GEMINI.md": "Use `~/.ai-memory/MEMORY.md` as the shared durable memory snapshot.\n",
                fake_home / ".ai-memory" / "tools" / "codex-app-shared-memory.md": (
                    "At the start of a session, read `~/.ai-memory/MEMORY.md` if it exists and use it as durable user/project context.\n"
                ),
            }
            for fp, text in files.items():
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_text(text, encoding="utf-8")

            audit_before = audit_bloat(root=repo, home=fake_home)
            self.assertEqual(
                set(audit_before["memory"]["hosts_loading_full_memory"]),
                {"codex", "claude", "antigravity", "codex-app"},
            )

            apply_slim(root=repo, home=fake_home)

            audit_after = audit_bloat(root=repo, home=fake_home)
            self.assertEqual(audit_after["memory"]["hosts_loading_full_memory"], [])

            inspected = {row["host"]: row for row in inspect_hosts(home=fake_home)}
            for host_name in ("codex", "claude", "antigravity", "codex-app"):
                self.assertTrue(inspected[host_name]["bootstrap_startup"], host_name)


class CliContractTests(unittest.TestCase):
    def test_slim_restore_json_returns_exit_code_1_when_not_restored(self) -> None:
        out = io.StringIO()
        err = io.StringIO()
        with mock.patch(
            "organon.cli.restore_slim",
            return_value={"status": "error", "message": "No slim backups found"},
        ):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = cli_main(["slim", "--restore", "--json"])
        self.assertEqual(rc, 1)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["status"], "error")

    def test_synapses_connect_and_disconnect_without_uri_exit_2(self) -> None:
        for flag in ("--connect", "--disconnect"):
            with self.subTest(flag=flag):
                out = io.StringIO()
                err = io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    rc = cli_main(["synapses", flag, "rule://b"])
                self.assertEqual(rc, 2)
                self.assertIn("require a source <uri>", err.getvalue())

    def test_explicit_nonexistent_root_rejected_at_cli_boundary(self) -> None:
        missing = "/tmp/organon-nonexistent-root-xyz-987654321"
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli_main(["search", "test", "--root", missing])
        self.assertNotEqual(rc, 0)
        self.assertIn("does not exist", err.getvalue())

        # Programmatic OrganonTree.resolve_root remains unchanged
        resolved = OrganonTree.resolve_root(missing)
        self.assertEqual(resolved, pathlib.Path(missing).resolve())

    def test_ui_out_of_range_port_rejected_in_cli_and_ui_server(self) -> None:
        for bad_port in ("99999", "-1"):
            with self.subTest(port=bad_port):
                out = io.StringIO()
                err = io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    rc = cli_main(["ui", "--port", bad_port, "--no-open"])
                self.assertNotEqual(rc, 0)
                self.assertIn("--port must be between 0 and 65535", err.getvalue())

        # Direct run_ui_server call with out-of-range port catches OverflowError/ValueError cleanly
        with tempfile.TemporaryDirectory() as td:
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = run_ui_server(root=td, port=99999, open_browser=False, strict_port=True)
            self.assertEqual(rc, 1)
            self.assertIn("failed to bind Organon UI", err.getvalue())


class AmhRecordHttpSyncTests(unittest.TestCase):
    def _run_mock_server(
        self,
        record_response: Dict[str, Any],
        sync_status: int = 200,
        sync_response: Dict[str, Any] | None = None,
    ) -> Tuple[ThreadingHTTPServer, List[str]]:
        calls: List[str] = []
        sync_body = sync_response if sync_response is not None else {"ok": True}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                if length:
                    self.rfile.read(length)
                calls.append(self.path)
                if self.path == "/api/record":
                    data = json.dumps(record_response).encode("utf-8")
                    self.send_response(200)
                elif self.path == "/api/sync":
                    data = json.dumps(sync_body).encode("utf-8")
                    self.send_response(sync_status)
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        return srv, calls

    def test_http_record_with_synced_true_completes_in_one_request(self) -> None:
        srv, calls = self._run_mock_server({"ok": True, "id": "m1", "synced": True})
        try:
            url = f"http://127.0.0.1:{srv.server_port}"
            with tempfile.TemporaryDirectory() as td:
                res = amh_record("durable fact", home=pathlib.Path(td), base_url=url)
            self.assertTrue(res["ok"])
            self.assertEqual(res["mode"], "http")
            self.assertTrue(res["synced"])
            self.assertEqual(calls, ["/api/record"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_http_record_legacy_daemon_falls_back_to_api_sync(self) -> None:
        srv, calls = self._run_mock_server({"ok": True, "id": "m2"}, sync_status=200, sync_response={"ok": True})
        try:
            url = f"http://127.0.0.1:{srv.server_port}"
            with tempfile.TemporaryDirectory() as td:
                res = amh_record("durable fact", home=pathlib.Path(td), base_url=url)
            self.assertTrue(res["ok"])
            self.assertEqual(res["mode"], "http")
            self.assertTrue(res["synced"])
            self.assertEqual(calls, ["/api/record", "/api/sync"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_http_record_sync_failure_reports_synced_false_without_duplicate_cli_call(self) -> None:
        srv, calls = self._run_mock_server(
            {"ok": True, "id": "m3"},
            sync_status=500,
            sync_response={"ok": False, "error": "lock timeout"},
        )
        try:
            url = f"http://127.0.0.1:{srv.server_port}"
            with tempfile.TemporaryDirectory() as td:
                with mock.patch("organon.amh_bridge.resolve_amh_bin", return_value="/usr/local/bin/ai-memory-hub"):
                    with mock.patch("organon.amh_bridge.subprocess.run") as mock_sub:
                        res = amh_record("durable fact", home=pathlib.Path(td), base_url=url)
                        mock_sub.assert_not_called()
            self.assertTrue(res["ok"])
            self.assertEqual(res["mode"], "http")
            self.assertFalse(res["synced"])
            self.assertIn("sync_error", res)
            self.assertEqual(calls, ["/api/record", "/api/sync"])
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()

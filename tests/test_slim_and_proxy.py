"""Unit tests for single-entry organon serve proxy, 5-branch polish, disconnect, and orgn slim."""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from organon.cli import main as cli_main
from organon.mcp_server import build_optional_proxy, handle_rpc_request
from organon.slim import apply_slim, audit_bloat, render_audit_report, restore_slim
from organon.tree import OrganonTree


def _seed_skill_entry(folder: pathlib.Path, desc: str, body: str = "Body.") -> pathlib.Path:
    folder.mkdir(parents=True, exist_ok=True)
    doc = folder / ("SKILL" + ".md")
    lines = ["---", f"description: {desc}", "---", body, ""]
    doc.write_text("\n".join(lines), encoding="utf-8")
    return doc


class SlimAndProxyTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "alpha-service"
        self.root.mkdir(parents=True)
        self.home = pathlib.Path(self.tmp.name) / "fake-home"
        self.home.mkdir(parents=True)
        self.db_path = self.root / "synapses.db"
        self.tree = OrganonTree(db_path=self.db_path, home=self.home)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_single_entry_organon_serve_with_proxy(self) -> None:
        magpie_lib = self.home / ".config" / "magpie" / "library.json"
        magpie_lib.parent.mkdir(parents=True)
        magpie_lib.write_text('{"mcp": [{"name": "demo-magpie", "command": "echo", "args": ["hi"]}]}', encoding="utf-8")

        self.assertIsNone(build_optional_proxy(with_proxy=None, home=self.home))
        forced_proxy = build_optional_proxy(with_proxy=True, home=self.home)
        self.assertIsNotNone(forced_proxy)
        forced_proxy.close()

        srv_json = self.home / ".config" / "mcp-meta" / "servers.json"
        srv_json.parent.mkdir(parents=True)
        srv_json.write_text('{"servers": {"demo-upstream": {"command": "echo", "args": ["ok"]}}}', encoding="utf-8")

        auto_proxy = build_optional_proxy(with_proxy=None, home=self.home)
        self.assertIsNotNone(auto_proxy)
        try:
            tools_resp = handle_rpc_request({"jsonrpc": "2.0", "id": 10, "method": "tools/list"}, self.tree, proxy=auto_proxy)
            names = [t["name"] for t in tools_resp["result"]["tools"]]
            self.assertEqual(len(names), 9)
            self.assertIn("mcp_tools", names)
            self.assertIn("mcp_call", names)

            err_call = handle_rpc_request(
                {
                    "jsonrpc": "2.0",
                    "id": 11,
                    "method": "tools/call",
                    "params": {"name": "mcp_call", "arguments": {"server": "missing-srv", "tool": "noop"}},
                },
                self.tree,
                proxy=auto_proxy,
            )
            self.assertTrue(err_call["result"]["isError"])
            self.assertIn("demo-upstream", err_call["result"]["content"][0]["text"])
        finally:
            auto_proxy.close()

        self.assertIsNone(build_optional_proxy(with_proxy=False, home=self.home))

    def test_synapse_and_antibody_disconnect(self) -> None:
        self.tree.synapses.connect("doc://docs/a.md", "rule://.agents/rules/ui.md", reason="manual")
        self.tree.synapses.add_antibody(
            "skill://demo",
            "doc://docs/retro.md",
            hazard="Obsolete pitfall after module rewrite",
        )
        self.assertEqual(self.tree.synapses.count_edges(), 3)

        resp = handle_rpc_request(
            {
                "jsonrpc": "2.0",
                "id": 21,
                "method": "tools/call",
                "params": {
                    "name": "organon_synapses",
                    "arguments": {
                        "uri": "doc://docs/a.md",
                        "connect_to": "rule://.agents/rules/ui.md",
                        "disconnect": True,
                    },
                },
            },
            self.tree,
        )
        self.assertIn("removed 2 edge(s)", resp["result"]["content"][0]["text"])
        self.assertEqual(self.tree.synapses.count_edges(), 1)

        removed_ab = self.tree.synapses.disconnect("skill://demo", "doc://docs/retro.md")
        self.assertEqual(removed_ab, 1)
        self.assertEqual(self.tree.synapses.count_edges(), 0)

    def test_five_branch_dedup_pagination_resources_and_repo_memory_ranking(self) -> None:
        rule_lines = (
            ["# Alpha Rules", "", "## Architecture"]
            + [f"Arch line {i}" for i in range(1, 130)]
            + ["## Testing"]
            + [f"Test line {i}" for i in range(1, 130)]
        )
        rule_doc = self.root / ("CLAUDE" + ".md")
        rule_doc.write_text("\n".join(rule_lines) + "\n", encoding="utf-8")

        (self.root / "specs").mkdir()
        long_spec = ["# Protocol Spec", "", "## Handshake"] + [f"Step {i}: verify sequence." for i in range(1, 245)]
        (self.root / "specs" / "protocol.md").write_text("\n".join(long_spec) + "\n", encoding="utf-8")
        (self.root / "packages" / "core" / "docs").mkdir(parents=True)
        (self.root / "packages" / "core" / "docs" / "engine.md").write_text("# Engine\n\n## Pipeline\nZero copy.\n", encoding="utf-8")

        sk_repo = self.root / ".agents" / "skills" / "release-helper"
        (sk_repo / "references").mkdir(parents=True)
        (sk_repo / "references" / "checklist.md").write_text("# Checklist\nVerify build.\n", encoding="utf-8")
        _seed_skill_entry(
            sk_repo,
            "Release workflow.",
            "# Release Helper\nValidates staple_ticket_marker before upload.",
        )
        _seed_skill_entry(self.home / ".cursor" / "skills" / "release-helper", "Old copy.", "Old.")

        slug_match = str(self.root.resolve()).replace("/", "-")
        (self.home / ".claude" / "projects" / slug_match / "memory").mkdir(parents=True)
        (self.home / ".claude" / "projects" / slug_match / "memory" / "note.md").write_text(
            "# Alpha Note\nCritical pkce_rotation note for alpha-service.\n",
            encoding="utf-8",
        )
        (self.home / ".claude" / "projects" / "-tmp-other-legacy-blog" / "memory").mkdir(parents=True)
        (self.home / ".claude" / "projects" / "-tmp-other-legacy-blog" / "memory" / "note.md").write_text(
            "# Legacy Blog Note\nOld pkce_rotation note from another repo.\n",
            encoding="utf-8",
        )

        all_uris = {lf.uri for lf in self.tree.all_known_leaves(self.root)}
        self.assertIn("rule://CLAUDE.md", all_uris)
        self.assertNotIn("doc://CLAUDE.md", all_uris)
        self.assertIn("doc://specs/protocol.md", all_uris)
        self.assertIn("doc://packages/core/docs/engine.md", all_uris)

        _, p1, _ = self.tree.activate("doc://specs/protocol.md#Handshake", root=self.root, offset=1, record_hebbian=False)
        self.assertIn("Truncated at 200 lines", p1)
        self.assertIn("Step 1:", p1)
        _, p2, _ = self.tree.activate("doc://specs/protocol.md#Handshake", root=self.root, offset=201, record_hebbian=False)
        self.assertIn("Step 240:", p2)

        _, r_full, _ = self.tree.activate("rule://CLAUDE.md", root=self.root, record_hebbian=False)
        self.assertIn("Truncated at 200 lines", r_full)
        self.assertIn("rule://CLAUDE.md#Testing", r_full)
        _, r_sec, _ = self.tree.activate("rule://CLAUDE.md#Testing", root=self.root, record_hebbian=False)
        self.assertIn("Test line 120", r_sec)
        self.assertNotIn("Arch line 1", r_sec)

        sk_hits = [n.uri for _, n in self.tree.search("staple_ticket_marker", branch="skill", root=self.root)]
        self.assertIn("skill://release-helper", sk_hits)
        _, sk_body, _ = self.tree.activate("skill://release-helper", root=self.root, record_hebbian=False)
        self.assertIn("Bundled Skill Resources", sk_body)
        self.assertIn("checklist.md", sk_body)
        dups = self.tree.providers["skill"].find_duplicates(self.root)  # type: ignore[attr-defined]
        self.assertIn("release-helper", dups)

        mem_hits = self.tree.search("pkce_rotation", branch="memory", root=self.root)
        self.assertGreaterEqual(len(mem_hits), 2)
        self.assertIn(slug_match, mem_hits[0][1].uri)
        self.assertIn("[current-repo]", mem_hits[0][1].summary)

    def test_orgn_slim_audit_apply_all_and_lossless_restore(self) -> None:
        host_json = self.home / ".cursor" / "mcp.json"
        host_json.parent.mkdir(parents=True)
        orig_host_obj = {
            "theme": "dark",
            "mcpServers": {
                "git-srv": {"command": "echo", "args": ["git"]},
                "db-srv": {"command": "echo", "args": ["db"]},
                "magpie": {"command": "echo", "args": ["hub"]},
            },
        }
        orig_host_txt = json.dumps(orig_host_obj, indent=2) + "\n"
        host_json.write_text(orig_host_txt, encoding="utf-8")

        sql_skill_a = _seed_skill_entry(self.home / ".cursor" / "skills" / "sql-helper", "SQL query helper")
        sql_skill_b = _seed_skill_entry(self.home / ".workbuddy" / "skills" / "sql-helper", "Duplicate SQL")
        ui_skill_repo = _seed_skill_entry(self.root / ".cursor" / "skills" / "ui-audit", "Repo UI audit")

        big_rule_lines = ["# Monolith Guide", "Intro rule."]
        for sec in ("Architecture", "Database", "Testing"):
            big_rule_lines.append(f"## {sec}")
            big_rule_lines.extend([f"- {sec} guideline item {i}" for i in range(1, 60)])
        orig_repo_rule = "\n".join(big_rule_lines) + "\n"
        entry_rule = self.root / ("CURSOR" + ".md")
        entry_rule.write_text(orig_repo_rule, encoding="utf-8")

        (self.home / ".ai-memory").mkdir(parents=True)
        (self.home / ".ai-memory" / "MEMORY.md").write_text("M" * 20000, encoding="utf-8")
        (self.home / ".ai-memory" / "BOOTSTRAP.md").write_text("B" * 2000, encoding="utf-8")
        cb_guide = self.home / ".codebuddy" / "CODEBUDDY.md"
        cb_guide.parent.mkdir(parents=True)
        orig_cb_txt = "- At session start, read `~/.ai-memory/MEMORY.md` when available before making project or workflow assumptions.\n"
        cb_guide.write_text(orig_cb_txt, encoding="utf-8")

        audit = audit_bloat(root=self.root, home=self.home)
        self.assertEqual(audit["mcp"]["total_direct_servers"], 2)
        self.assertEqual(audit["skill"]["eager_skill_count"], 3)
        self.assertEqual(audit["rule"]["oversized_splittable_count"], 1)
        self.assertIn("codebuddy", audit["memory"]["hosts_loading_full_memory"])
        self.assertLess(audit["totals"]["after_all_bytes"], audit["totals"]["before_bytes"])
        self.assertIn("Organon Context Slim Audit", render_audit_report(audit))

        applied = apply_slim(root=self.root, home=self.home, include_skills=True, split_rules=True)
        self.assertEqual(applied["status"], "applied")
        backup_id = applied["backup_id"]
        self.assertIsNotNone(backup_id)

        slim_host_obj = json.loads(host_json.read_text(encoding="utf-8"))
        self.assertEqual(slim_host_obj["theme"], "dark")
        self.assertIn("organon", slim_host_obj["mcpServers"])
        self.assertIn("magpie", slim_host_obj["mcpServers"])
        self.assertNotIn("git-srv", slim_host_obj["mcpServers"])

        servers_pool = json.loads((self.home / ".config" / "mcp-meta" / "servers.json").read_text(encoding="utf-8"))
        self.assertIn("git-srv", servers_pool["servers"])
        self.assertIn("db-srv", servers_pool["servers"])

        self.assertTrue((self.home / ".config" / "organon" / "skills" / "sql-helper").is_dir())
        self.assertTrue((self.root / ".agents" / "skills" / "ui-audit").is_dir())
        self.assertFalse(sql_skill_a.exists())

        split_files = list((self.root / ".agents" / "rules").glob("cursor-*.md"))
        self.assertEqual(len(split_files), 3)
        self.assertLess(len(entry_rule.read_text(encoding="utf-8").splitlines()), 40)

        second = apply_slim(root=self.root, home=self.home, include_skills=True, split_rules=True)
        self.assertEqual(second["status"], "already_slim")

        restored = restore_slim(backup_id=backup_id, home=self.home)
        self.assertEqual(restored["status"], "restored")
        self.assertEqual(host_json.read_text(encoding="utf-8"), orig_host_txt)
        self.assertFalse((self.home / ".config" / "mcp-meta" / "servers.json").exists())
        self.assertEqual(entry_rule.read_text(encoding="utf-8"), orig_repo_rule)
        self.assertEqual(list((self.root / ".agents" / "rules").glob("cursor-*.md")), [])
        self.assertTrue(sql_skill_a.is_file())
        self.assertTrue(sql_skill_b.is_file())
        self.assertTrue(ui_skill_repo.is_file())
        self.assertEqual(cb_guide.read_text(encoding="utf-8"), orig_cb_txt)

        db_tmp = str(self.db_path)
        import os
        old_env = os.environ.get("ORGANON_DB")
        os.environ["ORGANON_DB"] = db_tmp
        try:
            self.assertEqual(cli_main(["synapses", "doc://docs/x.md", "--connect", "rule://AGENTS.md"]), 0)
            self.assertEqual(cli_main(["synapses", "doc://docs/x.md", "--disconnect", "rule://AGENTS.md"]), 0)
        finally:
            if old_env is None:
                os.environ.pop("ORGANON_DB", None)
            else:
                os.environ["ORGANON_DB"] = old_env

    def test_orgn_slim_seeds_magpie_library_without_shadowing_and_redacts_header_args(self) -> None:
        magpie_lib = self.home / ".config" / "magpie" / "library.json"
        magpie_lib.parent.mkdir(parents=True)
        magpie_lib.write_text(
            json.dumps(
                {
                    "mcp": [
                        {
                            "name": "mailflare",
                            "url": "https://mail.example.com/mcp",
                            "headers": {"Authorization": "Bearer test-secret-val"},
                            "agents": ["agy", "claude"],
                        },
                        {
                            "name": "organon",
                            "command": "organon",
                            "args": ["serve"],
                        },
                        {
                            "name": "mcp-meta",
                            "command": "mcp-meta",
                            "args": [],
                        },
                    ]
                }
            ),
            encoding="utf-8",
        )

        host_json = self.home / ".claude.json"
        host_json.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "stitch": {
                            "command": "npx",
                            "args": ["-y", "mcp-remote", "https://stitch.example.com/mcp", "--header", "X-Goog-Api-Key: fake-key-123"],
                        }
                    }
                }
            ),
            encoding="utf-8",
        )

        applied = apply_slim(root=self.root, home=self.home)
        self.assertEqual(applied["status"], "applied")

        srv_path = self.home / ".config" / "mcp-meta" / "servers.json"
        pool = json.loads(srv_path.read_text(encoding="utf-8"))["servers"]
        self.assertIn("mailflare", pool)
        self.assertIn("stitch", pool)
        self.assertNotIn("organon", pool)
        self.assertNotIn("mcp-meta", pool)
        self.assertNotIn("agents", pool["mailflare"])

        import stat

        mode = stat.S_IMODE(srv_path.stat().st_mode)
        self.assertEqual(mode, 0o600)

        fresh_tree = OrganonTree(db_path=self.db_path, home=self.home)
        _, stitch_body, _ = fresh_tree.activate("mcp://stitch", root=self.root, record_hebbian=False)
        self.assertNotIn("fake-key-123", stitch_body)
        self.assertIn("X-Goog-Api-Key: ***REDACTED***", stitch_body)

    def test_mcp_call_passthrough_preserves_multimodal_blocks_and_formats_cli_text(self) -> None:
        import base64
        import os
        from unittest import mock
        from organon.mcp_proxy.config import ServerSpec
        from organon.mcp_proxy.server import MetaServer

        png_bytes = b"\x89PNG\r\n\x1a\nfake-png-payload-123456"
        png_b64 = base64.b64encode(png_bytes).decode("ascii")
        wav_bytes = b"RIFF0000WAVEfmt "
        wav_b64 = base64.b64encode(wav_bytes).decode("ascii")
        blob_bytes = b"\x00\x01\x02\x03\x04"
        blob_b64 = base64.b64encode(blob_bytes).decode("ascii")

        class _FakeSession:
            def __init__(self, responses: dict[str, dict]) -> None:
                self._responses = responses

            def call_tool(self, tool: str, arguments: dict) -> dict:
                return self._responses[tool]

            def close(self) -> None:
                pass

        responses = {
            "capture": {
                "content": [
                    {"type": "text", "text": "window=Finder (1440x900)"},
                    {"type": "image", "data": png_b64, "mimeType": "image/png"},
                    {"type": "audio", "data": wav_b64, "mimeType": "audio/wav"},
                    {
                        "type": "resource",
                        "resource": {
                            "uri": "file:///tmp/frame.bin",
                            "mimeType": "application/octet-stream",
                            "blob": blob_b64,
                        },
                    },
                ],
                "structuredContent": {"width": 1440, "height": 900},
                "isError": False,
            },
            "structured_only": {
                "content": [],
                "structuredContent": {"ok": True, "count": 3},
                "isError": False,
            },
            "boom": {
                "content": [{"type": "text", "text": "permission denied"}],
                "isError": True,
            },
        }

        spec = ServerSpec(name="vision-demo", command="echo", args=[])
        proxy = MetaServer({"vision-demo": spec})
        proxy._sessions["vision-demo"] = _FakeSession(responses)  # type: ignore[assignment]
        try:
            with mock.patch.dict(os.environ, {"ORGANON_DB": str(self.db_path)}):
                # 1) organon serve --with-proxy (handle_rpc_request) preserves multimodal blocks verbatim
                init_modern = handle_rpc_request(
                    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                    self.tree,
                    proxy=proxy,
                )
                self.assertEqual(init_modern["result"]["protocolVersion"], "2025-06-18")

                init_default = handle_rpc_request(
                    {"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {}},
                    self.tree,
                    proxy=proxy,
                )
                self.assertEqual(init_default["result"]["protocolVersion"], "2024-11-05")

                rpc_resp = handle_rpc_request(
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {
                            "name": "mcp_call",
                            "arguments": {"server": "vision-demo", "tool": "capture", "arguments": {}},
                        },
                    },
                    self.tree,
                    proxy=proxy,
                )
                result = rpc_resp["result"]
                self.assertFalse(result["isError"])
                self.assertEqual([b["type"] for b in result["content"]], ["text", "image", "audio", "resource"])
                self.assertEqual(result["content"][1]["data"], png_b64)
                self.assertEqual(result["content"][1]["mimeType"], "image/png")
                self.assertEqual(result["structuredContent"], {"width": 1440, "height": 900})

                # 2) standalone mcp-meta serve (MetaServer.handle) also preserves multimodal blocks verbatim
                meta_resp = proxy.handle(
                    {
                        "jsonrpc": "2.0",
                        "id": 4,
                        "method": "tools/call",
                        "params": {
                            "name": "mcp_call",
                            "arguments": {"server": "vision-demo", "tool": "capture", "arguments": {}},
                        },
                    }
                )
                self.assertEqual(meta_resp["result"]["content"][1], {"type": "image", "data": png_b64, "mimeType": "image/png"})
                self.assertEqual(meta_resp["result"]["structuredContent"], {"width": 1440, "height": 900})

                # 3) CLI / text path (tool_mcp_call) summarizes binary blocks instead of dumping raw base64
                cli_text, cli_err = proxy.tool_mcp_call({"server": "vision-demo", "tool": "capture", "arguments": {}})
                self.assertFalse(cli_err)
                self.assertIn("window=Finder (1440x900)", cli_text)
                self.assertIn(f"[image: image/png, {len(png_bytes)} bytes; omitted in text output]", cli_text)
                self.assertIn(f"[audio: audio/wav, {len(wav_bytes)} bytes; omitted in text output]", cli_text)
                self.assertIn(f"[resource blob: file:///tmp/frame.bin (application/octet-stream), {len(blob_bytes)} bytes; omitted in text output]", cli_text)
                self.assertNotIn(png_b64, cli_text)

                # 4) structuredContent-only upstream still synthesizes text fallback + preserves structuredContent
                st_resp = proxy.handle(
                    {
                        "jsonrpc": "2.0",
                        "id": 5,
                        "method": "tools/call",
                        "params": {
                            "name": "mcp_call",
                            "arguments": {"server": "vision-demo", "tool": "structured_only", "arguments": {}},
                        },
                    }
                )
                self.assertEqual(st_resp["result"]["structuredContent"], {"ok": True, "count": 3})
                self.assertEqual(st_resp["result"]["content"][0]["type"], "text")
                self.assertIn('"count": 3', st_resp["result"]["content"][0]["text"])

                # 5) upstream isError=True is preserved
                err_resp = proxy.handle(
                    {
                        "jsonrpc": "2.0",
                        "id": 6,
                        "method": "tools/call",
                        "params": {
                            "name": "mcp_call",
                            "arguments": {"server": "vision-demo", "tool": "boom", "arguments": {}},
                        },
                    }
                )
                self.assertTrue(err_resp["result"]["isError"])
                self.assertEqual(err_resp["result"]["content"][0]["text"], "permission denied")
        finally:
            proxy.close()


if __name__ == "__main__":
    unittest.main()

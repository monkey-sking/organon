"""Unit tests for Organon cortical context tree, immune antibodies, and social roles."""

from __future__ import annotations

import pathlib
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from organon.distill import render_distill_report
from organon.hosts import inspect_hosts, install_hosts
from organon.mcp_server import handle_rpc_request
from organon.roles import render_role_brief
from organon.tree import OrganonTree


class OrganonTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.db_path = self.root / "synapses.db"

        active_doc = self.root / "Docs" / "Design" / "UI.md"
        active_doc.parent.mkdir(parents=True, exist_ok=True)
        active_doc.write_text(
            "# UI Spec\n\n## Light Mode\nUse semantic tokens.\nFollow .agents/rules/ui.md and skill app-shots.\n",
            encoding="utf-8",
        )
        archived_doc = self.root / "Docs" / "Archive" / "Old.md"
        archived_doc.parent.mkdir(parents=True, exist_ok=True)
        archived_doc.write_text("# Old Spec\n\n## Light Mode\nDeprecated old light mode notes.\n", encoding="utf-8")

        rule_file = self.root / ".agents" / "rules" / "ui.md"
        rule_file.parent.mkdir(parents=True, exist_ok=True)
        rule_file.write_text(
            "---\ntrigger: glob\ndescription: UI rules\nglobs: \"**/*.ts\"\n---\nAlways run app-shots.\n",
            encoding="utf-8",
        )

        skill_dir = self.root / ".agents" / "skills" / "app-shots"
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: app-shots\ndescription: >\n  Capture dark and light\n  walkthrough screenshots.\n---\n# App Shots\nRun walkthrough.\n",
            encoding="utf-8",
        )

        self.tree = OrganonTree(db_path=self.db_path, skill_dirs=[self.root / ".agents" / "skills"])

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_branches_search_and_archive_exclusion(self) -> None:
        hits = self.tree.search("Light Mode", branch="doc", root=self.root, limit=10)
        uris = [node.uri for _, node in hits]
        self.assertIn("doc://Docs/Design/UI.md#Light Mode", uris)
        self.assertFalse(any("Archive" in u for u in uris))

        skill_hits = self.tree.search("walkthrough", branch="skill", root=self.root)
        self.assertEqual(skill_hits[0][1].uri, "skill://app-shots")
        self.assertIn("Capture dark and light", skill_hits[0][1].summary)

    def test_innate_synapse_extraction(self) -> None:
        node, rendered, edges = self.tree.activate(
            "doc://Docs/Design/UI.md#Light Mode",
            root=self.root,
            session_id="s1",
        )
        self.assertIsNotNone(node)
        targets = {e.target_uri for e in edges}
        self.assertIn("rule://.agents/rules/ui.md", targets)
        self.assertIn("skill://app-shots", targets)
        self.assertIn("Organon Synapses", rendered)

    def test_hebbian_coactivation_and_spreading(self) -> None:
        self.tree.activate("rule://.agents/rules/ui.md", root=self.root, session_id="s2")
        self.tree.activate("skill://app-shots", root=self.root, session_id="s2")

        _, rendered, edges = self.tree.activate(
            "skill://app-shots",
            root=self.root,
            session_id="s3",
            record_hebbian=False,
        )
        self.assertTrue(any(e.target_uri == "rule://.agents/rules/ui.md" and "hebbian" in e.kind for e in edges))
        self.assertIn("rule://.agents/rules/ui.md", rendered)

    def test_mcp_stdio_jsonrpc(self) -> None:
        init_resp = handle_rpc_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, self.tree)
        self.assertIsNotNone(init_resp)
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "organon")

        self.assertIsNone(handle_rpc_request({"jsonrpc": "2.0", "method": "notifications/initialized"}, self.tree))

        tools_resp = handle_rpc_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, self.tree)
        tool_names = [t["name"] for t in tools_resp["result"]["tools"]]
        self.assertEqual(
            tool_names,
            [
                "organon_tree",
                "organon_search",
                "organon_activate",
                "organon_synapses",
                "organon_role",
                "organon_prune",
                "organon_distill",
            ],
        )

        call_resp = handle_rpc_request(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "organon_tree", "arguments": {"root": str(self.root)}},
            },
            self.tree,
        )
        txt = call_resp["result"]["content"][0]["text"]
        self.assertIn("Organon Context Tree", txt)

    def test_immune_retro_antibodies_and_persistence(self) -> None:
        retro = self.root / "Docs" / "Process" / "retro-2026-11-light-mode.md"
        retro.parent.mkdir(parents=True, exist_ok=True)
        retro.write_text(
            "# Retro: Light Mode Contrast\n"
            "- Root Cause: Raw hex colors bypassed DesignTokens.\n"
            "- Guard: scripts/check-tokens.py\n",
            encoding="utf-8",
        )
        self.tree.synapses.add_antibody(
            "doc://Docs/Design/UI.md#Light Mode",
            "doc://Docs/Process/retro-2026-11-light-mode.md",
            hazard="Avoid raw hex colors in Light Mode",
            guard="scripts/check-tokens.py",
        )
        _, rendered, edges = self.tree.activate(
            "doc://Docs/Design/UI.md#Light Mode",
            root=self.root,
            session_id="s-ab",
        )
        self.assertIn("Immune Antibodies", rendered)
        self.assertTrue(any(e.kind == "antibody" for e in edges))

    def test_sleep_pruning(self) -> None:
        old_ts = time.time() - (60 * 86400.0)
        self.tree.synapses.record_activation("old-sess", "skill://app-shots", now=old_ts)
        self.tree.synapses.record_activation("old-sess", "rule://.agents/rules/ui.md", now=old_ts + 5)
        self.tree.synapses.add_antibody(
            "skill://app-shots",
            "doc://Docs/Design/UI.md",
            hazard="Must keep antibody across sleep pruning",
            now=old_ts,
        )
        stats = self.tree.synapses.prune(min_weight=0.15, max_activation_age_days=14.0)
        self.assertGreaterEqual(stats["pruned_synapses"], 2)
        self.assertGreaterEqual(stats["pruned_activations"], 2)
        rem = self.tree.synapses.stored_edges_for("skill://app-shots")
        self.assertEqual(len(rem), 1)
        self.assertEqual(rem[0].kind, "antibody")

    def test_role_specialization_brief(self) -> None:
        retro = self.root / "Docs" / "Process" / "retro-2026-11-ui.md"
        retro.parent.mkdir(parents=True, exist_ok=True)
        retro.write_text(
            "# Retro: UI Test Regression\n- Root Cause: Missing regression test.\n- Guard: scripts/check-ui.py\n",
            encoding="utf-8",
        )
        (self.root / "AGENTS.md").write_text("# Agents\nFollow rules.\n", encoding="utf-8")
        (self.root / "pyproject.toml").write_text("[project]\nname = 'demo'\n", encoding="utf-8")
        (self.root / "tests").mkdir(exist_ok=True)

        brief = render_role_brief(self.tree, "verifier", root=self.root)
        self.assertIsNotNone(brief)
        self.assertIn("Authority", brief)
        self.assertIn("Separation of Powers", brief)
        self.assertIn("python3 -m unittest discover -s tests -v", brief)
        self.assertIn("Immune Antibodies", brief)

    def test_universal_lowercase_docs_and_english_postmortem_and_auto_roles(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td)
            (repo / "AGENTS.md").write_text("# Repo Rules\nAlways test auth.\n", encoding="utf-8")
            (repo / "README.md").write_text(
                "# Web App\n\n## Overview\nEnglish overview.\n```bash\n# shell comment not a heading\nnpm test\n```\n",
                encoding="utf-8",
            )
            (repo / "README.zh-CN.md").write_text("# Web 应用\n\n## 概览\n中文概览说明。\n", encoding="utf-8")
            (repo / "package.json").write_text('{"name":"web-app"}', encoding="utf-8")
            (repo / "docs").mkdir()
            (repo / "docs" / "auth.md").write_text("# Auth\n\n## Token Refresh\nRotate JWT cleanly.\n", encoding="utf-8")
            (repo / "docs" / "postmortem-auth.md").write_text(
                "# Postmortem: JWT Refresh Race\n"
                "- Root Cause: Concurrent token refresh dropped active session in auth.ts.\n"
                "- Prevention: scripts/check-auth.py\n",
                encoding="utf-8",
            )
            (repo / "docs" / "archive").mkdir()
            (repo / "docs" / "archive" / "legacy-auth.md").write_text("# Legacy\nToken Refresh old.\n", encoding="utf-8")

            t = OrganonTree(db_path=repo / "syn.db", skill_dirs=[])
            hits = t.search("Token Refresh", branch="doc", root=repo)
            uris = [n.uri for _, n in hits]
            self.assertIn("doc://docs/auth.md#Token Refresh", uris)
            self.assertFalse(any("archive" in u for u in uris))

            en_hits = [n.uri for _, n in t.search("English overview", branch="doc", root=repo)]
            zh_hits = [n.uri for _, n in t.search("中文概览说明", branch="doc", root=repo)]
            self.assertIn("doc://README.md#Overview", en_hits)
            self.assertIn("doc://README.zh-CN.md#概览", zh_hits)

            _, rendered, edges = t.activate("doc://docs/auth.md#Token Refresh", root=repo, session_id="web")
            self.assertIn("Immune Antibodies", rendered)
            self.assertTrue(any("postmortem-auth.md" in e.target_uri for e in edges))

            brief = render_role_brief(t, "builder", root=repo)
            self.assertIsNotNone(brief)
            self.assertIn("npm test", brief)
            self.assertIn("rule://AGENTS.md", brief)

    def test_hosts_install_idempotent_and_bootstrap_switch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_home = pathlib.Path(td)
            codex_md = fake_home / ".codex" / "AGENTS.md"
            codex_md.parent.mkdir(parents=True, exist_ok=True)
            codex_md.write_text(
                "## Working Guardrails\n- Keep secrets out.\n\n"
                "<!-- AI_MEMORY_HUB_SHARED_SKILL_LAYER v1 -->\n"
                "- At session start, read `~/.ai-memory/MEMORY.md` when available before making project or workflow assumptions.\n"
                "<!-- /AI_MEMORY_HUB_SHARED_SKILL_LAYER -->\n",
                encoding="utf-8",
            )
            res1 = install_hosts(home=fake_home)
            self.assertTrue(any(r["host"] == "codex" and r["status"] == "updated" for r in res1))
            res2 = install_hosts(home=fake_home)
            self.assertTrue(any(r["host"] == "codex" and r["status"] == "unchanged" for r in res2))

            rows = {r["host"]: r for r in inspect_hosts(home=fake_home)}
            self.assertTrue(rows["codex"]["organon_installed"])
            self.assertTrue(rows["codex"]["bootstrap_startup"])
            txt = codex_md.read_text(encoding="utf-8")
            self.assertIn("Working Guardrails", txt)
            self.assertIn("AI_MEMORY_HUB_SHARED_SKILL_LAYER v1", txt)

    def test_mcp_proxy_builtin_engine(self) -> None:
        from organon.mcp_proxy.config import parse_config
        from organon.mcp_proxy.server import MetaServer

        specs = parse_config({"servers": {"demo": {"command": "echo", "args": ["ok"]}}})
        srv = MetaServer(specs)
        try:
            tool_names = [t["name"] for t in srv.tools_spec()]
            self.assertEqual(tool_names, ["mcp_tools", "mcp_call"])
        finally:
            srv.close()

    def test_sandbox_readonly_db_fallback(self) -> None:
        import os
        from organon.synapse import SynapseGraph

        ro_dir = self.root / "readonly_dir"
        ro_dir.mkdir()
        ro_dir.chmod(0o555)
        try:
            blocked_db = ro_dir / "sub" / "synapses.db"
            graph = SynapseGraph(db_path=blocked_db)
            self.assertTrue(graph.fallback_used)
            graph.record_activation("sbx", "skill://app-shots")
            graph.record_activation("sbx", "rule://.agents/rules/ui.md")
            edges = graph.stored_edges_for("skill://app-shots")
            self.assertTrue(any(e.target_uri == "rule://.agents/rules/ui.md" for e in edges))
        finally:
            ro_dir.chmod(0o755)

    def test_concept_level_innate_synapses(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td)
            (repo / "Docs" / "Design").mkdir(parents=True)
            (repo / ".agents" / "rules").mkdir(parents=True)
            (repo / ".agents" / "skills" / "visual-walkthrough").mkdir(parents=True)

            (repo / "Docs" / "Design" / "Light.md").write_text(
                "# Light Mode\n\n## Colors\nAlways reference DesignTokens semantic colors and run walkthrough screenshots.\n",
                encoding="utf-8",
            )
            (repo / ".agents" / "rules" / "tokens.md").write_text(
                "---\ntrigger: glob\ndescription: Enforce DesignTokens semantic colors and walkthrough checks.\nglobs: \"**/*.swift\"\n---\nUse DesignTokens.\n",
                encoding="utf-8",
            )
            (repo / ".agents" / "skills" / "visual-walkthrough" / "SKILL.md").write_text(
                "---\nname: visual-walkthrough\ndescription: Capture walkthrough screenshots using DesignTokens.\n---\nRun shots.\n",
                encoding="utf-8",
            )

            t = OrganonTree(db_path=repo / "syn.db", skill_dirs=[repo / ".agents" / "skills"])
            _, rendered, edges = t.activate("doc://Docs/Design/Light.md#Colors", root=repo, session_id="c1")
            targets = {e.target_uri for e in edges}
            self.assertIn("rule://.agents/rules/tokens.md", targets)
            self.assertIn("skill://visual-walkthrough", targets)
            self.assertIn("concept match", rendered)

    def test_five_layer_hierarchy_and_sleep_autonomy_in_role_brief(self) -> None:
        brief = render_role_brief(self.tree, "builder", root=self.root)
        self.assertIsNotNone(brief)
        self.assertIn("Five-Layer Authority & Unattended Sleep Policy", brief)
        self.assertIn("Allowed Layers", brief)
        self.assertIn("Escalate Upward", brief)
        self.assertIn("on_ambiguity", brief)
        self.assertIn("on_failure", brief)
        self.assertIn("on_blocked", brief)

    def test_distillation_ladder_report(self) -> None:
        retro_no_guard = self.root / "Docs" / "Process" / "retro-no-guard.md"
        retro_no_guard.parent.mkdir(parents=True, exist_ok=True)
        retro_no_guard.write_text("# Retro: Manual Check\n- Root Cause: Forgot manual review.\n", encoding="utf-8")

        # Record 2x co-activation so Hebbian pair crosses distillation threshold
        self.tree.synapses.record_activation("d1", "skill://app-shots")
        self.tree.synapses.record_activation("d1", "rule://.agents/rules/ui.md")
        self.tree.synapses.record_activation("d2", "skill://app-shots")
        self.tree.synapses.record_activation("d2", "rule://.agents/rules/ui.md")

        report = render_distill_report(self.tree, root=self.root)
        self.assertIn("五层问题体系覆盖度", report)
        self.assertIn("doc://Docs/Process/retro-no-guard.md", report)
        self.assertIn("coactivations=2", report)

    def test_multi_host_rules_skills_mcp_redaction_and_native_memories(self) -> None:
        with tempfile.TemporaryDirectory() as td_repo, tempfile.TemporaryDirectory() as td_home:
            repo = pathlib.Path(td_repo)
            home = pathlib.Path(td_home)

            # Repo rules across Claude, Cursor, Copilot
            (repo / "CLAUDE.md").write_text("# Claude Repo Guide\nUse strict types.\n", encoding="utf-8")
            (repo / ".cursor" / "rules").mkdir(parents=True)
            (repo / ".cursor" / "rules" / "frontend.mdc").write_text(
                "---\ndescription: Cursor frontend rule\nglobs: \"**/*.tsx\"\n---\nAvoid inline styles.\n",
                encoding="utf-8",
            )
            (repo / ".github").mkdir(parents=True)
            (repo / ".github" / "copilot-instructions.md").write_text("# Copilot\nCheck nullability.\n", encoding="utf-8")

            # Global rules across Claude, Codex, CodeBuddy
            (home / ".claude").mkdir(parents=True)
            (home / ".claude" / "CLAUDE.md").write_text("# Global Claude\nPrefer concise diffs.\n", encoding="utf-8")
            (home / ".codex").mkdir(parents=True)
            (home / ".codex" / "AGENTS.md").write_text("# Global Codex\nRun tests first.\n", encoding="utf-8")
            (home / ".codebuddy").mkdir(parents=True)
            (home / ".codebuddy" / "CODEBUDDY.md").write_text("# Global CodeBuddy\nNo hardcoded paths.\n", encoding="utf-8")

            # Skills across Cursor, Repo .claude, and Gemini plugin skills
            for sd, name, desc in (
                (repo / ".claude" / "skills", "repo-lint", "Repo local Claude lint skill"),
                (home / ".cursor" / "skills", "cursor-qa", "Cursor browser QA skill"),
                (home / ".gemini" / "config" / "plugins" / "demo-plug" / "skills", "plug-helper", "Plugin bundled skill"),
            ):
                (sd / name).mkdir(parents=True)
                (sd / name / "SKILL.md").write_text(
                    f"---\nname: {name}\ndescription: {desc}\n---\n# {name}\n",
                    encoding="utf-8",
                )

            # Host MCP config with secrets that must be redacted
            (home / ".cursor" / "mcp.json").write_text(
                '{"mcpServers": {"linear-private": {"command": "npx", "args": ["--api-key=sk-super-secret-123"], "env": {"LINEAR_API_KEY": "lin_secret_xyz"}}}}',
                encoding="utf-8",
            )

            # Native AI memory markdown + AMH BOOTSTRAP correction
            (home / ".claude" / "projects" / "my-app" / "memory").mkdir(parents=True)
            (home / ".claude" / "projects" / "my-app" / "memory" / "MEMORY.md").write_text(
                "# Claude Project Memory\nRemember that auth uses PKCE flow.\n",
                encoding="utf-8",
            )
            (home / ".workbuddy" / "memory").mkdir(parents=True)
            (home / ".workbuddy" / "memory" / "wb_note.md").write_text(
                "# WorkBuddy Note\nPrefer user-facing plain copy.\n",
                encoding="utf-8",
            )
            (home / ".ai-memory").mkdir(parents=True)
            (home / ".ai-memory" / "BOOTSTRAP.md").write_text(
                "# AI Memory Hub Bootstrap\n- [codex/correction score=95 project=demo] Never bypass migration lock.\n",
                encoding="utf-8",
            )

            t = OrganonTree(db_path=repo / "syn.db", home=home)
            all_uris = {lf.uri for lf in t.all_known_leaves(repo)}

            # Rules verified
            self.assertIn("rule://CLAUDE.md", all_uris)
            self.assertIn("rule://.cursor/rules/frontend.mdc", all_uris)
            self.assertIn("rule://.github/copilot-instructions.md", all_uris)
            self.assertIn("rule://global/CLAUDE.md", all_uris)
            self.assertIn("rule://global/codex/AGENTS.md", all_uris)
            self.assertIn("rule://global/CODEBUDDY.md", all_uris)

            # Skills verified
            self.assertIn("skill://repo-lint", all_uris)
            self.assertIn("skill://cursor-qa", all_uris)
            self.assertIn("skill://plug-helper", all_uris)

            # MCP discovered & secrets redacted
            self.assertIn("mcp://linear-private", all_uris)
            _, mcp_payload, _ = t.activate("mcp://linear-private", root=repo, record_hebbian=False)
            self.assertIn("***REDACTED***", mcp_payload)
            self.assertNotIn("sk-super-secret-123", mcp_payload)
            self.assertNotIn("lin_secret_xyz", mcp_payload)
            self.assertEqual(t.search("lin_secret_xyz", branch="mcp", root=repo), [])

            # Native AI memories + AMH correction distillation verified
            self.assertIn("memory://host/claude/my-app/MEMORY.md", all_uris)
            self.assertIn("memory://host/workbuddy/wb_note.md", all_uris)
            mem_hits = [n.uri for _, n in t.search("PKCE flow", branch="memory", root=repo)]
            self.assertIn("memory://host/claude/my-app/MEMORY.md", mem_hits)

            distill_txt = render_distill_report(t, root=repo)
            self.assertIn("Never bypass migration lock", distill_txt)

    def test_hebbian_auto_promotion_requires_cross_session_and_skips_global_hubs(self) -> None:
        syn = self.tree.synapses
        a = "skill://app-shots"
        b = "rule://.agents/rules/ui.md"

        # 1. Single-session repetition (6x in s1) must NOT auto-promote
        base_ts = time.time() - 300.0
        for i in range(6):
            syn.record_activation("s1", a, now=base_ts + i * 10)
            syn.record_activation("s1", b, now=base_ts + i * 10 + 2)
        edges_s1 = [e for e in syn.stored_edges_for(a) if e.target_uri == b]
        self.assertEqual(len(edges_s1), 1)
        self.assertEqual(edges_s1[0].kind, "hebbian")
        self.assertGreaterEqual(edges_s1[0].coactivations, 5)
        self.assertEqual(syn.recent_auto_promotions(), [])

        # 2. Second session still stays hebbian (< 3 distinct sessions)
        syn.record_activation("s2", a, now=base_ts + 100)
        syn.record_activation("s2", b, now=base_ts + 102)
        edges_s2 = [e for e in syn.stored_edges_for(a) if e.target_uri == b]
        self.assertEqual(edges_s2[0].kind, "hebbian")

        # 3. Third distinct session crosses both thresholds -> auto-promotes both directions
        syn.record_activation("s3", a, now=base_ts + 200)
        syn.record_activation("s3", b, now=base_ts + 202)
        edges_ab = [e for e in syn.stored_edges_for(a) if e.target_uri == b]
        edges_ba = [e for e in syn.stored_edges_for(b) if e.target_uri == a]
        self.assertEqual(edges_ab[0].kind, "explicit")
        self.assertEqual(edges_ba[0].kind, "explicit")
        self.assertIn("auto-promoted", edges_ab[0].reason)
        recent_auto = syn.recent_auto_promotions()
        self.assertEqual(len(recent_auto), 1)
        self.assertEqual(recent_auto[0]["distinct_sessions"], 3)

        report = render_distill_report(self.tree, root=self.root)
        self.assertIn("已自动固化", report)

        # 4. Global startup hubs must NEVER auto-promote even across 4 sessions & 8 co-activations
        hub = "memory://bootstrap"
        for idx in range(4):
            sid = f"hub-s{idx}"
            syn.record_activation(sid, hub, now=base_ts + idx * 30)
            syn.record_activation(sid, a, now=base_ts + idx * 30 + 2)
            syn.record_activation(sid, hub, now=base_ts + idx * 30 + 5)
            syn.record_activation(sid, a, now=base_ts + idx * 30 + 7)
        hub_edges = [e for e in syn.stored_edges_for(hub) if e.target_uri == a]
        self.assertEqual(len(hub_edges), 1)
        self.assertEqual(hub_edges[0].kind, "hebbian")

        # 5. Manual unbind of an auto-promoted edge is respected and not resurrected by casual co-activation
        removed = syn.disconnect(a, b, bidirectional=True, kind="explicit", reason="User undid auto-promotion")
        self.assertEqual(removed, 2)
        self.assertEqual(syn.recent_auto_promotions(), [])
        syn.record_activation("s4", a, now=base_ts + 250)
        syn.record_activation("s4", b, now=base_ts + 252)
        self.assertFalse(any(e.target_uri == b for e in syn.stored_edges_for(a)))

    def test_sleep_prune_consolidates_legacy_cross_session_hebbian_edges(self) -> None:
        syn = self.tree.synapses
        a = "skill://app-shots"
        b = "rule://.agents/rules/ui.md"
        now = time.time()

        # Simulate legacy Hebbian accumulation before real-time auto-promotion was enabled
        for idx, sid in enumerate(("leg1", "leg2", "leg3")):
            for rep in range(2):
                t0 = now - 60.0 + idx * 10 + rep * 3
                syn.record_activation(sid, a, now=t0, auto_promote=False)
                syn.record_activation(sid, b, now=t0 + 1, auto_promote=False)
        before = [e for e in syn.stored_edges_for(a) if e.target_uri == b]
        self.assertEqual(before[0].kind, "hebbian")

        stats = syn.prune(min_weight=0.15, max_activation_age_days=14.0, now=now + 5.0)
        self.assertEqual(stats["auto_promoted"], 1)
        after = [e for e in syn.stored_edges_for(a) if e.target_uri == b]
        self.assertEqual(after[0].kind, "explicit")
        self.assertIn("auto-promoted", after[0].reason)


if __name__ == "__main__":
    unittest.main()

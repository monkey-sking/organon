"""Regression tests for P0 recall signal hygiene, URI pollution guards, and synapse optimizations."""

from __future__ import annotations

import json
import math
import pathlib
import sqlite3
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from organon.distill import analyze_distillation
from organon.immune import SOURCE_FILE_RE
from organon.models import LeafNode
from organon.synapse import (
    AUTO_PROMOTE_EXCLUDED_URIS,
    COACTIVATION_WINDOW_SEC,
    SynapseGraph,
    is_auto_promote_excluded,
)
from organon.tap import (
    _evaluate_recall_candidate,
    _extract_recall_signals,
    _match_persisted_antibodies,
    infer_uri_from_hook_event,
    run_hook_recall,
)
from organon.tree import OrganonTree


class P0RecallAndSynapseHygieneTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.repo = self.base / "repo-a"
        self.repo_b = self.base / "repo-b"
        self.home = self.base / "home"
        self.kb = self.base / "dsh-kb"
        self.db_path = self.base / "synapses.db"

        self.repo.mkdir(parents=True)
        self.repo_b.mkdir(parents=True)
        self.home.mkdir(parents=True)
        (self.kb / "30-项目").mkdir(parents=True)

        # Configure mounted external KB
        mounts_file = self.home / ".config" / "organon" / "mounts.json"
        mounts_file.parent.mkdir(parents=True, exist_ok=True)
        mounts_file.write_text(
            json.dumps({"mounts": [{"alias": "dsh-kb", "path": str(self.kb), "branch": "doc"}]}),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run_recall(
        self,
        prompt: str,
        *,
        conv_id: str,
        tier: str = "frontier",
        limit: int = 3,
        root: pathlib.Path | None = None,
    ) -> tuple[int, str]:
        payload = json.dumps(
            {
                "hookEventName": "PreInvocation",
                "invocationNum": 1,
                "conversationId": conv_id,
                "cwd": str(root or self.repo),
                "lastUserInput": prompt,
            },
            ensure_ascii=False,
        )
        return run_hook_recall(
            source="antigravity",
            root=root or self.repo,
            db_path=self.db_path,
            raw_stdin=payload,
            home=self.home,
            tier=tier,
            limit=limit,
        )

    def test_cjk_cross_boundary_noise_and_job_search_boss_regression(self) -> None:
        prompt = (
            "这个项目看知识地图的时候，感觉有时候会突然放大一下\n"
            "根据你自己使用这个项目的情况看看有什么要优化修改和补充的\n"
            "还有你去调研下我们有什么可以优化和补充的。"
        )
        en_signals, cjk_signals = _extract_recall_signals(prompt)
        self.assertEqual(en_signals, [])
        forbidden_bigrams = {
            "个项", "目看", "图的", "的时", "有什", "么要", "要优",
            "化修", "改和", "和补", "充的", "你去", "去调", "研下",
            "下我", "们有", "么可", "以优", "化和",
            "然放", "大一", "况看", "有你", "还有你",
        }
        for bad in forbidden_bigrams:
            self.assertNotIn(bad, cjk_signals, f"Unexpected noise bigram: {bad}")
        self.assertIn("知识", cjk_signals)
        self.assertIn("地图", cjk_signals)

        # Direct 4-char domain chunk emits intact term alongside 2-char bigrams
        _, direct_cjk = _extract_recall_signals("知识地图")
        self.assertIn("知识地图", direct_cjk)
        self.assertIn("知识", direct_cjk)
        self.assertIn("地图", direct_cjk)

        # Mount doc whose section header contains matching CJK words must NOT bypass id_hits=0
        boss_doc = self.kb / "30-项目" / "job-search-boss.md"
        boss_doc.write_text(
            "# Boss 求职自动化\n\n"
            "## 知识地图与调研补充\n"
            "有时候会突然放大页面，需要优化修改和补充知识地图体验。\n",
            encoding="utf-8",
        )
        rc, out = self._run_recall(prompt, conv_id="boss-reg-1", tier="frontier")
        self.assertEqual(rc, 0)
        self.assertNotIn("job-search-boss.md", out)

    def test_frontier_mount_requires_identity_hit_without_header_bypass(self) -> None:
        leaf_no_id = LeafNode(
            uri="doc://mount/dsh-kb/30-项目/job-search-boss.md#alpha beta gamma",
            branch="doc",
            title="Boss Tracker :: alpha beta gamma",
            summary="Detailed alpha beta gamma notes.",
        )
        self.assertFalse(
            _evaluate_recall_candidate(
                120,
                leaf_no_id,
                ["alpha", "beta", "gamma"],
                [],
                tier="frontier",
            )
        )

        # With identity_hits >= 1 and header_hits >= 2, frontier mount passes
        leaf_with_id = LeafNode(
            uri="doc://mount/dsh-kb/30-项目/knowledge-map.md#alpha",
            branch="doc",
            title="Knowledge Map :: alpha",
            summary="Detailed knowledge map notes.",
        )
        self.assertTrue(
            _evaluate_recall_candidate(
                120,
                leaf_with_id,
                ["knowledge", "map", "alpha"],
                [],
                tier="frontier",
            )
        )

    def test_run_hook_recall_enforces_max_per_doc_one(self) -> None:
        doc1 = self.repo / "docs" / "synapse-engine.md"
        doc1.parent.mkdir(parents=True, exist_ok=True)
        doc1.write_text(
            "# Synapse Engine\n\n"
            "## Synapse Hebbian Weights\nsynapse engine weights tuning.\n\n"
            "## Synapse Hebbian Decay\nsynapse engine decay tuning.\n\n"
            "## Synapse Hebbian Pruning\nsynapse engine pruning tuning.\n",
            encoding="utf-8",
        )
        doc2 = self.repo / "docs" / "synapse-storage.md"
        doc2.write_text(
            "# Synapse Storage\n\n"
            "## Synapse SQLite Schema\nsynapse storage schema details.\n",
            encoding="utf-8",
        )
        rc, out = self._run_recall(
            "Explain synapse engine weights decay pruning and synapse storage schema",
            conv_id="dedup-doc-1",
            tier="frontier",
            limit=3,
        )
        self.assertEqual(rc, 0)
        parsed = json.loads(out)
        msg = parsed["injectSteps"][0]["systemMessage"]["systemMessage"]
        doc1_hits = [ln for ln in msg.splitlines() if "doc://docs/synapse-engine.md" in ln]
        self.assertEqual(len(doc1_hits), 1, msg)
        self.assertIn("doc://docs/synapse-storage.md", msg)

    def test_infer_uri_blocks_out_of_workspace_and_transient_dirs(self) -> None:
        # Out-of-workspace scratch markdown returns None
        scratch_md = self.base / "elsewhere" / "result.md"
        scratch_md.parent.mkdir(parents=True, exist_ok=True)
        scratch_md.write_text("# Result\n", encoding="utf-8")
        ev_outside = {
            "tool_name": "read_file",
            "tool_input": {"Path": str(scratch_md)},
            "cwd": str(self.repo),
        }
        self.assertIsNone(infer_uri_from_hook_event(ev_outside, home=self.home))

        # Missing cwd returns None for plain markdown & non-global rules
        ev_no_cwd = {
            "tool_name": "read_file",
            "tool_input": {"Path": str(self.repo / "docs" / "guide.md")},
        }
        self.assertIsNone(infer_uri_from_hook_event(ev_no_cwd, home=self.home))

        # Transient/ignored directories inside cwd return None
        for ignored in (
            ".git",
            "node_modules",
            ".venv",
            "__pycache__",
            "brain",
            "scratch",
            "tmp",
            ".pytest_cache",
        ):
            p = self.repo / ignored / "learning_proposal.md"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("# Transient\n", encoding="utf-8")
            ev_ign = {
                "tool_name": "read_file",
                "tool_input": {"Path": str(p)},
                "cwd": str(self.repo),
            }
            self.assertIsNone(
                infer_uri_from_hook_event(ev_ign, home=self.home),
                f"Expected None for transient dir {ignored}",
            )

        # Legitimate inside-workspace doc still resolves
        legit = self.repo / "docs" / "architecture.md"
        legit.parent.mkdir(parents=True, exist_ok=True)
        legit.write_text("# Arch\n", encoding="utf-8")
        inferred = infer_uri_from_hook_event(
            {"tool_name": "read_file", "tool_input": {"Path": str(legit)}, "cwd": str(self.repo)},
            home=self.home,
        )
        self.assertIsNotNone(inferred)
        assert inferred is not None
        self.assertEqual(inferred[0], "doc://docs/architecture.md")

    def test_source_file_regex_and_antibody_filename_boost(self) -> None:
        sample = "Check index.html, styles.css, App.vue, Panel.svelte, schema.sql, and ui_server.py"
        found = [m.group(0).lower() for m in SOURCE_FILE_RE.finditer(sample)]
        self.assertEqual(
            found,
            ["index.html", "styles.css", "app.vue", "panel.svelte", "schema.sql", "ui_server.py"],
        )

        # Persisted antibody boost for exact filename match (not substring)
        syn = SynapseGraph(db_path=self.db_path)
        syn.add_antibody(
            "doc://docs/ui.md",
            "doc://docs/retro-ui.md",
            hazard="Avoid stale cache headers in ui_server.py",
            guard="tests/test_ui_server.py",
        )
        syn.add_antibody(
            "doc://docs/web.md",
            "doc://docs/retro-web.md",
            hazard="Escape HTML entities in index.html",
            guard="check-xss.py",
        )
        syn.add_antibody(
            "doc://docs/other.md",
            "doc://docs/retro-other.md",
            hazard="Unrelated warning for server.py",
            guard="check-other.py",
        )

        matched = _match_persisted_antibodies(
            syn,
            "Fix layout issue in ui_server.py and index.html",
            ["layout", "issue", "ui_server.py", "index.html"],
            [],
            limit=2,
        )
        targets = [tgt for _, tgt, _ in matched]
        self.assertIn("doc://docs/retro-ui.md", targets)
        self.assertIn("doc://docs/retro-web.md", targets)
        self.assertNotIn("doc://docs/retro-other.md", targets)

        # Retro antibody boost inside run_hook_recall for .html filename
        retro_dir = self.repo / "docs"
        retro_dir.mkdir(parents=True, exist_ok=True)
        (retro_dir / "retro-html-zoom.md").write_text(
            "# Retro: Viewport Zoom Bug\n"
            "- Root Cause: CSS transform jumped inside index.html.\n"
            "- Guard: scripts/check-zoom.py\n",
            encoding="utf-8",
        )
        rc, out = self._run_recall("Investigate index.html", conv_id="html-ab-1", tier="frontier")
        self.assertEqual(rc, 0)
        self.assertIn("retro-html-zoom.md", out)

    def test_consecutive_duplicate_activation_guard_and_excluded_hubs(self) -> None:
        syn = SynapseGraph(db_path=self.db_path)
        t0 = time.time() - 600.0
        a = "skill://alpha"
        m = "doc://docs/manual.md"
        b = "rule://AGENTS.md"

        # A -> M -> M -> M (30x) increments (A, M) ONLY once
        syn.record_activation("dup-s1", a, now=t0)
        for i in range(30):
            syn.record_activation("dup-s1", m, now=t0 + 1 + i)
        edges_am = [e for e in syn.stored_edges_for(a) if e.target_uri == m]
        self.assertEqual(len(edges_am), 1)
        self.assertEqual(edges_am[0].coactivations, 1)

        # Alternating A -> B -> A -> B still increments every time
        for i in range(6):
            syn.record_activation("alt-s1", a, now=t0 + 100 + i * 10)
            syn.record_activation("alt-s1", b, now=t0 + 100 + i * 10 + 2)
        edges_ab = [e for e in syn.stored_edges_for(a) if e.target_uri == b]
        self.assertEqual(len(edges_ab), 1)
        self.assertGreaterEqual(edges_ab[0].coactivations, 5)

        # Duplicate after COACTIVATION_WINDOW_SEC is not suppressed
        syn.record_activation("dup-s1", m, now=t0 + 30 + COACTIVATION_WINDOW_SEC + 10)
        # Verify excluded meta MCP hubs
        for hub in ("mcp://organon", "mcp://mcp-meta", "mcp://magpie", "memory://pre-compact"):
            self.assertIn(hub, AUTO_PROMOTE_EXCLUDED_URIS)
            self.assertTrue(is_auto_promote_excluded(hub))
            for idx in range(4):
                sid = f"meta-{hub}-{idx}"
                syn.record_activation(sid, hub, now=t0 + idx * 20)
                syn.record_activation(sid, a, now=t0 + idx * 20 + 2)
                syn.record_activation(sid, hub, now=t0 + idx * 20 + 4)
                syn.record_activation(sid, a, now=t0 + idx * 20 + 6)
            hub_edges = [e for e in syn.stored_edges_for(hub) if e.target_uri == a]
            self.assertEqual(len(hub_edges), 1)
            self.assertEqual(hub_edges[0].kind, "hebbian")

    def test_spread_idf_hub_degree_dampening(self) -> None:
        syn = SynapseGraph(db_path=self.db_path)
        now = time.time()
        src = "doc://docs/source.md"
        hub = "doc://docs/mega-hub.md"
        hub_auto = "doc://docs/auto-hub.md"
        hub_manual = "doc://docs/manual-hub.md"
        hub_ab = "doc://docs/ab-hub.md"

        # Give hubs out-degree 20 (> 12)
        for h in (hub, hub_auto, hub_manual, hub_ab):
            for i in range(20):
                syn.connect(h, f"doc://docs/spoke-{i}.md", weight=0.6, bidirectional=False, now=now)

        # 1. Hebbian edge to mega-hub (base_weight = 0.75); record_activation adds 1 reverse edge so deg = 21
        syn.record_activation("h1", src, now=now)
        syn.record_activation("h1", hub, now=now + 1)
        expected_factor = math.log1p(12) / math.log1p(21)

        # 2. Auto-promoted explicit edge to hub_auto
        for idx in range(3):
            for rep in range(2):
                syn.record_activation(f"ap-{idx}-{rep}", src, now=now + idx * 10 + rep * 2)
                syn.record_activation(f"ap-{idx}-{rep}", hub_auto, now=now + idx * 10 + rep * 2 + 1)
        auto_edge = next(
            e for e in syn.all_stored_edges(now=now + 50)
            if e["source_uri"] == src and e["target_uri"] == hub_auto
        )
        self.assertTrue(auto_edge["auto_promoted"])

        # 3. Manual explicit edge to hub_manual (auto_promoted_at == 0)
        syn.connect(src, hub_manual, weight=1.0, bidirectional=False, now=now)

        # 4. Antibody edge to hub_ab
        syn.add_antibody(src, hub_ab, hazard="Keep full weight", weight=1.25, now=now)

        # Spread with an innate edge as well
        innate_target = LeafNode(uri="skill://innate-skill", branch="skill", title="innate-skill", summary="demo")
        edges = syn.spread(
            src,
            content="mention innate-skill",
            known_leaves=[innate_target],
            top_k=10,
            now=now + 50,
        )
        by_tgt = {e.target_uri: e for e in edges}

        self.assertAlmostEqual(by_tgt[hub].weight, round(0.75 * expected_factor, 3), places=2)
        self.assertAlmostEqual(
            by_tgt[hub_auto].weight,
            round(auto_edge["base_weight"] * expected_factor, 3),
            places=2,
        )
        # Manual explicit, antibody, and innate weights remain untouched
        self.assertAlmostEqual(by_tgt[hub_manual].weight, 1.0, places=3)
        self.assertAlmostEqual(by_tgt[hub_ab].weight, 1.25, places=3)
        self.assertAlmostEqual(by_tgt["skill://innate-skill"].weight, 0.75, places=3)

    def test_sync_fts_leaves_multi_repo_zero_thrash(self) -> None:
        syn = SynapseGraph(db_path=self.db_path)
        repo_a_leaves = [
            LeafNode(uri="doc://docs/alpha-only.md", branch="doc", title="Alpha Engine", summary="alpha unique notes"),
            LeafNode(uri="doc://README.md", branch="doc", title="Repo A", summary="repo a readme"),
        ]
        repo_b_leaves = [
            LeafNode(uri="doc://docs/beta-only.md", branch="doc", title="Beta Engine", summary="beta unique notes"),
            LeafNode(uri="doc://README.md", branch="doc", title="Repo B", summary="repo b readme"),
        ]

        # Pass 1: A then B both write (because new URIs / changed shared README)
        self.assertTrue(syn.sync_fts_leaves(repo_a_leaves))
        self.assertTrue(syn.sync_fts_leaves(repo_b_leaves))

        # Both distinct URIs remain searchable
        self.assertIn("doc://docs/alpha-only.md", syn.search_fts("alpha unique"))
        self.assertIn("doc://docs/beta-only.md", syn.search_fts("beta unique"))

        # Pass 2: switching back to distinct-only repo batches performs 0 SQLite writes
        repo_a_distinct = [repo_a_leaves[0]]
        repo_b_distinct = [repo_b_leaves[0]]
        observer = sqlite3.connect(str(self.db_path), timeout=2.0)
        try:
            dv0 = int(observer.execute("PRAGMA data_version").fetchone()[0])
            self.assertFalse(syn.sync_fts_leaves(repo_a_distinct))
            self.assertFalse(syn.sync_fts_leaves(repo_b_distinct))
            self.assertFalse(syn.sync_fts_leaves(repo_a_distinct))
            dv1 = int(observer.execute("PRAGMA data_version").fetchone()[0])
            self.assertEqual(dv0, dv1)
        finally:
            observer.close()

        # Updating one URI writes only that URI while preserving Repo B
        repo_a_updated = [
            LeafNode(uri="doc://docs/alpha-only.md", branch="doc", title="Alpha Engine V2", summary="updated alpha token"),
        ]
        self.assertTrue(syn.sync_fts_leaves(repo_a_updated))
        self.assertIn("doc://docs/alpha-only.md", syn.search_fts("updated alpha token"))
        self.assertIn("doc://docs/beta-only.md", syn.search_fts("beta unique"))

    def test_distill_filters_out_of_workspace_local_uris(self) -> None:
        (self.repo / "docs").mkdir(parents=True, exist_ok=True)
        (self.repo / "docs" / "local-a.md").write_text("# Local A\n\n## Intro\nHello.\n", encoding="utf-8")
        (self.repo_b / "docs").mkdir(parents=True, exist_ok=True)
        (self.repo_b / "docs" / "local-b.md").write_text("# Local B\n\n## Intro\nWorld.\n", encoding="utf-8")

        tree = OrganonTree(db_path=self.db_path, home=self.home, skill_dirs=[])
        syn = tree.synapses_for_root(self.repo)
        now = time.time()

        # Local-A <-> skill (should appear)
        for i in range(2):
            syn.record_activation(f"da-{i}", "doc://docs/local-a.md#Intro", now=now + i * 5)
            syn.record_activation(f"da-{i}", "skill://demo-skill", now=now + i * 5 + 1)

        # Local-B <-> skill (must NOT appear in repo-a distill)
        for i in range(2):
            syn.record_activation(f"db-{i}", "doc://docs/local-b.md#Intro", now=now + 20 + i * 5)
            syn.record_activation(f"db-{i}", "skill://demo-skill", now=now + 20 + i * 5 + 1)

        # Mount <-> global rule (should appear in repo-a distill)
        for i in range(2):
            syn.record_activation(f"dm-{i}", "doc://mount/dsh-kb/30-项目/shared.md", now=now + 40 + i * 5)
            syn.record_activation(f"dm-{i}", "rule://global/GEMINI.md", now=now + 40 + i * 5 + 1)

        # Auto-promoted Local-B edge (must NOT appear in repo-a distill)
        for idx in range(3):
            for rep in range(2):
                syn.record_activation(f"apb-{idx}-{rep}", "doc://docs/local-b.md", now=now + 100 + idx * 10 + rep * 2)
                syn.record_activation(f"apb-{idx}-{rep}", "rule://local-b-only.md", now=now + 100 + idx * 10 + rep * 2 + 1)

        data = analyze_distillation(tree, root=self.repo)
        heb_pairs = {(e.source_uri, e.target_uri) for e in data["hebbian_candidates"]}  # type: ignore[index]
        flat_heb = {u for pair in heb_pairs for u in pair}
        self.assertIn("doc://docs/local-a.md#Intro", flat_heb)
        self.assertIn("doc://mount/dsh-kb/30-项目/shared.md", flat_heb)
        self.assertIn("rule://global/GEMINI.md", flat_heb)
        self.assertNotIn("doc://docs/local-b.md#Intro", flat_heb)

        flat_ap = {
            u
            for ap in data["auto_promoted"]  # type: ignore[index]
            for u in (ap["source_uri"], ap["target_uri"])
        }
        self.assertNotIn("doc://docs/local-b.md", flat_ap)
        self.assertNotIn("rule://local-b-only.md", flat_ap)


if __name__ == "__main__":
    unittest.main()

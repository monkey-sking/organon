"""Unit tests for v0.5.0 multi-source mounts, symlink safety, retro folder detection, and probe hygiene."""

from __future__ import annotations

import os
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from organon.distill import render_distill_report
from organon.mounts import add_mount, load_mounts, remove_mount
from organon.roles import render_role_brief
from organon.tree import OrganonTree


def _seed_skill(folder: pathlib.Path, desc: str, body: str = "Body.") -> pathlib.Path:
    folder.mkdir(parents=True, exist_ok=True)
    doc = folder / ("SKILL" + ".md")
    doc.write_text("\n".join(["---", f"description: {desc}", "---", body, ""]), encoding="utf-8")
    return doc


class MountsAndHygieneTestCase(unittest.TestCase):
    def setUp(self) -> None:
        # Place fake home & external vaults outside /tmp if possible? No, we pass explicit db_path
        # for standard tests and test ephemeral probe routing specifically in test_probe_db_isolation.
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.home = self.base / "fake-home"
        self.home.mkdir(parents=True)

        # External personal knowledge stores (zero-copy targets)
        self.obsidian_vault = self.base / "external-obsidian"
        self.obsidian_vault.mkdir(parents=True)
        (self.obsidian_vault / "architecture-notes.md").write_text(
            "# Vault Architecture\n\n## Sync Engine\nCRDT conflict resolution notes.\n",
            encoding="utf-8",
        )

        self.mnemon_mem = self.base / "external-mnemon"
        self.mnemon_mem.mkdir(parents=True)
        (self.mnemon_mem / "hot-context.md").write_text(
            "# Mnemon Hot Memory\nUser prefers local-first SQLite storage.\n",
            encoding="utf-8",
        )

        self.dsh_rules = self.base / "external-dsh-rules"
        self.dsh_rules.mkdir(parents=True)
        (self.dsh_rules / "contract.md").write_text(
            "---\ntrigger: on_demand\ndescription: DSH execution contract\n---\n# DSH Rule\nVerify gates.\n",
            encoding="utf-8",
        )

        # External retro folder with NO 'retro-' filename prefix!
        self.ext_retros = self.base / "external-retros"
        self.ext_retros.mkdir(parents=True)
        (self.ext_retros / "2026-11-27-candidates.md").write_text(
            "# Sync Engine Deadlock\n"
            "- Root Cause: Holding SQLite write lock across async CRDT callback in sync_worker.py.\n"
            "- Guard: scripts/check-locks.py\n",
            encoding="utf-8",
        )

        self.ext_skills = self.base / "external-skills"
        _seed_skill(self.ext_skills / "vault-curator", "Curate Obsidian vault links")

        # Separate real business code repository (e.g. LifeOS)
        self.code_repo = self.base / "lifeos-repo"
        (self.code_repo / "docs").mkdir(parents=True)
        (self.code_repo / "docs" / "sync.md").write_text(
            "# LifeOS Sync\n\n## Worker\nRuns CRDT sync_worker.py loop.\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_global_mounts_visible_across_any_code_repo_and_fire_antibodies(self) -> None:
        add_mount("doc", "vault", self.obsidian_vault, home=self.home)
        add_mount("memory", "mnemon", self.mnemon_mem, home=self.home)
        add_mount("rule", "dsh", self.dsh_rules, home=self.home)
        add_mount("retro", "retros", self.ext_retros, home=self.home)
        add_mount("skill", "ext-sk", self.ext_skills, home=self.home)

        mounts = load_mounts(root=self.code_repo, home=self.home)
        self.assertEqual(len(mounts), 5)

        tree = OrganonTree(db_path=self.code_repo / "syn.db", home=self.home)
        ov = tree.overview(root=self.code_repo)
        self.assertEqual(ov["mounts"], 5)

        all_uris = {lf.uri for lf in tree.all_known_leaves(self.code_repo)}
        # Both business repo leaves AND global mounted leaves are online simultaneously!
        self.assertIn("doc://docs/sync.md", all_uris)
        self.assertIn("doc://mount/vault/architecture-notes.md", all_uris)
        self.assertIn("doc://mount/retros/2026-11-27-candidates.md", all_uris)
        self.assertIn("memory://mount/mnemon/hot-context.md", all_uris)
        self.assertIn("rule://mount/dsh/contract.md", all_uris)
        self.assertIn("skill://vault-curator", all_uris)

        # Search & activate mounted Obsidian section while --root points to code_repo
        doc_hits = [n.uri for _, n in tree.search("CRDT conflict", branch="doc", root=self.code_repo)]
        self.assertIn("doc://mount/vault/architecture-notes.md#Sync Engine", doc_hits)
        node, payload, _ = tree.activate(
            "doc://mount/vault/architecture-notes.md#Sync Engine",
            root=self.code_repo,
            record_hebbian=False,
        )
        self.assertIsNotNone(node)
        self.assertIn("CRDT conflict resolution", payload)

        # Activate mounted memory without polluting ~/.cursor/memories
        _, mem_payload, _ = tree.activate("memory://mount/mnemon/hot-context.md", root=self.code_repo, record_hebbian=False)
        self.assertIn("Mounted AI Memory", mem_payload)
        self.assertIn("local-first SQLite", mem_payload)

        # Activating code_repo's doc://docs/sync.md automatically fires antibody from mounted retro (even without 'retro-' filename prefix!)
        _, sync_rendered, edges = tree.activate("doc://docs/sync.md#Worker", root=self.code_repo, record_hebbian=False)
        self.assertIn("Immune Antibodies", sync_rendered)
        self.assertTrue(any(e.target_uri == "doc://mount/retros/2026-11-27-candidates.md" for e in edges))

        # Distill report also sees mounted retros
        distill = render_distill_report(tree, root=self.code_repo)
        self.assertIn("已配门禁复盘: `1` 篇", distill)

        # Role brief in code_repo can also surface mounted retros
        (self.code_repo / ".agents").mkdir(exist_ok=True)
        (self.code_repo / ".agents" / "roles.json").write_text(
            '{"sync-dev": {"title": "Sync Worker Dev", "authority": "builder", "domain_keywords": "CRDT SQLite sync_worker.py"}}',
            encoding="utf-8",
        )
        brief = render_role_brief(tree, "sync-dev", root=self.code_repo)
        self.assertIsNotNone(brief)
        self.assertIn("doc://mount/retros/2026-11-27-candidates.md", brief)

        # Remove mount cleanly
        removed = remove_mount("vault", home=self.home)
        self.assertEqual(removed, 1)
        uris_after = {lf.uri for lf in tree.all_known_leaves(self.code_repo)}
        self.assertNotIn("doc://mount/vault/architecture-notes.md", uris_after)

    def test_docs_symlinks_allowed_cycles_guarded_and_dotdot_blocked(self) -> None:
        # Symlink external obsidian folder inside code_repo/docs/linked-vault + circular symlink inside external folder
        loop_link = self.obsidian_vault / "self-loop"
        loop_link.symlink_to(self.obsidian_vault)
        vault_link = self.code_repo / "docs" / "linked-vault"
        vault_link.symlink_to(self.obsidian_vault)

        # Secret file outside repo to test '../' traversal block
        outside_md = self.base / "secret-outside.md"
        outside_md.write_text("# Secret\nDo not read.\n", encoding="utf-8")

        tree = OrganonTree(db_path=self.code_repo / "syn.db", home=self.home)
        uris = {lf.uri for lf in tree.all_known_leaves(self.code_repo)}
        self.assertIn("doc://docs/linked-vault/architecture-notes.md", uris)

        # Activating symlinked doc works!
        node, rendered, _ = tree.activate(
            "doc://docs/linked-vault/architecture-notes.md#Sync Engine",
            root=self.code_repo,
            record_hebbian=False,
        )
        self.assertIsNotNone(node)
        self.assertIn("CRDT conflict resolution", rendered)

        # Lexical '../' traversal is strictly blocked
        bad_node, _, _ = tree.activate("doc://../secret-outside.md", root=self.code_repo, record_hebbian=False)
        self.assertIsNone(bad_node)
        bad_node2, _, _ = tree.activate("doc://docs/../../secret-outside.md", root=self.code_repo, record_hebbian=False)
        self.assertIsNone(bad_node2)

    def test_retro_folder_and_frontmatter_detection_without_prefix(self) -> None:
        # 1. Plain date filename inside docs/retro/
        retro_dir = self.code_repo / "docs" / "retro"
        retro_dir.mkdir(parents=True)
        (retro_dir / "2026-11-28-queue.md").write_text(
            "# Worker Queue Starvation\n- Root Cause: Unbounded retry blocked sync_worker.py.\n",
            encoding="utf-8",
        )
        # 2. Frontmatter type: postmortem inside docs/design/
        design_dir = self.code_repo / "docs" / "design"
        design_dir.mkdir(parents=True)
        (design_dir / "cache-incident-notes.md").write_text(
            "---\ntype: postmortem\n---\n# Cache Stampede\n- Root Cause: Expired key storm in sync_worker.py.\n",
            encoding="utf-8",
        )

        tree = OrganonTree(db_path=self.code_repo / "syn.db", home=self.home)
        _, rendered, edges = tree.activate("doc://docs/sync.md#Worker", root=self.code_repo, record_hebbian=False)
        ab_targets = {e.target_uri for e in edges if e.kind == "antibody"}
        self.assertIn("doc://docs/retro/2026-11-28-queue.md", ab_targets)
        self.assertIn("doc://docs/design/cache-incident-notes.md", ab_targets)
        self.assertIn("Immune Antibodies", rendered)

    def test_tmp_probe_isolation_and_orphan_and_session_pruning(self) -> None:
        old_env = os.environ.pop("ORGANON_DB", None)
        try:
            # Tree with NO explicit db_path -> main DB is fake-home/.config/organon/synapses.db
            tree = OrganonTree(home=self.home)
            self.assertEqual(tree.synapses.count_edges(), 0)

            # Probe root inside system temp dir (self.code_repo is inside tempfile.TemporaryDirectory!)
            ov_probe = tree.overview(root=self.code_repo)
            self.assertTrue(ov_probe["probe_isolated"])

            tree.activate("doc://docs/sync.md#Worker", root=self.code_repo, session_id="probe-run")
            add_mount("rule", "dsh", self.dsh_rules, home=self.home)
            tree.activate("rule://mount/dsh/contract.md", root=self.code_repo, session_id="probe-run")

            # Probe DB recorded the Hebbian edge, while production home synapses.db stayed at ZERO!
            self.assertGreaterEqual(tree.synapses_for_root(self.code_repo).count_edges(), 2)
            self.assertEqual(tree.synapses.count_edges(), 0)
        finally:
            if old_env is not None:
                os.environ["ORGANON_DB"] = old_env

        # Test session cleanup & orphan URI cleanup on an explicit DB
        prod_tree = OrganonTree(db_path=self.base / "prod-syn.db", home=self.home)
        add_mount("rule", "dsh", self.dsh_rules, home=self.home)
        prod_tree.activate("doc://docs/sync.md#Worker", root=self.code_repo, session_id="probe-99")
        prod_tree.activate("rule://mount/dsh/contract.md", root=self.code_repo, session_id="probe-99")
        prod_tree.synapses.connect("doc://docs/deleted-old.md", "doc://docs/sync.md", reason="stale link")
        prod_tree.synapses.add_antibody("doc://docs/sync.md", "doc://docs/deleted-retro.md", hazard="Keep antibody")

        stats = prod_tree.prune_with_context(
            session_prefix="probe-",
            prune_orphans=True,
            root=self.code_repo,
        )
        self.assertGreaterEqual(stats["pruned_activations"], 2)
        self.assertGreaterEqual(stats["pruned_orphans"], 2)
        # Antibody edge must survive even --prune-orphans!
        rem = prod_tree.synapses.stored_edges_for("doc://docs/sync.md")
        self.assertEqual(len(rem), 1)
        self.assertEqual(rem[0].kind, "antibody")


if __name__ == "__main__":
    unittest.main()

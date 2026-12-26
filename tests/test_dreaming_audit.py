"""Unit tests for Dreaming / Knowledge Hygiene audit and Model-Tier recall gating."""

from __future__ import annotations

import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from organon.cli import build_parser, main as cli_main
from organon.distill import (
    HYGIENE_REPORT_CAP,
    analyze_distillation,
    render_distill_report,
    scan_knowledge_hygiene,
)
from organon.mounts import add_mount
from organon.tap import _extract_recall_signals, run_hook_recall
from organon.tree import OrganonTree


class DreamingHygieneAuditTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.home = self.base / "fake-home"
        self.home.mkdir(parents=True)
        self.repo = self.base / "sample-repo"
        (self.repo / "docs").mkdir(parents=True)
        (self.repo / ".agents" / "rules").mkdir(parents=True)
        self.db_path = self.base / "synapses.db"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_broken_wikilinks_and_code_fence_and_archive_ignoring(self) -> None:
        vault = self.base / "obsidian-vault"
        (vault / "00-索引").mkdir(parents=True)
        (vault / "10-规则").mkdir(parents=True)
        (vault / "05-归档").mkdir(parents=True)
        (vault / "90-模板").mkdir(parents=True)

        (vault / "diagram.png").write_bytes(b"PNG")
        (vault / "00-索引" / "00-总索引.md").write_text(
            "# Index\n- [[existing-guide]]\n- [[10-规则/broken-holder]]\n",
            encoding="utf-8",
        )
        (vault / "10-规则" / "existing-guide.md").write_text(
            "# Existing Guide\nValid doc.\n",
            encoding="utf-8",
        )
        (vault / "10-规则" / "broken-holder.md").write_text(
            "\n".join(
                [
                    "# Link Test",
                    "Valid links: [[existing-guide]], [[existing-guide|Friendly Alias]], "
                    "[[10-规则/existing-guide#Top]], [[#Link Test]], ![[diagram.png]].",
                    "Inline code ignored: `[[inline-fake]]` and `grep '[[:space:]]'`.",
                    "Broken links: [[ghost-note]] and [[vanished-doc|Custom Label]].",
                    "```markdown",
                    "[[inside-backtick-fence]]",
                    "```",
                    "~~~text",
                    "[[inside-tilde-fence]]",
                    "~~~",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        # Archive & template broken wikilinks must be skipped
        (vault / "05-归档" / "old-note.md").write_text(
            "# Archived\n[[archived-missing-target]]\n",
            encoding="utf-8",
        )
        (vault / "90-模板" / "daily.md").write_text(
            "# Template\n[[template-missing-target]]\n",
            encoding="utf-8",
        )

        # Repo doc + repo rule broken wikilinks
        (self.repo / "docs" / "real.md").write_text("# Real\n", encoding="utf-8")
        (self.repo / "docs" / "overview.md").write_text(
            "# Overview\nSee [[real]] and [[missing-repo-doc]].\n",
            encoding="utf-8",
        )
        (self.repo / ".agents" / "rules" / "style.md").write_text(
            "# Style\nRef [[missing-rule-link]] and `[[inline-ignored]]`.\n",
            encoding="utf-8",
        )

        add_mount("doc", "vault", vault, home=self.home)
        tree = OrganonTree(db_path=self.db_path, home=self.home)
        hygiene = scan_knowledge_hygiene(tree, self.repo)
        broken = hygiene["broken_wikilinks"]  # type: ignore[assignment]
        found_pairs = {(item["uri"], item["target"]) for item in broken}

        self.assertEqual(
            found_pairs,
            {
                ("doc://mount/vault/10-规则/broken-holder.md", "ghost-note"),
                ("doc://mount/vault/10-规则/broken-holder.md", "vanished-doc"),
                ("doc://docs/overview.md", "missing-repo-doc"),
                ("rule://.agents/rules/style.md", "missing-rule-link"),
            },
        )
        report = render_distill_report(tree, root=self.repo)
        self.assertIn("断链 wikilinks: `4`", report)
        self.assertIn("[[ghost-note]]", report)
        self.assertNotIn("inside-backtick-fence", report)
        self.assertNotIn("inside-tilde-fence", report)
        self.assertNotIn("archived-missing-target", report)

    def test_stale_local_script_refs_ignore_existing_json_and_placeholders(self) -> None:
        existing_script = self.home / ".dsh" / "scripts" / "ok_gate.sh"
        existing_script.parent.mkdir(parents=True)
        existing_script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

        (self.repo / ".agents" / "rules" / "ops.md").write_text(
            "\n".join(
                [
                    "# Ops Rule",
                    "- Existing script: `~/.dsh/scripts/ok_gate.sh`",
                    "- Stale script: `~/.dsh/skills/obsidian-knowledge-base/kb.sh`",
                    "- Duplicate mention: `~/.dsh/skills/obsidian-knowledge-base/kb.sh`",
                    "- JSON config (must NOT match .js): `~/.dsh/desktop-preferences.json`",
                    "- Placeholders ignored: `~/<skill>/run.sh`, `~/path/to/tool.py`, "
                    "`~/example/demo.sh`, `~/your-folder/check.py`",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        (self.repo / "docs" / "runbook.md").write_text(
            "# Runbook\n```bash\npython3 ~/tools/missing_helper.py --check\n```\n",
            encoding="utf-8",
        )

        tree = OrganonTree(db_path=self.db_path, home=self.home)
        hygiene = scan_knowledge_hygiene(tree, self.repo)
        stale = hygiene["stale_script_refs"]  # type: ignore[assignment]
        pairs = {(item["uri"], item["ref"]) for item in stale}

        self.assertEqual(
            pairs,
            {
                ("rule://.agents/rules/ops.md", "~/.dsh/skills/obsidian-knowledge-base/kb.sh"),
                ("doc://docs/runbook.md", "~/tools/missing_helper.py"),
            },
        )
        # Ensure duplicate in ops.md was deduplicated
        self.assertEqual(len(stale), 2)

    def test_unlinked_orphan_vault_docs_and_markdown_links(self) -> None:
        vault = self.base / "indexed-vault"
        (vault / "00-索引").mkdir(parents=True)
        (vault / "10-偏好与规则").mkdir(parents=True)
        (vault / "20-决策").mkdir(parents=True)
        (vault / "30-项目").mkdir(parents=True)
        (vault / "40-日记").mkdir(parents=True)
        (vault / "05-归档").mkdir(parents=True)

        (vault / "00-索引" / "00-总索引.md").write_text(
            "\n".join(
                [
                    "# 总索引",
                    "- [[01-core-rule]]",
                    "- [`01-linked-decision`](../20-决策/01-linked-decision.md)",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        (vault / "10-偏好与规则" / "01-core-rule.md").write_text(
            "# Core Rule\nLinks project [[alpha-project]].\n",
            encoding="utf-8",
        )
        (vault / "20-决策" / "01-linked-decision.md").write_text(
            "# Linked Decision\nLinked via Markdown link with backticked label.\n",
            encoding="utf-8",
        )
        (vault / "30-项目" / "alpha-project.md").write_text(
            "# Alpha Project\nLinked from core rule.\n",
            encoding="utf-8",
        )
        # True orphan: only self-links, not linked from index or any other doc
        (vault / "20-决策" / "02-forgotten-decision.md").write_text(
            "# Forgotten Decision\nSelf link [[02-forgotten-decision]] should not clear orphan status.\n",
            encoding="utf-8",
        )
        # Ephemeral daily note & archive doc should NOT be reported as orphans
        (vault / "40-日记" / "2026-12-14.md").write_text("# Daily Log\n", encoding="utf-8")
        (vault / "05-归档" / "legacy.md").write_text("# Archived\n", encoding="utf-8")

        # Flat mount without any index file should NOT trigger orphan warnings
        flat_mount = self.base / "flat-guides"
        (flat_mount / "guides").mkdir(parents=True)
        (flat_mount / "guides" / "standalone.md").write_text("# Standalone Guide\n", encoding="utf-8")

        add_mount("doc", "kb", vault, home=self.home)
        add_mount("doc", "flat", flat_mount, home=self.home)

        tree = OrganonTree(db_path=self.db_path, home=self.home)
        hygiene = scan_knowledge_hygiene(tree, self.repo)
        orphans = hygiene["orphan_docs"]  # type: ignore[assignment]

        self.assertEqual(
            [item["uri"] for item in orphans],
            ["doc://mount/kb/20-决策/02-forgotten-decision.md"],
        )

    def test_oversized_borges_map_detection_report_capping_and_json_cli(self) -> None:
        # 1. Oversized by bytes (> 20 KB, few lines)
        (self.repo / "docs" / "huge-bytes.md").write_text(
            "# Huge Bytes\n" + ("x" * 400 + "\n") * 60,
            encoding="utf-8",
        )
        # 2. Oversized by lines (> 450 lines, < 20 KB)
        (self.repo / ".agents" / "rules" / "long-rule.md").write_text(
            "# Long Rule\n" + "\n".join(f"- line {i}" for i in range(470)) + "\n",
            encoding="utf-8",
        )
        # 3. Changelog must be excluded even if > 25 KB
        (self.repo / "CHANGELOG.md").write_text(
            "# Changelog\n" + ("entry " * 80 + "\n") * 80,
            encoding="utf-8",
        )
        # 4. Small normal doc
        (self.repo / "docs" / "compact.md").write_text("# Compact\nShort.\n", encoding="utf-8")
        # 5. Many broken links to verify report capping (`... +N more`)
        extra_links = "\n".join(f"- [[missing-item-{i}]]" for i in range(HYGIENE_REPORT_CAP + 3))
        (self.repo / "docs" / "many-broken.md").write_text(f"# Many Broken\n{extra_links}\n", encoding="utf-8")

        tree = OrganonTree(db_path=self.db_path, home=self.home)
        data = analyze_distillation(tree, root=self.repo)
        hygiene = data["knowledge_hygiene"]  # type: ignore[assignment]
        oversized_uris = [item["uri"] for item in hygiene["oversized_docs"]]  # type: ignore[index]

        self.assertIn("doc://docs/huge-bytes.md", oversized_uris)
        self.assertIn("rule://.agents/rules/long-rule.md", oversized_uris)
        self.assertNotIn("doc://CHANGELOG.md", oversized_uris)
        self.assertNotIn("doc://docs/compact.md", oversized_uris)

        report = render_distill_report(tree, root=self.repo)
        self.assertIn("知识库健康度 / Dreaming 审计", report)
        self.assertIn("... +3 more", report)

        # CLI --json output must remain valid JSON and include knowledge_hygiene
        buf = io.StringIO()
        old_home = os.environ.get("HOME")
        old_db = os.environ.get("ORGANON_DB")
        try:
            os.environ["HOME"] = str(self.home)
            os.environ["ORGANON_DB"] = str(self.db_path)
            with redirect_stdout(buf):
                rc = cli_main(["distill", "--root", str(self.repo), "--json"])
        finally:
            if old_home is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = old_home
            if old_db is None:
                os.environ.pop("ORGANON_DB", None)
            else:
                os.environ["ORGANON_DB"] = old_db

        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertIn("knowledge_hygiene", parsed)
        self.assertEqual(parsed["knowledge_hygiene"]["summary"]["broken_wikilinks"], HYGIENE_REPORT_CAP + 3)
        self.assertEqual(parsed["knowledge_hygiene"]["summary"]["oversized_docs"], 2)


class HookRecallTierGatingTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.home = self.base / "fake-home"
        self.home.mkdir(parents=True)
        self.repo = self.base / "app-repo"
        (self.repo / "docs" / "retro").mkdir(parents=True)
        (self.repo / ".agents" / "rules").mkdir(parents=True)
        self.db_path = self.base / "synapses.db"

        # Seed mounted vault reproducing the real-world X URL + "AMH" false positive scenario
        self.vault = self.base / "dsh-kb"
        (self.vault / "10-偏好与规则").mkdir(parents=True)
        (self.vault / "20-决策").mkdir(parents=True)
        (self.vault / "30-项目").mkdir(parents=True)

        (self.vault / "README.md").write_text(
            "# Design Spec\n\n## Status\nDraft status notes.\n",
            encoding="utf-8",
        )
        (self.vault / "10-偏好与规则" / "00-偏好与规则总览.md").write_text(
            "# 偏好与规则总览\n\n## ego-browser 操作铁律（写入 AMH 同步）\nAlways pass background mode.\n",
            encoding="utf-8",
        )
        (self.vault / "20-决策" / "22-AI限额陪跑接单G0-20261118.md").write_text(
            "\n".join(
                [
                    "# 22-AI限额陪跑接单G0（2026-11-18）",
                    "",
                    "## ⑥ 时间盒与止损线",
                    "- 止损线：3 周，累计投入不超过 8 小时。",
                    "",
                    "### ⑦ 归属哪个项目",
                    "归属对外作品集，不新建项目。",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        (self.vault / "30-项目" / "ai-memory-hub.md").write_text(
            "# ai-memory-hub\nCross-AI local shared memory ledger and agent radio.\n",
            encoding="utf-8",
        )
        add_mount("doc", "dsh-kb", self.vault, home=self.home)

        # Repo doc with a modest body keyword for frontier vs standard tier comparison
        (self.repo / "docs" / "cache-guide.md").write_text(
            "# Cache Architecture\n\n## Connection Pool\nUse redis sentinel for failover.\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run_recall(
        self,
        prompt: str,
        *,
        conv_id: str,
        tier: str | None = None,
        min_score: int | None = None,
    ) -> tuple[int, str]:
        payload = json.dumps(
            {
                "hookEventName": "PreInvocation",
                "invocationNum": 1,
                "conversationId": conv_id,
                "lastUserInput": prompt,
                "cwd": str(self.repo),
            }
        )
        return run_hook_recall(
            source="antigravity",
            root=self.repo,
            db_path=self.db_path,
            raw_stdin=payload,
            home=self.home,
            tier=tier,
            min_score=min_score,
        )

    def test_url_noise_stripping_and_x_url_amh_false_positive_regression(self) -> None:
        noisy_prompt = (
            "看看这篇 https://x.com/chasen_liao/status/2132405033723379929 "
            "对我们 AMH 归属哪个项目有什么启发"
        )
        en_signals, _ = _extract_recall_signals(noisy_prompt)
        for bad_tok in ("https", "x.com", "chasen_liao", "status", "2132405033723379929"):
            self.assertNotIn(bad_tok, en_signals)
        self.assertIn("amh", en_signals)

        # Regression 1: X URL + "AMH" + "归属哪个项目" must NOT recall unrelated decision/status docs
        rc1, out1 = self._run_recall(noisy_prompt, conv_id="reg-1", tier="frontier")
        self.assertEqual(rc1, 0)
        self.assertEqual(out1, "{}")

        # Regression 2: Bare X URL + "AMH" must NOT recall unrelated docs
        rc2, out2 = self._run_recall(
            "https://x.com/chasen_liao/status/2132405033723379929 AMH",
            conv_id="reg-2",
            tier="frontier",
        )
        self.assertEqual(rc2, 0)
        self.assertEqual(out2, "{}")

        # Positive 1: Specific domain query DOES recall 22-AI限额陪跑接单G0-20261118.md in frontier tier
        rc3, out3 = self._run_recall(
            "查一下 AI限额陪跑接单 G0 的决策结论和止损线",
            conv_id="pos-1",
            tier="frontier",
        )
        self.assertEqual(rc3, 0)
        self.assertIn("22-AI限额陪跑接单G0-20261118.md", out3)

        # Positive 2: Exact entity/project slug DOES recall in frontier tier
        rc4, out4 = self._run_recall(
            "帮我看看 ai-memory-hub 的架构",
            conv_id="pos-2",
            tier="frontier",
        )
        self.assertEqual(rc4, 0)
        self.assertIn("doc://mount/dsh-kb/30-项目/ai-memory-hub.md", out4)

    def test_frontier_vs_standard_tier_env_override_min_score_and_antibodies(self) -> None:
        # Weak single-token body match ("redis"): suppressed in frontier, recalled in standard
        rc_f, out_f = self._run_recall("redis", conv_id="tier-f", tier="frontier")
        self.assertEqual(rc_f, 0)
        self.assertEqual(out_f, "{}")

        rc_s, out_s = self._run_recall("redis", conv_id="tier-s", tier="standard")
        self.assertEqual(rc_s, 0)
        self.assertIn("doc://docs/cache-guide.md", out_s)

        # Env var ORGANON_RECALL_TIER=standard works when tier=None
        old_env = os.environ.get("ORGANON_RECALL_TIER")
        try:
            os.environ["ORGANON_RECALL_TIER"] = "standard"
            rc_env, out_env = self._run_recall("redis", conv_id="tier-env", tier=None)
        finally:
            if old_env is None:
                os.environ.pop("ORGANON_RECALL_TIER", None)
            else:
                os.environ["ORGANON_RECALL_TIER"] = old_env
        self.assertEqual(rc_env, 0)
        self.assertIn("doc://docs/cache-guide.md", out_env)

        # High min_score suppresses even standard tier
        rc_hi, out_hi = self._run_recall("redis", conv_id="tier-hi", tier="standard", min_score=500)
        self.assertEqual(rc_hi, 0)
        self.assertEqual(out_hi, "{}")

        # Strong persisted antibody MUST still fire in frontier tier
        tree = OrganonTree(db_path=self.db_path, home=self.home)
        tree.synapses.add_antibody(
            "mcp://mailflare",
            "doc://docs/retro/retro-mailflare.md",
            hazard="Reply from matching example.com alias only",
        )
        rc_ab, out_ab = self._run_recall(
            "Check mailflare reply handling",
            conv_id="tier-ab",
            tier="frontier",
        )
        self.assertEqual(rc_ab, 0)
        self.assertIn("Reply from matching example.com alias only", out_ab)

        # CLI parser accepts --tier and --min-score
        parser = build_parser()
        args = parser.parse_args(["hook", "recall", "--source", "claude", "--tier", "standard", "--min-score", "25"])
        self.assertEqual(args.tier, "standard")
        self.assertEqual(args.min_score, 25)


if __name__ == "__main__":
    unittest.main()

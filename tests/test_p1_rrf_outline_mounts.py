"""Tests for P1.1 RRF multi-subquery + frontmatter indexing, P1.2 L1.5 outline + 404 hints, and P2.2 mount context."""

from __future__ import annotations

import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from organon.cli import main as cli_main
from organon.mcp_server import MCP_TOOLS, handle_rpc_request
from organon.mounts import add_mount, load_mounts, remove_mount
from organon.providers.text_utils import parse_frontmatter_list
from organon.tree import OrganonTree


class FrontmatterAndRRFTests(unittest.TestCase):
    def test_parse_frontmatter_list_variants(self) -> None:
        self.assertEqual(parse_frontmatter_list('[auth, "oauth2", \'鉴权\']'), ["auth", "oauth2", "鉴权"])
        self.assertEqual(parse_frontmatter_list("billing, ledger, Billing"), ["billing", "ledger"])
        self.assertEqual(parse_frontmatter_list('  "single"  '), ["single"])
        self.assertEqual(parse_frontmatter_list("[]"), [])
        self.assertEqual(parse_frontmatter_list(""), [])

    def test_frontmatter_aliases_keywords_tags_and_rrf_fusion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp) / "repo"
            docs = root / "docs"
            rules = root / ".agents" / "rules"
            docs.mkdir(parents=True)
            rules.mkdir(parents=True)
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            db_path = pathlib.Path(tmp) / "syn.db"

            # Doc A matches both English "idempotency" (via body) and Chinese "防重复扣款" (via alias)
            (docs / "billing.md").write_text(
                "---\n"
                'aliases: ["防重复扣款", payment-dedup]\n'
                "keywords: webhook, retry-safety\n"
                "tags: [payments, #reliability]\n"
                "---\n"
                "# Billing Service\n\n"
                "Handles ledger writes with idempotency keys.\n",
                encoding="utf-8",
            )
            # Doc B matches only English "idempotency" with strong title match
            (docs / "idempotency.md").write_text(
                "# Idempotency Guide\n\n"
                "General idempotency patterns for queues.\n",
                encoding="utf-8",
            )
            # Doc C matches only Chinese "防重复扣款" in body
            (docs / "finance.md").write_text(
                "# Finance FAQ\n\n"
                "财务系统需要防重复扣款校验。\n",
                encoding="utf-8",
            )
            # Rule with frontmatter alias/tags
            (rules / "payments.md").write_text(
                "---\n"
                "description: Payment safety policy\n"
                "aliases: [计费规范, charge-guard]\n"
                "keywords: refund-safety\n"
                "tags: [payments, security]\n"
                "---\n"
                "# Payment Rules\n\n"
                "Always validate signatures.\n",
                encoding="utf-8",
            )

            tree = OrganonTree(db_path=db_path, skill_dirs=[], home=home, include_global_mounts=False)

            # Frontmatter alias hits doc even though alias is outside # Heading body section
            alias_hits = tree.search("防重复扣款", branch="doc", root=root)
            self.assertTrue(alias_hits)
            self.assertEqual(alias_hits[0][1].path, "docs/billing.md")
            self.assertNotIn("防重复扣款", alias_hits[0][1].title)
            self.assertEqual(set(alias_hits[0][1].tags), {"payments", "reliability"})

            # Rule frontmatter alias & tags populated while keeping display title clean
            rule_hits = tree.search("计费规范", branch="rule", root=root)
            self.assertTrue(rule_hits)
            self.assertEqual(rule_hits[0][1].uri, "rule://.agents/rules/payments.md")
            self.assertNotIn("计费规范", rule_hits[0][1].title)
            self.assertEqual(set(rule_hits[0][1].tags), {"payments", "security"})

            # Single-query parity (duplicate query string collapses to single-query path)
            single = tree.search("idempotency", branch="doc", root=root)
            dedup = tree.search("idempotency", branch="doc", root=root, queries=["idempotency", "  ", "IDEMPOTENCY"])
            self.assertEqual([(s, n.uri) for s, n in single], [(s, n.uri) for s, n in dedup])

            # Empty query + empty queries returns []
            self.assertEqual(tree.search("", queries=["", "  "], root=root), [])

            # Multi-subquery RRF lifts docs/billing.md above single-hit docs
            rrf_hits = tree.search("idempotency", queries=["防重复扣款", "retry-safety"], branch="doc", root=root)
            self.assertTrue(rrf_hits)
            self.assertEqual(rrf_hits[0][1].path, "docs/billing.md")
            # Fused score exceeds single-query score for billing.md
            single_billing_sc = next(s for s, n in single if n.path == "docs/billing.md")
            self.assertGreater(rrf_hits[0][0], single_billing_sc)


class OutlineAndFuzzySuggestionTests(unittest.TestCase):
    def test_doc_and_rule_outline_and_truncated_hints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp) / "repo"
            docs = root / "docs"
            docs.mkdir(parents=True)
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            db_path = pathlib.Path(tmp) / "syn.db"

            # Build a long doc (>200 lines) with 3 headings
            long_doc = (
                "# Architecture\n"
                + "\n".join(f"arch line {i}" for i in range(1, 90))
                + "\n## Auth Flow\n"
                + "\n".join(f"auth line {i}" for i in range(1, 90))
                + "\n## Storage\n"
                + "\n".join(f"store line {i}" for i in range(1, 60))
                + "\n"
            )
            (docs / "architecture.md").write_text(long_doc, encoding="utf-8")
            (docs / "plain.md").write_text("just plain text\nno headings here\n", encoding="utf-8")
            (root / "AGENTS.md").write_text(
                "# Project Rules\nrule line 1\n\n## Testing\nrun unittest\n\n## Security\nno secrets\n",
                encoding="utf-8",
            )
            (root / "CLAUDE.md").write_text("plain rule text\nsecond line\n", encoding="utf-8")

            tree = OrganonTree(db_path=db_path, skill_dirs=[], home=home, include_global_mounts=False)

            # L1.5 outline for docs
            node, text, _ = tree.activate("doc://docs/architecture.md", root=root, outline=True)
            self.assertIsNotNone(node)
            self.assertIn("# Outline: docs/architecture.md", text)
            self.assertIn("`doc://docs/architecture.md#Architecture`", text)
            self.assertIn("`doc://docs/architecture.md#Auth Flow`", text)
            self.assertIn("`doc://docs/architecture.md#Storage`", text)
            self.assertNotIn("arch line 10", text)
            self.assertLess(len(text.splitlines()), 15)

            # No-heading doc handled gracefully
            node_p, text_p, _ = tree.activate("doc://docs/plain.md", root=root, outline=True)
            self.assertIsNotNone(node_p)
            self.assertIn("No Markdown headings found", text_p)

            # Truncated >200L doc (outline=False) includes [📑 Doc Sections] hints
            node_t, text_t, _ = tree.activate("doc://docs/architecture.md", root=root, outline=False)
            self.assertIsNotNone(node_t)
            self.assertIn("Truncated at 200 lines", text_t)
            self.assertIn("[📑 Doc Sections]:", text_t)
            self.assertIn("`doc://docs/architecture.md#Auth Flow`", text_t)

            # L1.5 outline for rules
            rnode, rtext, _ = tree.activate("rule://AGENTS.md", root=root, outline=True)
            self.assertIsNotNone(rnode)
            self.assertIn("# Outline: AGENTS.md", rtext)
            self.assertIn("`rule://AGENTS.md#Testing`", rtext)
            self.assertIn("`rule://AGENTS.md#Security`", rtext)

            # No-heading rule handled gracefully
            rnode_p, rtext_p, _ = tree.activate("rule://CLAUDE.md", root=root, outline=True)
            self.assertIsNotNone(rnode_p)
            self.assertIn("No Markdown headings found", rtext_p)

            # Batch outline threading
            bnodes, btext, _ = tree.activate_batch(
                ["doc://docs/architecture.md", "rule://AGENTS.md"],
                root=root,
                outline=True,
            )
            self.assertEqual(len(bnodes), 2)
            self.assertIn("`doc://docs/architecture.md#Storage`", btext)
            self.assertIn("`rule://AGENTS.md#Testing`", btext)

            # 404 fuzzy URI suggestions preserve exact error prefix
            miss_node, miss_msg, _ = tree.activate("doc://docs/architectur.md", root=root)
            self.assertIsNone(miss_node)
            self.assertTrue(miss_msg.startswith(f"Error: leaf 'doc://docs/architectur.md' not found under {root.resolve()}."))
            self.assertIn("Did you mean:", miss_msg)
            self.assertIn("`doc://docs/architecture.md`", miss_msg)

            # Stem substring match suggestion
            miss_stem, miss_stem_msg, _ = tree.activate("doc://arch", root=root)
            self.assertIsNone(miss_stem)
            self.assertIn("`doc://docs/architecture.md`", miss_stem_msg)


class MountContextAndInterfaceTests(unittest.TestCase):
    def test_mount_context_persistence_and_display(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp) / "repo"
            root.mkdir()
            ext_a = pathlib.Path(tmp) / "ext_a"
            ext_a.mkdir()
            (ext_a / "notes.md").write_text("# Ext A\nhello\n", encoding="utf-8")
            ext_b = pathlib.Path(tmp) / "ext_b"
            ext_b.mkdir()
            (ext_b / "other.md").write_text("# Ext B\nworld\n", encoding="utf-8")
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            mounts_path = pathlib.Path(tmp) / "mounts.json"
            db_path = pathlib.Path(tmp) / "syn.db"

            spec_a = add_mount("doc", "vault", ext_a, mounts_path=mounts_path, context="Architecture notes & ADRs")
            self.assertEqual(spec_a.context, "Architecture notes & ADRs")
            spec_b = add_mount("doc", "plain", ext_b, mounts_path=mounts_path)
            self.assertEqual(spec_b.context, "")

            raw = json.loads(mounts_path.read_text(encoding="utf-8"))
            by_alias = {item["alias"]: item for item in raw["mounts"]}
            self.assertEqual(by_alias["vault"]["context"], "Architecture notes & ADRs")
            self.assertNotIn("context", by_alias["plain"])

            # Re-adding without context preserves existing context; removing another preserves it too
            spec_a2 = add_mount("doc", "vault", ext_a, mounts_path=mounts_path)
            self.assertEqual(spec_a2.context, "Architecture notes & ADRs")
            removed = remove_mount("plain", mounts_path=mounts_path)
            self.assertEqual(removed, 1)
            loaded = load_mounts(mounts_path=mounts_path)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0].context, "Architecture notes & ADRs")

            tree = OrganonTree(db_path=db_path, skill_dirs=[], home=home, mounts_path=mounts_path, include_global_mounts=True)
            ov = tree.overview(root=root)
            self.assertEqual(
                ov["mount_contexts"],
                [{"branch": "doc", "alias": "vault", "scope": "global", "context": "Architecture notes & ADRs"}],
            )

            # MCP organon_tree includes mount context annotations
            resp = handle_rpc_request(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "organon_tree", "arguments": {"root": str(root)}}},
                tree,
            )
            assert resp is not None
            tree_text = resp["result"]["content"][0]["text"]
            self.assertIn("Mount contexts:", tree_text)
            self.assertIn("Architecture notes & ADRs", tree_text)

            # CLI mount list (--json and human) & tree display with env vars
            env = {
                "ORGANON_MOUNTS": str(mounts_path),
                "ORGANON_DB": str(db_path),
            }
            with patch.dict(os.environ, env, clear=False):
                out = io.StringIO()
                with redirect_stdout(out):
                    rc = cli_main(["mount", "list", "--json", "--root", str(root)])
                self.assertEqual(rc, 0)
                parsed = json.loads(out.getvalue())
                self.assertEqual(parsed[0]["context"], "Architecture notes & ADRs")

                out_h = io.StringIO()
                with redirect_stdout(out_h):
                    rc = cli_main(["mount", "list", "--root", str(root)])
                self.assertEqual(rc, 0)
                self.assertIn(" — Architecture notes & ADRs", out_h.getvalue())

                out_t = io.StringIO()
                with redirect_stdout(out_t):
                    rc = cli_main(["tree", "--root", str(root)])
                self.assertEqual(rc, 0)
                self.assertIn("Architecture notes & ADRs", out_t.getvalue())

                # CLI search empty query error exit 2
                err = io.StringIO()
                with redirect_stderr(err):
                    rc = cli_main(["search", "--root", str(root)])
                self.assertEqual(rc, 2)

                # CLI search with -q / --query only
                out_s = io.StringIO()
                with redirect_stdout(out_s):
                    rc = cli_main(["search", "-q", "Ext A", "--query", "hello", "--root", str(root)])
                self.assertEqual(rc, 0)
                self.assertIn("doc://mount/vault/notes.md", out_s.getvalue())

                # CLI activate --outline
                out_o = io.StringIO()
                with redirect_stdout(out_o):
                    rc = cli_main(["activate", "doc://mount/vault/notes.md", "--outline", "--root", str(root)])
                self.assertEqual(rc, 0)
                self.assertIn("# Outline: mount/vault/notes.md", out_o.getvalue())

    def test_mcp_schemas_and_calls_for_rrf_and_outline(self) -> None:
        by_name = {t["name"]: t for t in MCP_TOOLS}
        search_schema = by_name["organon_search"]["inputSchema"]
        self.assertIn("queries", search_schema["properties"])
        self.assertNotIn("query", search_schema.get("required", []))
        act_schema = by_name["organon_activate"]["inputSchema"]
        self.assertIn("outline", act_schema["properties"])

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp) / "repo"
            docs = root / "docs"
            docs.mkdir(parents=True)
            (docs / "guide.md").write_text(
                "---\naliases: [上手指南]\n---\n# Guide\n## Setup\ninstall steps\n## Deploy\nship steps\n",
                encoding="utf-8",
            )
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            tree = OrganonTree(db_path=pathlib.Path(tmp) / "syn.db", skill_dirs=[], home=home, include_global_mounts=False)

            # Call organon_search with queries only (no positional query)
            s_resp = handle_rpc_request(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "organon_search",
                        "arguments": {"queries": ["上手指南", "install"], "branch": "doc", "root": str(root)},
                    },
                },
                tree,
            )
            assert s_resp is not None
            self.assertIn("doc://docs/guide.md", s_resp["result"]["content"][0]["text"])

            # Call organon_activate with outline=True
            a_resp = handle_rpc_request(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "organon_activate",
                        "arguments": {"uri": "doc://docs/guide.md", "outline": True, "root": str(root)},
                    },
                },
                tree,
            )
            assert a_resp is not None
            a_text = a_resp["result"]["content"][0]["text"]
            self.assertIn("# Outline: docs/guide.md", a_text)
            self.assertIn("`doc://docs/guide.md#Setup`", a_text)


if __name__ == "__main__":
    unittest.main()

"""Regression tests for the reproducible Organon baseline comparison benchmark."""

from __future__ import annotations

import pathlib
import sys
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
BENCH_DIR = REPO_ROOT / "benchmarks"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import compare_baselines  # noqa: E402


class BenchmarkHarnessTests(unittest.TestCase):
    def test_reproducible_benchmark_baselines_and_trust_proofs(self) -> None:
        res = compare_baselines.run_benchmark()

        # 1. All 3 automated trust & safety proofs must pass strictly
        proofs = res["trust_proofs"]
        self.assertTrue(proofs["readonly_audit_zero_bytes_modified"])
        self.assertTrue(proofs["slim_apply_and_restore_sha256_exact"])
        self.assertTrue(proofs["mcp_secret_redacted"])

        # 2. Startup token reduction vs Eager Dump & Lazy MCP Proxy Only
        b = res["baselines"]
        orgn = b["D_organon"]
        eager = b["A_eager_dump"]
        manual = b["B_manual_slim_grep"]
        lazy_mcp = b["C_lazy_mcp_only"]

        self.assertLess(orgn["startup_tokens"], eager["startup_tokens"])
        self.assertLess(orgn["startup_tokens"], lazy_mcp["startup_tokens"])
        self.assertGreaterEqual(orgn["startup_reduction_vs_eager_pct"], 80.0)

        # 3. Safety & precision guarantees
        self.assertEqual(orgn["archive_hits"], 0)
        self.assertEqual(orgn["noise_fp_count"], 0)
        self.assertTrue(orgn["reflex_gate_auto_surface"])
        self.assertGreater(orgn["retro_recall_hits"], manual["retro_recall_hits"])
        self.assertGreaterEqual(orgn["doc_recall_hits"], 8)

        # 4. Honest limitation bucket must actually run and render cleanly
        self.assertEqual(len(orgn["paraphrase_details"]), 3)
        md = compare_baselines.render_markdown(res)
        self.assertIn("A. Eager Dump", md)
        self.assertIn("B. Manual Slim", md)
        self.assertIn("D. Organon", md)
        self.assertIn("honest FTS5 limit", md)

    def test_immune_and_hook_stopwords_do_not_false_positive_on_substrings(self) -> None:
        import json
        import tempfile

        from organon.immune import scan_retro_antibodies
        from organon.tap import run_hook_recall

        with tempfile.TemporaryDirectory(prefix="organon-stopword-") as tmp:
            base = pathlib.Path(tmp).resolve()
            repo, home, _ = compare_baselines.build_fixture(base)
            # "is" must not substring-match "isolation" or "mismatch" in retro titles
            self.assertEqual(
                scan_retro_antibodies(repo, "what day of the week is tomorrow", home=home, include_global_mounts=False),
                [],
            )
            hook_in = json.dumps(
                {
                    "hookEventName": "PreInvocation",
                    "invocationNum": 1,
                    "conversationId": "stopword-check",
                    "workspacePaths": [str(repo)],
                    "lastUserInput": "what day of the week is tomorrow",
                }
            )
            _, hook_out = run_hook_recall(
                source="test",
                root=repo,
                db_path=base / "sw.db",
                raw_stdin=hook_in,
                home=home,
            )
            self.assertEqual(hook_out, "{}")


if __name__ == "__main__":
    unittest.main()

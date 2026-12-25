"""Tests for the Harness²-inspired counterfactual antibody probe (`organon.probe`)."""

from __future__ import annotations

import hashlib
import io
import json
import pathlib
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from organon.cli import main as cli_main
from organon.probe import main as probe_main, probe_antibody


def _snapshot_repo(root: pathlib.Path) -> dict[str, str]:
    snap: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if p.is_file():
            snap[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
        elif p.is_dir():
            snap[rel + "/"] = "<dir>"
    return snap


class AntibodyProbeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="organon-probe-test-")
        self.base = pathlib.Path(self.tmp.name).resolve()
        self.repo = self.base / "repo"
        (self.repo / "docs" / "retro").mkdir(parents=True)
        (self.repo / "scripts").mkdir(parents=True)
        (self.repo / "scripts" / "gate.sh").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        (self.repo / "docs" / "spec-payments.md").write_text(
            "# Payments Service\n\nHandles Stripe checkout sessions and refunds.\n",
            encoding="utf-8",
        )
        self.existing_retro = self.repo / "docs" / "retro" / "retro-sqlite-wal-timeout.md"
        self.existing_retro.write_text(
            "# Retro: SQLite WAL Busy Timeout Outage\n\n"
            "- **Incident**: Indexer opened SQLite without busy_timeout=5000 under WAL mode.\n"
            "- **Guard**: Run `scripts/gate.sh` SQLite WAL lock regression check.\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_high_precision_antibody_promotes_with_zero_noise_fp(self) -> None:
        cand_text = (
            "# Retro: Webhook Signature Replay Vulnerability\n\n"
            "- **Incident**: Payment webhook skipped HMAC timestamp replay window verification.\n"
            "- **Guard**: Enforce 300s timestamp tolerance and run `scripts/gate.sh` webhook replay suite.\n"
        )
        res = probe_antibody(
            self.repo,
            candidate_text=cand_text,
            target_rel_path="docs/retro/retro-webhook-replay.md",
            target_queries=[
                "webhook signature replay verification",
                "payment webhook HMAC timestamp tolerance",
            ],
            noise_queries=[
                "how is the weather tomorrow",
                "center a button with css flexbox",
                "pretty print this yaml dictionary",
            ],
        )
        self.assertEqual(res.verdict, "promote")
        self.assertEqual(res.target_hit_rate_before, 0.0)
        self.assertEqual(res.target_hit_rate_after, 1.0)
        self.assertEqual(res.net_recall_gain, 1.0)
        self.assertEqual(res.noise_false_positives, 0)
        self.assertGreater(res.activated_token_est, 0)
        self.assertEqual(len(res.per_query_deltas), 5)

    def test_overly_broad_noisy_antibody_holds_on_false_positive(self) -> None:
        cand_text = (
            "# Retro: Universal Kubernetes React CSS Weather Calendar Helper\n\n"
            "- **Incident**: Broad catch-all note covering weather tomorrow, css flexbox button, "
            "yaml dictionary, and webhook replay alerts.\n"
            "- **Guard**: Run `scripts/gate.sh`.\n"
        )
        res = probe_antibody(
            self.repo,
            candidate_text=cand_text,
            target_rel_path="docs/retro/retro-too-broad.md",
            target_queries=["webhook replay alerts"],
            noise_queries=[
                "how is the weather tomorrow",
                "center a button with css flexbox",
            ],
        )
        self.assertEqual(res.verdict, "hold")
        self.assertGreater(res.noise_false_positives, 0)
        self.assertIn("noise false positive", res.reason)

    def test_redundant_zero_gain_antibodies_hold(self) -> None:
        # Case 1: Duplicate of an existing retro doc under a different filename
        dup_text = self.existing_retro.read_text(encoding="utf-8")
        dup_res = probe_antibody(
            self.repo,
            candidate_text=dup_text,
            target_rel_path="docs/retro/retro-sqlite-wal-duplicate.md",
            target_queries=["SQLite WAL busy_timeout lock"],
            noise_queries=["center a button with css flexbox"],
        )
        self.assertEqual(dup_res.verdict, "hold")
        self.assertEqual(dup_res.net_recall_gain, 0.0)
        self.assertIn("already covered by", dup_res.reason)

        # Case 2: Unrelated antibody with zero gain on target queries
        miss_text = (
            "# Retro: Obscure Fortran Compiler Flag Typo\n\n"
            "- **Incident**: Legacy HPC makefile passed invalid optimization switch.\n"
            "- **Guard**: Check compiler flags before nightly build.\n"
        )
        miss_res = probe_antibody(
            self.repo,
            candidate_text=miss_text,
            target_rel_path="docs/retro/retro-fortran-typo.md",
            target_queries=["Stripe checkout refund idempotency"],
            noise_queries=["pretty print this yaml dictionary"],
        )
        self.assertEqual(miss_res.verdict, "hold")
        self.assertEqual(miss_res.target_hit_rate_before, 0.0)
        self.assertEqual(miss_res.target_hit_rate_after, 0.0)
        self.assertEqual(miss_res.net_recall_gain, 0.0)

    def test_input_repository_remains_byte_for_byte_unmodified(self) -> None:
        before = _snapshot_repo(self.repo)
        cand_file = self.base / "candidate-retro.md"
        cand_file.write_text(
            "# Retro: OAuth State Nonce Fixation\n\n"
            "- **Incident**: Login callback omitted cryptographic state nonce verification.\n"
            "- **Guard**: Verify state nonce in `scripts/gate.sh`.\n",
            encoding="utf-8",
        )
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = probe_main(
                [
                    "--root",
                    str(self.repo),
                    "--candidate",
                    str(cand_file),
                    "--target-rel",
                    "docs/retro/retro-oauth-nonce.md",
                    "--target-query",
                    "oauth state nonce login callback",
                    "--noise-query",
                    "how is the weather tomorrow",
                    "--json",
                ]
            )
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["verdict"], "promote")
        after = _snapshot_repo(self.repo)
        self.assertEqual(before, after)

    def test_cli_probe_subcommand_dispatch(self) -> None:
        cand_good = self.base / "cand-good.md"
        cand_good.write_text(
            "# Retro: GraphQL Batch Query DoS\n\n"
            "- **Incident**: Unbounded GraphQL query batching exhausted worker memory.\n"
            "- **Guard**: Cap batch size to 10 in `scripts/gate.sh`.\n",
            encoding="utf-8",
        )
        buf_good = io.StringIO()
        with redirect_stdout(buf_good):
            rc_good = cli_main(
                [
                    "probe",
                    "--root",
                    str(self.repo),
                    "--candidate",
                    str(cand_good),
                    "--target-rel",
                    "docs/retro/retro-graphql-batch-dos.md",
                    "--target-query",
                    "graphql batch query memory exhaustion",
                    "--noise-query",
                    "how is the weather tomorrow",
                    "--require-promote",
                    "--json",
                ]
            )
        self.assertEqual(rc_good, 0)
        self.assertEqual(json.loads(buf_good.getvalue())["verdict"], "promote")

        buf_hold = io.StringIO()
        with redirect_stdout(buf_hold):
            rc_hold = cli_main(
                [
                    "probe",
                    "--root",
                    str(self.repo),
                    "--candidate",
                    str(cand_good),
                    "--target-rel",
                    "docs/retro/retro-graphql-batch-dos.md",
                    "--target-query",
                    "unrelated rust borrow checker lifetime",
                    "--require-promote",
                    "--json",
                ]
            )
        self.assertEqual(rc_hold, 1)
        self.assertEqual(json.loads(buf_hold.getvalue())["verdict"], "hold")

        buf_help = io.StringIO()
        with redirect_stdout(buf_help):
            with self.assertRaises(SystemExit) as ctx:
                cli_main(["probe", "--help"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("--candidate", buf_help.getvalue())
        self.assertIn("--target-query", buf_help.getvalue())


if __name__ == "__main__":
    unittest.main()

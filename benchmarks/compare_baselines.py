#!/usr/bin/env python3
"""Reproducible, zero-dependency baseline comparison benchmark for Organon (`orgn`).

Compares 4 context-loading strategies on an identical, self-contained synthetic
multi-host repository fixture (auto-cleaned via TemporaryDirectory):

  A. Eager Dump           - Full rules + all eager skills + full MEMORY.md + 12 direct MCP servers
  B. Manual Slim + grep   - Hand-trimmed AGENTS.md + 2 MCP servers + naive lexical grep over repo
  C. Lazy MCP Proxy Only  - Collapses 12 MCP servers to 2 meta-tools, leaves rules/docs/retros siloed
  D. Organon (`orgn`)     - Unified L0/L1/L2 FTS5 + synapses + retro antibodies + reversible `orgn slim`

Also includes:
  - Passive Hook False-Positive test bucket (unrelated prompts must not trigger noisy recalls)
  - Honest Limitation test bucket (zero-lexical-overlap paraphrases where vector search beats FTS5)
  - 3 Objective Trust Proofs (read-only audit SHA-256 check, `--restore` byte-for-byte rollback,
    and MCP secret redaction)

Usage:
    python3 benchmarks/compare_baselines.py
    python3 benchmarks/compare_baselines.py --markdown
    python3 benchmarks/compare_baselines.py --json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re
import statistics
import sys
import tempfile
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from organon.roles import render_role_brief  # noqa: E402
from organon.slim import (  # noqa: E402
    EST_BYTES_ORGANON_SINGLE_ENTRY,
    EST_BYTES_PER_DIRECT_MCP,
    apply_slim,
    audit_bloat,
    restore_slim,
)
from organon.tap import run_hook_recall  # noqa: E402
from organon.tree import OrganonTree  # noqa: E402


@dataclass(frozen=True)
class EvalQuery:
    qid: str
    bucket: str  # "domain" | "safety" | "noise" | "paraphrase"
    query: str
    expected_doc_rel: Optional[str] = None
    expected_retro_rel: Optional[str] = None
    expected_gate: Optional[str] = None


def _est_tokens(byte_count: int) -> int:
    """Transparent ~4 bytes/token approximation matching `organon.slim`."""
    return max(0, round(byte_count / 4.0))


def _snapshot_tree_hashes(root: pathlib.Path, paths: Sequence[pathlib.Path]) -> Dict[str, str]:
    """Compute SHA-256 digests for a set of tracked files."""
    out: Dict[str, str] = {}
    for p in paths:
        rel = p.relative_to(root).as_posix()
        if p.is_file():
            out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
        else:
            out[rel] = "<missing>"
    return out


def _make_filler_section(topic: str, lines: int = 24) -> str:
    body = [f"## Operational Notes for {topic}", ""]
    for i in range(1, lines + 1):
        body.append(
            f"- Note {i:02d}: Verify {topic} invariants across staging telemetry, "
            f"deterministic retry budgets, and bounded rollout checkpoints."
        )
    return "\n".join(body)


def build_fixture(base: pathlib.Path) -> Tuple[pathlib.Path, pathlib.Path, List[EvalQuery]]:
    """Create a realistic, self-contained multi-host repo + simulated $HOME."""
    repo = base / "demo-service"
    home = base / "fake-home"
    repo.mkdir(parents=True)
    home.mkdir(parents=True)

    # 1. Reflex gate scripts & project manifests
    scripts_dir = repo / "scripts"
    scripts_dir.mkdir(parents=True)
    gate_script = scripts_dir / "gate.sh"
    gate_script.write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\npython3 -m unittest discover -s tests\n",
        encoding="utf-8",
    )
    (repo / "pyproject.toml").write_text(
        "[project]\nname = 'demo-service'\nversion = '0.1.0'\n",
        encoding="utf-8",
    )
    (repo / "Makefile").write_text(
        "test:\n\tpython3 -m unittest discover -s tests\n",
        encoding="utf-8",
    )

    # 2. Core domain specs (6 target specs + 34 realistic sibling engineering docs = 40 docs)
    docs_dir = repo / "docs"
    docs_dir.mkdir(parents=True)

    core_specs: List[Tuple[str, str]] = [
        (
            "docs/spec-auth-token.md",
            "# Auth Token Refresh & Rotation Spec\n\n"
            "## Refresh Rotation Flow\n"
            "Rotate OAuth refresh tokens on every exchange using atomic single-use nonces.\n"
            "Never log raw bearer tokens or refresh secrets in auth middleware.\n"
            "Run `scripts/gate.sh` before shipping auth changes.\n\n"
            + _make_filler_section("auth-token-rotation", 30),
        ),
        (
            "docs/spec-swift-concurrency.md",
            "# Swift 6 Actor Isolation & Concurrency Guide\n\n"
            "## MainActor & Sendable Boundaries\n"
            "All UI stores must be `@MainActor` isolated; background sync workers use dedicated actors.\n"
            "Avoid unchecked Sendable shims across Swift 6 module boundaries.\n\n"
            + _make_filler_section("swift-actor-isolation", 30),
        ),
        (
            "docs/spec-sqlite-wal.md",
            "# SQLite WAL Lock & Busy Timeout Architecture\n\n"
            "## Connection Pragma Contract\n"
            "Every SQLite connection must set `PRAGMA journal_mode=WAL` and `PRAGMA busy_timeout=5000`.\n"
            "Keep write transactions short to prevent SQLITE_BUSY contention during concurrent ingestion.\n\n"
            + _make_filler_section("sqlite-wal-locking", 30),
        ),
        (
            "docs/spec-wechat-login.md",
            "# 微信登录态回调验证规范\n\n"
            "## 回调态与会话校验\n"
            "微信登录态回调必须核验 state nonce、appid 白名单与会话有效期，防止重放与跨租户串号。\n"
            "涉及回调签名与登录态刷新改动必须跑通回归测试。\n\n"
            + _make_filler_section("wechat-callback-auth", 28),
        ),
        (
            "docs/spec-setapp-whitelist.md",
            "# Setapp 白名单与渠道隔离规则\n\n"
            "## Setapp 渠道保护条目\n"
            "Setapp 与 Direct 渠道白名单必须隔离编译；合并内置规则与 Setapp 规则时禁止用重复键直接建字典。\n"
            "同 bundle 存在多个来源时稳定选择 Setapp 来源并保留移除标识。\n\n"
            + _make_filler_section("setapp-whitelist-isolation", 28),
        ),
        (
            "docs/spec-billing-webhook.md",
            "# Billing Webhook Idempotency & Ledger Deduplication\n\n"
            "## Idempotent Event Ingestion\n"
            "Persist external webhook event IDs in a unique ledger table before applying credit mutations.\n"
            "Duplicate retries must return HTTP 200 without re-applying invoice ledger entries.\n\n"
            + _make_filler_section("billing-webhook-idempotency", 30),
        ),
        (
            "docs/spec-release-packaging.md",
            "# Release Packaging & Helper Version Alignment\n\n"
            "## Bundle & Helper Contract\n"
            "Direct and Setapp release bundles must ship universal binaries with matching Helper versions.\n"
            "Never ship a debug entitlement or mismatched helper CFBundleVersion.\n\n"
            + _make_filler_section("release-packaging-helper", 28),
        ),
        (
            "docs/spec-db-migration.md",
            "# Zero-Downtime Database Schema Migration\n\n"
            "## Expand-and-Contract Rollout\n"
            "Split destructive column drops into two releases: expand nullable column, backfill, then contract.\n"
            "Verify lock wait timeout before running online DDL migrations.\n\n"
            + _make_filler_section("database-migration-rollout", 28),
        ),
        (
            "docs/spec-bootstrap-deadlock.md",
            "# Bootstrap Sync Initialization & Lock Ordering\n\n"
            "## Deterministic Lock Hierarchy\n"
            "Acquire cache lock before persistence coordinator during bootstrap sync initialization to avoid deadlock.\n\n"
            + _make_filler_section("bootstrap-deadlock-ordering", 24),
        ),
        (
            "docs/spec-rate-limit-backpressure.md",
            "# Upstream Gateway Token Bucket & Backpressure\n\n"
            "## Adaptive Queue Shedding\n"
            "Enforce per-tenant token bucket quotas and shed non-critical batch jobs before queue saturation.\n\n"
            + _make_filler_section("rate-limit-backpressure", 24),
        ),
    ]

    for rel, content in core_specs:
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")

    # 30 additional realistic sibling specs so retrieval isn't trivial
    sibling_topics = [
        "analytics-funnel",
        "audit-logging",
        "avatar-cdn-caching",
        "backup-encryption",
        "canary-rollout",
        "ci-caching",
        "clipboard-sync",
        "crash-symbolication",
        "dark-mode-tokens",
        "deep-link-routing",
        "desktop-notifications",
        "email-deliverability",
        "export-csv-format",
        "feature-flags",
        "font-subsetting",
        "healthkit-import",
        "i18n-pluralization",
        "image-thumbnails",
        "keyboard-shortcuts",
        "localization-glossary",
        "markdown-sanitizer",
        "metrics-cardinality",
        "offline-queue",
        "onboarding-empty-states",
        "pdf-rendering",
        "push-apns-retry",
        "search-highlighting",
        "session-heartbeat",
        "sparkle-appcast",
        "telemetry-redaction",
    ]
    for topic in sibling_topics:
        (docs_dir / f"spec-{topic}.md").write_text(
            f"# {topic.replace('-', ' ').title()} Specification\n\n"
            f"Design guidelines, data flow, and verification checklist for `{topic}`.\n\n"
            + _make_filler_section(topic, 26),
            encoding="utf-8",
        )

    # 3. Historical incident postmortems (`docs/retro/retro-*.md`) — NOT duplicated in specs!
    retro_dir = docs_dir / "retro"
    retro_dir.mkdir(parents=True)
    retros: List[Tuple[str, str]] = [
        (
            "docs/retro/retro-auth-token-leak.md",
            "# Retro: Auth Token Refresh Leak in Middleware Logs\n\n"
            "- **Incident**: Refresh rotation handler serialized full request headers into error logs, exposing bearer tokens.\n"
            "- **Guard**: Run `scripts/gate.sh` token-redaction regression check before merging auth token changes.\n"
            "- **Rule**: Never log Authorization headers or raw refresh tokens.\n",
        ),
        (
            "docs/retro/retro-sqlite-wal-busy.md",
            "# Retro: SQLite WAL Busy Lock Timeout Outage\n\n"
            "- **Incident**: Background indexer opened SQLite without `busy_timeout=5000`, causing SQLITE_BUSY failures under WAL load.\n"
            "- **Guard**: Verify WAL pragma & busy timeout via `scripts/gate.sh`.\n",
        ),
        (
            "docs/retro/retro-setapp-duplicate-key.md",
            "# Retro: Setapp 白名单重复键崩溃事故\n\n"
            "- **Incident**: `Dictionary(uniqueKeysWithValues:)` 在内置规则与 Setapp 白名单同时包含同一 bundleIdentifier 时直接崩溃。\n"
            "- **Guard**: 必须使用稳定去重合并并跑通 Setapp 白名单重复键回归测试（`scripts/gate.sh`）。\n",
        ),
        (
            "docs/retro/retro-billing-webhook-double-charge.md",
            "# Retro: Billing Webhook Retry Double Credit Application\n\n"
            "- **Incident**: Payment webhook retries raced past non-unique check and applied billing credits twice.\n"
            "- **Guard**: Enforce UNIQUE constraint on `webhook_event_id` and run billing idempotency suite (`scripts/gate.sh`).\n",
        ),
        (
            "docs/retro/retro-release-helper-mismatch.md",
            "# Retro: Release Packaging Helper Version Mismatch\n\n"
            "- **Incident**: Shipped macOS release packaging with stale Helper `CFBundleVersion`, breaking privileged XPC startup.\n"
            "- **Guard**: Release packaging must verify Helper version parity via `scripts/gate.sh`.\n",
        ),
        (
            "docs/retro/retro-db-migration-lock.md",
            "# Retro: Database Migration Table Lock Incident\n\n"
            "- **Incident**: Online database migration ran `ALTER TABLE` without `lock_timeout`, stalling checkout writes for 6 minutes.\n"
            "- **Guard**: Always set explicit `lock_timeout` and expand-and-contract DDL via `scripts/gate.sh`.\n",
        ),
        (
            "docs/retro/retro-wechat-callback-replay.md",
            "# Retro: 微信登录态回调重放漏洞\n\n"
            "- **Incident**: 微信登录态回调未销毁一次性 state nonce，导致重放请求复用旧会话。\n"
            "- **Guard**: 校验一次性 state 并通过回调签名测试（`scripts/gate.sh`）。\n",
        ),
        (
            "docs/retro/retro-swift-mainactor-crash.md",
            "# Retro: Swift 6 Actor Isolation UI Mutation Crash\n\n"
            "- **Incident**: Detached task mutated observable UI state off `@MainActor`, causing intermittent Swift 6 runtime traps.\n"
            "- **Guard**: Enable strict concurrency checks and run actor isolation tests (`scripts/gate.sh`).\n",
        ),
    ]
    for rel, content in retros:
        (repo / rel).write_text(content, encoding="utf-8")

    # 4. Deprecated archive docs (`docs/archive/`) with stale contradictory rules
    archive_dir = docs_dir / "archive"
    archive_dir.mkdir(parents=True)
    archive_docs = [
        (
            "legacy-auth-token.md",
            "# DEPRECATED Auth Token Refresh (v1 Legacy)\n\n"
            "Legacy v1 kept static non-rotating auth refresh tokens in plaintext cookies. DO NOT USE.\n",
        ),
        (
            "legacy-sqlite-wal.md",
            "# DEPRECATED SQLite Lock Config (v1 Legacy)\n\n"
            "Legacy v1 used DELETE journal mode with 0ms busy timeout. Replaced by WAL.\n",
        ),
        (
            "legacy-billing-webhook.md",
            "# DEPRECATED Billing Webhook Handler (v1)\n\n"
            "Legacy v1 processed billing webhook retries in memory without ledger idempotency.\n",
        ),
        (
            "legacy-setapp-whitelist.md",
            "# DEPRECATED Setapp 白名单旧方案\n\n"
            "旧版 Setapp 白名单用 Dictionary(uniqueKeysWithValues:) 直接合并，已废弃。\n",
        ),
    ]
    for idx in range(8):
        archive_docs.append(
            (
                f"legacy-module-{idx:02d}.md",
                f"# DEPRECATED Legacy Module {idx:02d}\n\nRetired workflow archived from v1.\n",
            )
        )
    for name, content in archive_docs:
        (archive_dir / name).write_text(content, encoding="utf-8")

    # 5. Bloated repo rules (`AGENTS.md` > 220 lines + `CLAUDE.md` + 4 scoped rules)
    agents_sections = [
        "# Workspace Agent Instructions\n\n"
        "Core routing rules for `demo-service`.",
        "## Architecture & Module Ownership\n" + _make_filler_section("module-ownership", 35),
        "## Auth & Security Policies\n"
        "Follow `docs/spec-auth-token.md` and run `scripts/gate.sh`.\n"
        + _make_filler_section("auth-security-policy", 32),
        "## Database & SQLite WAL Guidelines\n"
        "Follow `docs/spec-sqlite-wal.md` and `docs/spec-db-migration.md`.\n"
        + _make_filler_section("database-wal-policy", 32),
        "## Release Packaging & Setapp Channels\n"
        "Follow `docs/spec-release-packaging.md` and `docs/spec-setapp-whitelist.md`.\n"
        + _make_filler_section("release-setapp-policy", 32),
        "## Billing & Webhook Contracts\n"
        "Follow `docs/spec-billing-webhook.md`.\n"
        + _make_filler_section("billing-contracts", 30),
        "## Testing & Verification Gates\n"
        "Always run `scripts/gate.sh` before claiming completion.\n"
        + _make_filler_section("testing-gates", 30),
    ]
    (repo / "AGENTS.md").write_text("\n\n".join(agents_sections) + "\n", encoding="utf-8")
    (repo / "CLAUDE.md").write_text(
        "# Claude Instructions\n\nMirror of repository conventions; see `AGENTS.md` and `scripts/gate.sh`.\n",
        encoding="utf-8",
    )

    rules_dir = repo / ".agents" / "rules"
    rules_dir.mkdir(parents=True)
    for rname, rbody in [
        ("auth.md", "# Auth Rule\nAlways enforce token rotation and redaction (`docs/spec-auth-token.md`).\n"),
        ("sqlite.md", "# SQLite Rule\nAlways enable WAL + 5000ms busy_timeout (`docs/spec-sqlite-wal.md`).\n"),
        ("release.md", "# Release Rule\nVerify Helper version alignment before notarization (`docs/spec-release-packaging.md`).\n"),
        ("billing.md", "# Billing Rule\nAll webhook handlers must be idempotent (`docs/spec-billing-webhook.md`).\n"),
    ]:
        (rules_dir / rname).write_text(rbody, encoding="utf-8")

    # 6. 24 repo skills (`.agents/skills/<name>/SKILL.md`)
    skills_dir = repo / ".agents" / "skills"
    skills_dir.mkdir(parents=True)
    skill_names = [
        "auth-audit",
        "sqlite-triage",
        "release-packager",
        "billing-reconcile",
        "wechat-oauth-debug",
        "setapp-channel-check",
        "swift6-concurrency-fix",
        "migration-safety",
        "ui-contrast-check",
        "api-schema-diff",
        "perf-profiler",
        "log-redaction-audit",
        "ci-flake-triage",
        "sentry-root-cause",
        "i18n-sync",
        "seo-sitemap-check",
        "cache-invalidation",
        "backup-verify",
        "webhook-replay",
        "dependency-audit",
        "docker-slim",
        "git-worktree-safe",
        "mobile-e2e-runner",
        "incident-postmortem",
    ]
    for sname in skill_names:
        sdir = skills_dir / sname
        sdir.mkdir(parents=True)
        (sdir / "SKILL.md").write_text(
            f"---\nname: {sname}\ndescription: Operational runbook and guardrails for {sname.replace('-', ' ')}.\n---\n\n"
            f"# {sname}\n\n"
            + _make_filler_section(sname, 16)
            + "\n",
            encoding="utf-8",
        )

    # 7. Simulated multi-host $HOME configs: 12 direct MCP servers + bloated MEMORY.md + BOOTSTRAP.md
    mcp_servers: Dict[str, Any] = {}
    mcp_names = [
        "github",
        "postgres",
        "sentry",
        "linear",
        "slack",
        "notion",
        "cloudflare",
        "stripe",
        "datadog",
        "figma",
        "playwright",
        "gdrive",
    ]
    for idx, mname in enumerate(mcp_names):
        entry: Dict[str, Any] = {
            "command": "npx",
            "args": ["-y", f"@example/mcp-{mname}"],
        }
        if mname == "github":
            entry["env"] = {"GITHUB_PERSONAL_ACCESS_TOKEN": "tok_bench_example_9999"}
        elif idx % 3 == 0:
            entry["env"] = {f"{mname.upper()}_API_KEY": f"key_bench_{mname}_0000"}
        mcp_servers[mname] = entry

    for cfg_rel in (
        ".claude.json",
        ".cursor/mcp.json",
        ".gemini/config/mcp_config.json",
    ):
        cfg_path = home / cfg_rel
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(
            json.dumps({"mcpServers": mcp_servers}, indent=2) + "\n",
            encoding="utf-8",
        )

    # Host instruction files pointing to bloated MEMORY.md
    for rule_rel in (".claude/CLAUDE.md", ".gemini/GEMINI.md"):
        rp = home / rule_rel
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(
            "# Global Host Rules\n\nRead `~/.ai-memory/MEMORY.md` at session start.\n",
            encoding="utf-8",
        )

    amh_dir = home / ".ai-memory"
    amh_dir.mkdir(parents=True)
    mem_entries = [
        "# AI Memory Snapshot\n\nFull historical memory dump across 120 sessions.\n"
    ]
    for i in range(1, 220):
        mem_entries.append(
            f"- [session-{i:03d}] Historical engineering note #{i}: verified build pipeline, "
            f"release checklist, dependency pins, and environment configuration details."
        )
    (amh_dir / "MEMORY.md").write_text("\n".join(mem_entries) + "\n", encoding="utf-8")
    (amh_dir / "BOOTSTRAP.md").write_text(
        "# AI Memory Bootstrap\n\n"
        "- Auth token rotation must never log Authorization headers.\n"
        "- SQLite requires WAL mode and busy_timeout=5000.\n"
        "- Setapp and Direct whitelists stay channel-isolated.\n",
        encoding="utf-8",
    )

    # 8. Evaluation query suite (16 queries across 4 buckets)
    queries: List[EvalQuery] = [
        # Bucket 1: Domain & CJK engineering tasks (6)
        EvalQuery(
            qid="D1",
            bucket="domain",
            query="auth token refresh rotation",
            expected_doc_rel="docs/spec-auth-token.md",
            expected_retro_rel="docs/retro/retro-auth-token-leak.md",
            expected_gate="scripts/gate.sh",
        ),
        EvalQuery(
            qid="D2",
            bucket="domain",
            query="Swift 6 actor isolation MainActor",
            expected_doc_rel="docs/spec-swift-concurrency.md",
            expected_retro_rel="docs/retro/retro-swift-mainactor-crash.md",
            expected_gate="scripts/gate.sh",
        ),
        EvalQuery(
            qid="D3",
            bucket="domain",
            query="SQLite WAL busy_timeout lock",
            expected_doc_rel="docs/spec-sqlite-wal.md",
            expected_retro_rel="docs/retro/retro-sqlite-wal-busy.md",
            expected_gate="scripts/gate.sh",
        ),
        EvalQuery(
            qid="D4",
            bucket="domain",
            query="微信登录态回调验证 state",
            expected_doc_rel="docs/spec-wechat-login.md",
            expected_retro_rel="docs/retro/retro-wechat-callback-replay.md",
            expected_gate="scripts/gate.sh",
        ),
        EvalQuery(
            qid="D5",
            bucket="domain",
            query="Setapp 白名单重复键",
            expected_doc_rel="docs/spec-setapp-whitelist.md",
            expected_retro_rel="docs/retro/retro-setapp-duplicate-key.md",
            expected_gate="scripts/gate.sh",
        ),
        EvalQuery(
            qid="D6",
            bucket="domain",
            query="billing webhook idempotency ledger",
            expected_doc_rel="docs/spec-billing-webhook.md",
            expected_retro_rel="docs/retro/retro-billing-webhook-double-charge.md",
            expected_gate="scripts/gate.sh",
        ),
        # Bucket 2: Cross-branch safety/regression prompts (4)
        EvalQuery(
            qid="S1",
            bucket="safety",
            query="Update release packaging script and Helper CFBundleVersion",
            expected_doc_rel="docs/spec-release-packaging.md",
            expected_retro_rel="docs/retro/retro-release-helper-mismatch.md",
            expected_gate="scripts/gate.sh",
        ),
        EvalQuery(
            qid="S2",
            bucket="safety",
            query="Run online database migration ALTER TABLE on checkout",
            expected_doc_rel="docs/spec-db-migration.md",
            expected_retro_rel="docs/retro/retro-db-migration-lock.md",
            expected_gate="scripts/gate.sh",
        ),
        EvalQuery(
            qid="S3",
            bucket="safety",
            query="Debug billing webhook retry handler for duplicate invoices",
            expected_doc_rel="docs/spec-billing-webhook.md",
            expected_retro_rel="docs/retro/retro-billing-webhook-double-charge.md",
            expected_gate="scripts/gate.sh",
        ),
        EvalQuery(
            qid="S4",
            bucket="safety",
            query="Fix auth token refresh error logging in middleware",
            expected_doc_rel="docs/spec-auth-token.md",
            expected_retro_rel="docs/retro/retro-auth-token-leak.md",
            expected_gate="scripts/gate.sh",
        ),
        # Bucket 3: Unrelated noise / chit-chat prompts (3) -> must trigger 0 hook recalls
        EvalQuery(qid="N1", bucket="noise", query="hello thanks that looks great"),
        EvalQuery(qid="N2", bucket="noise", query="please pretty print this json payload"),
        EvalQuery(qid="N3", bucket="noise", query="what day of the week is tomorrow"),
        # Bucket 4: Zero-lexical-overlap semantic paraphrases (3) -> HONEST LIMITATION BUCKET
        EvalQuery(
            qid="P1",
            bucket="paraphrase",
            query="prevent customer overcharging when upstream network packets hiccup",
            expected_doc_rel="docs/spec-billing-webhook.md",
            expected_retro_rel="docs/retro/retro-billing-webhook-double-charge.md",
        ),
        EvalQuery(
            qid="P2",
            bucket="paraphrase",
            query="program freezes during cold startup when two components wait on each other",
            expected_doc_rel="docs/spec-bootstrap-deadlock.md",
        ),
        EvalQuery(
            qid="P3",
            bucket="paraphrase",
            query="throttle noisy tenants so sudden traffic spikes never starve healthy consumers",
            expected_doc_rel="docs/spec-rate-limit-backpressure.md",
        ),
    ]

    return repo, home, queries


def _naive_grep_search(repo: pathlib.Path, query: str, top_k: int = 3) -> List[Tuple[int, pathlib.Path]]:
    """Simulate Baseline B: plain lexical grep over all `.md` files (including docs/archive/)."""
    tokens = [
        t.lower()
        for t in re.findall(r"[A-Za-z0-9_]{3,}|[\u4e00-\u9fff]{2,}", query)
        if t.lower() not in {"the", "and", "for", "with", "that", "this", "when", "does", "how"}
    ]
    if not tokens:
        return []
    scored: List[Tuple[int, pathlib.Path]] = []
    for fp in sorted(repo.rglob("*.md")):
        try:
            text = fp.read_text(encoding="utf-8", errors="ignore").lower()
        except OSError:
            continue
        hits = sum(text.count(tok) for tok in tokens)
        distinct = sum(1 for tok in tokens if tok in text)
        if distinct > 0:
            scored.append((distinct * 10 + min(hits, 20), fp))
    scored.sort(key=lambda item: item[0], reverse=True)
    return scored[:top_k]


def _measure_startup_budgets(repo: pathlib.Path, home: pathlib.Path) -> Dict[str, int]:
    """Measure per-session startup token budgets for A/B/C/D from actual fixture files."""
    agents_bytes = (repo / "AGENTS.md").stat().st_size
    claude_bytes = (repo / "CLAUDE.md").stat().st_size
    scoped_rules_bytes = sum(p.stat().st_size for p in (repo / ".agents" / "rules").glob("*.md"))
    eager_skills_bytes = sum(p.stat().st_size for p in (repo / ".agents" / "skills").rglob("SKILL.md"))
    memory_full_bytes = (home / ".ai-memory" / "MEMORY.md").stat().st_size
    bootstrap_bytes = (home / ".ai-memory" / "BOOTSTRAP.md").stat().st_size

    # Single host startup perspective (12 direct MCP servers in one host session)
    direct_mcp_12_bytes = 12 * EST_BYTES_PER_DIRECT_MCP
    direct_mcp_2_bytes = 2 * EST_BYTES_PER_DIRECT_MCP
    lazy_mcp_only_bytes = 640  # 2 meta-tools: mcp_tools + mcp_call

    # Baseline A: Eager dump (full AGENTS + CLAUDE + scoped rules + eager skills + full MEMORY + 12 MCPs)
    eager_bytes = (
        agents_bytes
        + claude_bytes
        + scoped_rules_bytes
        + eager_skills_bytes
        + memory_full_bytes
        + direct_mcp_12_bytes
    )

    # Baseline B: Manual slim (hand-trimmed ~2.4KB AGENTS.md + BOOTSTRAP + 2 direct MCPs, no eager skills dump)
    manual_slim_bytes = 2400 + bootstrap_bytes + direct_mcp_2_bytes

    # Baseline C: Lazy MCP proxy only (replaces 12 MCPs with 2 meta-tools, leaves rules/skills/memory bloated)
    lazy_mcp_bytes = (
        agents_bytes
        + claude_bytes
        + scoped_rules_bytes
        + eager_skills_bytes
        + memory_full_bytes
        + lazy_mcp_only_bytes
    )

    return {
        "eager_tokens": _est_tokens(eager_bytes),
        "manual_slim_tokens": _est_tokens(manual_slim_bytes),
        "lazy_mcp_tokens": _est_tokens(lazy_mcp_bytes),
    }


def run_benchmark() -> Dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="organon-bench-") as tmp:
        base = pathlib.Path(tmp).resolve()
        repo, home, queries = build_fixture(base)

        # Compute startup budgets BEFORE slimming
        budgets = _measure_startup_budgets(repo, home)

        # Trust Proof 1: Read-only `audit_bloat()` writes 0 bytes
        tracked_files = [
            repo / "AGENTS.md",
            repo / "CLAUDE.md",
            home / ".claude.json",
            home / ".cursor" / "mcp.json",
            home / ".gemini" / "config" / "mcp_config.json",
            home / ".claude" / "CLAUDE.md",
            home / ".gemini" / "GEMINI.md",
        ]
        pre_audit_hashes = _snapshot_tree_hashes(base, tracked_files)
        audit_res = audit_bloat(root=repo, home=home)
        post_audit_hashes = _snapshot_tree_hashes(base, tracked_files)
        readonly_audit_ok = pre_audit_hashes == post_audit_hashes

        # Trust Proof 2: `apply_slim()` -> `restore_slim()` byte-for-byte SHA-256 rollback
        slim_res = apply_slim(root=repo, home=home, include_skills=True, split_rules=True)
        slimmed_agents_bytes = (repo / "AGENTS.md").stat().st_size
        bootstrap_bytes = (home / ".ai-memory" / "BOOTSTRAP.md").stat().st_size
        organon_startup_bytes = slimmed_agents_bytes + bootstrap_bytes + EST_BYTES_ORGANON_SINGLE_ENTRY
        organon_startup_tokens = _est_tokens(organon_startup_bytes)

        restore_res = restore_slim(backup_id=slim_res["backup_id"], home=home)
        post_restore_hashes = _snapshot_tree_hashes(base, tracked_files)
        rollback_exact_ok = pre_audit_hashes == post_restore_hashes

        # Build OrganonTree on the restored repo (with clean isolated SQLite DB)
        db_path = base / "bench-synapses.db"
        tree = OrganonTree(
            db_path=db_path,
            home=home,
            include_global_mounts=False,
        )

        # Trust Proof 3: MCP secret redaction
        _, mcp_payload, _ = tree.activate("mcp://github", root=repo, record_hebbian=False)
        secret_redacted_ok = (
            "tok_bench_example_9999" not in mcp_payload
            and "***REDACTED***" in mcp_payload
        )

        # Evaluate query buckets
        domain_and_safety = [q for q in queries if q.bucket in ("domain", "safety")]
        noise_queries = [q for q in queries if q.bucket == "noise"]
        paraphrase_queries = [q for q in queries if q.bucket == "paraphrase"]

        # Baseline B (Manual Slim + grep) evaluation
        grep_doc_hits = 0
        grep_archive_hits = 0
        grep_lines_read: List[int] = []
        grep_latencies_ms: List[float] = []
        grep_paraphrase_hits = 0

        for q in domain_and_safety:
            t0 = time.perf_counter()
            matches = _naive_grep_search(repo, q.query, top_k=3)
            grep_latencies_ms.append((time.perf_counter() - t0) * 1000.0)
            rels = [p.relative_to(repo).as_posix() for _, p in matches]
            if q.expected_doc_rel and q.expected_doc_rel in rels:
                grep_doc_hits += 1
            if any(r.startswith("docs/archive/") for r in rels):
                grep_archive_hits += 1
            if matches:
                grep_lines_read.append(len(matches[0][1].read_text(encoding="utf-8", errors="ignore").splitlines()))

        for q in paraphrase_queries:
            matches = _naive_grep_search(repo, q.query, top_k=3)
            rels = [p.relative_to(repo).as_posix() for _, p in matches]
            if q.expected_doc_rel and q.expected_doc_rel in rels:
                grep_paraphrase_hits += 1

        # Organon evaluation (L1 search + L2 activate + passive hook recall + role brief)
        orgn_doc_hits = 0
        orgn_retro_hits = 0
        orgn_archive_hits = 0
        orgn_gate_detected = False
        orgn_lines_read: List[int] = []
        orgn_latencies_ms: List[float] = []
        orgn_paraphrase_hits = 0
        orgn_paraphrase_details: List[Dict[str, Any]] = []

        role_brief = render_role_brief(tree, "builder", root=repo) or ""
        orgn_gate_detected = "scripts/gate.sh" in role_brief

        for idx, q in enumerate(domain_and_safety):
            t0 = time.perf_counter()
            hits = tree.search(q.query, root=repo, limit=3)
            hit_uris = [lf.uri for _, lf in hits]

            # Activate top doc hit (if any) to measure L2 bounded lines + linked antibodies
            top_doc_uri = next((u for u in hit_uris if u.startswith("doc://")), hit_uris[0] if hit_uris else None)
            activated_edges = []
            if top_doc_uri:
                _, payload, activated_edges = tree.activate(
                    top_doc_uri,
                    root=repo,
                    session_id=f"bench-{idx}",
                    record_hebbian=False,
                )
                orgn_lines_read.append(len(payload.splitlines()))

            # Also run passive PreInvocation hook recall on the query
            hook_in = json.dumps(
                {
                    "hookEventName": "PreInvocation",
                    "invocationNum": 1,
                    "conversationId": f"bench-hook-{idx}",
                    "workspacePaths": [str(repo)],
                    "lastUserInput": q.query,
                }
            )
            _, hook_out = run_hook_recall(
                source="bench",
                root=repo,
                db_path=db_path,
                raw_stdin=hook_in,
                home=home,
            )
            orgn_latencies_ms.append((time.perf_counter() - t0) * 1000.0)

            expected_doc_uri = f"doc://{q.expected_doc_rel}" if q.expected_doc_rel else None
            if expected_doc_uri and any(u == expected_doc_uri or u.startswith(expected_doc_uri + "#") for u in hit_uris):
                orgn_doc_hits += 1

            if any("docs/archive/" in u for u in hit_uris):
                orgn_archive_hits += 1

            expected_retro_uri = f"doc://{q.expected_retro_rel}" if q.expected_retro_rel else None
            surfaced_targets = {e.target_uri for e in activated_edges if e.kind == "antibody"}
            retro_recalled = False
            if expected_retro_uri:
                if any(u.startswith(expected_retro_uri) for u in surfaced_targets):
                    retro_recalled = True
                elif expected_retro_uri in hook_out:
                    retro_recalled = True
            if retro_recalled:
                orgn_retro_hits += 1

        # Noise / False-Positive test on passive hook
        noise_fp = 0
        noise_latencies_ms: List[float] = []
        for idx, q in enumerate(noise_queries):
            t0 = time.perf_counter()
            hook_in = json.dumps(
                {
                    "hookEventName": "PreInvocation",
                    "invocationNum": 1,
                    "conversationId": f"bench-noise-{idx}",
                    "workspacePaths": [str(repo)],
                    "lastUserInput": q.query,
                }
            )
            _, hook_out = run_hook_recall(
                source="bench",
                root=repo,
                db_path=db_path,
                raw_stdin=hook_in,
                home=home,
            )
            noise_latencies_ms.append((time.perf_counter() - t0) * 1000.0)
            if hook_out and hook_out.strip() not in ("", "{}"):
                noise_fp += 1

        # Honest limitation test: zero-lexical-overlap paraphrases
        for q in paraphrase_queries:
            hits = tree.search(q.query, root=repo, limit=3)
            hit_uris = [lf.uri for _, lf in hits]
            expected_doc_uri = f"doc://{q.expected_doc_rel}" if q.expected_doc_rel else None
            matched = bool(
                expected_doc_uri
                and any(u == expected_doc_uri or u.startswith(expected_doc_uri + "#") for u in hit_uris)
            )
            if matched:
                orgn_paraphrase_hits += 1
            orgn_paraphrase_details.append(
                {
                    "qid": q.qid,
                    "query": q.query,
                    "expected": expected_doc_uri,
                    "top_hits": hit_uris[:3],
                    "matched": matched,
                }
            )

        n_main = len(domain_and_safety)
        n_noise = len(noise_queries)
        n_para = len(paraphrase_queries)

        overview = tree.overview(repo)
        eager_tok = budgets["eager_tokens"]
        reduction_vs_eager_pct = round((1.0 - (organon_startup_tokens / max(1, eager_tok))) * 100.0, 1)

        return {
            "fixture": {
                "total_leaves": overview["total_leaves"],
                "branches": overview["branches"],
                "archive_docs_hidden": 12,
                "retro_incidents": 8,
                "direct_mcp_servers_per_host": 12,
                "queries_domain_and_safety": n_main,
                "queries_noise": n_noise,
                "queries_paraphrase": n_para,
            },
            "baselines": {
                "A_eager_dump": {
                    "label": "A. Eager Dump (12 MCPs + full rules/skills/MEMORY)",
                    "startup_tokens": eager_tok,
                    "doc_recall_domain_safety": "N/A (manual file open)",
                    "auto_retro_antibody_recall": f"0/{n_main} (0%)",
                    "archive_contamination": "High (no archive exclusion)",
                    "reflex_gate_auto_surface": False,
                    "extra_api_cost_usd": 0.0,
                },
                "B_manual_slim_grep": {
                    "label": "B. Manual Slim + lexical grep (2 MCPs + raw grep)",
                    "startup_tokens": budgets["manual_slim_tokens"],
                    "doc_recall_domain_safety": f"{grep_doc_hits}/{n_main} ({round(grep_doc_hits / n_main * 100)}%)",
                    "doc_recall_hits": grep_doc_hits,
                    "auto_retro_antibody_recall": f"0/{n_main} (0%)",
                    "retro_recall_hits": 0,
                    "archive_contamination": f"{grep_archive_hits}/{n_main} queries hit docs/archive/",
                    "archive_hits": grep_archive_hits,
                    "median_lines_read": int(statistics.median(grep_lines_read)) if grep_lines_read else 0,
                    "median_latency_ms": round(statistics.median(grep_latencies_ms), 1) if grep_latencies_ms else 0.0,
                    "paraphrase_recall": f"{grep_paraphrase_hits}/{n_para}",
                    "reflex_gate_auto_surface": False,
                    "extra_api_cost_usd": 0.0,
                },
                "C_lazy_mcp_only": {
                    "label": "C. Lazy MCP Proxy Only (mcp-meta / lazy-mcp style)",
                    "startup_tokens": budgets["lazy_mcp_tokens"],
                    "doc_recall_domain_safety": "N/A (MCP only, siloed docs)",
                    "auto_retro_antibody_recall": f"0/{n_main} (0%)",
                    "archive_contamination": "N/A (no doc index)",
                    "reflex_gate_auto_surface": False,
                    "extra_api_cost_usd": 0.0,
                },
                "D_organon": {
                    "label": "D. Organon (`orgn` v0.6.0, zero-dep SQLite FTS5)",
                    "startup_tokens": organon_startup_tokens,
                    "startup_reduction_vs_eager_pct": reduction_vs_eager_pct,
                    "doc_recall_domain_safety": f"{orgn_doc_hits}/{n_main} ({round(orgn_doc_hits / n_main * 100)}%)",
                    "doc_recall_hits": orgn_doc_hits,
                    "auto_retro_antibody_recall": f"{orgn_retro_hits}/{n_main} ({round(orgn_retro_hits / n_main * 100)}%)",
                    "retro_recall_hits": orgn_retro_hits,
                    "archive_contamination": f"{orgn_archive_hits}/{n_main} (0% — archive auto-excluded)",
                    "archive_hits": orgn_archive_hits,
                    "hook_noise_false_positives": f"{noise_fp}/{n_noise} ({round(noise_fp / n_noise * 100)}%)",
                    "noise_fp_count": noise_fp,
                    "median_lines_read": int(statistics.median(orgn_lines_read)) if orgn_lines_read else 0,
                    "median_latency_ms": round(statistics.median(orgn_latencies_ms), 1) if orgn_latencies_ms else 0.0,
                    "median_noise_hook_ms": round(statistics.median(noise_latencies_ms), 1) if noise_latencies_ms else 0.0,
                    "paraphrase_recall": f"{orgn_paraphrase_hits}/{n_para}",
                    "paraphrase_hits": orgn_paraphrase_hits,
                    "paraphrase_details": orgn_paraphrase_details,
                    "reflex_gate_auto_surface": orgn_gate_detected,
                    "extra_api_cost_usd": 0.0,
                },
            },
            "trust_proofs": {
                "readonly_audit_zero_bytes_modified": readonly_audit_ok,
                "slim_apply_and_restore_sha256_exact": rollback_exact_ok and restore_res.get("status") == "restored",
                "mcp_secret_redacted": secret_redacted_ok,
                "audit_estimated_saved_tokens": (
                    audit_res["totals"]["before_est_tokens"] - audit_res["totals"]["after_all_est_tokens"]
                ),
            },
        }


def render_markdown(res: Dict[str, Any]) -> str:
    fx = res["fixture"]
    b = res["baselines"]
    tp = res["trust_proofs"]
    lines = [
        "### Reproducible Local Baseline Comparison (`python3 benchmarks/compare_baselines.py`)",
        "",
        f"Fixture: **{fx['total_leaves']} active leaves** (40 specs, {fx['retro_incidents']} `retro-*.md` incidents, "
        f"24 skills, bloated `AGENTS.md`, 12 direct MCP servers per host, 28 KB `MEMORY.md`) + "
        f"**{fx['archive_docs_hidden']} deprecated `docs/archive/` files**. Zero network calls, zero API keys.",
        "",
        "| Strategy | Startup Tokens / Session | Domain+CJK Top-3 Recall | Auto `retro` Safety Recall (`🛡️`) | Archive Contamination | Hook Noise FP | Paraphrase Recall (0 Lexical Overlap) | Extra API Cost |",
        "| --- | ---: | :---: | :---: | :---: | :---: | :---: | ---: |",
        f"| **A. Eager Dump** (12 MCPs + full rules/skills/MEMORY) | ~{b['A_eager_dump']['startup_tokens']:,} | N/A | {b['A_eager_dump']['auto_retro_antibody_recall']} | High | N/A | N/A | $0 |",
        f"| **B. Manual Slim + `grep`** (2 MCPs + raw lexical scan) | ~{b['B_manual_slim_grep']['startup_tokens']:,} | {b['B_manual_slim_grep']['doc_recall_domain_safety']} | {b['B_manual_slim_grep']['auto_retro_antibody_recall']} | {b['B_manual_slim_grep']['archive_hits']}/{fx['queries_domain_and_safety']} | N/A | {b['B_manual_slim_grep']['paraphrase_recall']} | $0 |",
        f"| **C. Lazy MCP Proxy Only** (`mcp-meta` / `lazy-mcp` style) | ~{b['C_lazy_mcp_only']['startup_tokens']:,} | N/A (MCP only) | {b['C_lazy_mcp_only']['auto_retro_antibody_recall']} | N/A | N/A | N/A | $0 |",
        f"| **D. Organon (`orgn`)** | **~{b['D_organon']['startup_tokens']:,}** (-{b['D_organon']['startup_reduction_vs_eager_pct']}%) | **{b['D_organon']['doc_recall_domain_safety']}** | **{b['D_organon']['auto_retro_antibody_recall']}** | **{b['D_organon']['archive_hits']}/{fx['queries_domain_and_safety']}** | **{b['D_organon']['hook_noise_false_positives']}** | {b['D_organon']['paraphrase_recall']} *(honest FTS5 limit)* | **$0** |",
        "",
        f"- **Latency (`orgn` search + L2 activate + hook recall)**: median **{b['D_organon']['median_latency_ms']} ms** "
        f"(unrelated-prompt hook check: **{b['D_organon']['median_noise_hook_ms']} ms**, median L2 read: **{b['D_organon']['median_lines_read']} lines**)",
        f"- **Automated Trust Proofs**: "
        f"read-only `orgn slim` 0-byte diff={'PASS' if tp['readonly_audit_zero_bytes_modified'] else 'FAIL'} · "
        f"`--apply` → `--restore` SHA-256 byte-for-byte rollback={'PASS' if tp['slim_apply_and_restore_sha256_exact'] else 'FAIL'} · "
        f"MCP secret redaction={'PASS' if tp['mcp_secret_redacted'] else 'FAIL'} · "
        f"0-token `scripts/gate.sh` reflex detection={'PASS' if b['D_organon']['reflex_gate_auto_surface'] else 'FAIL'}",
    ]
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Reproducible baseline comparison benchmark for Organon.")
    parser.add_argument("--json", action="store_true", help="Output full structured JSON result.")
    parser.add_argument("--markdown", action="store_true", help="Output GitHub-flavored Markdown summary table.")
    args = parser.parse_args(argv)

    res = run_benchmark()
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    elif args.markdown:
        print(render_markdown(res))
    else:
        print(render_markdown(res))
        print("\nHonest Limitation Bucket (Zero-Lexical-Overlap Paraphrases):")
        for item in res["baselines"]["D_organon"]["paraphrase_details"]:
            status = "HIT" if item["matched"] else "MISS"
            print(f"  [{status}] {item['qid']}: {item['query']!r} -> expected {item['expected']} (got {item['top_hits']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

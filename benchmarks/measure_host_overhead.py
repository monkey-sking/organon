#!/usr/bin/env python3
"""Host startup context overhead & live OrganonTree latency benchmark.

Measures:
  1. Actual startup context bloat across branches on this host using
     `organon.slim.audit_bloat` (strictly redacting any secret/env/token values),
     comparing eager rules/skills/direct MCP estimates against Organon's
     single-entry lazy overhead (analogous to UnityMCP v4.1 fixed per-turn
     token measurement).
  2. Live `OrganonTree.search` and `OrganonTree.activate` p50/p95 latency (ms)
     over 20 representative bilingual (EN + CJK) queries, including mounted
     external knowledge bases.

Usage:
    python3 benchmarks/measure_host_overhead.py
    python3 benchmarks/measure_host_overhead.py --json
    python3 benchmarks/measure_host_overhead.py --markdown --out <path>
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import math
import pathlib
import re
import statistics
import sys
import time
from typing import Any, Dict, List, Optional, Sequence

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from organon.slim import (  # noqa: E402
    EST_BYTES_ORGANON_SINGLE_ENTRY,
    EST_BYTES_PER_DIRECT_MCP,
    audit_bloat,
)
from organon.tree import OrganonTree  # noqa: E402

SECRET_REDACT_RES = (
    re.compile(r"(?i)\b(sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{16,}|gho_[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,})\b"),
    re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-+/=]{16,}"),
    re.compile(r"(?i)((?:api[_-]?key|token|secret|password|authorization)\s*[:=]\s*['\"]?)([^\s'\",;}]{8,})"),
)

DEFAULT_QUERIES: List[str] = [
    "静奢渐变",
    "agent-text-ablation",
    "harness2-eval",
    "jev-compaction-eval",
    "deep-research",
    "Swift 6 concurrency",
    "UI tokens",
    "testflight release",
    "antibody immune",
    "SQLite WAL",
    "organon slim",
    "AI Memory Hub",
    "localization sync",
    "SEO audit",
    "motion design",
    "monetization",
    "design specimens",
    "mcp-meta proxy",
    "global rules",
    "bookmarks",
]


def _redact_secrets(text: str) -> str:
    cleaned = text
    cleaned = SECRET_REDACT_RES[0].sub("[REDACTED_SECRET]", cleaned)
    cleaned = SECRET_REDACT_RES[1].sub(r"\1[REDACTED_TOKEN]", cleaned)
    cleaned = SECRET_REDACT_RES[2].sub(r"\1[REDACTED]", cleaned)
    return cleaned


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = (len(ordered) - 1) * (pct / 100.0)
    lo = int(math.floor(idx))
    hi = min(lo + 1, len(ordered) - 1)
    frac = idx - lo
    return round(ordered[lo] * (1.0 - frac) + ordered[hi] * frac, 2)


def _count_mcp_pool_servers(home: pathlib.Path) -> Dict[str, Any]:
    """Count configured upstream MCP servers without ever reading/printing env values."""
    pool_path = home / ".config" / "mcp-meta" / "servers.json"
    if not pool_path.is_file():
        return {"exists": False, "server_count": 0, "server_names": [], "est_direct_tokens": 0}
    try:
        raw = json.loads(pool_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return {"exists": True, "server_count": 0, "server_names": [], "est_direct_tokens": 0, "parse_error": True}
    servers_obj = raw.get("servers") if isinstance(raw, dict) else {}
    if not isinstance(servers_obj, dict):
        return {"exists": True, "server_count": 0, "server_names": [], "est_direct_tokens": 0}
    names = sorted(str(k) for k in servers_obj.keys())
    return {
        "exists": True,
        "server_count": len(names),
        "server_names": names,
        "est_direct_tokens": (len(names) * EST_BYTES_PER_DIRECT_MCP) // 4,
        "est_organon_single_entry_tokens": EST_BYTES_ORGANON_SINGLE_ENTRY // 4,
    }


def _sanitize_audit(audit: Dict[str, Any]) -> Dict[str, Any]:
    """Return a JSON-safe, secret-free view of `audit_bloat()`."""
    home_str = str(pathlib.Path.home())

    def _mask_path(p: str) -> str:
        return p.replace(home_str, "~")

    return {
        "root": _mask_path(str(audit.get("root", ""))),
        "mcp": {
            "total_direct_servers": audit["mcp"]["total_direct_servers"],
            "eager_bytes_before": audit["mcp"]["eager_bytes_before"],
            "eager_bytes_after": audit["mcp"]["eager_bytes_after"],
            "hosts": [
                {
                    "host": h["host"],
                    "path": _mask_path(str(h["path"])),
                    "direct_count": h["direct_count"],
                    "wrappers": h["wrappers"],
                    "est_tokens_before": h["est_bytes_before"] // 4,
                    "est_tokens_after": h["est_bytes_after"] // 4,
                }
                for h in audit["mcp"]["hosts"]
            ],
        },
        "skill": {
            "eager_skill_count": audit["skill"]["eager_skill_count"],
            "lazy_skill_count": audit["skill"]["lazy_skill_count"],
            "duplicate_count": len(audit["skill"]["duplicates"]),
            "eager_tokens_before": audit["skill"]["eager_bytes_before"] // 4,
            "eager_dirs": [
                {
                    "source": d["source"],
                    "scope": d["scope"],
                    "count": d["count"],
                    "catalog_tokens": d["catalog_bytes"] // 4,
                }
                for d in audit["skill"]["eager_dirs"]
            ],
        },
        "rule": {
            "oversized_splittable_count": audit["rule"]["oversized_splittable_count"],
            "eager_tokens_before": audit["rule"]["eager_bytes_before"] // 4,
            "eager_tokens_after_split": audit["rule"]["eager_bytes_after_split"] // 4,
            "entries": [
                {
                    "scope": r["scope"],
                    "name": r["name"],
                    "lines": r["lines"],
                    "tokens": r["bytes"] // 4,
                    "h2_sections": r["h2_sections"],
                    "splittable": r["splittable"],
                }
                for r in audit["rule"]["entries"]
            ],
        },
        "memory": {
            "hosts_loading_full_memory": audit["memory"]["hosts_loading_full_memory"],
            "hosts_missing_organon_block": audit["memory"]["hosts_missing_organon_block"],
            "full_memory_bytes": audit["memory"]["full_memory_bytes"],
            "bootstrap_bytes": audit["memory"]["bootstrap_bytes"],
            "eager_tokens_before": audit["memory"]["eager_bytes_before"] // 4,
            "eager_tokens_after": audit["memory"]["eager_bytes_after"] // 4,
            "claude_repo_memories": audit["memory"]["claude_repo_memories"],
            "claude_other_project_memories": audit["memory"]["claude_other_project_memories"],
        },
        "doc": audit["doc"],
        "totals": audit["totals"],
    }


def run_measurement(root: Optional[str | pathlib.Path] = None, queries: Sequence[str] = DEFAULT_QUERIES) -> Dict[str, Any]:
    home = pathlib.Path.home()
    target_root = pathlib.Path(root).expanduser().resolve() if root is not None else REPO_ROOT

    raw_audit = audit_bloat(root=target_root, home=home)
    audit = _sanitize_audit(raw_audit)
    pool = _count_mcp_pool_servers(home)

    tree = OrganonTree(home=home)
    overview = tree.overview(root=target_root)

    # Warm-up one query so SQLite FTS5 index & provider caches are settled
    warmup_hits = tree.search(queries[0], root=target_root, limit=5)
    if warmup_hits:
        tree.activate(warmup_hits[0][1].uri, root=target_root, record_hebbian=False)

    search_ms: List[float] = []
    activate_ms: List[float] = []
    query_rows: List[Dict[str, Any]] = []

    for q in queries:
        t0 = time.perf_counter()
        hits = tree.search(q, root=target_root, limit=5)
        s_dt = (time.perf_counter() - t0) * 1000.0
        search_ms.append(s_dt)

        top_uri = hits[0][1].uri if hits else None
        a_dt: Optional[float] = None
        a_tokens = 0
        if top_uri:
            t1 = time.perf_counter()
            node, rendered, _ = tree.activate(top_uri, root=target_root, record_hebbian=False)
            a_dt = (time.perf_counter() - t1) * 1000.0
            activate_ms.append(a_dt)
            if node is not None:
                a_tokens = len(rendered.encode("utf-8", errors="replace")) // 4

        query_rows.append(
            {
                "query": q,
                "hit_count": len(hits),
                "top_uri": top_uri or "(none)",
                "search_ms": round(s_dt, 2),
                "activate_ms": round(a_dt, 2) if a_dt is not None else None,
                "activated_tokens_est": a_tokens,
            }
        )

    tot = audit["totals"]
    pool_direct_tok = pool.get("est_direct_tokens", 0)
    orgn_mcp_tok = EST_BYTES_ORGANON_SINGLE_ENTRY // 4
    # Single-host fixed per-turn estimate if all pooled MCPs were attached directly vs orgn single entry
    pool_reduction_pct = (
        round((1.0 - (orgn_mcp_tok / max(1, pool_direct_tok))) * 100.0, 1)
        if pool_direct_tok > 0
        else 0.0
    )
    audit_reduction_pct = (
        round((1.0 - (tot["after_all_est_tokens"] / max(1, tot["before_est_tokens"]))) * 100.0, 1)
        if tot["before_est_tokens"] > 0
        else 0.0
    )

    return {
        "measured_at_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
        "root": str(target_root).replace(str(home), "~"),
        "overview": {
            "branches": overview["branches"],
            "total_leaves": overview["total_leaves"],
            "mounts": overview["mounts"],
            "synapse_edges": overview["synapse_edges"],
        },
        "audit": audit,
        "mcp_pool_comparison": {
            "pool_server_count": pool["server_count"],
            "est_tokens_if_all_direct": pool_direct_tok,
            "est_tokens_organon_single_entry": orgn_mcp_tok,
            "reduction_pct": pool_reduction_pct,
            "bytes_per_direct_mcp_model": EST_BYTES_PER_DIRECT_MCP,
            "bytes_organon_single_entry_model": EST_BYTES_ORGANON_SINGLE_ENTRY,
            "reference_unitymcp_v4_1": {
                "before_tokens": 30973,
                "after_tokens": 2154,
                "before_ms": 130.0,
                "after_ms": 10.1,
                "source": "Bookmark #88 (@Shiranui_Isuzu_) published report (reference only)",
            },
        },
        "totals_summary": {
            "host_audit_before_tokens": tot["before_est_tokens"],
            "host_audit_after_apply_tokens": tot["after_apply_est_tokens"],
            "host_audit_after_all_tokens": tot["after_all_est_tokens"],
            "host_audit_full_slim_reduction_pct": audit_reduction_pct,
        },
        "latency_ms": {
            "query_count": len(queries),
            "search": {
                "p50": _percentile(search_ms, 50),
                "p95": _percentile(search_ms, 95),
                "mean": round(statistics.mean(search_ms), 2) if search_ms else 0.0,
                "min": round(min(search_ms), 2) if search_ms else 0.0,
                "max": round(max(search_ms), 2) if search_ms else 0.0,
            },
            "activate": {
                "count": len(activate_ms),
                "p50": _percentile(activate_ms, 50),
                "p95": _percentile(activate_ms, 95),
                "mean": round(statistics.mean(activate_ms), 2) if activate_ms else 0.0,
                "min": round(min(activate_ms), 2) if activate_ms else 0.0,
                "max": round(max(activate_ms), 2) if activate_ms else 0.0,
            },
        },
        "queries": query_rows,
    }


def render_markdown(data: Dict[str, Any]) -> str:
    ov = data["overview"]
    audit = data["audit"]
    tot = data["totals_summary"]
    pool = data["mcp_pool_comparison"]
    lat = data["latency_ms"]
    ref = pool["reference_unitymcp_v4_1"]

    lines = [
        "# Organon Live Host Overhead & Latency Benchmark (2026-12-25)",
        "",
        f"- **Measured at (UTC)**: `{data['measured_at_utc']}`",
        f"- **Target root**: `{data['root']}`",
        f"- **Cortical tree**: **{ov['total_leaves']} leaves** · **{ov['mounts']} mounts** · **{ov['synapse_edges']} persisted synapses**",
        f"  - Branch counts: "
        + ", ".join(f"`{k}://` {v}" for k, v in ov["branches"].items()),
        "- **Safety**: Read-only measurement (`record_hebbian=False`); zero env/secret/token values read or emitted.",
        "",
        "## 1. Fixed Per-Turn Startup Context Overhead (`organon.slim.audit_bloat`)",
        "",
        "| Scope / Metric | Eager (Before) Est. Tokens | Lazy / Slim (After) Est. Tokens | Delta |",
        "| --- | ---: | ---: | ---: |",
        f"| **Host Audit Total (All Branches)** | ~{tot['host_audit_before_tokens']:,} | ~{tot['host_audit_after_all_tokens']:,} | **-{tot['host_audit_full_slim_reduction_pct']}%** |",
        f"| Host MCP Configs (`mcp://`, {audit['mcp']['total_direct_servers']} direct) | ~{audit['mcp']['eager_bytes_before'] // 4:,} | ~{audit['mcp']['eager_bytes_after'] // 4:,} | {(audit['mcp']['eager_bytes_after'] - audit['mcp']['eager_bytes_before']) // 4:+,} |",
        f"| Host Eager Skills (`skill://`, {audit['skill']['eager_skill_count']} eager / {audit['skill']['lazy_skill_count']} lazy) | ~{audit['skill']['eager_tokens_before']:,} | 0 | -{audit['skill']['eager_tokens_before']:,} |",
        f"| Entry Rule Files (`rule://`, {audit['rule']['oversized_splittable_count']} splittable) | ~{audit['rule']['eager_tokens_before']:,} | ~{audit['rule']['eager_tokens_after_split']:,} | {audit['rule']['eager_tokens_after_split'] - audit['rule']['eager_tokens_before']:+,} |",
        f"| Startup Memory (`memory://`, full={audit['memory']['full_memory_bytes']:,}B / boot={audit['memory']['bootstrap_bytes']:,}B) | ~{audit['memory']['eager_tokens_before']:,} | ~{audit['memory']['eager_tokens_after']:,} | {audit['memory']['eager_tokens_after'] - audit['memory']['eager_tokens_before']:+,} |",
        "",
        "### Upstream MCP Pool Comparison (UnityMCP v4.1 Analogy)",
        "",
        "| Architecture | Fixed Per-Turn Schema Tokens | Notes |",
        "| --- | ---: | --- |",
        f"| Direct-attached MCP pool ({pool['pool_server_count']} servers in `~/.config/mcp-meta/servers.json`) | ~{pool['est_tokens_if_all_direct']:,} | Heuristic model: {pool['bytes_per_direct_mcp_model']} B (~1,200 tok) / server |",
        f"| **Organon single-entry proxy** (`organon` + `mcp_tools`/`mcp_call`) | **~{pool['est_tokens_organon_single_entry']:,}** | **-{pool['reduction_pct']}%** vs attaching all {pool['pool_server_count']} servers directly |",
        f"| *Published ref: UnityMCP v4.1* | *{ref['before_tokens']:,} → {ref['after_tokens']:,}* | *{ref['before_ms']}ms → {ref['after_ms']}ms ({ref['source']})* |",
        "",
        "### Detected Host MCP Status",
        "",
        "| Host | Direct Servers | Wrappers | Est. Tokens Before → After |",
        "| --- | ---: | --- | ---: |",
    ]
    if audit["mcp"]["hosts"]:
        for h in audit["mcp"]["hosts"]:
            wrappers = ", ".join(h["wrappers"]) if h["wrappers"] else "none"
            lines.append(
                f"| `{h['host']}` | {h['direct_count']} | `{wrappers}` | ~{h['est_tokens_before']:,} → ~{h['est_tokens_after']:,} |"
            )
    else:
        lines.append("| (none detected) | 0 | — | 0 → 0 |")

    lines.extend(["", "### Eager Skill Catalogs Detected", ""])
    if audit["skill"]["eager_dirs"]:
        lines.append("| Source | Scope | Skill Count | Catalog Est. Tokens |")
        lines.append("| --- | --- | ---: | ---: |")
        for d in audit["skill"]["eager_dirs"]:
            lines.append(f"| `{d['source']}` | {d['scope']} | {d['count']} | ~{d['catalog_tokens']:,} |")
    else:
        lines.append(f"- 0 eager skill directories detected ({audit['skill']['lazy_skill_count']} skills in lazy pools).")
    if audit["skill"]["duplicate_count"]:
        lines.append(f"- Shadowed duplicate skill names across folders: **{audit['skill']['duplicate_count']}** (names omitted for brevity).")

    lines.extend(
        [
            "",
            "## 2. Live `OrganonTree` Latency (20 Representative Queries)",
            "",
            "| Operation | n | p50 (ms) | p95 (ms) | Mean (ms) | Min (ms) | Max (ms) |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
            f"| `OrganonTree.search` | {lat['query_count']} | **{lat['search']['p50']}** | **{lat['search']['p95']}** | {lat['search']['mean']} | {lat['search']['min']} | {lat['search']['max']} |",
            f"| `OrganonTree.activate` | {lat['activate']['count']} | **{lat['activate']['p50']}** | **{lat['activate']['p95']}** | {lat['activate']['mean']} | {lat['activate']['min']} | {lat['activate']['max']} |",
            "",
            "### Per-Query Results",
            "",
            "| # | Query | Hits | Top URI | Search (ms) | Activate (ms) | Activated Est. Tokens |",
            "| ---: | --- | ---: | --- | ---: | ---: | ---: |",
        ]
    )
    for idx, row in enumerate(data["queries"], start=1):
        act_str = f"{row['activate_ms']}" if row["activate_ms"] is not None else "—"
        lines.append(
            f"| {idx} | `{row['query']}` | {row['hit_count']} | `{row['top_uri']}` | {row['search_ms']} | {act_str} | ~{row['activated_tokens_est']:,} |"
        )

    lines.extend(
        [
            "",
            "## 3. Methodology & Limitations",
            "",
            "- Token counts use Organon's standard `bytes // 4` heuristic (same formula as `organon.slim.audit_bloat`). Actual BPE counts vary slightly for CJK prose.",
            "- Direct MCP server overhead uses `EST_BYTES_PER_DIRECT_MCP = 4,800 B` (~1,200 tok/server) per `organon.slim`; real per-server tool schema sizes vary by upstream server.",
            "- `search`/`activate` timings were measured warm (after 1 untimed warmup query) on the live local machine with `record_hebbian=False`.",
            "- No secrets, tokens, or environment variable values were read or written.",
        ]
    )
    return _redact_secrets("\n".join(lines)) + "\n"


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Measure live host context overhead and OrganonTree latency.")
    parser.add_argument("--root", help="Repository root path (default: organon repo root).")
    parser.add_argument("--json", action="store_true", help="Print JSON output to stdout.")
    parser.add_argument("--markdown", action="store_true", help="Print Markdown report to stdout.")
    parser.add_argument("--out", help="Write Markdown report (or JSON when --json is set) to file.")
    args = parser.parse_args(argv)

    data = run_measurement(root=args.root)
    if args.json:
        rendered = _redact_secrets(json.dumps(data, indent=2, ensure_ascii=False)) + "\n"
    else:
        rendered = render_markdown(data)

    if args.out:
        out_path = pathlib.Path(args.out).expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
        print(f"Wrote benchmark report to {out_path}")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

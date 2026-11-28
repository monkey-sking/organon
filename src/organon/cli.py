"""Command-line interface for Organon (`organon` / `orgn`)."""

from __future__ import annotations

import argparse
import json
import sys
from typing import List, Optional

from . import __version__
from .distill import render_distill_report
from .hosts import inspect_hosts, install_hosts
from .mcp_proxy.__main__ import main as mcp_proxy_main
from .mcp_server import serve_stdio
from .roles import load_roles, render_role_brief
from .slim import apply_slim, audit_bloat, render_audit_report, restore_slim
from .tree import OrganonTree


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="organon",
        description="Organ (Brain & Immune) + Organism (Reflex & Sleep) + Organization (Roles & Separation of Powers).",
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command")

    p_tree = sub.add_parser("tree", help="Show cortical tree overview (branch leaf counts & synapses)")
    p_tree.add_argument("--root", help="Repository root path")

    p_search = sub.add_parser("search", help="Search leaves across all 5 branches or one branch")
    p_search.add_argument("query", help="Search query")
    p_search.add_argument("--branch", choices=["skill", "doc", "rule", "mcp", "memory"], help="Restrict to one branch")
    p_search.add_argument("--root", help="Repository root path")
    p_search.add_argument("--limit", type=int, default=8, help="Max results")

    p_act = sub.add_parser("activate", help="Activate a leaf URI and spread activation to synapses & antibodies")
    p_act.add_argument("uri", help="Leaf URI (e.g. skill://..., doc://...#heading, rule://...)")
    p_act.add_argument("--root", help="Repository root path")
    p_act.add_argument("--session", default="cli", help="Session ID for Hebbian co-activation")
    p_act.add_argument("--offset", type=int, default=1, help="1-based starting line offset for paginated leaves")
    p_act.add_argument("--no-record", action="store_true", help="Do not record Hebbian activation")

    p_syn = sub.add_parser("synapses", help="Inspect, connect, or disconnect lateral synapses")
    p_syn.add_argument("uri", nargs="?", help="Source leaf URI")
    p_syn.add_argument("--connect", dest="connect_to", help="Target leaf URI to connect")
    p_syn.add_argument("--disconnect", dest="disconnect_from", help="Target leaf URI to disconnect (removes explicit/antibody/hebbian edge)")
    p_syn.add_argument("--one-way", action="store_true", help="Only disconnect source -> target instead of both directions")
    p_syn.add_argument("--reason", default="explicit connection", help="Reason for explicit synapse")
    p_syn.add_argument("--root", help="Repository root path")

    p_role = sub.add_parser("role", help="List social role profiles or render a role onboarding brief")
    p_role.add_argument("name", nargs="?", help="Role profile name (omit to list all roles)")
    p_role.add_argument("--root", help="Repository root path")

    p_ab = sub.add_parser("antibody", help="Register a persistent immune antibody between a leaf and pitfall/guard")
    p_ab.add_argument("source_uri", help="Source leaf URI")
    p_ab.add_argument("--target", required=True, help="Target retro/doc/rule URI")
    p_ab.add_argument("--hazard", required=True, help="Pitfall description")
    p_ab.add_argument("--guard", default="", help="Mandatory guard script or check")

    p_prune = sub.add_parser("prune", help="Sleep consolidation: prune decayed weak Hebbian synapses")
    p_prune.add_argument("--min-weight", type=float, default=0.15, help="Minimum decayed weight to retain")
    p_prune.add_argument("--max-age-days", type=float, default=14.0, help="Max age for activation log rows")

    p_hosts = sub.add_parser("hosts", help="Inspect or install Organon + BOOTSTRAP guidance across local AI hosts")
    p_hosts.add_argument("--install", action="store_true", help="Write Organon block and switch MEMORY.md startup to BOOTSTRAP.md")

    p_slim = sub.add_parser("slim", help="Audit startup context bloat across all 5 branches or safely slim with rollback")
    p_slim.add_argument("--root", help="Repository root path")
    p_slim.add_argument("--apply", action="store_true", help="Execute reversible slimming (creates backup manifest)")
    p_slim.add_argument("--skills", action="store_true", help="Consolidate eager host skill folders into lazy pools (with --apply)")
    p_slim.add_argument("--split-rules", action="store_true", help="Split oversized entry rule files (>150 lines) into .agents/rules/ (with --apply)")
    p_slim.add_argument("--all", action="store_true", help="Enable MCP + Bootstrap + Skills + Split-Rules together (with --apply)")
    p_slim.add_argument("--restore", action="store_true", help="Roll back the latest (or --backup-id) slim backup")
    p_slim.add_argument("--backup-id", help="Specific backup ID to restore with --restore")
    p_slim.add_argument("--json", action="store_true", help="Emit JSON output")

    p_distill = sub.add_parser("distill", help="Run 5-stage distillation ladder & 5-layer audit (信息->知识->技能->思维模式)")
    p_distill.add_argument("--root", help="Repository root path")

    sub.add_parser("mcp", help="Run built-in mcp-meta proxy (serve/list/call/import)")

    p_serve = sub.add_parser("serve", help="Run stdio MCP server (auto-mounts mcp_tools/mcp_call when servers.json exists)")
    proxy_grp = p_serve.add_mutually_exclusive_group()
    proxy_grp.add_argument("--with-proxy", action="store_true", help="Force-enable built-in mcp_tools & mcp_call upstream proxy")
    proxy_grp.add_argument("--no-proxy", action="store_true", help="Disable upstream MCP proxy tools (expose only 7 organon_* tools)")
    p_serve.add_argument("--config", help="Optional upstream MCP servers.json config path")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] == "mcp":
        return mcp_proxy_main(raw_argv[1:])

    parser = build_parser()
    args = parser.parse_args(raw_argv)

    if args.command == "serve":
        with_proxy: Optional[bool] = True if args.with_proxy else (False if args.no_proxy else None)
        serve_stdio(with_proxy=with_proxy, proxy_config=args.config)
        return 0

    if args.command == "slim":
        if args.restore:
            res = restore_slim(backup_id=args.backup_id)
            if args.json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            elif res["status"] == "restored":
                print(f"Restored backup {res['backup_id']} ({res['restored_items']} item(s) rolled back).")
            else:
                print(f"Error: {res['message']}", file=sys.stderr)
                return 1
            return 0

        if args.apply:
            inc_skills = bool(args.skills or args.all)
            inc_rules = bool(args.split_rules or args.all)
            res = apply_slim(root=args.root, include_skills=inc_skills, split_rules=inc_rules)
            if args.json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            elif res["status"] == "already_slim":
                print("Everything is already slim — no files modified.")
            else:
                print(f"Applied {len(res['actions'])} slimming action(s) (backup_id={res['backup_id']}):")
                for act in res["actions"]:
                    print(f"  - {act}")
                print(f"Rollback anytime via: orgn slim --restore --backup-id {res['backup_id']}")
            return 0

        audit = audit_bloat(root=args.root)
        if args.json:
            print(json.dumps(audit, indent=2, ensure_ascii=False))
        else:
            print(render_audit_report(audit))
        return 0

    tree = OrganonTree()

    if args.command == "tree":
        ov = tree.overview(root=args.root)
        print(f"Organon Context Tree ({ov['root']})")
        print(f"Total leaves: {ov['total_leaves']} | Persisted synapses: {ov['synapse_edges']}")
        for br, cnt in ov["branches"].items():  # type: ignore[union-attr]
            print(f"  ├── {br}://   {cnt} leaves")
        return 0

    if args.command == "search":
        hits = tree.search(args.query, branch=args.branch, root=args.root, limit=args.limit)
        print(f"Matched {len(hits)} leaf(s) for '{args.query}':")
        for score, node in hits:
            print(f"  [{score:3d}] {node.uri}")
            if node.summary:
                print(f"        {node.summary}")
        return 0

    if args.command == "activate":
        node, rendered, _ = tree.activate(
            args.uri,
            root=args.root,
            session_id=args.session,
            record_hebbian=not args.no_record,
            offset=args.offset,
        )
        if node is None:
            print(rendered, file=sys.stderr)
            return 1
        print(rendered)
        return 0

    if args.command == "synapses":
        if args.uri and args.disconnect_from:
            removed = tree.synapses.disconnect(
                args.uri,
                args.disconnect_from,
                bidirectional=not args.one_way,
            )
            print(f"Disconnected {args.uri} and {args.disconnect_from} (removed {removed} edge(s))")
            return 0
        if args.uri and args.connect_to:
            tree.synapses.connect(args.uri, args.connect_to, reason=args.reason)
            print(f"Connected {args.uri} <-> {args.connect_to} ({args.reason})")
            return 0
        if args.uri:
            edges = tree.synapses.spread(args.uri, known_leaves=tree.all_known_leaves(args.root), top_k=10)
            print(f"Synapses for {args.uri} ({len(edges)}):")
            for e in edges:
                print(f"  - {e.target_uri} (weight={e.weight:.2f}, {e.kind}: {e.reason})")
            return 0
        print(f"Persisted synapse edges: {tree.synapses.count_edges()}")
        return 0

    if args.command == "role":
        r = tree.resolve_root(args.root)
        if not args.name:
            roles = load_roles(r)
            print(f"Organon Social Roles ({len(roles)}):")
            for name, prof in roles.items():
                print(f"  - {name:<14} [{prof.authority}] {prof.title}")
            return 0
        brief = render_role_brief(tree, args.name, root=r)
        if brief is None:
            print(f"Error: unknown role '{args.name}'.", file=sys.stderr)
            return 1
        print(brief)
        return 0

    if args.command == "antibody":
        tree.synapses.add_antibody(args.source_uri, args.target, hazard=args.hazard, guard=args.guard)
        print(f"Registered immune antibody: {args.source_uri} -> {args.target}")
        return 0

    if args.command == "prune":
        stats = tree.synapses.prune(min_weight=args.min_weight, max_activation_age_days=args.min_age_days if hasattr(args, "min_age_days") else args.max_age_days)
        print(
            f"Sleep consolidation complete: pruned_synapses={stats['pruned_synapses']}, "
            f"pruned_activations={stats['pruned_activations']}, remaining={stats['remaining_synapses']}"
        )
        return 0

    if args.command == "hosts":
        if args.install:
            for item in install_hosts():
                print(f"{item['host']:<12} {item['status']:<16} {item['path']}")
        else:
            for row in inspect_hosts():
                if row["exists"]:
                    print(
                        f"{row['host']:<12} organon={row['organon_installed']!s:<5} "
                        f"bootstrap={row['bootstrap_startup']!s:<5} size={row['size_bytes']}B  {row['path']}"
                    )
                else:
                    print(f"{row['host']:<12} missing         {row['path']}")
        return 0

    if args.command == "distill":
        print(render_distill_report(tree, root=args.root))
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

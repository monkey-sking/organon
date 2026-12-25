"""Command-line interface for Organon (`organon` / `orgn`)."""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
from typing import List, Optional

from . import __version__
from .amh_bridge import amh_record
from .distill import analyze_distillation, render_distill_report
from .hosts import inspect_hosts, install_hosts
from .mcp_proxy.__main__ import main as mcp_proxy_main
from .mcp_server import serve_stdio
from .mounts import VALID_MOUNT_BRANCHES, add_mount, load_mounts, remove_mount
from .probe import main as probe_main
from .roles import load_roles, render_role_brief
from .slim import apply_slim, audit_bloat, render_audit_report, restore_slim
from .tap import run_hook_recall, run_tap_from_stdin
from .tree import OrganonTree
from .ui_server import manage_ui_service, run_ui_server


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="organon",
        description="Organ (Brain & Immune) + Organism (Reflex & Sleep) + Organization (Roles & Separation of Powers).",
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command")

    p_tree = sub.add_parser("tree", help="Show cortical tree overview (branch leaf counts, mounts & synapses)")
    p_tree.add_argument("--root", help="Repository root path")

    p_search = sub.add_parser("search", help="Search leaves across all 5 branches or one branch")
    p_search.add_argument("query", nargs="?", default="", help="Search query")
    p_search.add_argument("-q", "--query", dest="queries", action="append", default=[], help="Additional sub-query for RRF multi-query fusion (repeatable, up to 6)")
    p_search.add_argument("--branch", choices=["skill", "doc", "rule", "mcp", "memory"], help="Restrict to one branch")
    p_search.add_argument("--mode", choices=["retrieval", "qa"], default="retrieval", help="Intent mode: retrieval (broad) or qa (precision-first)")
    p_search.add_argument("--tag", dest="tags", action="append", default=[], help="Filter by tag (repeatable)")
    p_search.add_argument("--path-prefix", dest="path_prefix", help="Filter by URI or file path substring")
    p_search.add_argument("--since-days", dest="since_days", type=float, help="Only include file-backed leaves modified within N days")
    p_search.add_argument("--root", help="Repository root path")
    p_search.add_argument("--limit", type=int, default=8, help="Max results")

    p_act = sub.add_parser("activate", help="Activate one or more leaf URIs and spread activation to synapses & antibodies")
    p_act.add_argument("uris", nargs="+", help="One or more leaf URIs (e.g. skill://..., doc://...#heading, rule://...)")
    p_act.add_argument("--root", help="Repository root path")
    p_act.add_argument("--session", default="cli", help="Session ID for Hebbian co-activation")
    p_act.add_argument("--offset", type=int, default=1, help="1-based starting line offset for paginated leaves")
    p_act.add_argument("--outline", action="store_true", help="Return compact L1.5 section outline (TOC with line ranges and #heading URIs) instead of body lines")
    p_act.add_argument("--no-record", action="store_true", help="Do not record Hebbian activation")

    p_syn = sub.add_parser("synapses", help="Inspect, connect, or disconnect lateral synapses")
    p_syn.add_argument("uri", nargs="?", help="Source leaf URI")
    p_syn.add_argument("--connect", dest="connect_to", help="Target leaf URI to connect")
    p_syn.add_argument("--disconnect", dest="disconnect_from", help="Target leaf URI to disconnect (removes explicit/antibody/hebbian edge)")
    p_syn.add_argument("--one-way", action="store_true", help="Only disconnect source -> target instead of both directions")
    p_syn.add_argument("--reason", default="explicit connection", help="Reason for explicit synapse")
    p_syn.add_argument("--root", help="Repository root path")

    p_mount = sub.add_parser("mount", help="Mount external read-only knowledge folders/files globally or per-repo (zero copy)")
    m_sub = p_mount.add_subparsers(dest="mount_action")
    m_list = m_sub.add_parser("list", help="List active global and repository mounts")
    m_list.add_argument("--root", help="Repository root path")
    m_list.add_argument("--json", action="store_true", help="Emit JSON output")

    m_add = m_sub.add_parser("add", help="Register an external read-only mount (visible across all repos by default)")
    m_add.add_argument("branch", choices=list(VALID_MOUNT_BRANCHES), help="Target branch (doc, retro, rule, memory, skill)")
    m_add.add_argument("alias", help="Short mount alias (e.g. vault, mnemon, dsh-rules)")
    m_add.add_argument("path", help="External folder or Markdown file path")
    m_add.add_argument("--context", default="", help="Optional scope description summarizing what lives in this mount")
    m_add.add_argument("--repo", action="store_true", help="Save to <root>/.agents/mounts.json instead of global ~/.config/organon/mounts.json")
    m_add.add_argument("--root", help="Repository root path when using --repo")

    m_rm = m_sub.add_parser("remove", help="Remove an existing mount by alias")
    m_rm.add_argument("alias", help="Mount alias to remove")
    m_rm.add_argument("--branch", choices=list(VALID_MOUNT_BRANCHES), help="Optional branch filter")
    m_rm.add_argument("--repo", action="store_true", help="Remove from <root>/.agents/mounts.json instead of global mounts.json")
    m_rm.add_argument("--root", help="Repository root path when using --repo")

    p_role = sub.add_parser("role", help="List social role profiles or render a role onboarding brief")
    p_role.add_argument("name", nargs="?", help="Role profile name (omit to list all roles)")
    p_role.add_argument("--root", help="Repository root path")

    p_ab = sub.add_parser("antibody", help="Register, stage, list, promote, or discard immune antibodies")
    p_ab.add_argument("source_uri", nargs="?", help="Source leaf URI")
    p_ab.add_argument("--target", help="Target retro/doc/rule URI")
    p_ab.add_argument("--hazard", help="Pitfall description")
    p_ab.add_argument("--guard", default="", help="Mandatory guard script or check")
    p_ab.add_argument("--staging", action="store_true", help="Stage as unreviewed candidate_antibody (does not fire until promoted)")
    p_ab.add_argument("--list-staged", action="store_true", help="List pending staged candidate antibodies")
    p_ab.add_argument("--promote", action="store_true", help="Promote staged candidate_antibody (source_uri -> --target) to active")
    p_ab.add_argument("--discard", action="store_true", help="Soft-discard staged candidate_antibody (source_uri -> --target)")
    p_ab.add_argument("--root", help="Optional repository root path")
    p_ab.add_argument("--sync-amh", action="store_true", help="Also write this antibody back to AMH durable ledger (staged as fleeting when --staging)")
    p_ab.add_argument("--project", default="", help="Optional AMH project label when using --sync-amh")

    p_prune = sub.add_parser("prune", help="Sleep consolidation: prune decayed weak Hebbian synapses, probe sessions, or dead URIs")
    p_prune.add_argument("--min-weight", type=float, default=0.15, help="Minimum decayed weight to retain")
    p_prune.add_argument("--max-age-days", type=float, default=14.0, help="Max age for activation log rows")
    p_prune.add_argument("--session", help="Clean up activations & single-fire Hebbian edges for a session ID/prefix")
    p_prune.add_argument("--prune-orphans", action="store_true", help="Remove non-antibody synapses pointing to deleted/unmounted leaves")
    p_prune.add_argument("--root", help="Optional repository root path when pruning repo-local orphans")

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
    p_distill.add_argument("--json", action="store_true", help="Emit JSON output")

    p_ui = sub.add_parser("ui", help="Launch local 3-tab Organon Context OS web UI (Live Flow · Knowledge Map · Distill)")
    p_ui.add_argument("ui_args", nargs="*", help="Optional background service control: service <install|status|restart|uninstall>")
    p_ui.add_argument("--root", help="Repository root path")
    p_ui.add_argument("--port", type=int, default=8765, help="Local 127.0.0.1 HTTP port (default: 8765)")
    p_ui.add_argument("--no-open", action="store_true", help="Do not auto-open browser tab")
    p_ui.add_argument("--no-reuse", action="store_true", help="Do not reuse an already running Organon UI instance on --port")
    p_ui.add_argument("--strict-port", action="store_true", help="Fail if --port is already bound instead of sliding ports")
    p_ui.add_argument("--idle-timeout", type=float, default=0.0, help="Auto-exit after N idle seconds with zero SSE tabs (0 = stay running)")

    p_tap = sub.add_parser("tap", help="Passive PostToolUse/PreCompact hook collector: reads hook JSON on stdin")
    p_tap.add_argument("--source", default="hook", help="Host/session prefix (e.g. antigravity, claude, codex)")
    p_tap.add_argument("--event", default="post-tool", choices=("post-tool", "pre-compact"), help="Hook lifecycle event type")

    p_hook = sub.add_parser("hook", help="Lifecycle hook entrypoints (e.g. `orgn hook recall`)")
    p_hook.add_argument("hook_action", choices=("recall",), help="Hook action to run")
    p_hook.add_argument("--source", default="hook", help="Host/session prefix")
    p_hook.add_argument("--root", help="Optional repository root override")
    p_hook.add_argument(
        "--tier",
        choices=("frontier", "standard"),
        default=None,
        help="Model capability tier for recall gating (frontier|standard; env ORGANON_RECALL_TIER, default: frontier)",
    )
    p_hook.add_argument(
        "--min-score",
        type=int,
        default=None,
        help="Optional minimum search score override for passive context recall",
    )

    sub.add_parser("mcp", help="Run built-in mcp-meta proxy (serve/list/call/import)")
    sub.add_parser("probe", help="Counterfactual Propose–Probe–Compose evaluator for candidate retro antibodies")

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
    if raw_argv and raw_argv[0] == "probe":
        return probe_main(raw_argv[1:])

    parser = build_parser()
    args = parser.parse_args(raw_argv)

    explicit_root = getattr(args, "root", None)
    if explicit_root is not None:
        root_path = pathlib.Path(explicit_root).expanduser()
        if not root_path.exists() or not root_path.is_dir():
            print(f"Error: --root directory does not exist: {explicit_root}", file=sys.stderr)
            return 2

    if args.command == "serve":
        with_proxy: Optional[bool] = True if args.with_proxy else (False if args.no_proxy else None)
        serve_stdio(with_proxy=with_proxy, proxy_config=args.config)
        return 0

    if args.command == "mount":
        act = getattr(args, "mount_action", None) or "list"
        if act == "add":
            repo_r = OrganonTree.resolve_root(args.root) if args.repo else None
            try:
                spec = add_mount(args.branch, args.alias, args.path, repo_root=repo_r, context=args.context)
            except ValueError as exc:
                print(f"Error: {exc}", file=sys.stderr)
                return 1
            uri_prefix = (
                f"skill://<name>" if spec.branch == "skill"
                else (f"doc://mount/{spec.alias}/..." if spec.branch in ("doc", "retro") else f"{spec.branch}://mount/{spec.alias}/...")
            )
            ab_note = " (+ auto immune antibodies)" if spec.branch == "retro" else ""
            print(f"Mounted [{spec.scope}] {spec.branch}:{spec.alias} -> {spec.path} as `{uri_prefix}`{ab_note}")
            return 0
        if act == "remove":
            repo_r = OrganonTree.resolve_root(args.root) if args.repo else None
            removed = remove_mount(args.alias, branch=args.branch, repo_root=repo_r)
            if removed == 0:
                print(f"No matching mount '{args.alias}' found.", file=sys.stderr)
                return 1
            print(f"Removed {removed} mount(s) for '{args.alias}'.")
            return 0

        r = OrganonTree.resolve_root(getattr(args, "root", None))
        mounts = load_mounts(root=r)
        if getattr(args, "json", False):
            print(
                json.dumps(
                    [
                        {
                            "branch": m.branch,
                            "alias": m.alias,
                            "path": str(m.path),
                            "scope": m.scope,
                            "context": m.context,
                            "exists": m.path.exists(),
                        }
                        for m in mounts
                    ],
                    indent=2,
                    ensure_ascii=False,
                )
            )
            return 0
        if not mounts:
            print("No external mounts configured. Add one via: orgn mount add <doc|retro|rule|memory|skill> <alias> <path>")
            return 0
        print(f"Organon Active Mounts ({len(mounts)}):")
        for m in mounts:
            status = "ok" if m.path.exists() else "MISSING"
            ctx_note = f" — {m.context}" if m.context else ""
            print(f"  - [{m.scope:<6}] {m.branch:<6} {m.alias:<16} ({status}) -> {m.path}{ctx_note}")
        return 0

    if args.command == "slim":
        if args.restore:
            res = restore_slim(backup_id=args.backup_id)
            ok = res.get("status") == "restored"
            if args.json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            elif ok:
                print(f"Restored backup {res['backup_id']} ({res['restored_items']} item(s) rolled back).")
            else:
                print(f"Error: {res['message']}", file=sys.stderr)
            return 0 if ok else 1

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

    if args.command == "ui":
        if not (0 <= args.port <= 65535):
            print(f"Error: --port must be between 0 and 65535 (got {args.port}).", file=sys.stderr)
            return 2
        ui_args = list(getattr(args, "ui_args", []) or [])
        if ui_args:
            if ui_args[0] == "service":
                act = ui_args[1] if len(ui_args) >= 2 else "status"
                rc, msg = manage_ui_service(
                    act,
                    port=args.port,
                    root=args.root,
                    idle_timeout=args.idle_timeout,
                )
                print(msg, file=(sys.stdout if rc == 0 else sys.stderr))
                return rc
            print(
                f"Error: unknown ui subcommand '{' '.join(ui_args)}'. "
                "Try: orgn ui service <install|status|restart|uninstall>",
                file=sys.stderr,
            )
            return 2
        return run_ui_server(
            root=args.root,
            port=args.port,
            open_browser=not args.no_open,
            reuse_running=not args.no_reuse,
            strict_port=args.strict_port,
            idle_timeout=args.idle_timeout,
        )

    tree = OrganonTree()

    if args.command == "tree":
        ov = tree.overview(root=args.root)
        iso_tag = " [probe-isolated DB]" if ov.get("probe_isolated") else ""
        print(f"Organon Context Tree ({ov['root']})")
        print(
            f"Total leaves: {ov['total_leaves']} | Mounts: {ov['mounts']} | "
            f"Persisted synapses: {ov['synapse_edges']}{iso_tag}"
        )
        for br, cnt in ov["branches"].items():  # type: ignore[union-attr]
            print(f"  ├── {br}://   {cnt} leaves")
        mount_contexts = ov.get("mount_contexts") or []
        if mount_contexts:
            print("Mount contexts:")
            for mc in mount_contexts:  # type: ignore[union-attr]
                print(f"  - [{mc['scope']}] {mc['branch']}:{mc['alias']} — {mc['context']}")
        return 0

    if args.command == "search":
        all_q = [q.strip() for q in ([args.query] + list(args.queries or [])) if q and q.strip()]
        if not all_q:
            print("Error: provide a positional query or at least one --query / -q flag.", file=sys.stderr)
            return 2
        hits = tree.search(
            args.query,
            branch=args.branch,
            root=args.root,
            limit=args.limit,
            mode=args.mode,
            tags=args.tags or None,
            path_prefix=args.path_prefix,
            since_days=args.since_days,
            queries=args.queries or None,
        )
        mode_tag = f" [mode={args.mode}]" if args.mode != "retrieval" else ""
        q_label = " | ".join(dict.fromkeys(all_q))
        print(f"Matched {len(hits)} leaf(s) for '{q_label}'{mode_tag}:")
        for score, node in hits:
            print(f"  [{score:3d}] {node.uri}")
            if node.summary:
                print(f"        {node.summary}")
        return 0

    if args.command == "activate":
        if len(args.uris) == 1:
            node, rendered, _ = tree.activate(
                args.uris[0],
                root=args.root,
                session_id=args.session,
                record_hebbian=not args.no_record,
                offset=args.offset,
                outline=args.outline,
            )
            if node is None:
                print(rendered, file=sys.stderr)
                return 1
            print(rendered)
            return 0
        nodes, rendered, _ = tree.activate_batch(
            args.uris,
            root=args.root,
            session_id=args.session,
            record_hebbian=not args.no_record,
            offset=args.offset,
            outline=args.outline,
        )
        print(rendered)
        return 0 if nodes else 1

    if args.command == "synapses":
        if (args.connect_to or args.disconnect_from) and not args.uri:
            print("Error: --connect and --disconnect require a source <uri>.", file=sys.stderr)
            return 2
        syn = tree.synapses_for_root(args.root)
        if args.uri and args.disconnect_from:
            removed = syn.disconnect(
                args.uri,
                args.disconnect_from,
                bidirectional=not args.one_way,
            )
            print(f"Disconnected {args.uri} and {args.disconnect_from} (removed {removed} edge(s))")
            return 0
        if args.uri and args.connect_to:
            syn.connect(args.uri, args.connect_to, reason=args.reason)
            print(f"Connected {args.uri} <-> {args.connect_to} ({args.reason})")
            return 0
        if args.uri:
            edges = syn.spread(args.uri, known_leaves=tree.all_known_leaves(args.root), top_k=10)
            print(f"Synapses for {args.uri} ({len(edges)}):")
            for e in edges:
                print(f"  - {e.target_uri} (weight={e.weight:.2f}, {e.kind}: {e.reason})")
            return 0
        print(f"Persisted synapse edges: {syn.count_edges()}")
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
        syn = tree.synapses_for_root(args.root)
        if args.list_staged:
            staged = syn.list_candidate_antibodies()
            print(f"Staged candidate antibodies ({len(staged)}):")
            for e in staged:
                print(f"  - {e.source_uri} -> {e.target_uri} ({e.reason})")
            return 0
        if args.promote:
            if not args.source_uri or not args.target:
                print("Error: --promote requires <source_uri> and --target <target_uri>.", file=sys.stderr)
                return 2
            cnt = syn.promote_antibody(args.source_uri, args.target)
            if cnt == 0:
                print(f"No pending staged candidate antibody for {args.source_uri} -> {args.target}.", file=sys.stderr)
                return 1
            print(f"Promoted candidate antibody to active: {args.source_uri} -> {args.target}")
            return 0
        if args.discard:
            if not args.source_uri or not args.target:
                print("Error: --discard requires <source_uri> and --target <target_uri>.", file=sys.stderr)
                return 2
            cnt = syn.discard_candidate_antibody(args.source_uri, args.target)
            if cnt == 0:
                print(f"No pending staged candidate antibody for {args.source_uri} -> {args.target}.", file=sys.stderr)
                return 1
            print(f"Discarded staged candidate antibody: {args.source_uri} -> {args.target}")
            return 0
        if not args.source_uri or not args.target or not args.hazard:
            print("Error: antibody requires <source_uri>, --target, and --hazard (or use --list-staged / --promote / --discard).", file=sys.stderr)
            return 2
        syn.add_antibody(
            args.source_uri, args.target, hazard=args.hazard, guard=args.guard, staging=args.staging
        )
        label = "Staged candidate antibody" if args.staging else "Registered immune antibody"
        print(f"{label}: {args.source_uri} -> {args.target}")
        if args.sync_amh:
            guard_part = f" | Guard: {args.guard}" if args.guard else ""
            prefix_tag = "[Organon Staged Antibody]" if args.staging else "[Organon Antibody]"
            rec_text = f"{prefix_tag} {args.source_uri} -> {args.target}: {args.hazard}{guard_part}"
            proj = args.project or (tree.resolve_root(args.root).name if args.root else "")
            res = amh_record(
                rec_text,
                kind="correction",
                project=proj,
                tags=["organon", "antibody"] + (["staging"] if args.staging else []),
                source="organon",
                fleeting=bool(args.staging),
                home=tree.home,
            )
            if res.get("ok"):
                lane = " (fleeting)" if args.staging else ""
                print(f"Synced to AMH{lane} ({res.get('mode')})")
            else:
                print(f"Warning: AMH sync failed ({res.get('error')})", file=sys.stderr)
        return 0

    if args.command == "prune":
        stats = tree.prune_with_context(
            min_weight=args.min_weight,
            max_age_days=args.max_age_days,
            session_prefix=args.session,
            prune_orphans=args.prune_orphans,
            root=args.root,
        )
        print(
            f"Sleep consolidation complete: auto_promoted={stats.get('auto_promoted', 0)}, "
            f"pruned_synapses={stats['pruned_synapses']} "
            f"(orphans={stats['pruned_orphans']}), "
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
                        f"bootstrap={row['bootstrap_startup']!s:<5} hooks={row.get('hooks_installed', False)!s:<5} "
                        f"size={row['size_bytes']}B  {row['path']}"
                    )
                else:
                    print(f"{row['host']:<12} missing         {row['path']}")
        return 0

    if args.command == "distill":
        if args.json:
            data = analyze_distillation(tree, root=args.root)
            data["hebbian_candidates"] = [
                {
                    "source_uri": e.source_uri,
                    "target_uri": e.target_uri,
                    "coactivations": e.coactivations,
                    "distinct_sessions": e.distinct_sessions,
                    "weight": e.weight,
                }
                for e in data["hebbian_candidates"]  # type: ignore[union-attr]
            ]
            print(json.dumps(data, indent=2, ensure_ascii=False))
        else:
            print(render_distill_report(tree, root=args.root))
        return 0

    if args.command == "tap":
        rc = run_tap_from_stdin(source=args.source, event_kind=args.event)
        if args.source == "antigravity":
            print("{}")
        return rc

    if args.command == "hook":
        if args.hook_action == "recall":
            rc, out = run_hook_recall(
                source=args.source,
                root=args.root,
                tier=args.tier,
                min_score=args.min_score,
            )
            if out:
                print(out)
            return rc
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

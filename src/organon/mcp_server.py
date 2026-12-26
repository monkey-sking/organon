"""Zero-dependency JSON-RPC 2.0 stdio MCP server for Organon (with optional single-entry MCP proxy)."""

from __future__ import annotations

import json
import os
import pathlib
import sys
from typing import Any, Dict, Optional

from . import __version__
from .distill import render_distill_report
from .epistemic import EPISTEMIC_RELATIONS
from .mcp_proxy.config import ConfigError, USER_CONFIG_PATHS, load_config, resolve_config_path
from .mcp_proxy.rpc import PROTOCOL_VERSIONS
from .mcp_proxy.server import MetaServer
from .mcp_search import configure_utf8_stdio, render_enriched_mcp_search
from .roles import load_roles, render_role_brief
from .tree import OrganonTree

MCP_TOOLS = [
    {
        "name": "organon_tree",
        "description": "L0 cortical tree overview: inspect branch leaf counts (skill/doc/rule/mcp/memory), mounts, and lateral synapse count.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "root": {"type": "string", "description": "Optional repository root path (defaults to cwd)."},
            },
        },
    },
    {
        "name": "organon_search",
        "description": "L1 sparse + in-memory Okapi BM25 + 1-hop epistemic hybrid search across all 5 branches (skill, doc, rule, mcp, memory). Demotes deprecated leaves, promotes active replacements (`SUPERSEDED_BY`), surfaces linked `antibody` guardrails, and supports RRF `queries` and `tags`/`path_prefix`/`since_days` filters.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search keywords or phrase (English or Chinese). Optional when `queries` is provided."},
                "queries": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional synonym/bilingual sub-queries (up to 6) fused via Reciprocal Rank Fusion (k=20).",
                },
                "branch": {
                    "type": "string",
                    "enum": ["skill", "doc", "rule", "mcp", "memory"],
                    "description": "Optional branch filter.",
                },
                "mode": {
                    "type": "string",
                    "enum": ["retrieval", "qa"],
                    "description": "Search intent mode: 'retrieval' (default broad recall) or 'qa' (precision-first, prunes low-confidence noise).",
                },
                "expand_hops": {
                    "type": "integer",
                    "enum": [0, 1],
                    "description": "1-hop epistemic & antibody synapse expansion (default 1; set 0 for pure lexical).",
                },
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional tag filters (leaf must match all specified tags).",
                },
                "path_prefix": {
                    "type": "string",
                    "description": "Optional URI or file path substring filter (e.g. 'mount/global-rules', 'docs/').",
                },
                "since_days": {
                    "type": "number",
                    "description": "Optional recency filter: only return file-backed leaves modified within the last N days.",
                },
                "root": {"type": "string", "description": "Optional repository root path."},
                "limit": {"type": "integer", "description": "Maximum results (default 8)."},
            },
        },
    },
    {
        "name": "organon_activate",
        "description": "L2 activate one leaf (`uri`) or batch-activate multiple leaves (`uris`, 1-10 items) in one round, fire Hebbian co-activation, and return content (or compact L1.5 heading TOC when `outline=true`) plus deduplicated lateral synapses & immune antibodies.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "uri": {"type": "string", "description": "Single leaf URI returned by organon_search or a synapse."},
                "uris": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Batch of 1-10 leaf URIs to activate in a single call (deduplicates shared synapses/antibodies).",
                },
                "root": {"type": "string", "description": "Optional repository root path."},
                "session_id": {"type": "string", "description": "Session key for Hebbian co-activation (default 'mcp')."},
                "offset": {"type": "integer", "description": "Optional 1-based starting line offset for paginated leaves (default 1)."},
                "outline": {"type": "boolean", "description": "If true, return a compact L1.5 Markdown heading outline with line ranges and `#heading` URIs instead of body lines."},
            },
        },
    },
    {
        "name": "organon_synapses",
        "description": "Inspect lateral synapses for a leaf URI, wire an explicit/antibody/candidate_antibody edge (with optional epistemic `relation`), promote or list staged candidate antibodies, or disconnect an existing edge.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "uri": {"type": "string", "description": "Source leaf URI."},
                "connect_to": {"type": "string", "description": "Optional target leaf URI to wire, promote, or disconnect."},
                "kind": {
                    "type": "string",
                    "enum": ["explicit", "antibody", "candidate_antibody"],
                    "description": "Edge kind when wiring (default explicit; use candidate_antibody to stage an unreviewed pitfall).",
                },
                "relation": {
                    "type": "string",
                    "enum": sorted(EPISTEMIC_RELATIONS),
                    "description": "Optional typed epistemic subtype (`supersedes`, `contradicts`, `corroborates`, `extends`).",
                },
                "promote": {"type": "boolean", "description": "Set true with uri and connect_to to promote a staged candidate_antibody to active antibody."},
                "list_staged": {"type": "boolean", "description": "Set true to list pending staged candidate antibodies awaiting review."},
                "disconnect": {"type": "boolean", "description": "Set true with uri and connect_to to remove persisted edge(s)."},
                "reason": {"type": "string", "description": "Reason or hazard description when wiring."},
                "guard": {"type": "string", "description": "Optional mandatory guard script (for antibody edges)."},
                "root": {"type": "string", "description": "Optional repository root path."},
            },
        },
    },
    {
        "name": "organon_role",
        "description": "Social organization layer: list role profiles or render a bounded role onboarding brief (mounted leaves + separation of powers + reflex gates + immune antibodies).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "role": {"type": "string", "description": "Role name (e.g. 'builder', 'verifier', 'auditor', 'investigator', or repo-defined roles). Omit to list roles."},
                "root": {"type": "string", "description": "Optional repository root path."},
            },
        },
    },
    {
        "name": "organon_prune",
        "description": "Human-body sleep consolidation: prune decayed weak Hebbian synapses, probe sessions, or dead orphan URIs while preserving immune antibodies.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "min_weight": {"type": "number", "description": "Minimum decayed weight to keep (default 0.15)."},
                "session": {"type": "string", "description": "Optional session ID or prefix to clean up probe activations."},
                "prune_orphans": {"type": "boolean", "description": "Set true to remove non-antibody synapses pointing to deleted leaves."},
                "root": {"type": "string", "description": "Optional repository root path when pruning repo orphans."},
            },
        },
    },
    {
        "name": "organon_distill",
        "description": "5-stage knowledge distillation (Information -> Knowledge -> Skill -> Mental Model -> Reasoning) & 5-layer problem audit.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "root": {"type": "string", "description": "Optional repository root path."},
            },
        },
    },
]


def build_optional_proxy(
    with_proxy: Optional[bool] = None,
    proxy_config: Optional[str] = None,
    home: Optional[pathlib.Path] = None,
    synapses: Optional[Any] = None,
) -> Optional[MetaServer]:
    """Create an embedded MetaServer (`mcp_tools` & `mcp_call`) when enabled or auto-detected."""
    if with_proxy is False:
        return None

    candidate: Optional[str] = None
    if proxy_config:
        candidate = os.path.expanduser(proxy_config)
    elif with_proxy is True:
        if home is not None:
            for rel in (".config/mcp-meta/servers.json", ".config/mcp-meta/config.json", ".config/magpie/library.json"):
                fp = home / rel
                if fp.is_file():
                    candidate = str(fp)
                    break
        else:
            candidate = resolve_config_path(None)
    else:
        env_cfg = os.environ.get("MCP_META_CONFIG")
        if env_cfg and os.path.exists(os.path.expanduser(env_cfg)):
            candidate = os.path.expanduser(env_cfg)
        else:
            base = home or pathlib.Path.home()
            for p in USER_CONFIG_PATHS:
                rel = p[2:] if p.startswith("~/") else p
                fp = base / rel
                if fp.is_file():
                    candidate = str(fp)
                    break

    if not candidate or not os.path.exists(candidate):
        return None

    try:
        specs, resolved = load_config(candidate)
    except ConfigError:
        return None
    return MetaServer(specs, reload=lambda: load_config(resolved), synapses=synapses)


def handle_rpc_request(
    req: Dict[str, Any],
    tree: OrganonTree,
    proxy: Optional[MetaServer] = None,
) -> Optional[Dict[str, Any]]:
    req_id = req.get("id")
    method = req.get("method")
    if method in ("notifications/initialized", "notifications/cancelled") or req_id is None:
        return None

    raw_params = req.get("params")
    if raw_params is not None and not isinstance(raw_params, dict):
        raise TypeError("'params' must be a JSON object")
    params = raw_params or {}

    if method == "initialize":
        requested_ver = params.get("protocolVersion")
        negotiated_ver = requested_ver if requested_ver in PROTOCOL_VERSIONS else "2024-11-05"
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": negotiated_ver,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "organon", "version": __version__},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        tools = list(MCP_TOOLS)
        if proxy is not None:
            tools.extend(proxy.tools_spec())
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": tools}}

    if method == "tools/call":
        tool_name = params.get("name")
        raw_args = params.get("arguments")
        if raw_args is not None and not isinstance(raw_args, dict):
            raise TypeError("'arguments' must be a JSON object")
        args = raw_args or {}
        root = args.get("root")

        if proxy is not None and tool_name == "mcp_tools":
            text, is_err = proxy.tool_mcp_tools(args)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": text}], "isError": is_err},
            }
        if proxy is not None and tool_name == "mcp_call":
            return {"jsonrpc": "2.0", "id": req_id, "result": proxy.tool_mcp_call_result(args)}

        if tool_name == "organon_tree":
            ov = tree.overview(root=root)
            iso_tag = " [probe-isolated DB]" if ov.get("probe_isolated") else ""
            lines = [
                f"Organon Context Tree ({ov['root']}) — {ov['total_leaves']} leaves, "
                f"{ov['mounts']} mount(s), {ov['synapse_edges']} persisted synapses{iso_tag}"
            ]
            for br, cnt in ov["branches"].items():  # type: ignore[union-attr]
                lines.append(f"- `{br}://` : {cnt} leaves")
            for mc in ov.get("mount_contexts") or []:  # type: ignore[union-attr]
                if lines[-1].startswith("- `") and "Mount contexts:" not in lines:
                    lines.append("Mount contexts:")
                lines.append(f"- `{mc['branch']}://mount/{mc['alias']}/` [{mc['scope']}] — {mc['context']}")
            text = "\n".join(lines)
        elif tool_name == "organon_search":
            q = str(args.get("query") or "")
            raw_queries = args.get("queries")
            queries = [str(x) for x in raw_queries] if isinstance(raw_queries, list) else None
            br = args.get("branch")
            limit = int(args.get("limit") or 8)
            mode = str(args.get("mode") or "retrieval")
            expand_hops = int(args["expand_hops"]) if args.get("expand_hops") is not None else 1
            raw_tags = args.get("tags")
            tags = [str(t) for t in raw_tags] if isinstance(raw_tags, list) else None
            path_prefix = str(args["path_prefix"]) if args.get("path_prefix") else None
            since_days = float(args["since_days"]) if args.get("since_days") is not None else None
            hits = tree.search(
                q,
                branch=br,
                root=root,
                limit=limit,
                mode=mode,
                tags=tags,
                path_prefix=path_prefix,
                since_days=since_days,
                queries=queries,
            )
            has_filters = bool(tags or path_prefix or (since_days is not None) or mode == "qa" or queries)
            text = render_enriched_mcp_search(
                tree,
                hits,
                query=q,
                queries=queries,
                branch=br,
                root=root,
                limit=limit,
                mode=mode,
                has_filters=has_filters,
                expand_hops=expand_hops,
            )
        elif tool_name == "organon_activate":
            sid = str(args.get("session_id") or "mcp")
            offset = int(args.get("offset") or 1)
            outline = bool(args.get("outline"))
            raw_uris = args.get("uris")
            if isinstance(raw_uris, list) and raw_uris:
                uri_list = [str(u) for u in raw_uris if str(u or "").strip()]
                if args.get("uri"):
                    single = str(args.get("uri")).strip()
                    if single and single not in uri_list:
                        uri_list.insert(0, single)
                _, text, _ = tree.activate_batch(uri_list, root=root, session_id=sid, offset=offset, outline=outline)
            else:
                _, text, _ = tree.activate(str(args.get("uri") or ""), root=root, session_id=sid, offset=offset, outline=outline)
        elif tool_name == "organon_synapses":
            uri = args.get("uri")
            connect_to = args.get("connect_to")
            edge_kind = str(args.get("kind") or "explicit")
            relation = str(args.get("relation") or "").strip().lower()
            do_disconnect = bool(args.get("disconnect"))
            do_promote = bool(args.get("promote"))
            do_list_staged = bool(args.get("list_staged"))
            reason = str(args.get("reason") or "explicit synapse")
            guard = str(args.get("guard") or "")
            syn = tree.synapses_for_root(root)
            if do_list_staged:
                staged = syn.list_candidate_antibodies()
                lines = [f"Staged candidate antibodies ({len(staged)}):"]
                for e in staged:
                    lines.append(f"- `{e.source_uri}` -> `{e.target_uri}` ({e.reason})")
                if not staged:
                    lines.append("_(None)_")
                text = "\n".join(lines)
            elif uri and connect_to:
                if do_disconnect:
                    removed = syn.disconnect(str(uri), str(connect_to))
                    text = f"Disconnected `{uri}` <-> `{connect_to}` (removed {removed} edge(s))"
                elif do_promote:
                    promoted = syn.promote_antibody(str(uri), str(connect_to))
                    text = (
                        f"Promoted staged candidate antibody to active: `{uri}` -> `{connect_to}`"
                        if promoted
                        else f"No pending staged candidate antibody found for `{uri}` -> `{connect_to}`."
                    )
                elif edge_kind == "candidate_antibody":
                    syn.add_antibody(str(uri), str(connect_to), hazard=reason, guard=guard, staging=True, relation=relation)
                    text = f"Staged candidate antibody (pending review): `{uri}` -> `{connect_to}` ({reason})"
                elif edge_kind == "antibody":
                    syn.add_antibody(str(uri), str(connect_to), hazard=reason, guard=guard, relation=relation)
                    text = f"Registered immune antibody: `{uri}` -> `{connect_to}` ({reason})"
                else:
                    syn.connect(str(uri), str(connect_to), reason=reason, relation=relation)
                    rel_tag = f" [{relation}]" if relation else ""
                    text = f"Wired synapse{rel_tag}: `{uri}` <-> `{connect_to}` ({reason})"
            elif uri:
                edges = syn.spread(str(uri), known_leaves=tree.all_known_leaves(root), top_k=10)
                lines = [f"Synapses for `{uri}` ({len(edges)}):"]
                for e in edges:
                    rel_tag = f"[{e.relation}] " if getattr(e, "relation", "") else ""
                    lines.append(f"- `{e.target_uri}` (weight={e.weight:.2f}, {e.kind}: {rel_tag}{e.reason})")
                text = "\n".join(lines)
            else:
                ov = tree.overview(root=root)
                text = f"Total persisted synapse edges: {ov['synapse_edges']}"
        elif tool_name == "organon_role":
            role_name = args.get("role")
            r = tree.resolve_root(root)
            if not role_name:
                roles = load_roles(r)
                lines = [f"Organon Social Roles ({len(roles)}):"]
                for name, prof in roles.items():
                    lines.append(f"- `{name}` [{prof.authority}] {prof.title} — {prof.separation_of_powers}")
                text = "\n".join(lines)
            else:
                brief = render_role_brief(tree, str(role_name), root=r)
                text = brief if brief is not None else f"Error: unknown role '{role_name}'."
        elif tool_name == "organon_prune":
            min_w = float(args.get("min_weight") if args.get("min_weight") is not None else 0.15)
            sess_pref = str(args["session"]) if args.get("session") else None
            stats = tree.prune_with_context(
                min_weight=min_w,
                session_prefix=sess_pref,
                prune_orphans=bool(args.get("prune_orphans")),
                root=root,
            )
            text = (
                f"Sleep consolidation complete: auto_promoted={stats.get('auto_promoted', 0)}, "
                f"pruned_synapses={stats['pruned_synapses']} (orphans={stats['pruned_orphans']}), "
                f"pruned_activations={stats['pruned_activations']}, remaining={stats['remaining_synapses']}"
            )
        elif tool_name == "organon_distill":
            text = render_distill_report(tree, root=root)
        else:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {tool_name}"}}

        return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": text}]}}

    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Unsupported method: {method}"}}


def serve_stdio(
    tree: Optional[OrganonTree] = None,
    with_proxy: Optional[bool] = None,
    proxy_config: Optional[str] = None,
) -> None:
    configure_utf8_stdio()
    engine = tree or OrganonTree()
    proxy = build_optional_proxy(with_proxy=with_proxy, proxy_config=proxy_config, home=engine.home, synapses=engine.synapses)
    try:
        while True:
            line = sys.stdin.readline()
            if not line:
                break
            line = line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(req, dict):
                continue
            req_id = req.get("id")
            try:
                resp = handle_rpc_request(req, engine, proxy=proxy)
            except (ValueError, TypeError) as exc:
                print(f"[organon] invalid params: {exc}", file=sys.stderr)
                resp = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": f"Invalid params: {exc}"}} if req_id is not None else None
            except Exception as exc:
                print(f"[organon] internal error: {exc}", file=sys.stderr)
                resp = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": f"Internal error: {exc}"}} if req_id is not None else None
            if resp is not None:
                try:
                    sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                    sys.stdout.flush()
                except BrokenPipeError:
                    break
    finally:
        if proxy is not None:
            proxy.close()

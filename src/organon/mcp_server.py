"""Zero-dependency JSON-RPC 2.0 stdio MCP server for Organon (with optional single-entry MCP proxy)."""

from __future__ import annotations

import json
import os
import pathlib
import sys
from typing import Any, Dict, Optional

from . import __version__
from .distill import render_distill_report
from .mcp_proxy.config import ConfigError, USER_CONFIG_PATHS, load_config, resolve_config_path
from .mcp_proxy.rpc import PROTOCOL_VERSIONS
from .mcp_proxy.server import MetaServer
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
        "description": "L1 sparse search across all 5 branches (skill, doc, rule, mcp, memory) or one specific branch. Returns matching leaf URIs and 1-line summaries.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search keywords or phrase (English or Chinese)."},
                "branch": {
                    "type": "string",
                    "enum": ["skill", "doc", "rule", "mcp", "memory"],
                    "description": "Optional branch filter.",
                },
                "root": {"type": "string", "description": "Optional repository root path."},
                "limit": {"type": "integer", "description": "Maximum results (default 8)."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "organon_activate",
        "description": "L2 activate a leaf by URI (e.g. skill://..., doc://...#heading, doc://mount/<alias>/..., rule://..., mcp://..., memory://...), fire Hebbian co-activation, and return content plus lateral synapses & immune antibodies.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "uri": {"type": "string", "description": "Leaf URI returned by organon_search or a synapse."},
                "root": {"type": "string", "description": "Optional repository root path."},
                "session_id": {"type": "string", "description": "Session key for Hebbian co-activation (default 'mcp')."},
                "offset": {"type": "integer", "description": "Optional 1-based starting line offset for paginated leaves (default 1)."},
            },
            "required": ["uri"],
        },
    },
    {
        "name": "organon_synapses",
        "description": "Inspect lateral synapses for a leaf URI, wire an explicit/antibody edge, or disconnect an existing edge.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "uri": {"type": "string", "description": "Source leaf URI."},
                "connect_to": {"type": "string", "description": "Optional target leaf URI to wire or disconnect."},
                "kind": {"type": "string", "enum": ["explicit", "antibody"], "description": "Edge kind when wiring (default explicit)."},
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
    return MetaServer(specs, reload=lambda: load_config(resolved))


def handle_rpc_request(
    req: Dict[str, Any],
    tree: OrganonTree,
    proxy: Optional[MetaServer] = None,
) -> Optional[Dict[str, Any]]:
    req_id = req.get("id")
    method = req.get("method")
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if req_id is None:
        return None

    params = req.get("params") or {}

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
        args = params.get("arguments") or {}
        root = args.get("root")

        if proxy is not None and tool_name == "mcp_tools":
            text, is_err = proxy.tool_mcp_tools(args)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": text}], "isError": is_err},
            }
        if proxy is not None and tool_name == "mcp_call":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": proxy.tool_mcp_call_result(args),
            }

        if tool_name == "organon_tree":
            ov = tree.overview(root=root)
            iso_tag = " [probe-isolated DB]" if ov.get("probe_isolated") else ""
            lines = [
                f"Organon Context Tree ({ov['root']}) — {ov['total_leaves']} leaves, "
                f"{ov['mounts']} mount(s), {ov['synapse_edges']} persisted synapses{iso_tag}"
            ]
            for br, cnt in ov["branches"].items():  # type: ignore[union-attr]
                lines.append(f"- `{br}://` : {cnt} leaves")
            text = "\n".join(lines)
        elif tool_name == "organon_search":
            q = str(args.get("query") or "")
            br = args.get("branch")
            limit = int(args.get("limit") or 8)
            hits = tree.search(q, branch=br, root=root, limit=limit)
            lines = [f"Found {len(hits)} leaf(s) matching '{q}':"]
            for score, node in hits:
                lines.append(f"- [{score}] `{node.uri}` — {node.title}: {node.summary}")
            text = "\n".join(lines)
        elif tool_name == "organon_activate":
            uri = str(args.get("uri") or "")
            sid = str(args.get("session_id") or "mcp")
            offset = int(args.get("offset") or 1)
            _, rendered, _ = tree.activate(uri, root=root, session_id=sid, offset=offset)
            text = rendered
        elif tool_name == "organon_synapses":
            uri = args.get("uri")
            connect_to = args.get("connect_to")
            edge_kind = str(args.get("kind") or "explicit")
            do_disconnect = bool(args.get("disconnect"))
            reason = str(args.get("reason") or "explicit synapse")
            guard = str(args.get("guard") or "")
            syn = tree.synapses_for_root(root)
            if uri and connect_to:
                if do_disconnect:
                    removed = syn.disconnect(str(uri), str(connect_to))
                    text = f"Disconnected `{uri}` <-> `{connect_to}` (removed {removed} edge(s))"
                elif edge_kind == "antibody":
                    syn.add_antibody(str(uri), str(connect_to), hazard=reason, guard=guard)
                    text = f"Registered immune antibody: `{uri}` -> `{connect_to}` ({reason})"
                else:
                    syn.connect(str(uri), str(connect_to), reason=reason)
                    text = f"Wired bidirectional synapse: `{uri}` <-> `{connect_to}` ({reason})"
            elif uri:
                edges = syn.spread(str(uri), known_leaves=tree.all_known_leaves(root), top_k=10)
                lines = [f"Synapses for `{uri}` ({len(edges)}):"]
                for e in edges:
                    lines.append(f"- `{e.target_uri}` (weight={e.weight:.2f}, {e.kind}: {e.reason})")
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
            do_orphans = bool(args.get("prune_orphans"))
            stats = tree.prune_with_context(
                min_weight=min_w,
                session_prefix=sess_pref,
                prune_orphans=do_orphans,
                root=root,
            )
            text = (
                f"Sleep consolidation complete: auto_promoted={stats.get('auto_promoted', 0)}, "
                f"pruned_synapses={stats['pruned_synapses']} "
                f"(orphans={stats['pruned_orphans']}), "
                f"pruned_activations={stats['pruned_activations']}, remaining={stats['remaining_synapses']}"
            )
        elif tool_name == "organon_distill":
            text = render_distill_report(tree, root=root)
        else:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {tool_name}"},
            }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"content": [{"type": "text", "text": text}]},
        }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Unsupported method: {method}"},
    }


def serve_stdio(
    tree: Optional[OrganonTree] = None,
    with_proxy: Optional[bool] = None,
    proxy_config: Optional[str] = None,
) -> None:
    engine = tree or OrganonTree()
    proxy = build_optional_proxy(with_proxy=with_proxy, proxy_config=proxy_config, home=engine.home)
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
            resp = handle_rpc_request(req, engine, proxy=proxy)
            if resp is not None:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()
    finally:
        if proxy is not None:
            proxy.close()

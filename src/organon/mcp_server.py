"""Zero-dependency JSON-RPC 2.0 stdio MCP server for Organon."""

from __future__ import annotations

import json
import sys
from typing import Any, Dict, Optional

from . import __version__
from .distill import render_distill_report
from .roles import load_roles, render_role_brief
from .tree import OrganonTree

MCP_TOOLS = [
    {
        "name": "organon_tree",
        "description": "L0 cortical tree overview: inspect branch leaf counts (skill/doc/rule/mcp/memory) and lateral synapse count.",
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
        "description": "L2 activate a leaf by URI (e.g. skill://..., doc://...#heading, rule://..., mcp://..., memory://bootstrap), fire Hebbian co-activation, and return content plus lateral synapses & immune antibodies.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "uri": {"type": "string", "description": "Leaf URI returned by organon_search or a synapse."},
                "root": {"type": "string", "description": "Optional repository root path."},
                "session_id": {"type": "string", "description": "Session key for Hebbian co-activation (default 'mcp')."},
            },
            "required": ["uri"],
        },
    },
    {
        "name": "organon_synapses",
        "description": "Inspect lateral synapses for a leaf URI, or wire an explicit/antibody edge between two leaves.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "uri": {"type": "string", "description": "Source leaf URI."},
                "connect_to": {"type": "string", "description": "Optional target leaf URI to wire."},
                "kind": {"type": "string", "enum": ["explicit", "antibody"], "description": "Edge kind when wiring (default explicit)."},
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
        "description": "Human-body sleep consolidation: prune decayed weak Hebbian synapses while preserving immune antibodies.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "min_weight": {"type": "number", "description": "Minimum decayed weight to keep (default 0.15)."},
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


def handle_rpc_request(req: Dict[str, Any], tree: OrganonTree) -> Optional[Dict[str, Any]]:
    req_id = req.get("id")
    if req_id is None:
        return None

    method = req.get("method")
    params = req.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "organon", "version": __version__},
            },
        }

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}}

    if method == "tools/call":
        tool_name = params.get("name")
        args = params.get("arguments") or {}
        root = args.get("root")

        if tool_name == "organon_tree":
            ov = tree.overview(root=root)
            lines = [f"Organon Context Tree ({ov['root']}) — {ov['total_leaves']} leaves, {ov['synapse_edges']} persisted synapses"]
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
            _, rendered, _ = tree.activate(uri, root=root, session_id=sid)
            text = rendered
        elif tool_name == "organon_synapses":
            uri = args.get("uri")
            connect_to = args.get("connect_to")
            edge_kind = str(args.get("kind") or "explicit")
            reason = str(args.get("reason") or "explicit synapse")
            guard = str(args.get("guard") or "")
            if uri and connect_to:
                if edge_kind == "antibody":
                    tree.synapses.add_antibody(str(uri), str(connect_to), hazard=reason, guard=guard)
                    text = f"Registered immune antibody: `{uri}` -> `{connect_to}` ({reason})"
                else:
                    tree.synapses.connect(str(uri), str(connect_to), reason=reason)
                    text = f"Wired bidirectional synapse: `{uri}` <-> `{connect_to}` ({reason})"
            elif uri:
                edges = tree.synapses.spread(str(uri), known_leaves=tree.all_known_leaves(root), top_k=10)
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
            stats = tree.synapses.prune(min_weight=min_w)
            text = (
                f"Sleep consolidation complete: pruned_synapses={stats['pruned_synapses']}, "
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


def serve_stdio(tree: Optional[OrganonTree] = None) -> None:
    engine = tree or OrganonTree()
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
        resp = handle_rpc_request(req, engine)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()

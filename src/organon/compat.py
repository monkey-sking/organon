"""Backward-compatible CLI & stdio MCP entrypoints for `skill-meta` and `docs-meta`."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, List, Optional

from . import __version__
from .tree import OrganonTree

SKILL_MCP_TOOLS = [
    {
        "name": "skill_search",
        "description": "Search local Agent Skills catalog by natural language keywords or task description.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Keywords or task description."},
                "limit": {"type": "integer", "description": "Maximum results (default 8)."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "skill_load",
        "description": "Load full instructions of a specific Agent Skill on demand (with Organon synapses & immune antibodies).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Exact skill name."},
            },
            "required": ["name"],
        },
    },
    {
        "name": "skill_list",
        "description": "List all registered agent skills with concise one-line descriptions.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "Optional substring filter."},
            },
        },
    },
]

DOCS_MCP_TOOLS = [
    {
        "name": "docs_list",
        "description": "List active Markdown documents under a repository (excludes Archive / 05-归档 by default).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "root": {"type": "string"},
                "folder": {"type": "string"},
            },
        },
    },
    {
        "name": "docs_search",
        "description": "Search active repository Markdown docs by heading & keyword/phrase.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "root": {"type": "string"},
                "limit": {"type": "integer"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "docs_section",
        "description": "Read a single heading section or bounded line range from a repository Markdown doc.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "heading": {"type": "string"},
                "root": {"type": "string"},
            },
            "required": ["path"],
        },
    },
]


def _serve_compat_mcp(server_name: str, tools: List[Dict[str, Any]], handler: Any) -> None:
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
        if req_id is None:
            continue
        method = req.get("method")
        params = req.get("params") or {}
        if method == "initialize":
            resp: Dict[str, Any] = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": server_name, "version": __version__},
                },
            }
        elif method == "tools/list":
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {"tools": tools}}
        elif method == "tools/call":
            tool_name = str(params.get("name") or "")
            args = params.get("arguments") or {}
            text = handler(tool_name, args)
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": text}]},
            }
        else:
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Unsupported method: {method}"},
            }
        sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def skill_meta_main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="skill-meta", description="Unified Skill Lazy Loading (powered by Organon)")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command")

    p_list = sub.add_parser("list", help="List discovered skills")
    p_list.add_argument("--json", action="store_true")

    p_search = sub.add_parser("search", help="Search skills by query")
    p_search.add_argument("query")
    p_search.add_argument("--limit", type=int, default=8)

    p_show = sub.add_parser("show", help="Show full content of a skill")
    p_show.add_argument("name")

    sub.add_parser("serve", help="Run stdio MCP server")
    args = parser.parse_args(argv)

    tree = OrganonTree()

    def _handle_mcp(tool_name: str, t_args: Dict[str, Any]) -> str:
        if tool_name == "skill_search":
            q = str(t_args.get("query") or "")
            lim = int(t_args.get("limit") or 8)
            hits = tree.search(q, branch="skill", limit=lim)
            lines = [f"Found {len(hits)} skills matching '{q}':\n"]
            for _, node in hits:
                lines.append(f"- **{node.title}**: {node.summary}")
            return "\n".join(lines)
        if tool_name == "skill_load":
            name = str(t_args.get("name") or "")
            _, rendered, _ = tree.activate(f"skill://{name}", session_id="skill-meta")
            return rendered
        if tool_name == "skill_list":
            pat = str(t_args.get("pattern") or "").lower()
            leaves = tree.providers["skill"].list_leaves(None)  # type: ignore[attr-defined]
            matched = [lf for lf in leaves if not pat or pat in lf.title.lower() or pat in lf.summary.lower()]
            lines = [f"Total {len(matched)} skills available:\n"]
            for lf in matched:
                lines.append(f"- `{lf.title}`: {lf.summary[:100]}")
            return "\n".join(lines)
        return f"Error: unknown tool '{tool_name}'."

    if args.command == "serve":
        _serve_compat_mcp("skill-meta", SKILL_MCP_TOOLS, _handle_mcp)
        return 0
    if args.command == "list":
        leaves = tree.providers["skill"].list_leaves(None)  # type: ignore[attr-defined]
        if args.json:
            print(json.dumps({lf.title: {"description": lf.summary, "path": lf.path} for lf in leaves}, ensure_ascii=False, indent=2))
        else:
            print(f"Unified Skills Catalog ({len(leaves)} skills found):")
            for lf in leaves:
                print(f"  • {lf.title:<30} {lf.summary[:70]}")
        return 0
    if args.command == "search":
        hits = tree.search(args.query, branch="skill", limit=args.limit)
        print(f"Matched {len(hits)} skills for '{args.query}':\n")
        for _, node in hits:
            print(f"- {node.title}\n    {node.summary}\n")
        return 0
    if args.command == "show":
        node, rendered, _ = tree.activate(f"skill://{args.name}", session_id="skill-meta-cli")
        if node is None:
            print(rendered, file=sys.stderr)
            return 1
        print(rendered)
        return 0

    parser.print_help()
    return 0


def docs_meta_main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="docs-meta", description="Section-level lazy doc reader (powered by Organon)")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command")

    p_list = sub.add_parser("list")
    p_list.add_argument("--root")
    p_list.add_argument("--folder")

    p_search = sub.add_parser("search")
    p_search.add_argument("query")
    p_search.add_argument("--root")
    p_search.add_argument("--limit", type=int, default=8)

    p_sec = sub.add_parser("section")
    p_sec.add_argument("path")
    p_sec.add_argument("--heading")
    p_sec.add_argument("--root")

    sub.add_parser("serve")
    args = parser.parse_args(argv)

    tree = OrganonTree()

    def _handle_mcp(tool_name: str, t_args: Dict[str, Any]) -> str:
        r = tree.resolve_root(t_args.get("root"))
        if tool_name == "docs_list":
            folder = str(t_args.get("folder") or "").strip().strip("/").lower()
            leaves = tree.providers["doc"].list_leaves(r)  # type: ignore[attr-defined]
            if folder:
                leaves = [lf for lf in leaves if (lf.path or "").lower().startswith(folder)]
            return "\n".join([f"Active docs under {r} ({len(leaves)} files):"] + [f"- `{lf.path}` — {lf.title}" for lf in leaves])
        if tool_name == "docs_search":
            q = str(t_args.get("query") or "")
            lim = int(t_args.get("limit") or 8)
            hits = tree.search(q, branch="doc", root=r, limit=lim)
            lines = [f"Found {len(hits)} section(s) matching '{q}' under {r}:"]
            for score, node in hits:
                lines.append(f"- [{score}] `{node.uri}`\n  {node.summary}")
            return "\n".join(lines)
        if tool_name == "docs_section":
            rel = str(t_args.get("path") or "")
            hd = t_args.get("heading")
            uri = f"doc://{rel}#{hd}" if hd else f"doc://{rel}"
            _, rendered, _ = tree.activate(uri, root=r, session_id="docs-meta")
            return rendered
        return f"Error: unknown tool '{tool_name}'."

    if args.command == "serve":
        _serve_compat_mcp("docs-meta", DOCS_MCP_TOOLS, _handle_mcp)
        return 0
    if args.command == "list":
        r = tree.resolve_root(args.root)
        leaves = tree.providers["doc"].list_leaves(r)  # type: ignore[attr-defined]
        folder = (args.folder or "").strip().strip("/").lower()
        if folder:
            leaves = [lf for lf in leaves if (lf.path or "").lower().startswith(folder)]
        print(f"Active docs under {r} ({len(leaves)} files):")
        for lf in leaves:
            print(f"  - {lf.path} | {lf.title}")
        return 0
    if args.command == "search":
        r = tree.resolve_root(args.root)
        hits = tree.search(args.query, branch="doc", root=r, limit=args.limit)
        print(f"Matched {len(hits)} section(s) for '{args.query}':")
        for score, node in hits:
            print(f"  [{score:3d}] {node.uri}\n        {node.summary}")
        return 0
    if args.command == "section":
        r = tree.resolve_root(args.root)
        uri = f"doc://{args.path}#{args.heading}" if args.heading else f"doc://{args.path}"
        node, rendered, _ = tree.activate(uri, root=r, session_id="docs-meta-cli")
        if node is None:
            print(rendered, file=sys.stderr)
            return 1
        print(rendered)
        return 0

    parser.print_help()
    return 0

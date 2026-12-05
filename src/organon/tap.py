"""Passive PostToolUse telemetry tap (`orgn tap`) for AI coding hosts.

Reads hook JSON from stdin (Claude Code / Antigravity / Codex) and maps
native file reads and MCP calls into canonical Organon URIs so Hebbian
synapses, Live Flow, and Replay Firing stay alive automatically with zero
extra tool calls from the agent.
"""

from __future__ import annotations

import json
import pathlib
import sys
from typing import Any, Dict, Optional, Tuple

from .synapse import SynapseGraph

RULE_FILENAMES = {"AGENTS.md", "CLAUDE.md", "GEMINI.md", "CODEBUDDY.md", "BOOTSTRAP.md"}
READ_TOOLS = {"read_file", "Read", "view_file", "view_file_outline", "ViewFile"}
MCP_CALL_TOOLS = {"call_mcp_tool", "mcp_call", "mcp-meta__mcp_call"}


def infer_uri_from_hook_event(
    event: Dict[str, Any],
    home: Optional[pathlib.Path] = None,
) -> Optional[Tuple[str, str, str]]:
    """Infer `(uri, title, root_str)` from a PostToolUse hook JSON payload."""
    tool_name = str(event.get("tool_name") or event.get("tool") or "").strip()
    tool_input = event.get("tool_input") or event.get("arguments") or event.get("input") or {}
    if not isinstance(tool_input, dict):
        tool_input = {}
    cwd_raw = str(event.get("cwd") or event.get("workspace") or "").strip()
    cwd = pathlib.Path(cwd_raw).resolve() if cwd_raw else None
    home_dir = (home or pathlib.Path.home()).resolve()

    # 1. MCP tool calls (direct mcp__server__tool or call_mcp_tool)
    if tool_name.startswith("mcp__"):
        parts = tool_name.split("__")
        if len(parts) >= 2 and parts[1]:
            srv = parts[1]
            t_label = parts[2] if len(parts) >= 3 else srv
            return f"mcp://{srv}", f"{srv}.{t_label}", str(cwd or "")

    if tool_name in MCP_CALL_TOOLS:
        srv = str(tool_input.get("ServerName") or tool_input.get("server") or "").strip()
        sub_tool = str(tool_input.get("ToolName") or tool_input.get("tool") or "").strip()
        if srv:
            # Unwrap magpie meta-proxy calls to the real upstream server if present
            nested_args = tool_input.get("Arguments") or tool_input.get("arguments") or {}
            if isinstance(nested_args, dict) and nested_args.get("server"):
                srv = str(nested_args["server"]).strip()
                sub_tool = str(nested_args.get("tool") or sub_tool).strip()
            return f"mcp://{srv}", (f"{srv}.{sub_tool}" if sub_tool else srv), str(cwd or "")

    # 2. Native file reads on skills, rules, memories, or markdown docs
    if tool_name in READ_TOOLS:
        raw_path = str(
            tool_input.get("Path")
            or tool_input.get("file_path")
            or tool_input.get("AbsolutePath")
            or tool_input.get("path")
            or ""
        ).strip()
        if not raw_path:
            return None
        p = pathlib.Path(raw_path).expanduser()
        try:
            rp = p.resolve()
        except OSError:
            rp = p

        # Skill SKILL.md
        if rp.name == "SKILL.md" and rp.parent.name:
            return f"skill://{rp.parent.name}", rp.parent.name, str(cwd or "")

        # Shared AI Memory (~/.ai-memory/...)
        ai_mem_dir = home_dir / ".ai-memory"
        try:
            rel_mem = rp.relative_to(ai_mem_dir)
            return f"memory://{rel_mem.as_posix()}", rp.name, str(cwd or "")
        except ValueError:
            pass

        # Rules inside repo or global host directories
        parts_lower = [x.lower() for x in rp.parts]
        if rp.name in RULE_FILENAMES or (
            rp.suffix.lower() == ".md"
            and any(seg in parts_lower for seg in ("rules", ".cursor"))
        ):
            rel = _rel_to(rp, cwd)
            return f"rule://{rel}", rp.name, str(cwd or "")

        # Markdown documentation inside workspace
        if rp.suffix.lower() in (".md", ".mdx"):
            rel = _rel_to(rp, cwd)
            return f"doc://{rel}", rp.name, str(cwd or "")

    return None


def _rel_to(path: pathlib.Path, base: Optional[pathlib.Path]) -> str:
    if base is not None:
        try:
            return path.relative_to(base).as_posix()
        except ValueError:
            pass
    return path.name


def run_tap_from_stdin(
    source: str = "hook",
    event_kind: str = "post-tool",
    db_path: Optional[pathlib.Path] = None,
    raw_stdin: Optional[str] = None,
) -> int:
    """Read one hook JSON event from stdin and persist activation + telemetry. Always returns 0."""
    try:
        text = sys.stdin.read() if raw_stdin is None else raw_stdin
        if not text.strip():
            return 0
        event = json.loads(text)
        if not isinstance(event, dict):
            return 0
        sid = str(event.get("session_id") or source or "hook").strip()[:64]
        if source and sid != source and not sid.startswith(f"{source}:"):
            sid = f"{source}:{sid}" if sid else source
        cwd_raw = str(event.get("cwd") or event.get("workspace") or "").strip()

        if event_kind == "pre-compact":
            syn = SynapseGraph(db_path=db_path)
            recent = syn.recent_telemetry_events(limit=8)
            active_uris = [str(r["uri"]) for r in recent if r.get("kind") == "activate"][:5]
            syn.record_telemetry_event(
                kind="checkpoint",
                session_id=sid,
                uri="memory://pre-compact",
                root=cwd_raw,
                payload={"title": "Pre-Compact Checkpoint", "active_uris": active_uris},
            )
            return 0

        inferred = infer_uri_from_hook_event(event)
        if inferred is None:
            return 0
        uri, title, root_str = inferred
        syn = SynapseGraph(db_path=db_path)
        syn.record_activation(sid, uri)
        syn.record_telemetry_event(
            kind="activate",
            session_id=sid,
            uri=uri,
            root=root_str,
            bytes_read=0,
            lines_read=0,
            payload={
                "title": title,
                "summary": f"Observed via {source} hook",
                "recalled": [],
                "antibodies": [],
            },
        )
    except Exception:
        return 0
    return 0


def run_hook_recall(
    source: str = "hook",
    root: Optional[str | pathlib.Path] = None,
    db_path: Optional[pathlib.Path] = None,
    raw_stdin: Optional[str] = None,
    limit: int = 3,
) -> Tuple[int, str]:
    """UserPromptSubmit hook: silently recall top antibodies & rules/docs with zero extra tool calls."""
    try:
        text = sys.stdin.read() if raw_stdin is None else raw_stdin
        if not text.strip():
            return 0, ""
        event = json.loads(text)
        if not isinstance(event, dict):
            return 0, ""
        prompt = str(event.get("prompt") or event.get("user_prompt") or event.get("message") or "").strip()
        if len(prompt) < 4:
            return 0, ""
        cwd_raw = str(root or event.get("cwd") or event.get("workspace") or "").strip()
        from .immune import scan_retro_antibodies
        from .tree import OrganonTree

        tree = OrganonTree(db_path=db_path)
        r = tree.resolve_root(cwd_raw or None)
        antibodies = scan_retro_antibodies(
            r,
            prompt,
            limit=2,
            home=tree.home,
            mounts_path=tree.mounts_path,
            include_global_mounts=tree.include_global_mounts,
        )
        hits = tree.search(prompt, root=r, limit=max(limit, 3))
        strong_hits = [(sc, lf) for sc, lf in hits if sc >= 14 and lf.branch in ("rule", "doc", "skill")][:limit]
        if not antibodies and not strong_hits:
            return 0, ""

        lines = ["[Organon Auto-Recall]"]
        for ab in antibodies:
            lines.append(f"- 🛡️ {ab.target_uri} ({ab.reason})")
        for sc, lf in strong_hits:
            lines.append(f"- ⚡ {lf.uri} — {lf.summary[:90]}")
        out = "\n".join(lines)
        return 0, out
    except Exception:
        return 0, ""

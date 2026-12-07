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

from .mounts import load_mounts
from .synapse import SynapseGraph

RULE_FILENAMES = {"AGENTS.md", "CLAUDE.md", "GEMINI.md", "CODEBUDDY.md", "BOOTSTRAP.md"}
FILE_TOOLS = {
    "read_file",
    "Read",
    "view_file",
    "view_file_outline",
    "ViewFile",
    "edit_file",
    "Edit",
    "write_file",
    "Write",
    "replace_file_content",
    "multi_replace_file_content",
    "write_to_file",
}
MCP_CALL_TOOLS = {"call_mcp_tool", "mcp_call", "mcp-meta__mcp_call"}


def _extract_tool_and_input(event: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    """Extract `(tool_name, tool_input)` across Antigravity (`toolCall`) and Claude (`tool_name`) schemas."""
    tool_call = event.get("toolCall") if isinstance(event.get("toolCall"), dict) else {}
    tool_name = str(
        tool_call.get("name") or event.get("tool_name") or event.get("tool") or ""
    ).strip()
    tool_input = (
        tool_call.get("args")
        if isinstance(tool_call.get("args"), dict)
        else (event.get("tool_input") or event.get("arguments") or event.get("input") or {})
    )
    if not isinstance(tool_input, dict):
        tool_input = {}
    return tool_name, tool_input


def _extract_cwd(event: Dict[str, Any]) -> str:
    ws_paths = event.get("workspacePaths")
    ws_first = str(ws_paths[0]).strip() if isinstance(ws_paths, list) and ws_paths else ""
    return str(event.get("cwd") or event.get("workspace") or ws_first or "").strip()


def _extract_session_id(event: Dict[str, Any], source: str) -> str:
    sid = str(event.get("conversationId") or event.get("session_id") or source or "hook").strip()[:64]
    if source and sid != source and not sid.startswith(f"{source}:"):
        sid = f"{source}:{sid}" if sid else source
    return sid


def _canonical_global_rule_uri(rp: pathlib.Path, home_dir: pathlib.Path) -> Optional[str]:
    direct_map = (
        ("global/GEMINI.md", home_dir / ".gemini" / "GEMINI.md"),
        ("global/CLAUDE.md", home_dir / ".claude" / "CLAUDE.md"),
        ("global/codex/AGENTS.md", home_dir / ".codex" / "AGENTS.md"),
        ("global/CODEBUDDY.md", home_dir / ".codebuddy" / "CODEBUDDY.md"),
        ("global/dsh/AGENTS.md", home_dir / ".dsh" / "AGENTS.md"),
        ("global/opencode/AGENTS.md", home_dir / ".config" / "opencode" / "AGENTS.md"),
    )
    for rel_key, candidate in direct_map:
        try:
            if rp == candidate.resolve():
                return f"rule://{rel_key}"
        except OSError:
            if rp == candidate:
                return f"rule://{rel_key}"
    dir_map = (
        ("global/gemini-rules", home_dir / ".gemini" / "config" / "rules"),
        ("global/claude-rules", home_dir / ".claude" / "rules"),
        ("global/cursor-rules", home_dir / ".cursor" / "rules"),
    )
    for prefix, folder in dir_map:
        try:
            rel = rp.relative_to(folder.resolve()).as_posix()
            return f"rule://{prefix}/{rel}"
        except (OSError, ValueError):
            pass
    return None


def _canonical_mount_uri(
    rp: pathlib.Path,
    cwd: Optional[pathlib.Path],
    home_dir: pathlib.Path,
) -> Optional[str]:
    try:
        mounts = load_mounts(root=cwd, home=home_dir, include_global=True)
    except Exception:
        return None
    for m in mounts:
        try:
            m_resolved = m.path.resolve()
        except OSError:
            m_resolved = m.path
        branch = "doc" if m.branch == "retro" else m.branch
        if rp == m_resolved:
            return f"{branch}://mount/{m.alias}/{rp.name}"
        try:
            sub_rel = rp.relative_to(m_resolved).as_posix()
            return f"{branch}://mount/{m.alias}/{sub_rel}"
        except ValueError:
            continue
    return None


def infer_uri_from_hook_event(
    event: Dict[str, Any],
    home: Optional[pathlib.Path] = None,
) -> Optional[Tuple[str, str, str]]:
    """Infer `(uri, title, root_str)` from a PostToolUse hook JSON payload."""
    tool_name, tool_input = _extract_tool_and_input(event)
    cwd_raw = _extract_cwd(event)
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
            # Unwrap organon/magpie meta-proxy calls to the real upstream server if present
            nested_args = tool_input.get("Arguments") or tool_input.get("arguments") or {}
            if isinstance(nested_args, dict) and nested_args.get("server"):
                srv = str(nested_args["server"]).strip()
                sub_tool = str(nested_args.get("tool") or sub_tool).strip()
            elif srv in ("magpie", "organon", "mcp-meta") and "__" in sub_tool:
                prefix, rest = sub_tool.split("__", 1)
                if prefix and prefix not in ("mcp-meta", "organon"):
                    srv = prefix
                    sub_tool = rest
            return f"mcp://{srv}", (f"{srv}.{sub_tool}" if sub_tool else srv), str(cwd or "")

    # 2. Native file reads/edits on skills, rules, memories, mounts, or markdown docs
    if tool_name in FILE_TOOLS:
        raw_path = str(
            tool_input.get("Path")
            or tool_input.get("file_path")
            or tool_input.get("AbsolutePath")
            or tool_input.get("TargetFile")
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

        # Skill SKILL.md (or bundled reference/script inside .../skills/<skill_name>/...)
        if rp.name == "SKILL.md" and rp.parent.name:
            return f"skill://{rp.parent.name}", rp.parent.name, str(cwd or "")
        parts = rp.parts
        for idx, seg in enumerate(parts):
            if seg == "skills" and idx + 1 < len(parts) and rp.suffix.lower() in (".md", ".mdx"):
                sk_name = parts[idx + 1]
                if sk_name and not sk_name.startswith("."):
                    return f"skill://{sk_name}", f"{sk_name}/{rp.name}", str(cwd or "")

        # Shared AI Memory (~/.ai-memory/...)
        ai_mem_dir = home_dir / ".ai-memory"
        try:
            rel_mem = rp.relative_to(ai_mem_dir).as_posix()
            if rel_mem == "BOOTSTRAP.md":
                return "memory://bootstrap", rp.name, str(cwd or "")
            return f"memory://{rel_mem}", rp.name, str(cwd or "")
        except ValueError:
            pass

        # Global host rules (canonical rule://global/...)
        global_rule = _canonical_global_rule_uri(rp, home_dir)
        if global_rule:
            return global_rule, rp.name, str(cwd or "")

        # Mounted external knowledge bases (doc://mount/<alias>/...)
        if rp.suffix.lower() in (".md", ".mdx", ".mdc"):
            mount_uri = _canonical_mount_uri(rp, cwd, home_dir)
            if mount_uri:
                return mount_uri, rp.name, str(cwd or "")

        # Rules inside repo or host directories
        parts_lower = [x.lower() for x in rp.parts]
        if rp.name in RULE_FILENAMES or (
            rp.suffix.lower() in (".md", ".mdc")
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
    home: Optional[pathlib.Path] = None,
) -> int:
    """Read one hook JSON event from stdin and persist activation + telemetry. Always returns 0."""
    try:
        text = sys.stdin.read() if raw_stdin is None else raw_stdin
        if not text.strip():
            return 0
        event = json.loads(text)
        if not isinstance(event, dict):
            return 0
        sid = _extract_session_id(event, source)
        cwd_raw = _extract_cwd(event)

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

        inferred = infer_uri_from_hook_event(event, home=home)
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
    home: Optional[pathlib.Path] = None,
) -> Tuple[int, str]:
    """PreInvocation / UserPromptSubmit hook: silently recall top antibodies & rules/docs."""
    is_ag_pre_invocation = False
    try:
        text = sys.stdin.read() if raw_stdin is None else raw_stdin
        if not text.strip():
            return 0, ""
        event = json.loads(text)
        if not isinstance(event, dict):
            return 0, ""

        hook_event_name = str(event.get("hookEventName") or "").strip()
        is_ag_pre_invocation = hook_event_name == "PreInvocation" or "invocationNum" in event
        if is_ag_pre_invocation:
            inv_num = event.get("invocationNum")
            # Only inject auto-recall on the initial invocation of a user turn to avoid mid-loop spam
            if isinstance(inv_num, int) and inv_num > 1:
                return 0, "{}"

        prompt = str(
            event.get("lastUserInput")
            or event.get("prompt")
            or event.get("user_prompt")
            or event.get("message")
            or ""
        ).strip()
        if len(prompt) < 4:
            return 0, ("{}" if is_ag_pre_invocation else "")

        cwd_raw = str(root or _extract_cwd(event) or "").strip()
        from .immune import scan_retro_antibodies
        from .tree import OrganonTree

        tree = OrganonTree(db_path=db_path, home=home)
        r = tree.resolve_root(cwd_raw or None)
        antibodies = scan_retro_antibodies(
            r,
            prompt,
            limit=2,
            home=tree.home,
            mounts_path=tree.mounts_path,
            include_global_mounts=tree.include_global_mounts,
        )
        hits = tree.search(prompt, root=r, limit=max(limit, 5))
        strong_hits = [(sc, lf) for sc, lf in hits if sc >= 14 and lf.branch in ("rule", "doc", "skill", "mcp")][:limit]

        # Also surface persisted 🛡️ immune antibodies bound to matched leaves in SynapseGraph
        syn = tree.synapses_for_root(r)
        persisted_ab_lines: list[str] = []
        seen_ab: set[tuple[str, str]] = set()
        for _, lf in strong_hits:
            cand_uris = [lf.uri]
            if "#" in lf.uri:
                cand_uris.append(lf.uri.split("#", 1)[0])
            for cand_uri in cand_uris:
                for edge in syn.stored_edges_for(cand_uri):
                    if edge.kind == "antibody":
                        key = (str(edge.source_uri or cand_uri), str(edge.target_uri or ""))
                        if key in seen_ab:
                            continue
                        seen_ab.add(key)
                        persisted_ab_lines.append(f"- 🛡️ {key[0]} → {key[1]} ({edge.reason or 'antibody'})")
                        if len(persisted_ab_lines) >= 2:
                            break
                if len(persisted_ab_lines) >= 2:
                    break
            if len(persisted_ab_lines) >= 2:
                break

        if not antibodies and not persisted_ab_lines and not strong_hits:
            return 0, ("{}" if is_ag_pre_invocation else "")

        lines = ["[Organon Auto-Recall]"]
        for ab in antibodies:
            lines.append(f"- 🛡️ {ab.target_uri} ({ab.reason})")
        lines.extend(persisted_ab_lines)
        for sc, lf in strong_hits:
            lines.append(f"- ⚡ {lf.uri} — {lf.summary[:90]}")
        recall_msg = "\n".join(lines)

        try:
            sid = _extract_session_id(event, source)
            recalled_uris = [lf.uri for _, lf in strong_hits]
            if recalled_uris:
                syn.record_telemetry_event(
                    kind="recall",
                    session_id=sid,
                    uri=recalled_uris[0],
                    root=str(r),
                    payload={
                        "title": "Auto-Recall",
                        "summary": f"Recalled {len(recalled_uris)} leaf(s) via {source} hook",
                        "recalled": recalled_uris,
                        "antibodies": [ab.target_uri for ab in antibodies] + [k[1] for k in seen_ab],
                    },
                )
        except Exception:
            pass

        if is_ag_pre_invocation:
            payload = {
                "injectSteps": [
                    {"systemMessage": {"systemMessage": recall_msg}}
                ]
            }
            return 0, json.dumps(payload, ensure_ascii=False)
        return 0, recall_msg
    except Exception:
        return 0, ("{}" if is_ag_pre_invocation else "")

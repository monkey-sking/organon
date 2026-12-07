"""Passive PostToolUse telemetry tap (`orgn tap`) for AI coding hosts.

Reads hook JSON from stdin (Claude Code / Antigravity / Codex) and maps
native file reads and MCP calls into canonical Organon URIs so Hebbian
synapses, Live Flow, and Replay Firing stay alive automatically with zero
extra tool calls from the agent.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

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


_EN_WORD_RE = re.compile(r"[a-z0-9][a-z0-9_.-]{1,}", re.IGNORECASE)
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")

_RECALL_STOPWORDS_EN = {
    "the", "and", "for", "with", "this", "that", "from", "into", "about",
    "have", "has", "had", "not", "are", "was", "were", "can", "could",
    "should", "would", "will", "how", "what", "when", "where", "why", "who",
    "use", "using", "used", "new", "all", "one", "two", "get", "set", "run",
    "fix", "add", "did", "does", "done", "just", "also", "then", "than",
    "only", "some", "any", "more", "most", "make", "need", "want", "like",
    "check", "look", "see", "let", "try", "help", "please", "thanks",
    "mcp", "skill", "skills", "rule", "rules", "doc", "docs", "file", "files",
    "code", "tool", "tools", "app", "apps", "test", "tests", "orgn", "ogrn",
    "do", "is", "in", "on", "to", "of", "at", "by", "or", "as", "if", "it",
    "be", "we", "me", "my", "you", "your", "our", "so", "no", "up", "out",
}

_RECALL_STOPWORDS_CJK = {
    "怎么", "什么", "这个", "那个", "这些", "那些", "可以", "是不是", "是否",
    "后续", "一下", "看看", "帮我", "等等", "通过", "或者", "如果", "需要",
    "现在", "以后", "为什么", "应该", "没有", "已经", "我们", "一个", "今天",
    "处理", "问题", "报错", "里面", "那边", "有人", "发了", "就是", "还是",
    "不要", "不用", "不能", "自己", "其他", "所有", "全部", "目前", "之前",
    "之后", "好的", "可以吗", "有没有", "怎么弄", "怎么样", "还有", "但是",
    "然后", "因为", "所以", "如果", "其实", "大概", "可能", "应该", "觉得",
    "知道", "东西", "地方", "时候", "事情", "工作", "使用", "进行", "完成",
}

_ANTIBODY_GENERIC_EN = _RECALL_STOPWORDS_EN | {
    "never", "always", "first", "before", "after", "must", "based", "local",
    "build", "builds", "direct", "reply", "thread", "threads", "email", "emails",
    "alias", "aliases", "copy", "copies", "guard", "source", "target", "version",
    "versions", "update", "verify", "running", "leaves", "matching", "personal",
    "product", "domain", "default", "instead", "breaks", "leaks", "blocking",
    "raw", "text", "prose", "user", "users", "stuck", "stale", "inside",
    "without", "causes", "every", "change", "changes", "archive", "report",
    "ready", "confirm", "host", "hosts", "shared", "memory", "write", "edit",
    "trigger", "register", "guardrails", "violates", "primary", "flow",
    "editable", "preview", "portal", "submit", "pipeline", "remote", "visual",
    "review", "beta", "promo", "community", "release", "check", "checks",
    "triage", "ops", "hub", "sync", "system", "auto", "manual", "only",
}


def _extract_recall_signals(prompt: str) -> Tuple[List[str], List[str]]:
    """Return `(en_words, cjk_terms)` stripped of high-frequency conversational stopwords."""
    pl = prompt.lower()
    en_words: List[str] = []
    for raw in _EN_WORD_RE.findall(pl):
        tok = raw.strip("._-")
        if len(tok) >= 3 and tok not in _RECALL_STOPWORDS_EN and tok not in en_words:
            en_words.append(tok)
    cjk_terms: List[str] = []
    for run in _CJK_RUN_RE.findall(pl):
        if len(run) < 2:
            continue
        if len(run) == 2:
            if run not in _RECALL_STOPWORDS_CJK and run not in cjk_terms:
                cjk_terms.append(run)
        else:
            for i in range(len(run) - 1):
                bg = run[i : i + 2]
                if bg not in _RECALL_STOPWORDS_CJK and bg not in cjk_terms:
                    cjk_terms.append(bg)
    return en_words, cjk_terms


def _has_whole_word(text_lower: str, word: str) -> bool:
    if not word:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", text_lower) is not None


def _match_persisted_antibodies(
    syn: SynapseGraph,
    prompt: str,
    en_signals: List[str],
    matched_leaf_uris: List[str],
    limit: int = 2,
) -> List[Tuple[str, str, str]]:
    """Match persisted 🛡️ antibodies via either matched leaf URIs or direct domain tokens."""
    pl = prompt.lower()
    matched_set = set(matched_leaf_uris)
    for u in matched_leaf_uris:
        if "#" in u:
            matched_set.add(u.split("#", 1)[0])

    scored: List[Tuple[int, str, str, str]] = []
    seen: set[Tuple[str, str]] = set()
    try:
        edges = syn.all_stored_edges(include_invalid=False)
    except Exception:
        return []

    for edge in edges:
        if edge.get("kind") != "antibody":
            continue
        src = str(edge.get("source_uri") or "")
        tgt = str(edge.get("target_uri") or "")
        reason = str(edge.get("reason") or "antibody")
        key = (src, tgt)
        if key in seen:
            continue
        seen.add(key)

        score = 0
        if src in matched_set:
            score += 6

        slug = src.split("://", 1)[-1].split("#", 1)[0].strip().lower()
        slug_parts = [p for p in re.split(r"[^a-z0-9]+", slug) if len(p) >= 4 and p not in _ANTIBODY_GENERIC_EN]

        if len(slug) >= 4 and slug not in _ANTIBODY_GENERIC_EN and _has_whole_word(pl, slug):
            score += 5
        for idx, part in enumerate(slug_parts):
            if _has_whole_word(pl, part):
                score += 4 if idx == 0 else 2

        reason_l = reason.lower()
        # Catch crisp 2-word proper phrases like "linux do", "mac mini", "app store"
        for m in re.finditer(r"\b([a-z][a-z0-9_-]{2,})\s+([a-z][a-z0-9_-]{1,})\b", reason_l):
            w1, w2 = m.group(1), m.group(2)
            if w1 not in _ANTIBODY_GENERIC_EN and (len(w2) >= 2):
                phrase = f"{w1} {w2}"
                if _has_whole_word(pl, phrase):
                    score += 4
                    break

        reason_words = {
            w.strip("._-")
            for w in _EN_WORD_RE.findall(reason_l)
            if len(w.strip("._-")) >= 4 and w.strip("._-") not in _ANTIBODY_GENERIC_EN
        }
        overlap = [w for w in en_signals if w in reason_words]
        score += 2 * len(overlap)

        if score >= 4:
            scored.append((score, src, tgt, reason))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [(src, tgt, reason) for _, src, tgt, reason in scored[:limit]]


def _already_recalled_prompt(syn: SynapseGraph, sid: str, prompt_hash: str) -> bool:
    """Return True if the latest recall telemetry row for `sid` already fired for `prompt_hash`."""
    try:
        rows = syn.recent_telemetry_events(limit=40)
    except Exception:
        return False
    for row in rows:
        if row.get("kind") == "recall" and row.get("session_id") == sid:
            payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
            return str(payload.get("prompt_hash") or "") == prompt_hash
    return False


def run_hook_recall(
    source: str = "hook",
    root: Optional[str | pathlib.Path] = None,
    db_path: Optional[pathlib.Path] = None,
    raw_stdin: Optional[str] = None,
    limit: int = 3,
    home: Optional[pathlib.Path] = None,
) -> Tuple[int, str]:
    """PreInvocation / UserPromptSubmit hook: high-precision antibody & context auto-recall."""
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
        syn = tree.synapses_for_root(r)
        sid = _extract_session_id(event, source)
        prompt_hash = hashlib.sha1(prompt.encode("utf-8", errors="ignore")).hexdigest()[:16]

        # Strict per-turn deduplication for Antigravity PreInvocation (fires at most once per user message)
        if is_ag_pre_invocation and _already_recalled_prompt(syn, sid, prompt_hash):
            return 0, "{}"

        en_signals, cjk_signals = _extract_recall_signals(prompt)
        all_signals = en_signals + cjk_signals
        clean_query = " ".join(all_signals).strip()

        antibodies = (
            scan_retro_antibodies(
                r,
                clean_query,
                limit=2,
                home=tree.home,
                mounts_path=tree.mounts_path,
                include_global_mounts=tree.include_global_mounts,
            )
            if clean_query
            else []
        )

        strong_hits = []
        if clean_query:
            hits = tree.search(clean_query, root=r, limit=max(limit, 8))
            for sc, lf in hits:
                if lf.branch not in ("rule", "doc", "skill", "mcp"):
                    continue
                is_mount = lf.uri.startswith("doc://mount/") or lf.uri.startswith("rule://mount/")
                if is_mount:
                    # External mounts require stronger multi-signal agreement to avoid noisy diary/doc hits
                    uri_title_l = (lf.uri + " " + lf.title).lower()
                    distinct_hits = sum(
                        1 for tok in en_signals if _has_whole_word(uri_title_l, tok)
                    ) + sum(1 for tok in cjk_signals if tok in uri_title_l)
                    if sc >= 60 and distinct_hits >= 2:
                        strong_hits.append((sc, lf))
                else:
                    min_score = 18 if lf.branch in ("rule", "doc") else 35
                    if sc >= min_score:
                        strong_hits.append((sc, lf))
                if len(strong_hits) >= limit:
                    break

        persisted_abs = _match_persisted_antibodies(
            syn,
            prompt,
            en_signals,
            [lf.uri for _, lf in strong_hits],
            limit=2,
        )

        if not antibodies and not persisted_abs and not strong_hits:
            return 0, ("{}" if is_ag_pre_invocation else "")

        lines = ["[Organon Auto-Recall]"]
        for ab in antibodies:
            lines.append(f"- 🛡️ {ab.target_uri} ({ab.reason})")
        for src, tgt, reason in persisted_abs:
            lines.append(f"- 🛡️ {src} → {tgt} ({reason})")
        for sc, lf in strong_hits:
            lines.append(f"- ⚡ {lf.uri} — {lf.summary[:90]}")
        recall_msg = "\n".join(lines)

        try:
            recalled_uris = [lf.uri for _, lf in strong_hits]
            ab_targets = [ab.target_uri for ab in antibodies] + [tgt for _, tgt, _ in persisted_abs]
            primary_uri = recalled_uris[0] if recalled_uris else (persisted_abs[0][0] if persisted_abs else antibodies[0].target_uri)
            syn.record_telemetry_event(
                kind="recall",
                session_id=sid,
                uri=primary_uri,
                root=str(r),
                payload={
                    "title": "Auto-Recall",
                    "summary": f"Recalled {len(recalled_uris)} leaf(s), {len(ab_targets)} antibody(ies) via {source} hook",
                    "prompt_hash": prompt_hash,
                    "recalled": recalled_uris,
                    "antibodies": ab_targets,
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

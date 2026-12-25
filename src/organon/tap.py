"""Passive PostToolUse telemetry tap (`orgn tap`) for AI coding hosts.

Reads hook JSON from stdin (Claude Code / Antigravity / Codex) and maps
native file reads and MCP calls into canonical Organon URIs so Hebbian
synapses, Live Flow, and Replay Firing stay alive automatically with zero
extra tool calls from the agent.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

from .amh_bridge import resolve_amh_dir
from .immune import SOURCE_FILE_RE
from .mounts import load_mounts
from .synapse import SynapseGraph

TRANSIENT_IGNORED_DIRS = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "__pycache__",
        "brain",
        "scratch",
        "tmp",
        ".pytest_cache",
    }
)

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

        # Shared AI Memory (~/.ai-memory/... or $AI_MEMORY_DIR/...)
        ai_mem_dir = resolve_amh_dir(home)
        try:
            ai_mem_dir_resolved = ai_mem_dir.resolve()
        except OSError:
            ai_mem_dir_resolved = ai_mem_dir
        try:
            rel_mem = rp.relative_to(ai_mem_dir_resolved).as_posix()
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

        # Rules or Markdown documentation inside workspace only (never fabricate out-of-workspace basenames)
        if cwd is None:
            return None
        try:
            rel_path = rp.relative_to(cwd)
        except ValueError:
            return None
        rel_dir_parts = {seg.lower() for seg in rel_path.parts[:-1]}
        if rel_dir_parts & TRANSIENT_IGNORED_DIRS:
            return None
        rel = rel_path.as_posix()

        # Rules inside repo
        parts_lower = [x.lower() for x in rel_path.parts]
        if rp.name in RULE_FILENAMES or (
            rp.suffix.lower() in (".md", ".mdc")
            and any(seg in parts_lower for seg in ("rules", ".cursor"))
        ):
            return f"rule://{rel}", rp.name, str(cwd)

        # Markdown documentation inside workspace
        if rp.suffix.lower() in (".md", ".mdx"):
            return f"doc://{rel}", rp.name, str(cwd)

    return None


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
        syn.record_activation_and_telemetry(
            sid,
            uri,
            kind="activate",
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
_MD_HTTP_LINK_RE = re.compile(r"\[([^\]\n]*)\]\(\s*(?:https?://|www\.)[^)\s]+\s*\)", re.IGNORECASE)
_RAW_URL_RE = re.compile(r"(?:https?://[^\s<>\"'\)\]]+|\bwww\.[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/[^\s<>\"'\)\]]*)?)", re.IGNORECASE)

VALID_RECALL_TIERS = ("frontier", "standard")
DEFAULT_RECALL_TIER = "frontier"

_GENERIC_ENTITY_STEMS = {
    "readme", "index", "agents", "claude", "gemini", "codebuddy", "bootstrap",
    "memory", "notes", "todo", "status", "changelog", "spec", "design",
    "overview", "summary", "contributing", "philosophy", "license", "home",
}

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
    "project", "projects",
    "do", "is", "in", "on", "to", "of", "at", "by", "or", "as", "if", "it",
    "be", "we", "me", "my", "you", "your", "our", "so", "no", "up", "out",
    "http", "https", "www", "html", "htm", "utm",
}

_RECALL_STOPWORDS_CJK = {
    "怎么", "什么", "这个", "那个", "这些", "那些", "可以", "是不是", "是否",
    "后续", "一下", "看看", "帮我", "等等", "通过", "或者", "如果", "需要",
    "现在", "以后", "为什么", "应该", "没有", "已经", "我们", "一个", "今天",
    "处理", "问题", "报错", "里面", "那边", "有人", "发了", "就是", "还是",
    "不要", "不用", "不能", "自己", "其他", "所有", "全部", "目前", "之前",
    "之后", "好的", "可以吗", "有没有", "怎么弄", "怎么样", "还有", "但是",
    "然后", "因为", "所以", "其实", "大概", "可能", "觉得", "知道", "东西",
    "地方", "时候", "事情", "工作", "使用", "进行", "完成",
    "哪个", "哪些", "哪里", "哪边", "这里", "那里", "这边", "这篇", "那篇",
    "关于", "对于", "针对", "属于", "归属", "参考", "借鉴", "启发", "如何",
    "适合", "合适", "方案", "思路", "建议", "查看", "请问", "一点", "一些",
    "一起", "非常", "比较", "对比", "区别", "差异", "优化", "改进", "调整",
    "分析", "评估", "总结", "整理", "梳理", "文章", "帖子", "链接", "内容",
    "你们", "他们", "大家", "最近", "昨天", "明天", "能不能", "有什么",
    "想要", "希望", "准备", "打算", "虽然", "不过", "而且", "只要", "只有",
    "除了", "包括", "以及", "之类", "项目", "几个", "几篇", "部分", "方面",
    "情况", "整体", "具体", "主要", "重点",
    "感觉", "有时候", "有时", "突然", "放大", "缩小", "修改", "补充",
    "调研", "根据", "看有", "去调", "有什",
}

_RECALL_STOPPHRASES_CJK: Tuple[str, ...] = tuple(
    sorted(
        {
            "这个项目",
            "那个项目",
            "根据你自己",
            "你自己",
            "感觉有时候",
            "有时候",
            "有什么可以",
            "可以优化",
            "优化修改",
            "修改和补充",
            "和补充",
            "去调研下",
            "调研下",
        },
        key=len,
        reverse=True,
    )
)
_RECALL_STOPPHRASE_RE = re.compile("|".join(re.escape(p) for p in _RECALL_STOPPHRASES_CJK))
_RECALL_STOPWORD_CJK_RE = re.compile(
    "|".join(re.escape(w) for w in sorted(_RECALL_STOPWORDS_CJK, key=len, reverse=True))
)
_RECALL_CJK_GLUE_RE = re.compile(r"[的了着过吗呢吧啊和与或把被让给在去会要下]+")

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


def _resolve_recall_tier(tier: Optional[str] = None) -> str:
    cand = (tier if tier is not None else os.environ.get("ORGANON_RECALL_TIER", "")).strip().lower()
    if cand in VALID_RECALL_TIERS:
        return cand
    return DEFAULT_RECALL_TIER


def _strip_urls_for_recall(prompt: str) -> str:
    """Strip raw URL host/path/ID tokens while keeping non-URL Markdown link labels."""
    def _keep_label(m: re.Match[str]) -> str:
        label = m.group(1).strip()
        if not label or _RAW_URL_RE.search(label):
            return " "
        return f" {label} "

    cleaned = _MD_HTTP_LINK_RE.sub(_keep_label, prompt)
    cleaned = _RAW_URL_RE.sub(" ", cleaned)
    return cleaned


def _extract_recall_signals(prompt: str) -> Tuple[List[str], List[str]]:
    """Return `(en_words, cjk_terms)` stripped of raw URLs, numeric IDs, and conversational stopwords."""
    pl = _strip_urls_for_recall(prompt).lower()
    en_words: List[str] = []
    for raw in _EN_WORD_RE.findall(pl):
        tok = raw.strip("._-")
        if len(tok) < 3:
            continue
        # Drop pure long numeric tokens (e.g. snowflake IDs, timestamps)
        if tok.isdigit() and len(tok) >= 5:
            continue
        if tok not in _RECALL_STOPWORDS_EN and tok not in en_words:
            en_words.append(tok)
    cjk_terms: List[str] = []
    for run in _CJK_RUN_RE.findall(pl):
        if len(run) < 2:
            continue
        cleaned_run = _RECALL_STOPPHRASE_RE.sub(" ", run)
        cleaned_run = _RECALL_STOPWORD_CJK_RE.sub(" ", cleaned_run)
        for seg in cleaned_run.split():
            for chunk in _RECALL_CJK_GLUE_RE.split(seg):
                if len(chunk) < 2 or chunk in _RECALL_STOPWORDS_CJK:
                    continue
                if len(chunk) == 2:
                    if chunk not in cjk_terms:
                        cjk_terms.append(chunk)
                else:
                    if len(chunk) in (3, 4) and chunk not in cjk_terms:
                        cjk_terms.append(chunk)
                    for i in range(len(chunk) - 1):
                        bg = chunk[i : i + 2]
                        if bg not in _RECALL_STOPWORDS_CJK and bg not in cjk_terms:
                            cjk_terms.append(bg)
    return en_words, cjk_terms


def _has_whole_word(text_lower: str, word: str) -> bool:
    if not word:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", text_lower) is not None


def _count_independent_signal_hits(
    text_lower: str,
    en_signals: List[str],
    cjk_signals: List[str],
) -> int:
    """Count non-overlapping lexical signals matched in `text_lower`.

    Overlapping CJK bigrams from one short phrase (e.g. '哪个' + '个项' + '项目' inside
    '哪个项目') merge into a single contiguous span rather than inflating distinct hits.
    """
    en_hits = sum(1 for tok in en_signals if _has_whole_word(text_lower, tok))

    spans: List[Tuple[int, int]] = []
    for bg in cjk_signals:
        start = text_lower.find(bg)
        while start != -1:
            spans.append((start, start + len(bg)))
            start = text_lower.find(bg, start + 1)

    if not spans:
        return en_hits

    spans.sort()
    merged: List[Tuple[int, int]] = []
    for s, e in spans:
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))

    cjk_hits = 0
    for s, e in merged:
        span_len = e - s
        # A 2–5 char contiguous CJK span is 1 lexical unit; a 6+ char exact phrase counts as 2.
        cjk_hits += 2 if span_len >= 6 else 1
    return en_hits + cjk_hits


def _extract_leaf_stem(base_uri: str) -> str:
    body = base_uri.split("://", 1)[-1]
    leaf_name = body.rsplit("/", 1)[-1].strip().lower()
    for ext in (".markdown", ".md", ".mdc"):
        if leaf_name.endswith(ext):
            leaf_name = leaf_name[: -len(ext)]
            break
    return leaf_name


def _evaluate_recall_candidate(
    sc: int,
    lf: Any,
    en_signals: List[str],
    cjk_signals: List[str],
    *,
    tier: str,
    min_score: Optional[int] = None,
) -> bool:
    """Tier-aware confidence gate for passive recall candidates (`frontier` vs `standard`)."""
    branch = str(getattr(lf, "branch", "") or "")
    uri = str(getattr(lf, "uri", "") or "")
    title = str(getattr(lf, "title", "") or "")
    summary = str(getattr(lf, "summary", "") or "")

    if branch not in ("rule", "doc", "skill", "mcp", "memory"):
        return False
    # Session bootstrap is already read at startup; never spam line snippets passively.
    if uri == "memory://bootstrap" or uri.startswith("memory://bootstrap#"):
        return False

    base_uri = uri.split("#", 1)[0]
    doc_title = title.split(" :: ", 1)[0] if " :: " in title else title
    doc_stem = _extract_leaf_stem(base_uri)

    doc_identity_l = f"{base_uri} {doc_title}".lower()
    full_header_l = f"{uri} {title}".lower()
    full_text_l = f"{full_header_l} {summary}".lower()

    identity_hits = _count_independent_signal_hits(doc_identity_l, en_signals, cjk_signals)
    header_hits = _count_independent_signal_hits(full_header_l, en_signals, cjk_signals)
    total_hits = _count_independent_signal_hits(full_text_l, en_signals, cjk_signals)

    exact_stem_match = False
    strong_stem_part_match = False
    if doc_stem and doc_stem not in _GENERIC_ENTITY_STEMS:
        for tok in en_signals:
            if tok == doc_stem and tok not in _ANTIBODY_GENERIC_EN and len(tok) >= 3:
                exact_stem_match = True
                break
            if len(tok) >= 5 and tok not in _ANTIBODY_GENERIC_EN and _has_whole_word(doc_stem, tok):
                strong_stem_part_match = True

    is_mount = (
        uri.startswith("doc://mount/")
        or uri.startswith("rule://mount/")
        or uri.startswith("memory://mount/")
    )

    if tier == "standard":
        if is_mount:
            floor = min_score if min_score is not None else 45
            if sc < floor:
                return False
            return (
                exact_stem_match
                or header_hits >= 2
                or (identity_hits >= 1 and total_hits >= 2)
                or (strong_stem_part_match and total_hits >= 1)
            )
        if branch in ("rule", "doc"):
            floor = min_score if min_score is not None else 18
            return sc >= floor and (total_hits >= 1 or sc >= max(floor, 24))
        if branch == "memory":
            floor = min_score if min_score is not None else 25
            return sc >= floor and (exact_stem_match or total_hits >= 2 or identity_hits >= 1)
        floor = min_score if min_score is not None else 30
        return sc >= floor and (exact_stem_match or total_hits >= 1)

    # `frontier` tier (default): sniper-grade precision to avoid polluting frontier model context.
    if is_mount:
        floor = min_score if min_score is not None else 72
        if exact_stem_match and sc >= (min_score if min_score is not None else 40):
            return True
        if sc < floor:
            return False
        return (
            (identity_hits >= 1 and (header_hits >= 2 or total_hits >= 3))
            or (strong_stem_part_match and total_hits >= 2)
        )

    if branch in ("rule", "doc"):
        floor = min_score if min_score is not None else 38
        if exact_stem_match and sc >= (min_score if min_score is not None else 30):
            return True
        if sc < floor:
            return False
        return (
            header_hits >= 2
            or (identity_hits >= 1 and total_hits >= 2)
            or (strong_stem_part_match and total_hits >= 2)
        )

    if branch == "memory":
        floor = min_score if min_score is not None else 55
        if exact_stem_match and sc >= (min_score if min_score is not None else 35):
            return True
        if sc < floor:
            return False
        return (header_hits >= 2 and identity_hits >= 1) or (identity_hits >= 1 and total_hits >= 2)

    # skill:// and mcp://
    floor = min_score if min_score is not None else 50
    if exact_stem_match and sc >= (min_score if min_score is not None else 30):
        return True
    if sc < floor:
        return False
    return header_hits >= 2 or (identity_hits >= 1 and total_hits >= 2)


def _extract_source_filenames(text: str) -> List[str]:
    """Extract unique lowercase source filenames (e.g. `ui_server.py`, `index.html`) from text."""
    seen: List[str] = []
    for m in SOURCE_FILE_RE.finditer(text or ""):
        fname = m.group(0).lower()
        if fname not in seen:
            seen.append(fname)
    return seen


def _has_exact_filename(text_lower: str, fname: str) -> bool:
    if not fname:
        return False
    return re.search(rf"(?<![a-z0-9_.-]){re.escape(fname)}(?![a-z0-9_.-])", text_lower) is not None


def _match_persisted_antibodies(
    syn: SynapseGraph,
    prompt: str,
    en_signals: List[str],
    matched_leaf_uris: List[str],
    limit: int = 2,
    source_files: Optional[List[str]] = None,
) -> List[Tuple[str, str, str]]:
    """Match persisted 🛡️ antibodies via matched leaf URIs, source filenames, or direct domain tokens."""
    pl = prompt.lower()
    prompt_files = source_files if source_files is not None else _extract_source_filenames(prompt)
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

        haystack_l = f"{src} {tgt} {reason}".lower()
        file_hits = [fn for fn in prompt_files if _has_exact_filename(haystack_l, fn)]
        if file_hits:
            score += 6 * len(file_hits)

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
    tier: Optional[str] = None,
    min_score: Optional[int] = None,
) -> Tuple[int, str]:
    """PreInvocation / UserPromptSubmit hook: tier-gated antibody & context auto-recall."""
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

        effective_tier = _resolve_recall_tier(tier)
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

        clean_prompt = _strip_urls_for_recall(prompt)
        prompt_source_files = _extract_source_filenames(clean_prompt)
        en_signals, cjk_signals = _extract_recall_signals(prompt)
        all_signals = en_signals + cjk_signals
        clean_query = " ".join(all_signals).strip()

        raw_antibodies = (
            scan_retro_antibodies(
                r,
                clean_query,
                limit=6 if prompt_source_files else 2,
                home=tree.home,
                mounts_path=tree.mounts_path,
                include_global_mounts=tree.include_global_mounts,
            )
            if clean_query
            else []
        )
        if prompt_source_files and raw_antibodies:
            def _ab_file_boost(ab: Any) -> int:
                hay = f"{getattr(ab, 'source_uri', '')} {getattr(ab, 'target_uri', '')} {getattr(ab, 'reason', '')}".lower()
                return sum(1 for fn in prompt_source_files if _has_exact_filename(hay, fn))

            antibodies = sorted(
                raw_antibodies,
                key=lambda ab: (_ab_file_boost(ab), float(getattr(ab, "weight", 0.0))),
                reverse=True,
            )[:2]
        else:
            antibodies = raw_antibodies[:2]

        strong_hits = []
        seen_base_uris: Dict[str, int] = {}
        max_per_doc = 1
        if clean_query:
            hits = tree.search(clean_query, root=r, limit=max(limit, 8))
            for sc, lf in hits:
                base_uri = str(lf.uri).split("#", 1)[0]
                if seen_base_uris.get(base_uri, 0) >= max_per_doc:
                    continue
                if _evaluate_recall_candidate(
                    sc,
                    lf,
                    en_signals,
                    cjk_signals,
                    tier=effective_tier,
                    min_score=min_score,
                ):
                    strong_hits.append((sc, lf))
                    seen_base_uris[base_uri] = seen_base_uris.get(base_uri, 0) + 1
                if len(strong_hits) >= limit:
                    break

        persisted_abs = _match_persisted_antibodies(
            syn,
            clean_prompt,
            en_signals,
            [lf.uri for _, lf in strong_hits],
            limit=2,
            source_files=prompt_source_files,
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
                    "summary": f"Recalled {len(recalled_uris)} leaf(s), {len(ab_targets)} antibody(ies) via {source} hook [{effective_tier}]",
                    "tier": effective_tier,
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

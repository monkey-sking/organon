"""Rules branch provider (rule://<rel_or_global_or_mount_path>[#<heading>]) across AI coding hosts."""

from __future__ import annotations

import pathlib
import re
from typing import Dict, List, Optional, Tuple

from ..models import LeafNode
from ..mounts import load_mounts, mounts_for_branch, walk_markdown_files
from .text_utils import parse_frontmatter, parse_frontmatter_list, score_text, tokenize_query

MAX_RULE_LINES = 200
HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
RULE_EXCLUDED_DIRS = {"Archive", "archive", "deprecated", "legacy", ".git", "node_modules"}

REPO_TOP_RULE_FILES = (
    "AGENTS.md",
    "CLAUDE.md",
    "GEMINI.md",
    "CODEBUDDY.md",
    "CURSOR.md",
    ".cursorrules",
    ".windsurfrules",
    ".clinerules",
    ".github/copilot-instructions.md",
)

REPO_RULE_DIRS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    (".agents/rules", ("*.md",)),
    (".claude/rules", ("*.md",)),
    (".cursor/rules", ("*.md", "*.mdc")),
    (".windsurf/rules", ("*.md",)),
    (".clinerules", ("*.md",)),
    (".roo/rules", ("*.md",)),
)


def _split_rule_headings(lines: List[str]) -> List[Tuple[int, int, str]]:
    headings: List[Tuple[int, int, str]] = []
    in_fence = False
    fence_marker = ""
    for idx, line in enumerate(lines, start=1):
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            marker = stripped[:3]
            if not in_fence:
                in_fence = True
                fence_marker = marker
            elif stripped.startswith(fence_marker):
                in_fence = False
                fence_marker = ""
            continue
        if in_fence:
            continue
        m = HEADING_RE.match(line)
        if m:
            headings.append((idx, len(m.group(1)), m.group(2).strip()))
    out: List[Tuple[int, int, str]] = []
    for i, (s_ln, _lvl, text) in enumerate(headings):
        e_ln = headings[i + 1][0] - 1 if i + 1 < len(headings) else len(lines)
        out.append((s_ln, e_ln, text))
    return out


class RulesProvider:
    branch = "rule"

    def __init__(
        self,
        home: Optional[pathlib.Path] = None,
        mounts_path: Optional[pathlib.Path] = None,
        include_global_mounts: bool = True,
    ) -> None:
        self.home = home
        self.mounts_path = mounts_path
        self.include_global_mounts = include_global_mounts

    def _home(self) -> pathlib.Path:
        return self.home or pathlib.Path.home()

    def _collect_with_text(self, root: Optional[pathlib.Path]) -> Dict[str, Tuple[LeafNode, pathlib.Path, str]]:
        items: Dict[str, Tuple[LeafNode, pathlib.Path, str]] = {}
        candidates: List[Tuple[str, pathlib.Path]] = []

        if root is not None:
            for rel_top in REPO_TOP_RULE_FILES:
                p = root / rel_top
                if p.is_file():
                    candidates.append((rel_top, p))

            for rel_dir, patterns in REPO_RULE_DIRS:
                d = root / rel_dir
                if not d.is_dir():
                    continue
                matched: List[pathlib.Path] = []
                for pat in patterns:
                    matched.extend(d.glob(pat))
                for p in sorted(set(matched), key=lambda x: x.name):
                    if p.is_file():
                        candidates.append((f"{rel_dir}/{p.name}", p))

        h = self._home()
        global_files = (
            ("global/GEMINI.md", h / ".gemini" / "GEMINI.md"),
            ("global/CLAUDE.md", h / ".claude" / "CLAUDE.md"),
            ("global/codex/AGENTS.md", h / ".codex" / "AGENTS.md"),
            ("global/CODEBUDDY.md", h / ".codebuddy" / "CODEBUDDY.md"),
            ("global/dsh/AGENTS.md", h / ".dsh" / "AGENTS.md"),
            ("global/opencode/AGENTS.md", h / ".config" / "opencode" / "AGENTS.md"),
        )
        for key, fp in global_files:
            if fp.is_file():
                candidates.append((key, fp))

        global_rule_dirs: Tuple[Tuple[str, pathlib.Path, Tuple[str, ...]], ...] = (
            ("global/gemini-rules", h / ".gemini" / "config" / "rules", ("*.md",)),
            ("global/claude-rules", h / ".claude" / "rules", ("*.md",)),
            ("global/cursor-rules", h / ".cursor" / "rules", ("*.md", "*.mdc")),
        )
        for prefix, gd, patterns in global_rule_dirs:
            if not gd.is_dir():
                continue
            matched = []
            for pat in patterns:
                matched.extend(gd.glob(pat))
            for p in sorted(set(matched), key=lambda x: x.name):
                if p.is_file():
                    candidates.append((f"{prefix}/{p.name}", p))

        rule_mounts = mounts_for_branch(
            load_mounts(
                root=root,
                home=self.home,
                mounts_path=self.mounts_path,
                include_global=self.include_global_mounts,
            ),
            "rule",
        )
        for m in rule_mounts:
            if m.path.is_file():
                candidates.append((f"mount/{m.alias}/{m.path.name}", m.path))
            elif m.path.is_dir():
                for sub_rel, fp in walk_markdown_files(m.path, RULE_EXCLUDED_DIRS, extensions=(".md", ".markdown", ".mdc")):
                    candidates.append((f"mount/{m.alias}/{sub_rel}", fp))

        for rel_key, fp in candidates:
            if rel_key in items:
                continue
            try:
                text = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            meta, body = parse_frontmatter(text)
            trig = meta.get("trigger") or (
                "always_on" if not meta.get("globs") and not meta.get("alwaysApply") else meta.get("alwaysApply", "glob")
            )
            desc = meta.get("description", "")
            if not desc:
                first_lines = [ln.strip() for ln in body.splitlines() if ln.strip() and not ln.startswith("#")]
                desc = first_lines[0] if first_lines else rel_key
            tags = [t.lstrip("#") for t in parse_frontmatter_list(meta.get("tags", "")) if t.lstrip("#")]
            summary = f"[{trig}] {desc}"[:180]
            node = LeafNode(
                uri=f"rule://{rel_key}",
                branch=self.branch,
                title=rel_key,
                summary=summary,
                path=str(fp),
                tags=tags,
            )
            items[rel_key] = (node, fp, text)
        return items

    def _collect(self, root: Optional[pathlib.Path]) -> Dict[str, Tuple[LeafNode, pathlib.Path]]:
        return {k: (node, fp) for k, (node, fp, _) in self._collect_with_text(root).items()}

    def list_leaves(self, root: Optional[pathlib.Path] = None) -> List[LeafNode]:
        return [entry[0] for entry in self._collect_with_text(root).values()]

    def search_with_leaves(
        self, query: str, root: Optional[pathlib.Path] = None, limit: int = 8
    ) -> Tuple[List[Tuple[int, LeafNode]], List[LeafNode]]:
        terms, cjk_chars, phrase = tokenize_query(query)
        collected = self._collect_with_text(root)
        leaves: List[LeafNode] = []
        scored: List[Tuple[int, LeafNode]] = []
        for node, _fp, body in collected.values():
            leaves.append(node)
            alias_text = ""
            if body.startswith("---"):
                meta, _ = parse_frontmatter(body)
                alias_terms = parse_frontmatter_list(meta.get("aliases", "")) + parse_frontmatter_list(
                    meta.get("keywords", "")
                )
                alias_text = " ".join(alias_terms)
            score_title = f"{node.title} {alias_text}".strip() if alias_text else node.title
            s = score_text(terms, cjk_chars, phrase, score_title, body)
            if s > 0:
                scored.append((s, node))
        scored.sort(key=lambda item: item[0], reverse=True)
        return scored[:limit], leaves

    def search(self, query: str, root: Optional[pathlib.Path] = None, limit: int = 8) -> List[Tuple[int, LeafNode]]:
        hits, _ = self.search_with_leaves(query, root=root, limit=limit)
        return hits

    def activate(
        self,
        target: str,
        root: Optional[pathlib.Path] = None,
        offset: int = 1,
        outline: bool = False,
    ) -> Optional[Tuple[LeafNode, str]]:
        if "#" in target:
            rel_key, heading_q = target.split("#", 1)
        else:
            rel_key, heading_q = target, None

        items = self._collect_with_text(root)
        entry = items.get(rel_key)
        if not entry:
            return None
        base_node, fp, content = entry
        lines = content.splitlines()
        total = len(lines)
        rel_offset = max(1, int(offset))

        if outline:
            sections = _split_rule_headings(lines)
            if not sections:
                out = (
                    f"# Outline: {rel_key} ({total} lines)\nPath: {fp}\n\n"
                    f"_(No Markdown headings found — activate `rule://{rel_key}` with offset=1 "
                    f"to read L1-L{min(total, MAX_RULE_LINES)}.)_"
                )
                return base_node, out
            toc_lines = [
                f"# Outline: {rel_key} ({total} lines, {len(sections)} section(s))",
                f"Path: {fp}",
                "",
            ]
            for s_ln, e_ln, sec_title in sections:
                toc_lines.append(f"- L{s_ln}-L{e_ln} ({e_ln - s_ln + 1}L) `rule://{rel_key}#{sec_title}` — {sec_title}")
            return base_node, "\n".join(toc_lines)

        if heading_q:
            sections = _split_rule_headings(lines)
            ql = heading_q.strip().lower()
            exact = [sec for sec in sections if sec[2].lower() == ql]
            partial = [sec for sec in sections if ql in sec[2].lower()]
            chosen = exact[0] if exact else (partial[0] if partial else None)
            if not chosen:
                return None
            sec_start, sec_end, sec_title = chosen
            s_ln = min(sec_end, sec_start + rel_offset - 1) if total > 0 else 1
            e_ln = min(sec_end, s_ln + MAX_RULE_LINES - 1)
            sliced = "\n".join(lines[s_ln - 1 : e_ln])
            node = LeafNode(
                uri=f"rule://{rel_key}#{sec_title}",
                branch=self.branch,
                title=f"{rel_key} :: {sec_title}",
                summary=base_node.summary,
                path=str(fp),
                start_line=s_ln,
                end_line=e_ln,
                tags=list(base_node.tags),
            )
            out = f"# Rule: {rel_key}#{sec_title} (L{s_ln}-L{e_ln} of {total})\nPath: {fp}\n\n{sliced}"
            if e_ln < sec_end:
                next_off = (e_ln - sec_start) + 2
                out += f"\n\n... [Truncated at {MAX_RULE_LINES} lines — pass offset={next_off} to read L{e_ln + 1}-L{sec_end}]"
            return node, out

        if total <= MAX_RULE_LINES and rel_offset == 1:
            return base_node, f"# Rule: {base_node.title}\nPath: {fp}\n\n{content}"

        s_ln = min(max(1, total), rel_offset)
        e_ln = min(total, s_ln + MAX_RULE_LINES - 1)
        sliced = "\n".join(lines[s_ln - 1 : e_ln]) if total > 0 else ""
        out = f"# Rule: {base_node.title} (L{s_ln}-L{e_ln} of {total})\nPath: {fp}\n\n{sliced}"
        if e_ln < total:
            sections = _split_rule_headings(lines)
            sec_hints = [f"`rule://{rel_key}#{sec[2]}`" for sec in sections[:8]]
            out += (
                f"\n\n... [Truncated at {MAX_RULE_LINES} lines — pass offset={e_ln + 1} "
                f"to read L{e_ln + 1}-L{total}]"
            )
            if sec_hints:
                out += "\n[📑 Rule Sections]: " + ", ".join(sec_hints)
        return base_node, out

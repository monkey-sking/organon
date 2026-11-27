"""Rules branch provider (rule://<rel_or_global_path>) across AI coding hosts."""

from __future__ import annotations

import pathlib
from typing import Dict, List, Optional, Tuple

from ..models import LeafNode
from .text_utils import parse_frontmatter, score_text, tokenize_query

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


class RulesProvider:
    branch = "rule"

    def __init__(self, home: Optional[pathlib.Path] = None) -> None:
        self.home = home

    def _home(self) -> pathlib.Path:
        return self.home or pathlib.Path.home()

    def _collect(self, root: Optional[pathlib.Path]) -> Dict[str, Tuple[LeafNode, pathlib.Path]]:
        items: Dict[str, Tuple[LeafNode, pathlib.Path]] = {}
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

        for rel_key, fp in candidates:
            if rel_key in items:
                continue
            try:
                text = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            meta, body = parse_frontmatter(text)
            trig = meta.get("trigger") or ("always_on" if not meta.get("globs") and not meta.get("alwaysApply") else meta.get("alwaysApply", "glob"))
            desc = meta.get("description", "")
            if not desc:
                first_lines = [ln.strip() for ln in body.splitlines() if ln.strip() and not ln.startswith("#")]
                desc = first_lines[0] if first_lines else rel_key
            summary = f"[{trig}] {desc}"[:180]
            node = LeafNode(
                uri=f"rule://{rel_key}",
                branch=self.branch,
                title=rel_key,
                summary=summary,
                path=str(fp),
            )
            items[rel_key] = (node, fp)
        return items

    def list_leaves(self, root: Optional[pathlib.Path] = None) -> List[LeafNode]:
        return [pair[0] for pair in self._collect(root).values()]

    def search(self, query: str, root: Optional[pathlib.Path] = None, limit: int = 8) -> List[Tuple[int, LeafNode]]:
        terms, cjk_chars, phrase = tokenize_query(query)
        scored: List[Tuple[int, LeafNode]] = []
        for node, fp in self._collect(root).values():
            try:
                body = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            s = score_text(terms, cjk_chars, phrase, node.title, body)
            if s > 0:
                scored.append((s, node))
        scored.sort(key=lambda item: item[0], reverse=True)
        return scored[:limit]

    def activate(self, target: str, root: Optional[pathlib.Path] = None) -> Optional[Tuple[LeafNode, str]]:
        items = self._collect(root)
        pair = items.get(target)
        if not pair:
            return None
        node, fp = pair
        content = fp.read_text(encoding="utf-8", errors="replace")
        return node, f"# Rule: {node.title}\nPath: {fp}\n\n{content}"

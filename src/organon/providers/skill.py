"""Skill branch provider (skill://<name>) across repo and multi-host AI directories."""

from __future__ import annotations

import pathlib
from typing import Dict, List, Optional, Tuple

from ..models import LeafNode
from .text_utils import parse_frontmatter, score_text, tokenize_query


def _plugin_skill_dirs(plugins_root: pathlib.Path) -> List[pathlib.Path]:
    if not plugins_root.is_dir():
        return []
    found: List[pathlib.Path] = []
    try:
        entries = sorted(plugins_root.iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    for entry in entries:
        sd = entry / "skills"
        if sd.is_dir():
            found.append(sd)
    return found


def default_skill_dirs(
    root: Optional[pathlib.Path] = None,
    home: Optional[pathlib.Path] = None,
) -> List[pathlib.Path]:
    h = home or pathlib.Path.home()
    dirs: List[pathlib.Path] = []
    if root is not None:
        for rel in (
            ".agents/skills",
            ".claude/skills",
            ".cursor/skills",
            ".codex/skills",
            ".gemini/skills",
        ):
            dirs.append(root / rel)

    dirs.extend(
        [
            h / ".config" / "magpie" / "library" / "skills",
            h / ".agents" / "skills",
            h / ".gemini" / "config" / "skills",
            *_plugin_skill_dirs(h / ".gemini" / "config" / "plugins"),
            h / ".gemini" / "antigravity" / "builtin" / "skills",
            h / ".claude" / "skills",
            *_plugin_skill_dirs(h / ".claude" / "plugins"),
            h / ".codex" / "skills",
            h / ".cursor" / "skills",
            h / ".codebuddy" / "skills",
            h / ".workbuddy" / "skills",
            h / ".config" / "opencode" / "skills",
            h / ".dsh" / "skills",
        ]
    )
    return dirs


class SkillProvider:
    branch = "skill"

    def __init__(
        self,
        skill_dirs: Optional[List[pathlib.Path]] = None,
        home: Optional[pathlib.Path] = None,
    ) -> None:
        self.custom_dirs = skill_dirs
        self.home = home

    def _dirs(self, root: Optional[pathlib.Path]) -> List[pathlib.Path]:
        if self.custom_dirs is not None:
            return self.custom_dirs
        return default_skill_dirs(root, home=self.home)

    def _load_catalog(self, root: Optional[pathlib.Path]) -> Dict[str, Tuple[LeafNode, pathlib.Path]]:
        catalog: Dict[str, Tuple[LeafNode, pathlib.Path]] = {}
        for d in self._dirs(root):
            if not d.is_dir():
                continue
            try:
                names = sorted(d.iterdir(), key=lambda p: p.name)
            except OSError:
                continue
            for entry in names:
                if entry.name.startswith(".") or entry.name in catalog:
                    continue
                skill_file = entry / "SKILL.md"
                if not skill_file.is_file():
                    continue
                try:
                    text = skill_file.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                meta, body = parse_frontmatter(text)
                desc = meta.get("description", "")
                if not desc:
                    lines = [ln.strip() for ln in body.splitlines() if ln.strip() and not ln.startswith("#")]
                    desc = lines[0] if lines else ""
                node = LeafNode(
                    uri=f"skill://{entry.name}",
                    branch=self.branch,
                    title=entry.name,
                    summary=desc[:180],
                    path=str(skill_file),
                )
                catalog[entry.name] = (node, skill_file)
        return catalog

    def list_leaves(self, root: Optional[pathlib.Path] = None) -> List[LeafNode]:
        return [pair[0] for pair in self._load_catalog(root).values()]

    def search(self, query: str, root: Optional[pathlib.Path] = None, limit: int = 8) -> List[Tuple[int, LeafNode]]:
        terms, cjk_chars, phrase = tokenize_query(query)
        scored: List[Tuple[int, LeafNode]] = []
        for node, _ in self._load_catalog(root).values():
            s = score_text(terms, cjk_chars, phrase, node.title, node.summary)
            if s > 0:
                scored.append((s, node))
        scored.sort(key=lambda item: item[0], reverse=True)
        return scored[:limit]

    def activate(self, target: str, root: Optional[pathlib.Path] = None) -> Optional[Tuple[LeafNode, str]]:
        catalog = self._load_catalog(root)
        item = catalog.get(target)
        if not item:
            return None
        node, skill_file = item
        content = skill_file.read_text(encoding="utf-8", errors="replace")
        return node, f"# Skill: {node.title}\nPath: {skill_file}\n\n{content}"

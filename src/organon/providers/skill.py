"""Skill branch provider (skill://<name>) across repo, mounts, and multi-host AI directories."""

from __future__ import annotations

import pathlib
from typing import Dict, List, Optional, Tuple

from ..models import LeafNode
from ..mounts import load_mounts, mounts_for_branch
from .text_utils import parse_frontmatter, score_text, tokenize_query

MAX_SKILL_LINES = 250
BUNDLED_RESOURCE_DIRS = ("scripts", "references", "assets", "templates")

REPO_EAGER_SKILL_REL_DIRS = (
    ".claude/skills",
    ".cursor/skills",
    ".codex/skills",
    ".gemini/skills",
)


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


def eager_host_skill_dirs(home: Optional[pathlib.Path] = None) -> List[Tuple[str, pathlib.Path]]:
    """Global skill directories eagerly injected into system prompts by AI hosts."""
    h = home or pathlib.Path.home()
    return [
        ("claude", h / ".claude" / "skills"),
        ("codex", h / ".codex" / "skills"),
        ("cursor", h / ".cursor" / "skills"),
        ("antigravity", h / ".gemini" / "config" / "skills"),
        ("codebuddy", h / ".codebuddy" / "skills"),
        ("workbuddy", h / ".workbuddy" / "skills"),
        ("opencode", h / ".config" / "opencode" / "skills"),
        ("dsh", h / ".dsh" / "skills"),
    ]


def default_skill_dirs(
    root: Optional[pathlib.Path] = None,
    home: Optional[pathlib.Path] = None,
    mounts_path: Optional[pathlib.Path] = None,
    include_global_mounts: bool = True,
) -> List[pathlib.Path]:
    h = home or pathlib.Path.home()
    dirs: List[pathlib.Path] = []
    if root is not None:
        for rel in (
            ".agents/skills",
            *REPO_EAGER_SKILL_REL_DIRS,
        ):
            dirs.append(root / rel)

    skill_mounts = mounts_for_branch(
        load_mounts(
            root=root,
            home=home,
            mounts_path=mounts_path,
            include_global=include_global_mounts,
        ),
        "skill",
    )
    for m in skill_mounts:
        dirs.append(m.path)

    dirs.extend(
        [
            h / ".config" / "organon" / "skills",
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


def _list_bundled_resources(skill_dir: pathlib.Path, limit: int = 20) -> List[str]:
    found: List[str] = []
    for sub_name in BUNDLED_RESOURCE_DIRS:
        sub = skill_dir / sub_name
        if not sub.is_dir():
            continue
        for fp in sorted(sub.rglob("*")):
            if fp.is_file() and not fp.name.startswith("."):
                found.append(fp.relative_to(skill_dir).as_posix())
                if len(found) >= limit:
                    return found
    return found


class SkillProvider:
    branch = "skill"

    def __init__(
        self,
        skill_dirs: Optional[List[pathlib.Path]] = None,
        home: Optional[pathlib.Path] = None,
        mounts_path: Optional[pathlib.Path] = None,
        include_global_mounts: bool = True,
    ) -> None:
        self.custom_dirs = skill_dirs
        self.home = home
        self.mounts_path = mounts_path
        self.include_global_mounts = include_global_mounts

    def _dirs(self, root: Optional[pathlib.Path]) -> List[pathlib.Path]:
        if self.custom_dirs is not None:
            return self.custom_dirs
        return default_skill_dirs(
            root,
            home=self.home,
            mounts_path=self.mounts_path,
            include_global_mounts=self.include_global_mounts,
        )

    def find_duplicates(self, root: Optional[pathlib.Path] = None) -> Dict[str, List[str]]:
        """Return skill names appearing in 2+ distinct directories (first wins, rest shadowed)."""
        by_name: Dict[str, List[str]] = {}
        seen_real: set[pathlib.Path] = set()
        for d in self._dirs(root):
            if not d.is_dir():
                continue
            try:
                names = sorted(d.iterdir(), key=lambda p: p.name)
            except OSError:
                continue
            for entry in names:
                if entry.name.startswith("."):
                    continue
                sf = entry / ("SKILL" + ".md")
                if not sf.is_file():
                    continue
                try:
                    real_sf = sf.resolve()
                except OSError:
                    real_sf = sf
                if real_sf in seen_real:
                    continue
                seen_real.add(real_sf)
                by_name.setdefault(entry.name, []).append(str(sf))
        return {k: v for k, v in by_name.items() if len(v) > 1}

    def _load_catalog_with_body(
        self, root: Optional[pathlib.Path]
    ) -> Dict[str, Tuple[LeafNode, pathlib.Path, str, str]]:
        catalog: Dict[str, Tuple[LeafNode, pathlib.Path, str, str]] = {}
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
                skill_file = entry / ("SKILL" + ".md")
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
                catalog[entry.name] = (node, skill_file, text, body)
        return catalog

    def _load_catalog(self, root: Optional[pathlib.Path]) -> Dict[str, Tuple[LeafNode, pathlib.Path]]:
        return {k: (node, sf) for k, (node, sf, _, _) in self._load_catalog_with_body(root).items()}

    def list_leaves(self, root: Optional[pathlib.Path] = None) -> List[LeafNode]:
        return [entry[0] for entry in self._load_catalog_with_body(root).values()]

    def search_with_leaves(
        self, query: str, root: Optional[pathlib.Path] = None, limit: int = 8
    ) -> Tuple[List[Tuple[int, LeafNode]], List[LeafNode]]:
        terms, cjk_chars, phrase = tokenize_query(query)
        catalog = self._load_catalog_with_body(root)
        leaves: List[LeafNode] = []
        scored: List[Tuple[int, LeafNode]] = []
        for node, _skill_file, _raw, body in catalog.values():
            leaves.append(node)
            s_head = score_text(terms, cjk_chars, phrase, node.title, node.summary)
            s_body = score_text(terms, cjk_chars, phrase, "", body[:3000])
            s = s_head + (s_body // 3 if s_body > 0 else 0)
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
    ) -> Optional[Tuple[LeafNode, str]]:
        catalog = self._load_catalog_with_body(root)
        item = catalog.get(target)
        if not item:
            return None
        node, skill_file, raw_text, _body = item
        lines = raw_text.splitlines()
        total = len(lines)
        s_ln = max(1, min(max(1, total), int(offset)))
        e_ln = min(total, s_ln + MAX_SKILL_LINES - 1)
        sliced = "\n".join(lines[s_ln - 1 : e_ln]) if total > 0 else ""

        parts = [f"# Skill: {node.title}\nPath: {skill_file}"]
        if total > MAX_SKILL_LINES or s_ln > 1:
            parts[0] += f" (L{s_ln}-L{e_ln} of {total})"
        parts.append(sliced)

        if e_ln < total:
            parts.append(
                f"... [Truncated at {MAX_SKILL_LINES} lines — pass offset={e_ln + 1} to read L{e_ln + 1}-L{total}]"
            )

        resources = _list_bundled_resources(skill_file.parent)
        if resources:
            res_block = ["[📦 Bundled Skill Resources]"] + [f"- `{skill_file.parent / rel}`" for rel in resources]
            parts.append("\n".join(res_block))

        return node, "\n\n".join(parts)

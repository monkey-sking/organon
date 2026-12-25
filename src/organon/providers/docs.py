"""Docs branch provider (doc://<rel_path>[#<heading>] & doc://mount/<alias>/<rel_path>[#<heading>])."""

from __future__ import annotations

import os
import pathlib
import re
from typing import List, Optional, Tuple

from ..models import LeafNode
from ..mounts import MountSpec, load_mounts, mounts_for_branch, safe_rel_subpath, walk_markdown_files
from .text_utils import parse_frontmatter, parse_frontmatter_list, score_text, tokenize_query

DOC_ROOT_NAMES = (
    "Docs",
    "docs",
    "doc",
    "documentation",
    "specs",
    "rfcs",
    "adr",
    "adrs",
    "wiki",
    "design",
)
MONOREPO_CONTAINERS = ("packages", "apps", "crates", "services")
EXCLUDED_DIRS = {
    "Archive",
    "archive",
    "archives",
    "deprecated",
    "legacy",
    "old",
    "05-归档",
    "04-截图与证据",
    ".git",
    "node_modules",
    ".build",
    "dist",
    "build",
    "artifacts",
    ".agents",
    ".claude",
    ".gemini",
    ".obsidian",
    ".trash",
}
# Note: AGENTS.md / CLAUDE.md / GEMINI.md / CODEBUDDY.md / CURSOR.md live canonically in rule://
TOP_LEVEL_DOCS = (
    "README.md",
    "README.zh-CN.md",
    "README.zh.md",
    "README_zh.md",
    "README_EN.md",
    "README_en.md",
    "CONTRIBUTING.md",
    "ARCHITECTURE.md",
    "CHANGELOG.md",
    "DESIGN.md",
)
HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
MAX_SECTION_LINES = 200


class DocsProvider:
    branch = "doc"

    def __init__(
        self,
        home: Optional[pathlib.Path] = None,
        mounts_path: Optional[pathlib.Path] = None,
        include_global_mounts: bool = True,
    ) -> None:
        self.home = home
        self.mounts_path = mounts_path
        self.include_global_mounts = include_global_mounts

    def _doc_mounts(self, root: Optional[pathlib.Path]) -> List[MountSpec]:
        all_m = load_mounts(
            root=root,
            home=self.home,
            mounts_path=self.mounts_path,
            include_global=self.include_global_mounts,
        )
        return mounts_for_branch(all_m, "doc")

    def _iter_doc_roots(self, root: pathlib.Path) -> List[pathlib.Path]:
        wanted_dirs = {n.lower() for n in DOC_ROOT_NAMES}
        mono_names = {n.lower() for n in MONOREPO_CONTAINERS}
        doc_roots: List[pathlib.Path] = []
        try:
            root_entries = sorted(root.iterdir(), key=lambda p: p.name)
        except OSError:
            return doc_roots

        for entry in root_entries:
            if not entry.is_dir() or entry.name in EXCLUDED_DIRS:
                continue
            low = entry.name.lower()
            if low in wanted_dirs:
                doc_roots.append(entry)
            elif low in mono_names:
                try:
                    pkgs = sorted(entry.iterdir(), key=lambda p: p.name)
                except OSError:
                    continue
                for pkg in pkgs:
                    if not pkg.is_dir() or pkg.name in EXCLUDED_DIRS:
                        continue
                    try:
                        sub_entries = sorted(pkg.iterdir(), key=lambda p: p.name)
                    except OSError:
                        continue
                    for sub in sub_entries:
                        if sub.is_dir() and sub.name.lower() in wanted_dirs:
                            doc_roots.append(sub)
        return doc_roots

    def _iter_entries(self, root: Optional[pathlib.Path]) -> List[Tuple[str, pathlib.Path]]:
        """Yield `(uri_rel_key, file_path)` across repo docs (following symlinks safely) + mounted doc/retro dirs."""
        entries: List[Tuple[str, pathlib.Path]] = []
        seen_inodes: set[tuple[int, int]] = set()
        wanted_top = {n.lower() for n in TOP_LEVEL_DOCS}

        if root is not None and root.is_dir():
            try:
                root_entries = sorted(root.iterdir(), key=lambda p: p.name)
            except OSError:
                root_entries = []

            for p in root_entries:
                if p.is_file() and p.name.lower() in wanted_top:
                    try:
                        st = p.stat()
                    except OSError:
                        continue
                    key = (st.st_dev, st.st_ino)
                    if key not in seen_inodes:
                        seen_inodes.add(key)
                        entries.append((p.relative_to(root).as_posix(), p))

            for docs_dir in self._iter_doc_roots(root):
                dir_prefix = docs_dir.relative_to(root).as_posix()
                for sub_rel, fp in walk_markdown_files(docs_dir, EXCLUDED_DIRS):
                    try:
                        st = fp.stat()
                    except OSError:
                        continue
                    key = (st.st_dev, st.st_ino)
                    if key not in seen_inodes:
                        seen_inodes.add(key)
                        entries.append((f"{dir_prefix}/{sub_rel}", fp))

        for m in self._doc_mounts(root):
            if m.path.is_file():
                try:
                    st = m.path.stat()
                except OSError:
                    continue
                key = (st.st_dev, st.st_ino)
                if key not in seen_inodes:
                    seen_inodes.add(key)
                    entries.append((f"mount/{m.alias}/{m.path.name}", m.path))
            elif m.path.is_dir():
                for sub_rel, fp in walk_markdown_files(m.path, EXCLUDED_DIRS):
                    try:
                        st = fp.stat()
                    except OSError:
                        continue
                    key = (st.st_dev, st.st_ino)
                    if key not in seen_inodes:
                        seen_inodes.add(key)
                        entries.append((f"mount/{m.alias}/{sub_rel}", fp))
        return entries

    def _iter_files(self, root: pathlib.Path) -> List[pathlib.Path]:
        """Backward-compatible repo file iterator (excludes external mounts for repo-only bloat counts)."""
        return [fp for key, fp in self._iter_entries(root) if not key.startswith("mount/")]

    def _extract_frontmatter_fields(self, lines: List[str]) -> Tuple[List[str], str]:
        """Return `(tags, aliases_and_keywords_text)` from YAML frontmatter if present."""
        if not lines or not lines[0].startswith("---"):
            return [], ""
        meta, _ = parse_frontmatter("\n".join(lines))
        tags = [t.lstrip("#") for t in parse_frontmatter_list(meta.get("tags", "")) if t.lstrip("#")]
        alias_terms = parse_frontmatter_list(meta.get("aliases", "")) + parse_frontmatter_list(
            meta.get("keywords", "")
        )
        return tags, " ".join(alias_terms)

    def _split_sections_from_lines(
        self,
        rel_key: str,
        file_path: pathlib.Path,
        lines: List[str],
        tags: Optional[List[str]] = None,
    ) -> List[Tuple[LeafNode, str]]:
        doc_title = file_path.stem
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
                lvl = len(m.group(1))
                text = m.group(2).strip()
                if lvl == 1 and doc_title == file_path.stem:
                    doc_title = text
                headings.append((idx, lvl, text))

        if not headings:
            body = "\n".join(lines)
            node = LeafNode(
                uri=f"doc://{rel_key}",
                branch=self.branch,
                title=doc_title,
                summary=body[:180].replace("\n", " "),
                path=rel_key,
                start_line=1,
                end_line=max(1, len(lines)),
                tags=list(tags or []),
            )
            return [(node, body)]

        sections: List[Tuple[LeafNode, str]] = []
        for i, (start_ln, _lvl, heading) in enumerate(headings):
            end_ln = headings[i + 1][0] - 1 if i + 1 < len(headings) else len(lines)
            sec_text = "\n".join(lines[start_ln - 1 : end_ln])
            preview_lines = [ln.strip() for ln in sec_text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
            node = LeafNode(
                uri=f"doc://{rel_key}#{heading}",
                branch=self.branch,
                title=f"{doc_title} :: {heading}",
                summary=" ".join(preview_lines)[:180],
                path=rel_key,
                start_line=start_ln,
                end_line=end_ln,
                tags=list(tags or []),
            )
            sections.append((node, sec_text))
        return sections

    def _split_sections_by_key(self, rel_key: str, file_path: pathlib.Path) -> List[Tuple[LeafNode, str]]:
        try:
            lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
        return self._split_sections_from_lines(rel_key, file_path, lines)

    def _split_sections(self, root: pathlib.Path, file_path: pathlib.Path) -> List[Tuple[LeafNode, str]]:
        rel_path = file_path.relative_to(root).as_posix()
        return self._split_sections_by_key(rel_path, file_path)

    def list_leaves(self, root: Optional[pathlib.Path] = None) -> List[LeafNode]:
        leaves: List[LeafNode] = []
        for rel_key, fp in self._iter_entries(root):
            title = fp.stem
            head_lines: List[str] = []
            try:
                with fp.open("r", encoding="utf-8", errors="replace") as f:
                    for _ in range(25):
                        ln = f.readline()
                        if not ln:
                            break
                        head_lines.append(ln.rstrip("\r\n"))
                        m = HEADING_RE.match(ln)
                        if m and len(m.group(1)) == 1 and title == fp.stem:
                            title = m.group(2).strip()
            except OSError:
                pass
            tags, _ = self._extract_frontmatter_fields(head_lines)
            leaves.append(
                LeafNode(uri=f"doc://{rel_key}", branch=self.branch, title=title, summary=rel_key, path=rel_key, tags=tags)
            )
        return leaves

    def search_with_leaves(
        self, query: str, root: Optional[pathlib.Path] = None, limit: int = 8
    ) -> Tuple[List[Tuple[int, LeafNode]], List[LeafNode]]:
        terms, cjk_chars, phrase = tokenize_query(query)
        leaves: List[LeafNode] = []
        scored: List[Tuple[int, LeafNode]] = []
        for rel_key, fp in self._iter_entries(root):
            title = fp.stem
            try:
                lines = fp.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                leaves.append(
                    LeafNode(uri=f"doc://{rel_key}", branch=self.branch, title=title, summary=rel_key, path=rel_key)
                )
                continue
            for ln in lines[:25]:
                m = HEADING_RE.match(ln)
                if m and len(m.group(1)) == 1:
                    title = m.group(2).strip()
                    break
            tags, alias_text = self._extract_frontmatter_fields(lines)
            leaves.append(
                LeafNode(
                    uri=f"doc://{rel_key}",
                    branch=self.branch,
                    title=title,
                    summary=rel_key,
                    path=rel_key,
                    tags=list(tags),
                )
            )
            for node, sec_text in self._split_sections_from_lines(rel_key, fp, lines, tags=tags):
                heading = node.uri.split("#", 1)[1] if "#" in node.uri else ""
                score_title = f"{node.path} {node.title} {alias_text}".strip() if alias_text else f"{node.path} {node.title}"
                s = score_text(terms, cjk_chars, phrase, score_title, sec_text, heading=heading)
                if s > 0:
                    scored.append((s, node))
        scored.sort(key=lambda item: item[0], reverse=True)
        return scored[:limit], leaves

    def search(self, query: str, root: Optional[pathlib.Path] = None, limit: int = 8) -> List[Tuple[int, LeafNode]]:
        hits, _ = self.search_with_leaves(query, root=root, limit=limit)
        return hits

    def _resolve_target_file(self, rel_key: str, root: Optional[pathlib.Path]) -> Optional[pathlib.Path]:
        if rel_key.startswith("mount/"):
            rest = rel_key[len("mount/") :]
            if "/" not in rest:
                alias, sub_rel = rest, ""
            else:
                alias, sub_rel = rest.split("/", 1)
            matched = [m for m in self._doc_mounts(root) if m.alias == alias]
            if not matched:
                return None
            m = matched[0]
            if m.path.is_file():
                if not sub_rel or sub_rel == m.path.name:
                    return m.path
                return None
            cand = safe_rel_subpath(m.path, sub_rel)
            if cand is not None and cand.is_file() and cand.name.lower().endswith((".md", ".markdown")):
                return cand
            return None

        if root is None:
            return None
        cand = safe_rel_subpath(root, rel_key)
        if cand is None or not cand.is_file() or not cand.name.lower().endswith((".md", ".markdown")):
            return None
        return cand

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

        file_path = self._resolve_target_file(rel_key, root)
        if file_path is None:
            return None

        lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
        total = len(lines)
        rel_offset = max(1, int(offset))
        tags, _ = self._extract_frontmatter_fields(lines)

        if outline:
            doc_title = file_path.stem
            for ln in lines[:25]:
                m = HEADING_RE.match(ln)
                if m and len(m.group(1)) == 1:
                    doc_title = m.group(2).strip()
                    break
            base_node = LeafNode(
                uri=f"doc://{rel_key}",
                branch=self.branch,
                title=doc_title,
                summary=rel_key,
                path=rel_key,
                start_line=1,
                end_line=max(1, total),
                tags=tags,
            )
            sections = self._split_sections_from_lines(rel_key, file_path, lines, tags=tags)
            heading_sections = [pair for pair in sections if "#" in pair[0].uri]
            if not heading_sections:
                body = (
                    f"# Outline: {rel_key} ({total} lines)\n\n"
                    f"_(No Markdown headings found — activate `doc://{rel_key}` with offset=1 "
                    f"to read L1-L{min(total, MAX_SECTION_LINES)}.)_"
                )
                return base_node, body
            toc_lines = [f"# Outline: {rel_key} ({total} lines, {len(heading_sections)} section(s))", ""]
            for sec_node, _ in heading_sections:
                s_l = sec_node.start_line or 1
                e_l = sec_node.end_line or total
                h_title = sec_node.uri.split("#", 1)[1]
                toc_lines.append(f"- L{s_l}-L{e_l} ({e_l - s_l + 1}L) `{sec_node.uri}` — {h_title}")
            return base_node, "\n".join(toc_lines)

        if heading_q:
            sections = self._split_sections_from_lines(rel_key, file_path, lines, tags=tags)
            ql = heading_q.strip().lower()
            exact = [pair for pair in sections if pair[0].uri.split("#", 1)[-1].lower() == ql]
            partial = [pair for pair in sections if ql in pair[0].uri.split("#", 1)[-1].lower()]
            chosen = exact[0] if exact else (partial[0] if partial else None)
            if not chosen:
                return None
            node, _ = chosen
            base_start = node.start_line or 1
            target_end = node.end_line or total
            s_ln = min(target_end, base_start + rel_offset - 1) if total > 0 else 1
            e_ln = min(target_end, s_ln + MAX_SECTION_LINES - 1)
        else:
            base_start = 1
            target_end = total
            s_ln = min(max(1, total), rel_offset)
            e_ln = min(total, s_ln + MAX_SECTION_LINES - 1)
            node = LeafNode(
                uri=f"doc://{rel_key}",
                branch=self.branch,
                title=file_path.stem,
                summary=rel_key,
                path=rel_key,
                start_line=s_ln,
                end_line=e_ln,
                tags=tags,
            )

        numbered = "\n".join(f"L{ln}: {lines[ln - 1]}" for ln in range(s_ln, e_ln + 1)) if total > 0 else ""
        header = f"# {rel_key} (L{s_ln}-L{e_ln} of {total})"
        body = f"{header}\n\n{numbered}"
        if e_ln < target_end:
            next_offset = (e_ln - base_start) + 2
            body += (
                f"\n\n... [Truncated at {MAX_SECTION_LINES} lines — "
                f"pass offset={next_offset} to read L{e_ln + 1}-L{target_end}]"
            )
            if heading_q is None:
                sections = self._split_sections_from_lines(rel_key, file_path, lines, tags=tags)
                sec_hints = [f"`{sn.uri}`" for sn, _ in sections if "#" in sn.uri][:8]
                if sec_hints:
                    body += "\n[📑 Doc Sections]: " + ", ".join(sec_hints)
        return node, body

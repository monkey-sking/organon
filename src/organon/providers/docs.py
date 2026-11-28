"""Docs branch provider (doc://<rel_path>[#<heading>])."""

from __future__ import annotations

import os
import pathlib
import re
from typing import List, Optional, Tuple

from ..models import LeafNode
from .text_utils import score_text, tokenize_query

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

    def _iter_doc_roots(self, root: pathlib.Path) -> List[pathlib.Path]:
        wanted_dirs = {n.lower() for n in DOC_ROOT_NAMES}
        mono_Names = {n.lower() for n in MONOREPO_CONTAINERS}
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
            elif low in mono_Names:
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

    def _iter_files(self, root: pathlib.Path) -> List[pathlib.Path]:
        files: List[pathlib.Path] = []
        seen_inodes: set[tuple[int, int]] = set()
        wanted_top = {n.lower() for n in TOP_LEVEL_DOCS}

        try:
            root_entries = sorted(root.iterdir(), key=lambda p: p.name)
        except OSError:
            return files

        for p in root_entries:
            if p.is_file() and p.name.lower() in wanted_top:
                try:
                    st = p.stat()
                except OSError:
                    continue
                key = (st.st_dev, st.st_ino)
                if key not in seen_inodes:
                    seen_inodes.add(key)
                    files.append(p)

        for docs_dir in self._iter_doc_roots(root):
            for dirpath, dirnames, filenames in os.walk(docs_dir):
                dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_DIRS)
                for fn in sorted(filenames):
                    if not fn.lower().endswith((".md", ".markdown")):
                        continue
                    fp = pathlib.Path(dirpath) / fn
                    try:
                        st = fp.stat()
                    except OSError:
                        continue
                    key = (st.st_dev, st.st_ino)
                    if key not in seen_inodes:
                        seen_inodes.add(key)
                        files.append(fp)
        return files

    def _split_sections(self, root: pathlib.Path, file_path: pathlib.Path) -> List[Tuple[LeafNode, str]]:
        rel_path = file_path.relative_to(root).as_posix()
        try:
            lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []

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
                uri=f"doc://{rel_path}",
                branch=self.branch,
                title=doc_title,
                summary=body[:180].replace("\n", " "),
                path=rel_path,
                start_line=1,
                end_line=max(1, len(lines)),
            )
            return [(node, body)]

        sections: List[Tuple[LeafNode, str]] = []
        for i, (start_ln, _lvl, heading) in enumerate(headings):
            end_ln = headings[i + 1][0] - 1 if i + 1 < len(headings) else len(lines)
            sec_text = "\n".join(lines[start_ln - 1 : end_ln])
            preview_lines = [ln.strip() for ln in sec_text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
            node = LeafNode(
                uri=f"doc://{rel_path}#{heading}",
                branch=self.branch,
                title=f"{doc_title} :: {heading}",
                summary=" ".join(preview_lines)[:180],
                path=rel_path,
                start_line=start_ln,
                end_line=end_ln,
            )
            sections.append((node, sec_text))
        return sections

    def list_leaves(self, root: Optional[pathlib.Path] = None) -> List[LeafNode]:
        if root is None or not root.is_dir():
            return []
        leaves: List[LeafNode] = []
        for fp in self._iter_files(root):
            rel = fp.relative_to(root).as_posix()
            title = fp.stem
            try:
                with fp.open("r", encoding="utf-8", errors="replace") as f:
                    for _ in range(25):
                        ln = f.readline()
                        if not ln:
                            break
                        m = HEADING_RE.match(ln)
                        if m and len(m.group(1)) == 1:
                            title = m.group(2).strip()
                            break
            except OSError:
                pass
            leaves.append(LeafNode(uri=f"doc://{rel}", branch=self.branch, title=title, summary=rel, path=rel))
        return leaves

    def search(self, query: str, root: Optional[pathlib.Path] = None, limit: int = 8) -> List[Tuple[int, LeafNode]]:
        if root is None or not root.is_dir():
            return []
        terms, cjk_chars, phrase = tokenize_query(query)
        scored: List[Tuple[int, LeafNode]] = []
        for fp in self._iter_files(root):
            for node, sec_text in self._split_sections(root, fp):
                heading = node.uri.split("#", 1)[1] if "#" in node.uri else ""
                s = score_text(terms, cjk_chars, phrase, f"{node.path} {node.title}", sec_text, heading=heading)
                if s > 0:
                    scored.append((s, node))
        scored.sort(key=lambda item: item[0], reverse=True)
        return scored[:limit]

    def activate(
        self,
        target: str,
        root: Optional[pathlib.Path] = None,
        offset: int = 1,
    ) -> Optional[Tuple[LeafNode, str]]:
        if root is None:
            return None
        root_resolved = root.resolve()
        if "#" in target:
            rel_path, heading_q = target.split("#", 1)
        else:
            rel_path, heading_q = target, None

        file_path = (root_resolved / rel_path).resolve()
        try:
            file_path.relative_to(root_resolved)
        except ValueError:
            return None
        if not file_path.is_file():
            return None

        lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
        total = len(lines)
        rel_offset = max(1, int(offset))

        if heading_q:
            sections = self._split_sections(root_resolved, file_path)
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
                uri=f"doc://{rel_path}",
                branch=self.branch,
                title=file_path.stem,
                summary=rel_path,
                path=rel_path,
                start_line=s_ln,
                end_line=e_ln,
            )

        numbered = "\n".join(f"L{ln}: {lines[ln - 1]}" for ln in range(s_ln, e_ln + 1)) if total > 0 else ""
        header = f"# {rel_path} (L{s_ln}-L{e_ln} of {total})"
        body = f"{header}\n\n{numbered}"
        if e_ln < target_end:
            next_offset = (e_ln - base_start) + 2
            body += (
                f"\n\n... [Truncated at {MAX_SECTION_LINES} lines — "
                f"pass offset={next_offset} to read L{e_ln + 1}-L{target_end}]"
            )
        return node, body

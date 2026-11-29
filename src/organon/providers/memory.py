"""Memory branch provider: bridges AMH (BOOTSTRAP, search, recall), native AI memory notes, & mounted memory dirs."""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
from typing import Dict, List, Optional, Tuple

from ..models import LeafNode
from ..mounts import load_mounts, mounts_for_branch, walk_markdown_files
from .text_utils import score_text, tokenize_query

MAX_MEMORY_LINES = 200
MEM_EXCLUDED_DIRS = {"Archive", "archive", "deprecated", "legacy", ".git", "node_modules", ".obsidian", ".trash"}


def _resolve_cli_bin(name: str, home: Optional[pathlib.Path] = None) -> Optional[str]:
    """Find CLI binary across PATH and common user/Homebrew dirs (sandbox PermissionError-safe)."""
    try:
        found = shutil.which(name)
        if found:
            return found
    except OSError:
        pass
    cands = [
        (home or pathlib.Path.home()) / ".local" / "bin" / name,
        (home or pathlib.Path.home()) / "bin" / name,
    ]
    if home is None:
        cands.extend(
            [
                pathlib.Path("/opt/homebrew/bin") / name,
                pathlib.Path("/usr/local/bin") / name,
            ]
        )
    for cand in cands:
        try:
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
        except OSError:
            continue
    return None


def claude_slug_matches_root(proj_slug: str, root: Optional[pathlib.Path]) -> bool:
    """Check whether a `~/.claude/projects/<slug>` folder corresponds to `root`."""
    if root is None or not proj_slug:
        return False
    try:
        resolved = root.resolve()
    except OSError:
        resolved = root
    slug_norm = proj_slug.strip("-").lower()
    full_dash = str(resolved).strip("/").replace("/", "-").replace("_", "-").lower()
    slug_norm_dash = slug_norm.replace("_", "-")
    if slug_norm_dash == full_dash:
        return True
    repo_name = resolved.name.lower().replace("_", "-")
    if repo_name and (slug_norm_dash == repo_name or slug_norm_dash.endswith(f"-{repo_name}")):
        return True
    return False


class MemoryProvider:
    branch = "memory"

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

    def _bootstrap_path(self) -> pathlib.Path:
        return self._home() / ".ai-memory" / "BOOTSTRAP.md"

    def _discover_memory_files(
        self, root: Optional[pathlib.Path] = None
    ) -> Dict[str, Tuple[LeafNode, pathlib.Path, Optional[str]]]:
        """Discover standalone host memory files + mounted memory folders/files."""
        h = self._home()
        items: Dict[str, Tuple[LeafNode, pathlib.Path, Optional[str]]] = {}
        candidates: List[Tuple[str, pathlib.Path, Optional[str]]] = []

        claude_projects = h / ".claude" / "projects"
        if claude_projects.is_dir():
            for fp in sorted(claude_projects.glob("*/memory/*.md")):
                if fp.is_file():
                    proj_slug = fp.parent.parent.name
                    candidates.append((f"host/claude/{proj_slug}/{fp.name}", fp, proj_slug))

        host_mem_dirs = (
            ("workbuddy", h / ".workbuddy" / "memory"),
            ("cursor", h / ".cursor" / "memories"),
            ("codebuddy", h / ".codebuddy" / "memory"),
        )
        for host_name, mdir in host_mem_dirs:
            if mdir.is_dir():
                for sub_rel, fp in walk_markdown_files(mdir, MEM_EXCLUDED_DIRS):
                    candidates.append((f"host/{host_name}/{sub_rel}", fp, None))

        agy_knowledge = h / ".gemini" / "antigravity" / "knowledge"
        if agy_knowledge.is_dir():
            for sub_rel, fp in walk_markdown_files(agy_knowledge, MEM_EXCLUDED_DIRS):
                candidates.append((f"host/antigravity/{sub_rel}", fp, None))

        mem_mounts = mounts_for_branch(
            load_mounts(
                root=root,
                home=self.home,
                mounts_path=self.mounts_path,
                include_global=self.include_global_mounts,
            ),
            "memory",
        )
        for m in mem_mounts:
            if m.path.is_file():
                candidates.append((f"mount/{m.alias}/{m.path.name}", m.path, None))
            elif m.path.is_dir():
                for sub_rel, fp in walk_markdown_files(m.path, MEM_EXCLUDED_DIRS):
                    candidates.append((f"mount/{m.alias}/{sub_rel}", fp, None))

        for key, fp, proj_slug in candidates:
            if key in items:
                continue
            try:
                lines = fp.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            preview = " ".join(ln.strip() for ln in lines[:8] if ln.strip())[:160]
            scope_prefix = ""
            if proj_slug is not None and root is not None:
                if claude_slug_matches_root(proj_slug, root):
                    scope_prefix = "[current-repo] "
                else:
                    scope_prefix = "[other-project] "
            node = LeafNode(
                uri=f"memory://{key}",
                branch=self.branch,
                title=key,
                summary=(scope_prefix + (preview or fp.name))[:180],
                path=str(fp),
                start_line=1,
                end_line=max(1, len(lines)),
            )
            items[key] = (node, fp, proj_slug)
        return items

    def list_leaves(self, root: Optional[pathlib.Path] = None) -> List[LeafNode]:
        leaves: List[LeafNode] = []
        bp = self._bootstrap_path()
        if bp.is_file():
            leaves.append(
                LeafNode(
                    uri="memory://bootstrap",
                    branch=self.branch,
                    title="AI Memory Hub Bootstrap",
                    summary="Compact cross-AI startup essentials (~5 KB)",
                    path=str(bp),
                )
            )
            try:
                for idx, line in enumerate(bp.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
                    if line.startswith("- ["):
                        leaves.append(
                            LeafNode(
                                uri=f"memory://bootstrap#L{idx}",
                                branch=self.branch,
                                title=line[:72],
                                summary=line[:180],
                                path=str(bp),
                                start_line=idx,
                                end_line=idx,
                            )
                        )
            except OSError:
                pass

        for node, _, _ in self._discover_memory_files(root=root).values():
            leaves.append(node)
        return leaves

    def search(self, query: str, root: Optional[pathlib.Path] = None, limit: int = 8) -> List[Tuple[int, LeafNode]]:
        terms, cjk_chars, phrase = tokenize_query(query)
        scored: List[Tuple[int, LeafNode]] = []
        bp = self._bootstrap_path()
        if bp.is_file():
            try:
                bp_lines = bp.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                bp_lines = []
            for idx, line in enumerate(bp_lines, start=1):
                if not line.strip():
                    continue
                s = score_text(terms, cjk_chars, phrase, "bootstrap", line)
                if s > 0:
                    scored.append(
                        (
                            s,
                            LeafNode(
                                uri=f"memory://bootstrap#L{idx}",
                                branch=self.branch,
                                title=f"BOOTSTRAP L{idx}",
                                summary=line.strip()[:180],
                                path=str(bp),
                                start_line=idx,
                                end_line=idx,
                            ),
                        )
                    )

        for node, fp, proj_slug in self._discover_memory_files(root=root).values():
            try:
                body = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            s = score_text(terms, cjk_chars, phrase, node.title, body)
            if s > 0:
                if proj_slug is not None and root is not None:
                    if claude_slug_matches_root(proj_slug, root):
                        s += 45
                    else:
                        s = max(1, int(s * 0.35))
                scored.append((s, node))

        q_clean = query.strip()
        amh_bin = _resolve_cli_bin("ai-memory-hub", home=self.home)
        if amh_bin and q_clean:
            scored.append(
                (
                    15,
                    LeafNode(
                        uri=f"memory://search/{q_clean}",
                        branch=self.branch,
                        title=f"AMH Ledger Search: {q_clean}",
                        summary=f"Run `ai-memory-hub search {q_clean}` across shared AI memories",
                    ),
                )
            )
            scored.append(
                (
                    14,
                    LeafNode(
                        uri=f"memory://recall/{q_clean}",
                        branch=self.branch,
                        title=f"AMH Cross-AI Turn Recall: {q_clean}",
                        summary=f"Run `ai-memory-hub capture recall {q_clean}` across captured AI conversations",
                    ),
                )
            )
        scored.sort(key=lambda item: item[0], reverse=True)
        return scored[:limit]

    def activate(
        self,
        target: str,
        root: Optional[pathlib.Path] = None,
        offset: int = 1,
    ) -> Optional[Tuple[LeafNode, str]]:
        bp = self._bootstrap_path()
        rel_offset = max(1, int(offset))

        if target == "bootstrap":
            if not bp.is_file():
                return None
            lines = bp.read_text(encoding="utf-8", errors="replace").splitlines()
            total = len(lines)
            s_ln = min(max(1, total), rel_offset)
            e_ln = min(total, s_ln + MAX_MEMORY_LINES - 1)
            clipped = "\n".join(lines[s_ln - 1 : e_ln]) if total > 0 else ""
            if e_ln < total:
                clipped += f"\n\n... [Truncated after {MAX_MEMORY_LINES} lines — pass offset={e_ln + 1} to read L{e_ln + 1}-L{total}]"
            node = LeafNode(uri="memory://bootstrap", branch=self.branch, title="BOOTSTRAP.md", summary="Startup memory", path=str(bp))
            return node, f"# AI Memory Bootstrap\nPath: {bp}\n\n{clipped}"

        if target.startswith("bootstrap#L"):
            if not bp.is_file():
                return None
            try:
                ln = int(target.split("#L", 1)[1])
            except ValueError:
                return None
            lines = bp.read_text(encoding="utf-8", errors="replace").splitlines()
            if 1 <= ln <= len(lines):
                node = LeafNode(uri=f"memory://{target}", branch=self.branch, title=f"BOOTSTRAP L{ln}", summary=lines[ln - 1][:180], path=str(bp))
                return node, f"# AI Memory Bootstrap L{ln}\n\n{lines[ln - 1]}"
            return None

        if target.startswith(("host/", "mount/")):
            all_items = self._discover_memory_files(root=root)
            pair = all_items.get(target)
            if not pair:
                return None
            node, fp, _ = pair
            lines = fp.read_text(encoding="utf-8", errors="replace").splitlines()
            total = len(lines)
            s_ln = min(max(1, total), rel_offset)
            e_ln = min(total, s_ln + MAX_MEMORY_LINES - 1)
            clipped = "\n".join(lines[s_ln - 1 : e_ln]) if total > 0 else ""
            if e_ln < total:
                clipped += f"\n\n... [truncated after {MAX_MEMORY_LINES} lines — pass offset={e_ln + 1} to read L{e_ln + 1}-L{total}]"
            label = "Mounted AI Memory" if target.startswith("mount/") else "Host AI Memory"
            return node, f"# {label}: {node.title}\nPath: {fp}\n\n{clipped}"

        amh_bin = _resolve_cli_bin("ai-memory-hub", home=self.home)
        if target.startswith("search/"):
            q = target[len("search/") :]
            if not amh_bin:
                return None
            proc = subprocess.run(
                [amh_bin, "search", q, "--limit", "8"],
                capture_output=True,
                text=True,
                timeout=8,
            )
            out = (proc.stdout or proc.stderr or "").strip()
            node = LeafNode(uri=f"memory://{target}", branch=self.branch, title=f"AMH Search: {q}", summary=q)
            return node, f"# AMH Search: {q}\n\n{out}"

        if target.startswith("recall/"):
            q = target[len("recall/") :]
            if not amh_bin:
                return None
            proc = subprocess.run(
                [amh_bin, "capture", "recall", q, "--limit", "6"],
                capture_output=True,
                text=True,
                timeout=8,
            )
            out = (proc.stdout or proc.stderr or "").strip()
            node = LeafNode(uri=f"memory://{target}", branch=self.branch, title=f"AMH Cross-AI Recall: {q}", summary=q)
            return node, f"# AMH Cross-AI Conversation Recall: {q}\n\n{out}"

        return None

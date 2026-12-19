"""Memory branch provider: bridges AMH (BOOTSTRAP, search, recall), native AI memory notes, & mounted memory dirs."""

from __future__ import annotations

import pathlib
from typing import Dict, List, Optional, Tuple

from ..amh_bridge import (
    amh_ingested_native_paths,
    amh_list_corrections,
    amh_list_fleeting,
    amh_search,
    format_amh_results,
    is_amh_active,
    resolve_amh_bin,
    resolve_amh_dir,
)
from ..models import LeafNode
from ..mounts import load_mounts, mounts_for_branch, walk_markdown_files
from .text_utils import score_text, tokenize_query

MAX_MEMORY_LINES = 200
MEM_EXCLUDED_DIRS = {"Archive", "archive", "deprecated", "legacy", ".git", "node_modules", ".obsidian", ".trash"}


def _resolve_cli_bin(name: str, home: Optional[pathlib.Path] = None) -> Optional[str]:
    """Backwards-compatible helper preserved for existing callers/tests."""
    if name in ("ai-memory-hub", "amh"):
        return resolve_amh_bin(home=home)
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
        return resolve_amh_dir(self.home) / "BOOTSTRAP.md"

    def _discover_memory_files_with_text(
        self,
        root: Optional[pathlib.Path] = None,
        bootstrap_text: Optional[str] = None,
    ) -> Dict[str, Tuple[LeafNode, pathlib.Path, Optional[str], str]]:
        """Discover standalone host memory files + mounted memory folders/files, retaining read text."""
        h = self._home()
        items: Dict[str, Tuple[LeafNode, pathlib.Path, Optional[str], str]] = {}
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

        # Avoid duplicate scanning of Codex native summaries when AMH already owns native-memory audit;
        # keep standalone fallback when AMH is not installed.
        amh_present = is_amh_active(home=self.home)
        if not amh_present:
            for rel_codex in (".codex/memories_v2/memory_summary.md", ".codex/memories/memory_summary.md"):
                cfp = h / rel_codex
                if cfp.is_file():
                    candidates.append((f"host/codex/{cfp.name}", cfp, None))
                    break

        ingested_paths = (
            amh_ingested_native_paths(home=self.home, bootstrap_text=bootstrap_text)
            if amh_present
            else set()
        )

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
            # Deduplicate host memory files that AMH has already merged into BOOTSTRAP/ledger.
            if key.startswith("host/") and ingested_paths:
                try:
                    resolved_fp = str(fp.resolve())
                except OSError:
                    resolved_fp = str(fp)
                if resolved_fp in ingested_paths:
                    continue
            try:
                raw_text = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            lines = raw_text.splitlines()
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
            items[key] = (node, fp, proj_slug, raw_text)
        return items

    def _discover_memory_files(
        self, root: Optional[pathlib.Path] = None
    ) -> Dict[str, Tuple[LeafNode, pathlib.Path, Optional[str]]]:
        """Discover standalone host memory files + mounted memory folders/files."""
        return {
            k: (node, fp, proj_slug)
            for k, (node, fp, proj_slug, _raw) in self._discover_memory_files_with_text(root=root).items()
        }

    def list_leaves(self, root: Optional[pathlib.Path] = None) -> List[LeafNode]:
        leaves: List[LeafNode] = []
        bp = self._bootstrap_path()
        bp_text: Optional[str] = None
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
                bp_text = bp.read_text(encoding="utf-8", errors="replace")
                for idx, line in enumerate(bp_text.splitlines(), start=1):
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

        if is_amh_active(home=self.home):
            leaves.append(
                LeafNode(
                    uri="memory://amh/corrections",
                    branch=self.branch,
                    title="AMH Cross-AI Corrections",
                    summary="Live cross-AI durable corrections from AMH (HTTP / read-only FTS5 / BOOTSTRAP)",
                )
            )
            leaves.append(
                LeafNode(
                    uri="memory://amh/fleeting",
                    branch=self.branch,
                    title="AMH Fleeting Staging Inbox",
                    summary="Unreviewed fleeting thoughts staged in AMH awaiting review/promotion",
                )
            )

        for node, _, _, _ in self._discover_memory_files_with_text(root=root, bootstrap_text=bp_text).values():
            leaves.append(node)
        return leaves

    def search_with_leaves(
        self, query: str, root: Optional[pathlib.Path] = None, limit: int = 8
    ) -> Tuple[List[Tuple[int, LeafNode]], List[LeafNode]]:
        terms, cjk_chars, phrase = tokenize_query(query)
        leaves: List[LeafNode] = []
        scored: List[Tuple[int, LeafNode]] = []
        bp = self._bootstrap_path()
        bp_text: Optional[str] = None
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
                bp_text = bp.read_text(encoding="utf-8", errors="replace")
                bp_lines = bp_text.splitlines()
            except OSError:
                bp_lines = []
            for idx, line in enumerate(bp_lines, start=1):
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

        amh_active = is_amh_active(home=self.home)
        if amh_active:
            leaves.append(
                LeafNode(
                    uri="memory://amh/corrections",
                    branch=self.branch,
                    title="AMH Cross-AI Corrections",
                    summary="Live cross-AI durable corrections from AMH (HTTP / read-only FTS5 / BOOTSTRAP)",
                )
            )
            leaves.append(
                LeafNode(
                    uri="memory://amh/fleeting",
                    branch=self.branch,
                    title="AMH Fleeting Staging Inbox",
                    summary="Unreviewed fleeting thoughts staged in AMH awaiting review/promotion",
                )
            )

        for node, _fp, proj_slug, body in self._discover_memory_files_with_text(
            root=root, bootstrap_text=bp_text
        ).values():
            leaves.append(node)
            s = score_text(terms, cjk_chars, phrase, node.title, body)
            if s > 0:
                if proj_slug is not None and root is not None:
                    if claude_slug_matches_root(proj_slug, root):
                        s += 45
                    else:
                        s = max(1, int(s * 0.35))
                scored.append((s, node))

        q_clean = query.strip()
        if q_clean and amh_active:
            scored.append(
                (
                    15,
                    LeafNode(
                        uri=f"memory://search/{q_clean}",
                        branch=self.branch,
                        title=f"AMH Ledger Search: {q_clean}",
                        summary=f"Query AMH shared memories (HTTP FTS5 / read-only DB / CLI) for `{q_clean}`",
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
                        summary=f"Recall captured cross-AI conversation turns from AMH for `{q_clean}`",
                    ),
                )
            )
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

        if target == "amh/corrections":
            corr = amh_list_corrections(limit=30, home=self.home)
            items = corr["items"]
            mode = corr["mode"]
            if mode == "unavailable":
                return None
            lines = [f"# AMH Cross-AI Corrections (via {mode}, {len(items)} items)", ""]
            for c in items:
                lines.append(f"- `{c['uri']}` — {c['summary']}")
            if not items:
                lines.append("_(No active correction records found.)_")
            node = LeafNode(
                uri="memory://amh/corrections",
                branch=self.branch,
                title="AMH Cross-AI Corrections",
                summary=f"{len(items)} active correction record(s) via {mode}",
            )
            return node, "\n".join(lines)

        if target.startswith("amh/correction/"):
            cid = target[len("amh/correction/") :].strip()
            corr = amh_list_corrections(limit=50, home=self.home)
            for c in corr["items"]:
                if c.get("id") == cid:
                    node = LeafNode(
                        uri=f"memory://{target}",
                        branch=self.branch,
                        title=f"AMH Correction: {cid}",
                        summary=c["summary"],
                    )
                    return node, f"# AMH Cross-AI Correction ({cid})\n\n{c['summary']}"
            return None

        if target == "amh/fleeting":
            fl = amh_list_fleeting(limit=30, home=self.home)
            items = fl["items"]
            mode = fl["mode"]
            if mode == "unavailable":
                return None
            lines = [f"# AMH Fleeting Staging Inbox (via {mode}, {len(items)} items)", ""]
            for it in items:
                meta = [f"kind={it['kind']}"]
                if it.get("project"):
                    meta.append(f"project={it['project']}")
                if it.get("ts"):
                    meta.append(it["ts"][:19])
                lines.append(f"- `{it['id']}` [{', '.join(meta)}] {it['summary']}")
            if not items:
                lines.append("_(No pending fleeting thoughts.)_")
            node = LeafNode(
                uri="memory://amh/fleeting",
                branch=self.branch,
                title="AMH Fleeting Staging Inbox",
                summary=f"{len(items)} pending fleeting record(s) via {mode}",
            )
            return node, "\n".join(lines)

        if target.startswith("amh/fleeting/"):
            fid = target[len("amh/fleeting/") :].strip()
            if not fid:
                return None
            fl = amh_list_fleeting(limit=50, home=self.home)
            for it in fl["items"]:
                if it.get("id") == fid:
                    meta = [f"kind={it['kind']}"]
                    if it.get("project"):
                        meta.append(f"project={it['project']}")
                    if it.get("source"):
                        meta.append(f"source={it['source']}")
                    if it.get("ts"):
                        meta.append(it["ts"][:19])
                    node = LeafNode(
                        uri=f"memory://{target}",
                        branch=self.branch,
                        title=f"AMH Fleeting: {fid}",
                        summary=it["summary"],
                    )
                    meta_line = f"Metadata: {', '.join(meta)}\n\n" if meta else ""
                    return node, f"# AMH Fleeting ({fid})\n{meta_line}{it['summary']}"
            return None

        if target.startswith("search/"):
            q = target[len("search/") :]
            res = amh_search(q, entity_type="memory", limit=8, home=self.home)
            if res["mode"] == "unavailable":
                return None
            node = LeafNode(
                uri=f"memory://{target}",
                branch=self.branch,
                title=f"AMH Search: {q}",
                summary=f"via {res['mode']}",
            )
            return node, format_amh_results(res, f"AMH Search: {q}")

        if target.startswith("recall/"):
            q = target[len("recall/") :]
            res = amh_search(q, entity_type="memory", limit=6, recall_turns=True, home=self.home)
            if res["mode"] == "unavailable":
                return None
            node = LeafNode(
                uri=f"memory://{target}",
                branch=self.branch,
                title=f"AMH Cross-AI Recall: {q}",
                summary=f"via {res['mode']}",
            )
            return node, format_amh_results(res, f"AMH Cross-AI Conversation Recall: {q}")

        rel = target.strip()
        if not rel or rel.startswith("/"):
            return None
        amh_base = resolve_amh_dir(self.home)
        try:
            resolved_base = amh_base.resolve()
            resolved_target = (amh_base / rel).resolve()
        except OSError:
            return None
        if not resolved_target.is_relative_to(resolved_base) or not resolved_target.is_file():
            return None
        try:
            lines = resolved_target.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return None
        total = len(lines)
        s_ln = min(max(1, total), rel_offset)
        e_ln = min(total, s_ln + MAX_MEMORY_LINES - 1)
        clipped = "\n".join(lines[s_ln - 1 : e_ln]) if total > 0 else ""
        if e_ln < total:
            clipped += f"\n\n... [truncated after {MAX_MEMORY_LINES} lines — pass offset={e_ln + 1} to read L{e_ln + 1}-L{total}]"
        rel_posix = resolved_target.relative_to(resolved_base).as_posix()
        preview = " ".join(ln.strip() for ln in lines[:8] if ln.strip())[:160]
        node = LeafNode(
            uri=f"memory://{rel_posix}",
            branch=self.branch,
            title=resolved_target.name,
            summary=(preview or resolved_target.name)[:180],
            path=str(resolved_target),
            start_line=1,
            end_line=max(1, total),
        )
        return node, f"# AI Memory File: {rel_posix}\nPath: {resolved_target}\n\n{clipped}"

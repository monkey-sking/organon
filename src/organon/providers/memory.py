"""Memory branch provider (thin adapter over ai-memory-hub BOOTSTRAP.md & search)."""

from __future__ import annotations

import pathlib
import shutil
import subprocess
from typing import List, Optional, Tuple

from ..models import LeafNode
from .text_utils import score_text, tokenize_query


class MemoryProvider:
    branch = "memory"

    def _bootstrap_path(self) -> pathlib.Path:
        return pathlib.Path.home() / ".ai-memory" / "BOOTSTRAP.md"

    def list_leaves(self, root: Optional[pathlib.Path] = None) -> List[LeafNode]:
        bp = self._bootstrap_path()
        if not bp.is_file():
            return []
        leaves = [
            LeafNode(
                uri="memory://bootstrap",
                branch=self.branch,
                title="AI Memory Hub Bootstrap",
                summary="Compact startup essentials (~5 KB)",
                path=str(bp),
            )
        ]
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
        return leaves

    def search(self, query: str, root: Optional[pathlib.Path] = None, limit: int = 8) -> List[Tuple[int, LeafNode]]:
        terms, cjk_chars, phrase = tokenize_query(query)
        scored: List[Tuple[int, LeafNode]] = []
        bp = self._bootstrap_path()
        if bp.is_file():
            for idx, line in enumerate(bp.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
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

        if shutil.which("ai-memory-hub") and query.strip():
            scored.append(
                (
                    15,
                    LeafNode(
                        uri=f"memory://search/{query.strip()}",
                        branch=self.branch,
                        title=f"AMH Search: {query.strip()}",
                        summary=f"Run `ai-memory-hub search {query.strip()}` on demand",
                    ),
                )
            )
        scored.sort(key=lambda item: item[0], reverse=True)
        return scored[:limit]

    def activate(self, target: str, root: Optional[pathlib.Path] = None) -> Optional[Tuple[LeafNode, str]]:
        bp = self._bootstrap_path()
        if target == "bootstrap":
            if not bp.is_file():
                return None
            text = bp.read_text(encoding="utf-8", errors="replace")
            node = LeafNode(uri="memory://bootstrap", branch=self.branch, title="BOOTSTRAP.md", summary="Startup memory", path=str(bp))
            return node, f"# AI Memory Bootstrap\nPath: {bp}\n\n{text}"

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

        if target.startswith("search/"):
            q = target[len("search/") :]
            if not shutil.which("ai-memory-hub"):
                return None
            proc = subprocess.run(
                ["ai-memory-hub", "search", q, "--limit", "8"],
                capture_output=True,
                text=True,
                timeout=8,
            )
            out = (proc.stdout or proc.stderr or "").strip()
            node = LeafNode(uri=f"memory://{target}", branch=self.branch, title=f"AMH Search: {q}", summary=q)
            return node, f"# AMH Search: {q}\n\n{out}"

        return None

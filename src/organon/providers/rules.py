"""Rules branch provider (rule://<rel_or_global_path>)."""

from __future__ import annotations

import pathlib
from typing import Dict, List, Optional, Tuple

from ..models import LeafNode
from .text_utils import parse_frontmatter, score_text, tokenize_query


class RulesProvider:
    branch = "rule"

    def _collect(self, root: Optional[pathlib.Path]) -> Dict[str, Tuple[LeafNode, pathlib.Path]]:
        items: Dict[str, Tuple[LeafNode, pathlib.Path]] = {}
        candidates: List[Tuple[str, pathlib.Path]] = []

        if root is not None:
            for top in ("AGENTS.md", "GEMINI.md"):
                p = root / top
                if p.is_file():
                    candidates.append((top, p))
            rules_dir = root / ".agents" / "rules"
            if rules_dir.is_dir():
                for p in sorted(rules_dir.glob("*.md")):
                    candidates.append((f".agents/rules/{p.name}", p))

        global_gemini = pathlib.Path.home() / ".gemini" / "GEMINI.md"
        if global_gemini.is_file():
            candidates.append(("global/GEMINI.md", global_gemini))

        for rel_key, fp in candidates:
            try:
                text = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            meta, body = parse_frontmatter(text)
            trig = meta.get("trigger", "always_on")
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
            body = fp.read_text(encoding="utf-8", errors="replace")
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

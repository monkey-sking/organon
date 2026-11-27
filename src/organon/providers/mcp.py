"""MCP branch provider (mcp://<server_name>)."""

from __future__ import annotations

import json
import pathlib
from typing import Dict, List, Optional, Tuple

from ..models import LeafNode
from .text_utils import score_text, tokenize_query


class McpProvider:
    branch = "mcp"

    def _load_servers(self) -> Dict[str, Tuple[LeafNode, Dict[str, object]]]:
        home = pathlib.Path.home()
        servers: Dict[str, Tuple[LeafNode, Dict[str, object]]] = {}

        magpie_lib = home / ".config" / "magpie" / "library.json"
        if magpie_lib.is_file():
            try:
                data = json.loads(magpie_lib.read_text(encoding="utf-8"))
                for item in data.get("mcp", []):
                    if not isinstance(item, dict) or not item.get("name"):
                        continue
                    name = str(item["name"])
                    transport = str(item.get("transport") or ("http" if item.get("url") else "stdio"))
                    target = str(item.get("url") or item.get("command") or "")
                    node = LeafNode(
                        uri=f"mcp://{name}",
                        branch=self.branch,
                        title=name,
                        summary=f"[{transport}] {target}"[:180],
                    )
                    servers[name] = (node, item)
            except (OSError, json.JSONDecodeError):
                pass

        mcp_meta_cfg = home / ".config" / "mcp-meta" / "servers.json"
        if mcp_meta_cfg.is_file():
            try:
                data = json.loads(mcp_meta_cfg.read_text(encoding="utf-8"))
                raw = data.get("servers") or data.get("mcpServers") or {}
                if isinstance(raw, dict):
                    for name, spec in raw.items():
                        if name in servers or not isinstance(spec, dict):
                            continue
                        transport = "http" if spec.get("url") else "stdio"
                        target = str(spec.get("url") or spec.get("command") or "")
                        node = LeafNode(
                            uri=f"mcp://{name}",
                            branch=self.branch,
                            title=str(name),
                            summary=f"[{transport}] {target}"[:180],
                        )
                        servers[str(name)] = (node, spec)
            except (OSError, json.JSONDecodeError):
                pass

        return servers

    def list_leaves(self, root: Optional[pathlib.Path] = None) -> List[LeafNode]:
        return [pair[0] for pair in self._load_servers().values()]

    def search(self, query: str, root: Optional[pathlib.Path] = None, limit: int = 8) -> List[Tuple[int, LeafNode]]:
        terms, cjk_chars, phrase = tokenize_query(query)
        scored: List[Tuple[int, LeafNode]] = []
        for node, spec in self._load_servers().values():
            s = score_text(terms, cjk_chars, phrase, node.title, json.dumps(spec, ensure_ascii=False))
            if s > 0:
                scored.append((s, node))
        scored.sort(key=lambda item: item[0], reverse=True)
        return scored[:limit]

    def activate(self, target: str, root: Optional[pathlib.Path] = None) -> Optional[Tuple[LeafNode, str]]:
        servers = self._load_servers()
        pair = servers.get(target)
        if not pair:
            return None
        node, spec = pair
        body = (
            f"# MCP Server: {node.title}\n"
            f"Summary: {node.summary}\n"
            f"Inspect tools via: mcp_tools(server=\"{node.title}\")\n\n"
            f"```json\n{json.dumps(spec, indent=2, ensure_ascii=False)}\n```"
        )
        return node, body

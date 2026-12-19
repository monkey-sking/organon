"""MCP branch provider (mcp://<server_name>) across Magpie and AI host configs."""

from __future__ import annotations

import json
import pathlib
import re
from typing import Any, Dict, List, Optional, Tuple

from ..models import LeafNode
from .text_utils import score_text, tokenize_query

SECRET_KEY_RE = re.compile(
    r"(token|secret|password|passwd|api[_-]?key|authorization|auth|credential|cookie|bearer)",
    re.IGNORECASE,
)
INLINE_SECRET_ARG_RE = re.compile(
    r"((?:--?[a-z0-9_-]*(?:key|token|secret|password|auth)[a-z0-9_-]*=)|(?:[a-z0-9_-]*(?:key|token|secret|password|authorization)[a-z0-9_-]*:\s*)|(?:Bearer\s+))(\S+)",
    re.IGNORECASE,
)
MAX_HOST_CONFIG_BYTES = 4 * 1024 * 1024


def _redact_value(val: Any, parent_key: str = "") -> Any:
    if parent_key.lower() in ("env", "headers") and isinstance(val, dict):
        return {str(k): "***REDACTED***" for k in val}
    if SECRET_KEY_RE.search(parent_key) and isinstance(val, (str, int, float)):
        return "***REDACTED***"
    if isinstance(val, dict):
        return {str(k): _redact_value(v, parent_key=str(k)) for k, v in val.items()}
    if isinstance(val, list):
        return [_redact_value(item, parent_key=parent_key) for item in val]
    if isinstance(val, str):
        return INLINE_SECRET_ARG_RE.sub(r"\1***REDACTED***", val)
    return val


class McpProvider:
    branch = "mcp"

    def __init__(self, home: Optional[pathlib.Path] = None) -> None:
        self.home = home

    def _home(self) -> pathlib.Path:
        return self.home or pathlib.Path.home()

    @staticmethod
    def _register(
        servers: Dict[str, Tuple[LeafNode, Dict[str, Any]]],
        name: str,
        spec: Dict[str, Any],
        source_label: str,
    ) -> None:
        clean_name = name.strip()
        if not clean_name or clean_name in servers:
            return
        safe_spec = _redact_value(dict(spec))
        safe_spec.setdefault("_source", source_label)
        transport = str(
            safe_spec.get("transport")
            or safe_spec.get("type")
            or ("http" if (safe_spec.get("url") or safe_spec.get("serverUrl")) else "stdio")
        )
        target = str(
            safe_spec.get("url")
            or safe_spec.get("serverUrl")
            or safe_spec.get("command")
            or ""
        )
        node = LeafNode(
            uri=f"mcp://{clean_name}",
            branch="mcp",
            title=clean_name,
            summary=f"[{transport} · {source_label}] {target}"[:180],
        )
        servers[clean_name] = (node, safe_spec)

    @classmethod
    def _load_dict_config(
        cls,
        servers: Dict[str, Tuple[LeafNode, Dict[str, Any]]],
        fp: pathlib.Path,
        source_label: str,
        skip_self_wrappers: bool = False,
    ) -> None:
        try:
            if not fp.is_file() or fp.stat().st_size > MAX_HOST_CONFIG_BYTES:
                return
            data = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(data, dict):
            return
        raw = data.get("mcpServers") or data.get("servers") or data.get("mcp") or {}
        if not isinstance(raw, dict):
            return
        for name, spec in raw.items():
            if not isinstance(spec, dict):
                continue
            if skip_self_wrappers and str(name) in ("organon", "mcp-meta", "magpie"):
                continue
            cls._register(servers, str(name), spec, source_label)

    def _load_servers(self, root: Optional[pathlib.Path] = None) -> Dict[str, Tuple[LeafNode, Dict[str, Any]]]:
        h = self._home()
        servers: Dict[str, Tuple[LeafNode, Dict[str, Any]]] = {}

        if root is not None:
            self._load_dict_config(servers, root / ".mcp.json", "repo:.mcp.json")
            self._load_dict_config(servers, root / ".cursor" / "mcp.json", "repo:.cursor")

        self._load_dict_config(servers, h / ".config" / "mcp-meta" / "servers.json", "mcp-meta", skip_self_wrappers=True)

        magpie_lib = h / ".config" / "magpie" / "library.json"
        if magpie_lib.is_file():
            try:
                data = json.loads(magpie_lib.read_text(encoding="utf-8", errors="replace"))
                for item in data.get("mcp", []):
                    if isinstance(item, dict) and item.get("name"):
                        self._register(servers, str(item["name"]), item, "magpie")
            except (OSError, json.JSONDecodeError):
                pass

        host_configs = (
            (h / ".gemini" / "config" / "mcp_config.json", "antigravity"),
            (h / ".cursor" / "mcp.json", "cursor"),
            (h / ".claude.json", "claude"),
            (h / ".codebuddy" / "mcp.json", "codebuddy"),
            (h / ".codebuddy" / ".mcp.json", "codebuddy"),
            (h / ".workbuddy" / "mcp.json", "workbuddy"),
            (h / ".config" / "opencode" / "opencode.json", "opencode"),
        )
        for fp, label in host_configs:
            self._load_dict_config(servers, fp, label, skip_self_wrappers=True)

        return servers

    def list_leaves(self, root: Optional[pathlib.Path] = None) -> List[LeafNode]:
        return [pair[0] for pair in self._load_servers(root).values()]

    def search_with_leaves(
        self, query: str, root: Optional[pathlib.Path] = None, limit: int = 8
    ) -> Tuple[List[Tuple[int, LeafNode]], List[LeafNode]]:
        terms, cjk_chars, phrase = tokenize_query(query)
        servers = self._load_servers(root)
        leaves: List[LeafNode] = []
        scored: List[Tuple[int, LeafNode]] = []
        for node, spec in servers.values():
            leaves.append(node)
            s = score_text(terms, cjk_chars, phrase, node.title, json.dumps(spec, ensure_ascii=False))
            if s > 0:
                scored.append((s, node))
        scored.sort(key=lambda item: item[0], reverse=True)
        return scored[:limit], leaves

    def search(self, query: str, root: Optional[pathlib.Path] = None, limit: int = 8) -> List[Tuple[int, LeafNode]]:
        hits, _ = self.search_with_leaves(query, root=root, limit=limit)
        return hits

    def activate(self, target: str, root: Optional[pathlib.Path] = None) -> Optional[Tuple[LeafNode, str]]:
        servers = self._load_servers(root)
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

"""Multi-host instruction integration (`orgn hosts [--install]`)."""

from __future__ import annotations

import pathlib
import re
import shutil
from dataclasses import dataclass
from typing import Dict, List, Optional

ORGANON_START = "<!-- ORGANON_CONTEXT_OS v1 -->"
ORGANON_END = "<!-- /ORGANON_CONTEXT_OS -->"

ORGANON_BLOCK = f"""{ORGANON_START}
## Organon Context OS (`orgn` / `organon`)

Prefer sparse progressive disclosure via `orgn` CLI (or `organon` MCP via `mcp-meta`) instead of reading huge docs, rules, or retro folders wholesale:

1. **Role & Separation of Powers**: At task start, run `orgn role --root <repo>` or `orgn role <role> --root <repo>` to mount minimal rules, 0-token spinal reflex gates, and `🛡️` immune antibodies.
2. **Sparse Tree Search & Activation**: Use `orgn search "<query>" --root <repo>` (L1) and `orgn activate "<uri>" --root <repo> --session <id>` (L2) to read bounded sections (<=200 lines, auto-skipping `Archive/` / `05-归档/`) and follow `[⚡ Organon Synapses]` & `[🛡️ Immune Antibodies]`.
3. **Zero-Copy External Mounts**: Mount external vaults/rules/retros/memories directly via `orgn mount add <doc|retro|rule|memory|skill> <alias> <path>` (visible across all `--root` repos; never copy files just to satisfy discovery).
4. **Sleep Pruning**: Periodically run `orgn prune` (or `orgn prune --prune-orphans`) to clear stale Hebbian edges while preserving immune antibodies.
{ORGANON_END}"""

MEMORY_STARTUP_RE = re.compile(
    r"-\s+At session start,\s+read\s+`?([^\s`]+/)MEMORY\.md`?\s+when available before making project or workflow assumptions\.",
    re.IGNORECASE,
)
BLOCK_RE = re.compile(
    re.escape(ORGANON_START) + r".*?" + re.escape(ORGANON_END),
    re.DOTALL,
)


@dataclass
class HostTarget:
    name: str
    path: pathlib.Path


def default_host_targets(home: Optional[pathlib.Path] = None) -> List[HostTarget]:
    h = home or pathlib.Path.home()
    return [
        HostTarget("antigravity", h / ".gemini" / "GEMINI.md"),
        HostTarget("codex", h / ".codex" / "AGENTS.md"),
        HostTarget("claude", h / ".claude" / "CLAUDE.md"),
        HostTarget("codebuddy", h / ".codebuddy" / "CODEBUDDY.md"),
        HostTarget("dsh", h / ".dsh" / "AGENTS.md"),
        HostTarget("opencode", h / ".config" / "opencode" / "AGENTS.md"),
        HostTarget("codex-app", h / ".ai-memory" / "tools" / "codex-app-shared-memory.md"),
    ]


def inspect_hosts(home: Optional[pathlib.Path] = None) -> List[Dict[str, object]]:
    results: List[Dict[str, object]] = []
    for target in default_host_targets(home):
        if not target.path.is_file():
            results.append(
                {
                    "host": target.name,
                    "path": str(target.path),
                    "exists": False,
                    "organon_installed": False,
                    "bootstrap_startup": False,
                }
            )
            continue
        text = target.path.read_text(encoding="utf-8", errors="replace")
        results.append(
            {
                "host": target.name,
                "path": str(target.path),
                "exists": True,
                "organon_installed": ORGANON_START in text or "organon" in text.lower(),
                "bootstrap_startup": "BOOTSTRAP.md" in text and not bool(MEMORY_STARTUP_RE.search(text)),
                "size_bytes": len(text.encode("utf-8")),
            }
        )
    return results


def _apply_to_text(text: str) -> str:
    updated = MEMORY_STARTUP_RE.sub(
        lambda m: (
            f"- At session start, read `{m.group(1)}BOOTSTRAP.md` when available before making project or workflow assumptions; "
            f'use `ai-memory-hub search "<query>" --limit 8` on demand instead of loading full `MEMORY.md`.'
        ),
        text,
    )
    if BLOCK_RE.search(updated):
        updated = BLOCK_RE.sub(ORGANON_BLOCK, updated, count=1)
    else:
        updated = updated.rstrip() + "\n\n" + ORGANON_BLOCK + "\n"
    return updated


def install_hosts(home: Optional[pathlib.Path] = None, backup_suffix: str = ".bak-organon-20261127") -> List[Dict[str, object]]:
    outcomes: List[Dict[str, object]] = []
    for target in default_host_targets(home):
        if not target.path.is_file():
            outcomes.append({"host": target.name, "path": str(target.path), "status": "skipped-missing"})
            continue

        original = target.path.read_text(encoding="utf-8", errors="replace")
        updated = _apply_to_text(original)
        if updated == original:
            outcomes.append({"host": target.name, "path": str(target.path), "status": "unchanged"})
            continue

        backup_path = target.path.with_name(target.path.name + backup_suffix)
        if not backup_path.exists():
            shutil.copy2(target.path, backup_path)
        target.path.write_text(updated, encoding="utf-8")
        outcomes.append(
            {
                "host": target.name,
                "path": str(target.path),
                "status": "updated",
                "backup": str(backup_path),
            }
        )
    return outcomes

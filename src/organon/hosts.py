"""Multi-host instruction integration (`orgn hosts [--install]`)."""

from __future__ import annotations

import json
import pathlib
import re
import shutil
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .amh_bridge import resolve_amh_dir

ORGANON_START = "<!-- ORGANON_CONTEXT_OS v1 -->"
ORGANON_END = "<!-- /ORGANON_CONTEXT_OS -->"

ORGANON_BLOCK = f"""{ORGANON_START}
## Organon Context OS (`orgn` / `organon`)

Organon is the **Read & Attention Plane** (sparse retrieval, synapses, immune antibodies, and lazy MCP proxy). When AI Memory Hub (`amh`) is installed, AMH remains the **Write & Coordination Plane** (durable memory `amh record`, tasks, workflows, Radio, dispatch) — never duplicate writes across both.

1. **Role & Separation of Powers**: At task start, run `orgn role --root <repo>` or `orgn role <role> --root <repo>` to mount minimal rules, 0-token spinal reflex gates, and `🛡️` immune antibodies.
2. **Sparse Tree Search & Activation**: Use `orgn search "<query>" --root <repo>` (L1) and `orgn activate "<uri>" --root <repo> --session <id>` (L2) to read bounded sections (<=200 lines, auto-skipping `Archive/` / `05-归档/`) and follow `[⚡ Organon Synapses]` & `[🛡️ Immune Antibodies]`.
3. **Zero-Copy External Mounts & AMH Bridge**: Mount external vaults/rules/retros/memories via `orgn mount add <doc|retro|rule|memory|skill> <alias> <path>`. Use `orgn antibody ... --sync-amh` to write validated pitfalls back to AMH.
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
        HostTarget("codex-app", resolve_amh_dir(home) / "tools" / "codex-app-shared-memory.md"),
    ]


def inspect_host_hooks(home: Optional[pathlib.Path] = None) -> Dict[str, bool]:
    """Check whether passive lifecycle hooks (`orgn tap` / `orgn hook recall`) are installed per host."""
    h = home or pathlib.Path.home()
    ag_hooks = h / ".gemini" / "config" / "plugins" / "organon-tap" / "hooks.json"
    ag_ok = ag_hooks.is_file() and "orgn tap" in ag_hooks.read_text(encoding="utf-8", errors="replace")

    claude_settings = h / ".claude" / "settings.json"
    cl_ok = claude_settings.is_file() and "orgn tap" in claude_settings.read_text(encoding="utf-8", errors="replace")
    return {"antigravity": ag_ok, "claude": cl_ok}


def install_host_hooks(home: Optional[pathlib.Path] = None) -> List[Dict[str, object]]:
    """Idempotently install passive PostToolUse (`orgn tap`) & recall (`orgn hook recall`) hooks."""
    h = home or pathlib.Path.home()
    orgn_bin = shutil.which("orgn") or "orgn"
    results: List[Dict[str, object]] = []

    # 1. Antigravity plugin hook (~/.gemini/config/plugins/organon-tap/)
    ag_plugins_dir = h / ".gemini" / "config" / "plugins"
    if (h / ".gemini").exists():
        plug_dir = ag_plugins_dir / "organon-tap"
        plug_dir.mkdir(parents=True, exist_ok=True)
        plug_json = plug_dir / "plugin.json"
        hooks_json = plug_dir / "hooks.json"
        plug_json.write_text(
            json.dumps(
                {
                    "name": "organon-tap",
                    "version": "1.1.0",
                    "description": "Passive Organon Context OS telemetry tap & auto-recall hooks",
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        hooks_payload = {
            "organon-tap": {
                "enabled": True,
                "PostToolUse": [
                    {
                        "matcher": "read_file|view_file|edit_file|write_file|call_mcp_tool",
                        "hooks": [
                            {
                                "type": "command",
                                "command": f"{orgn_bin} tap --source antigravity",
                                "timeout": 5,
                            }
                        ],
                    }
                ],
                "PreInvocation": [
                    {
                        "type": "command",
                        "command": f"{orgn_bin} hook recall --source antigravity",
                        "timeout": 5,
                    }
                ],
            }
        }
        hooks_json.write_text(json.dumps(hooks_payload, indent=2) + "\n", encoding="utf-8")
        results.append({"host": "antigravity-hooks", "path": str(hooks_json), "status": "installed"})

    # 2. Claude Code settings.json (~/.claude/settings.json)
    claude_dir = h / ".claude"
    if claude_dir.exists():
        settings_path = claude_dir / "settings.json"
        data: Dict[str, Any] = {}
        if settings_path.is_file():
            try:
                parsed = json.loads(settings_path.read_text(encoding="utf-8", errors="replace"))
                if isinstance(parsed, dict):
                    data = parsed
            except json.JSONDecodeError:
                data = {}
        hooks_obj = data.setdefault("hooks", {})
        if not isinstance(hooks_obj, dict):
            hooks_obj = {}
            data["hooks"] = hooks_obj

        changed = False
        desired_post = {
            "matcher": "Read|Edit|Write|mcp__.*",
            "hooks": [
                {
                    "type": "command",
                    "command": f"{orgn_bin} tap --source claude",
                    "timeout": 5,
                }
            ],
        }
        post_list = hooks_obj.setdefault("PostToolUse", [])
        if isinstance(post_list, list):
            updated_existing = False
            for idx, item in enumerate(post_list):
                if "orgn tap" in json.dumps(item):
                    if item != desired_post:
                        post_list[idx] = desired_post
                        changed = True
                    updated_existing = True
                    break
            if not updated_existing:
                post_list.append(desired_post)
                changed = True

        desired_prompt = {
            "hooks": [
                {
                    "type": "command",
                    "command": f"{orgn_bin} hook recall --source claude",
                    "timeout": 5,
                }
            ]
        }
        prompt_list = hooks_obj.setdefault("UserPromptSubmit", [])
        if isinstance(prompt_list, list):
            updated_existing = False
            for idx, item in enumerate(prompt_list):
                if "orgn hook recall" in json.dumps(item):
                    if item != desired_prompt:
                        prompt_list[idx] = desired_prompt
                        changed = True
                    updated_existing = True
                    break
            if not updated_existing:
                prompt_list.append(desired_prompt)
                changed = True

        desired_compact = {
            "hooks": [
                {
                    "type": "command",
                    "command": f"{orgn_bin} tap --source claude --event pre-compact",
                    "timeout": 5,
                }
            ]
        }
        compact_list = hooks_obj.setdefault("PreCompact", [])
        if isinstance(compact_list, list):
            updated_existing = False
            for idx, item in enumerate(compact_list):
                if "orgn tap" in json.dumps(item):
                    if item != desired_compact:
                        compact_list[idx] = desired_compact
                        changed = True
                    updated_existing = True
                    break
            if not updated_existing:
                compact_list.append(desired_compact)
                changed = True

        if changed:
            settings_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            results.append({"host": "claude-hooks", "path": str(settings_path), "status": "updated"})
        else:
            results.append({"host": "claude-hooks", "path": str(settings_path), "status": "unchanged"})

    return results


def inspect_hosts(home: Optional[pathlib.Path] = None) -> List[Dict[str, object]]:
    hook_status = inspect_host_hooks(home)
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
                    "hooks_installed": hook_status.get(target.name, False),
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
                "hooks_installed": hook_status.get(target.name, False),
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


def install_hosts(
    home: Optional[pathlib.Path] = None,
    backup_suffix: str = ".bak-organon-20261127",
    with_hooks: bool = True,
) -> List[Dict[str, object]]:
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
    if with_hooks:
        outcomes.extend(install_host_hooks(home=home))
    return outcomes

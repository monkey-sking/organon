"""Multi-host instruction integration (`orgn hosts [--install]`)."""

from __future__ import annotations

import json
import os
import pathlib
import re
import shlex
import shutil
import tempfile
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .amh_bridge import resolve_amh_dir

ORGANON_START = "<!-- ORGANON_CONTEXT_OS v1 -->"
ORGANON_END = "<!-- /ORGANON_CONTEXT_OS -->"

AMH_MEMORY_STARTUP_START = "<!-- AMH_MEMORY_STARTUP v1 -->"
AMH_MEMORY_STARTUP_END = "<!-- /AMH_MEMORY_STARTUP -->"

ORGANON_BLOCK = f"""{ORGANON_START}
## Organon Context OS (`orgn` / `organon`)

Organon is the **Read & Attention Plane** (sparse retrieval, synapses, immune antibodies, and lazy MCP proxy). When AI Memory Hub (`amh`) is installed, AMH remains the **Write & Coordination Plane** (durable memory `amh record`, tasks, workflows, Radio, dispatch) — never duplicate writes across both.

1. **Role & Separation of Powers**: At task start, run `orgn role --root <repo>` or `orgn role <role> --root <repo>` to mount minimal rules, 0-token spinal reflex gates, and `🛡️` immune antibodies.
2. **Sparse Tree Search & Activation**: Use `orgn search "<query>" --root <repo>` (L1) and `orgn activate "<uri>" --root <repo> --session <id>` (L2) to read bounded sections (<=200 lines, auto-skipping `Archive/` / `05-归档/`) and follow `[⚡ Organon Synapses]` & `[🛡️ Immune Antibodies]`.
3. **Zero-Copy External Mounts & AMH Bridge**: Mount external vaults/rules/retros/memories via `orgn mount add <doc|retro|rule|memory|skill> <alias> <path>`. Use `orgn antibody ... --sync-amh` to write validated pitfalls back to AMH.
4. **Sleep Pruning**: Periodically run `orgn prune` (or `orgn prune --prune-orphans`) to clear stale Hebbian edges while preserving immune antibodies.
{ORGANON_END}"""

AMH_MEMORY_STARTUP_BLOCK_RE = re.compile(
    r"(<!--\s*AMH_MEMORY_STARTUP(?:\s+v\d+|[:\s]+START)?\s*-->)(.*?)(<!--\s*(?:/AMH_MEMORY_STARTUP|AMH_MEMORY_STARTUP[:\s]+END)\s*-->)",
    re.DOTALL | re.IGNORECASE,
)
_MEMORY_DIR_PREFIX_RE = re.compile(
    r"(?:`([^`\n]+[/\\])MEMORY\.md`|([^\s`]+[/\\])MEMORY\.md)",
    re.IGNORECASE,
)
MEMORY_STARTUP_RE = re.compile(
    r"^(?:-\s+)?(?:at\s+(?:the\s+start\s+of\s+a\s+session|session\s+start),?\s+read\s+|read\s+(?:the\s+shared\s+memory\s+snapshot\s+at\s+)?|use\s+)(?:`([^`\n]+[/\\])MEMORY\.md`|([^\s`]+[/\\])MEMORY\.md)[^\n]*$",
    re.IGNORECASE | re.MULTILINE,
)
BLOCK_RE = re.compile(
    re.escape(ORGANON_START) + r".*?" + re.escape(ORGANON_END),
    re.DOTALL,
)


def _atomic_write_text(path: pathlib.Path, content: str) -> None:
    """Atomically write UTF-8 text via a same-directory temp file + fsync + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = handle.name
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise


def _bootstrap_startup_line(prefix: str) -> str:
    return (
        f"- At session start, read `{prefix}BOOTSTRAP.md` when available before making project or workflow assumptions; "
        f'use `ai-memory-hub search "<query>" --limit 8` on demand instead of loading full `MEMORY.md`.'
    )


def _is_organon_hook_command(command: str, subcommand: str) -> bool:
    """Return True if a shell hook command invokes Organon's `tap` or `hook recall`."""
    if not command:
        return False
    try:
        tokens = shlex.split(command)
    except ValueError:
        tokens = []
    if tokens:
        exe_name = pathlib.Path(tokens[0]).name.lower()
        if exe_name in ("orgn", "organon", "orgn.exe", "organon.exe"):
            sub_tokens = subcommand.split()
            if len(tokens) >= 1 + len(sub_tokens) and tokens[1 : 1 + len(sub_tokens)] == sub_tokens:
                return True
    return f"orgn {subcommand}" in command or f"organon {subcommand}" in command


def _hooks_json_has_organon_tap(path: pathlib.Path) -> bool:
    if not path.is_file():
        return False
    text = path.read_text(encoding="utf-8", errors="replace")
    if "orgn tap" in text:
        return True
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return False

    def _walk(obj: Any) -> bool:
        if isinstance(obj, dict):
            cmd = obj.get("command")
            if isinstance(cmd, str) and _is_organon_hook_command(cmd, "tap"):
                return True
            return any(_walk(v) for v in obj.values())
        if isinstance(obj, list):
            return any(_walk(item) for item in obj)
        return False

    return _walk(parsed)


def _merge_claude_hook_event(
    event_list: List[Any],
    desired_hook: Dict[str, Any],
    subcommand: str,
    desired_matcher: Optional[str] = None,
) -> bool:
    """Merge an Organon-owned hook item into a Claude Code event list without clobbering user hooks."""
    # 1. Update an existing Organon hook item in place inside its matcher entry's hooks list.
    for entry in event_list:
        if not isinstance(entry, dict):
            continue
        inner_hooks = entry.get("hooks")
        if not isinstance(inner_hooks, list):
            continue
        for h_idx, hook_item in enumerate(inner_hooks):
            if isinstance(hook_item, dict) and _is_organon_hook_command(str(hook_item.get("command", "")), subcommand):
                if hook_item != desired_hook:
                    inner_hooks[h_idx] = desired_hook
                    return True
                return False

    # 2. If a matcher entry with the same matcher already exists, append to its hooks list.
    for entry in event_list:
        if not isinstance(entry, dict):
            continue
        inner_hooks = entry.get("hooks")
        if not isinstance(inner_hooks, list):
            continue
        if desired_matcher is not None:
            if entry.get("matcher") == desired_matcher:
                inner_hooks.append(desired_hook)
                return True
        else:
            if "matcher" not in entry or not entry.get("matcher"):
                inner_hooks.append(desired_hook)
                return True

    # 3. Otherwise append a new matcher entry.
    new_entry: Dict[str, Any] = {"hooks": [desired_hook]}
    if desired_matcher is not None:
        new_entry = {"matcher": desired_matcher, "hooks": [desired_hook]}
    event_list.append(new_entry)
    return True


def has_full_memory_startup(text: str) -> bool:
    """Return True if host instructions still direct reading full MEMORY.md at session start."""
    for match in AMH_MEMORY_STARTUP_BLOCK_RE.finditer(text):
        inner = match.group(2)
        if "memory.md" in inner.lower() and "bootstrap.md" not in inner.lower():
            return True
    stripped = AMH_MEMORY_STARTUP_BLOCK_RE.sub("", text)
    return bool(MEMORY_STARTUP_RE.search(stripped))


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
    ag_ok = _hooks_json_has_organon_tap(ag_hooks)

    claude_settings = h / ".claude" / "settings.json"
    cl_ok = _hooks_json_has_organon_tap(claude_settings)
    return {"antigravity": ag_ok, "claude": cl_ok}


def install_host_hooks(
    home: Optional[pathlib.Path] = None,
    backup_suffix: str = ".bak-organon-20261127",
) -> List[Dict[str, object]]:
    """Idempotently install passive PostToolUse (`orgn tap`) & recall (`orgn hook recall`) hooks."""
    h = home or pathlib.Path.home()
    orgn_bin = shutil.which("orgn") or "orgn"
    quoted_orgn_bin = shlex.quote(orgn_bin)
    results: List[Dict[str, object]] = []

    # 1. Antigravity plugin hook (~/.gemini/config/plugins/organon-tap/)
    ag_plugins_dir = h / ".gemini" / "config" / "plugins"
    if (h / ".gemini").exists():
        plug_dir = ag_plugins_dir / "organon-tap"
        plug_dir.mkdir(parents=True, exist_ok=True)
        plug_json = plug_dir / "plugin.json"
        hooks_json = plug_dir / "hooks.json"
        plug_content = (
            json.dumps(
                {
                    "name": "organon-tap",
                    "version": "1.1.0",
                    "description": "Passive Organon Context OS telemetry tap & auto-recall hooks",
                },
                indent=2,
            )
            + "\n"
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
                                "command": f"{quoted_orgn_bin} tap --source antigravity",
                                "timeout": 5,
                            }
                        ],
                    }
                ],
                "PreInvocation": [
                    {
                        "type": "command",
                        "command": f"{quoted_orgn_bin} hook recall --source antigravity",
                        "timeout": 5,
                    }
                ],
            }
        }
        hooks_content = json.dumps(hooks_payload, indent=2) + "\n"
        ag_changed = False
        if not plug_json.is_file() or plug_json.read_text(encoding="utf-8", errors="replace") != plug_content:
            _atomic_write_text(plug_json, plug_content)
            ag_changed = True
        if not hooks_json.is_file() or hooks_json.read_text(encoding="utf-8", errors="replace") != hooks_content:
            _atomic_write_text(hooks_json, hooks_content)
            ag_changed = True
        results.append(
            {
                "host": "antigravity-hooks",
                "path": str(hooks_json),
                "status": "installed" if ag_changed else "unchanged",
            }
        )

    # 2. Claude Code settings.json (~/.claude/settings.json)
    claude_dir = h / ".claude"
    if claude_dir.exists():
        settings_path = claude_dir / "settings.json"
        data: Dict[str, Any] = {}
        parse_error: Optional[str] = None
        if settings_path.is_file():
            try:
                parsed = json.loads(settings_path.read_text(encoding="utf-8", errors="replace"))
            except json.JSONDecodeError as exc:
                parse_error = f"Invalid JSON in {settings_path}: {exc}"
            else:
                if not isinstance(parsed, dict):
                    parse_error = f"Expected JSON object in {settings_path}, got {type(parsed).__name__}"
                else:
                    data = parsed

        if parse_error is not None:
            results.append(
                {
                    "host": "claude-hooks",
                    "path": str(settings_path),
                    "status": "error",
                    "error": parse_error,
                }
            )
            return results

        if "hooks" in data and data["hooks"] is not None and not isinstance(data["hooks"], dict):
            results.append(
                {
                    "host": "claude-hooks",
                    "path": str(settings_path),
                    "status": "error",
                    "error": f"Expected JSON object for 'hooks' in {settings_path}, got {type(data['hooks']).__name__}",
                }
            )
            return results

        hooks_obj = data.get("hooks")
        if hooks_obj is None:
            hooks_obj = {}
            data["hooks"] = hooks_obj

        changed = False
        desired_post_hook = {
            "type": "command",
            "command": f"{quoted_orgn_bin} tap --source claude",
            "timeout": 5,
        }
        post_list = hooks_obj.setdefault("PostToolUse", [])
        if isinstance(post_list, list):
            if _merge_claude_hook_event(
                post_list,
                desired_post_hook,
                subcommand="tap",
                desired_matcher="Read|Edit|Write|mcp__.*",
            ):
                changed = True

        desired_prompt_hook = {
            "type": "command",
            "command": f"{quoted_orgn_bin} hook recall --source claude",
            "timeout": 5,
        }
        prompt_list = hooks_obj.setdefault("UserPromptSubmit", [])
        if isinstance(prompt_list, list):
            if _merge_claude_hook_event(
                prompt_list,
                desired_prompt_hook,
                subcommand="hook recall",
                desired_matcher=None,
            ):
                changed = True

        desired_compact_hook = {
            "type": "command",
            "command": f"{quoted_orgn_bin} tap --source claude --event pre-compact",
            "timeout": 5,
        }
        compact_list = hooks_obj.setdefault("PreCompact", [])
        if isinstance(compact_list, list):
            if _merge_claude_hook_event(
                compact_list,
                desired_compact_hook,
                subcommand="tap",
                desired_matcher=None,
            ):
                changed = True

        if changed:
            outcome: Dict[str, object] = {
                "host": "claude-hooks",
                "path": str(settings_path),
                "status": "updated",
            }
            if settings_path.is_file():
                backup_path = settings_path.with_name(settings_path.name + backup_suffix)
                if not backup_path.exists():
                    shutil.copy2(settings_path, backup_path)
                outcome["backup"] = str(backup_path)
            _atomic_write_text(settings_path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
            results.append(outcome)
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
                "bootstrap_startup": "BOOTSTRAP.md" in text and not has_full_memory_startup(text),
                "hooks_installed": hook_status.get(target.name, False),
                "size_bytes": len(text.encode("utf-8")),
            }
        )
    return results


def _apply_to_text(text: str) -> str:
    def _replace_marked_block(match: re.Match[str]) -> str:
        start_tag, inner, end_tag = match.group(1), match.group(2), match.group(3)
        if "bootstrap.md" in inner.lower():
            return match.group(0)
        if "memory.md" not in inner.lower():
            return match.group(0)
        prefix_match = _MEMORY_DIR_PREFIX_RE.search(inner)
        prefix = (prefix_match.group(1) or prefix_match.group(2)) if prefix_match else "~/.ai-memory/"
        return f"{start_tag}\n{_bootstrap_startup_line(prefix)}\n{end_tag}"

    updated = AMH_MEMORY_STARTUP_BLOCK_RE.sub(_replace_marked_block, text)

    # Apply fallback prose/legacy bullet matcher outside marked blocks.
    parts: List[str] = []
    cursor = 0
    for match in AMH_MEMORY_STARTUP_BLOCK_RE.finditer(updated):
        segment = updated[cursor : match.start()]
        parts.append(
            MEMORY_STARTUP_RE.sub(
                lambda m: _bootstrap_startup_line(m.group(1) or m.group(2)),
                segment,
            )
        )
        parts.append(match.group(0))
        cursor = match.end()
    parts.append(
        MEMORY_STARTUP_RE.sub(
            lambda m: _bootstrap_startup_line(m.group(1) or m.group(2)),
            updated[cursor:],
        )
    )
    updated = "".join(parts)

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
        _atomic_write_text(target.path, updated)
        outcomes.append(
            {
                "host": target.name,
                "path": str(target.path),
                "status": "updated",
                "backup": str(backup_path),
            }
        )
    if with_hooks:
        outcomes.extend(install_host_hooks(home=home, backup_suffix=backup_suffix))
    return outcomes

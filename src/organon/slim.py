"""Context Bloat Doctor & Reversible One-Command Slimmer (`orgn slim`).

Audits startup eager-loaded overhead across all 5 legacy asset branches
(mcp, skill, rule, memory, doc) and safely migrates bloated configs into
Organon's lazy-loading layers with full manifest-backed `--restore` rollback.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import pathlib
import re
import shutil
import time
from typing import Any, Dict, List, Optional, Tuple

from .amh_bridge import resolve_amh_dir
from .hosts import (
    BLOCK_RE,
    MEMORY_STARTUP_RE,
    ORGANON_BLOCK,
    _apply_to_text,
    _atomic_write_text,
    default_host_targets,
    has_full_memory_startup,
)
from .mcp_proxy.config import ConfigError as _McpConfigError, normalize_config as _normalize_mcp_config
from .providers.docs import DocsProvider, MAX_SECTION_LINES
from .providers.mcp import INLINE_SECRET_ARG_RE as _INLINE_SECRET_ARG_RE, SECRET_KEY_RE as _SECRET_KEY_RE
from .providers.memory import claude_slug_matches_root
from .providers.skill import (
    REPO_EAGER_SKILL_REL_DIRS,
    SkillProvider,
    eager_host_skill_dirs,
)
from .providers.text_utils import parse_frontmatter

PROXY_WRAPPERS = {"organon", "mcp-meta", "magpie"}
EST_BYTES_PER_DIRECT_MCP = 4800  # ~1,200 tokens of tool schemas per upstream server
EST_BYTES_ORGANON_SINGLE_ENTRY = 960  # compact schemas for organon + mcp_tools/mcp_call
RULE_OVERSIZE_LINES = 150
H2_RE = re.compile(r"^##\s+(.+?)\s*$")
SLUG_CLEAN_RE = re.compile(r"[^a-z0-9\u4e00-\u9fff]+")


def _slugify(text: str) -> str:
    cleaned = SLUG_CLEAN_RE.sub("-", text.strip().lower()).strip("-")
    return (cleaned[:36] or "section").strip("-")


def _backups_root(home: Optional[pathlib.Path] = None) -> pathlib.Path:
    h = home or pathlib.Path.home()
    return h / ".config" / "organon" / "backups"


def _host_mcp_targets(
    root: Optional[pathlib.Path],
    home: Optional[pathlib.Path],
) -> List[Tuple[str, pathlib.Path, str]]:
    h = home or pathlib.Path.home()
    targets: List[Tuple[str, pathlib.Path, str]] = [
        ("antigravity", h / ".gemini" / "config" / "mcp_config.json", "mcpServers"),
        ("cursor", h / ".cursor" / "mcp.json", "mcpServers"),
        ("claude", h / ".claude.json", "mcpServers"),
        ("codebuddy", h / ".codebuddy" / "mcp.json", "mcpServers"),
        ("workbuddy", h / ".workbuddy" / "mcp.json", "mcpServers"),
        ("opencode", h / ".config" / "opencode" / "opencode.json", "mcp"),
    ]
    if root is not None:
        targets.extend(
            [
                ("repo:.mcp.json", root / ".mcp.json", "mcpServers"),
                ("repo:.cursor", root / ".cursor" / "mcp.json", "mcpServers"),
            ]
        )
    return targets


def _split_markdown_h2(text: str) -> Tuple[str, List[Tuple[str, str]]]:
    """Strip ORGANON_BLOCK, then split Markdown into preamble and `## ` sections."""
    stripped_doc = BLOCK_RE.sub("", text).rstrip()
    lines = stripped_doc.splitlines()
    h2_indices: List[Tuple[int, str]] = []
    in_fence = False
    fence_marker = ""
    for idx, ln in enumerate(lines):
        s = ln.lstrip()
        if s.startswith(("```", "~~~")):
            m = s[:3]
            if not in_fence:
                in_fence = True
                fence_marker = m
            elif s.startswith(fence_marker):
                in_fence = False
                fence_marker = ""
            continue
        if in_fence:
            continue
        hm = H2_RE.match(ln)
        if hm:
            h2_indices.append((idx, hm.group(1).strip()))

    if not h2_indices:
        return stripped_doc, []

    preamble = "\n".join(lines[: h2_indices[0][0]]).strip()
    sections: List[Tuple[str, str]] = []
    for i, (start_i, heading) in enumerate(h2_indices):
        end_i = h2_indices[i + 1][0] if i + 1 < len(h2_indices) else len(lines)
        sec_body = "\n".join(lines[start_i:end_i]).strip()
        sections.append((heading, sec_body))
    return preamble, sections


def audit_bloat(
    root: Optional[str | pathlib.Path] = None,
    home: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    """Scan all 5 branches across local AI hosts & repo to quantify startup context bloat."""
    h = home or pathlib.Path.home()
    r = pathlib.Path(root).expanduser().resolve() if root is not None else pathlib.Path.cwd().resolve()

    # 1. MCP audit
    mcp_hosts: List[Dict[str, Any]] = []
    mcp_eager_bytes = 0
    mcp_after_bytes = 0
    total_direct_mcp = 0
    for label, fp, key in _host_mcp_targets(r, h):
        if not fp.is_file():
            continue
        try:
            doc = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(doc, dict):
            continue
        entries = doc.get(key)
        if not isinstance(entries, dict) or not entries:
            continue
        direct_names: List[str] = []
        wrapper_names: List[str] = []
        for srv_name, spec in entries.items():
            if isinstance(spec, dict) and spec.get("disabled"):
                continue
            if str(srv_name) in PROXY_WRAPPERS:
                wrapper_names.append(str(srv_name))
            elif isinstance(spec, (dict, str)):
                direct_names.append(str(srv_name))
        est_before = len(direct_names) * EST_BYTES_PER_DIRECT_MCP + len(wrapper_names) * EST_BYTES_ORGANON_SINGLE_ENTRY
        est_after = EST_BYTES_ORGANON_SINGLE_ENTRY if (direct_names or wrapper_names) else 0
        mcp_eager_bytes += est_before
        mcp_after_bytes += est_after
        total_direct_mcp += len(direct_names)
        mcp_hosts.append(
            {
                "host": label,
                "path": str(fp),
                "mcp_key": key,
                "direct_count": len(direct_names),
                "direct_servers": direct_names,
                "wrappers": wrapper_names,
                "est_bytes_before": est_before,
                "est_bytes_after": est_after,
            }
        )

    # 2. Skill audit (eager host dirs vs neutral lazy pools)
    eager_skill_entries: List[Dict[str, Any]] = []
    skill_eager_bytes = 0
    eager_dirs_to_check: List[Tuple[str, pathlib.Path, str]] = [
        (host_name, d, "global") for host_name, d in eager_host_skill_dirs(h)
    ]
    for rel in REPO_EAGER_SKILL_REL_DIRS:
        eager_dirs_to_check.append((f"repo:{rel}", r / rel, "repo"))

    for label, sdir, scope in eager_dirs_to_check:
        if not sdir.is_dir():
            continue
        count = 0
        dir_bytes = 0
        skill_names: List[str] = []
        try:
            children = sorted(sdir.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        for child in children:
            if child.name.startswith(".") or not (child / "SKILL.md").is_file():
                continue
            sf = child / "SKILL.md"
            try:
                meta, body = parse_frontmatter(sf.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            desc = meta.get("description") or (body.splitlines()[0] if body.splitlines() else "")
            entry_bytes = 120 + len(child.name.encode("utf-8")) + len(desc.encode("utf-8"))
            count += 1
            dir_bytes += entry_bytes
            skill_names.append(child.name)
        if count > 0:
            skill_eager_bytes += dir_bytes
            eager_skill_entries.append(
                {
                    "source": label,
                    "scope": scope,
                    "path": str(sdir),
                    "count": count,
                    "skills": skill_names,
                    "catalog_bytes": dir_bytes,
                }
            )

    lazy_skill_count = 0
    for ldir in (h / ".config" / "organon" / "skills", h / ".config" / "magpie" / "library" / "skills", r / ".agents" / "skills", h / ".agents" / "skills"):
        if ldir.is_dir():
            try:
                lazy_skill_count += sum(1 for c in ldir.iterdir() if not c.name.startswith(".") and (c / "SKILL.md").is_file())
            except OSError:
                pass
    duplicates = SkillProvider(home=h).find_duplicates(r)

    # 3. Rule audit (oversized entry rules)
    rule_entries: List[Dict[str, Any]] = []
    rule_eager_bytes = 0
    rule_after_bytes = 0
    oversized_rules = 0
    repo_entry_names = ("AGENTS.md", "CLAUDE.md", "GEMINI.md", "CODEBUDDY.md", "CURSOR.md", ".cursorrules", ".windsurfrules")
    for rname in repo_entry_names:
        fp = r / rname
        if not fp.is_file():
            continue
        try:
            txt = fp.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        b_size = len(txt.encode("utf-8"))
        l_cnt = len(txt.splitlines())
        _, sections = _split_markdown_h2(txt)
        splittable = rname.endswith(".md") and l_cnt > RULE_OVERSIZE_LINES and len(sections) >= 2
        after_b = min(b_size, 1400) if splittable else b_size
        if splittable:
            oversized_rules += 1
        rule_eager_bytes += b_size
        rule_after_bytes += after_b
        rule_entries.append(
            {
                "scope": "repo",
                "name": rname,
                "path": str(fp),
                "lines": l_cnt,
                "bytes": b_size,
                "h2_sections": len(sections),
                "splittable": splittable,
                "bytes_after": after_b,
            }
        )

    for target in default_host_targets(h):
        if target.name == "codex-app" or not target.path.is_file():
            continue
        try:
            txt = target.path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        b_size = len(txt.encode("utf-8"))
        l_cnt = len(txt.splitlines())
        rule_eager_bytes += b_size
        rule_after_bytes += b_size
        rule_entries.append(
            {
                "scope": f"global:{target.name}",
                "name": target.path.name,
                "path": str(target.path),
                "lines": l_cnt,
                "bytes": b_size,
                "h2_sections": len(_split_markdown_h2(txt)[1]),
                "splittable": False,
                "bytes_after": b_size,
            }
        )

    # 4. Memory & host bootstrap audit
    amh_dir = resolve_amh_dir(home)
    full_mem_file = amh_dir / "MEMORY.md"
    boot_mem_file = amh_dir / "BOOTSTRAP.md"
    full_mem_bytes = full_mem_file.stat().st_size if full_mem_file.is_file() else 0
    boot_mem_bytes = boot_mem_file.stat().st_size if boot_mem_file.is_file() else 0

    hosts_needing_bootstrap: List[str] = []
    hosts_needing_organon: List[str] = []
    mem_eager_bytes = 0
    mem_after_bytes = 0
    for target in default_host_targets(h):
        if not target.path.is_file():
            continue
        txt = target.path.read_text(encoding="utf-8", errors="replace")
        if has_full_memory_startup(txt):
            hosts_needing_bootstrap.append(target.name)
            eff_full = full_mem_bytes if full_mem_bytes > 0 else 24000
            eff_boot = boot_mem_bytes if boot_mem_bytes > 0 else 4500
            mem_eager_bytes += eff_full
            mem_after_bytes += min(eff_full, eff_boot)
        if ORGANON_BLOCK.splitlines()[0] not in txt and "organon" not in txt.lower():
            hosts_needing_organon.append(target.name)

    claude_match_cnt = 0
    claude_other_cnt = 0
    claude_projects = h / ".claude" / "projects"
    if claude_projects.is_dir():
        for fp in claude_projects.glob("*/memory/*.md"):
            if fp.is_file():
                if claude_slug_matches_root(fp.parent.parent.name, r):
                    claude_match_cnt += 1
                else:
                    claude_other_cnt += 1

    # 5. Doc audit
    doc_prov = DocsProvider()
    doc_files = doc_prov._iter_files(r)
    long_sections = 0
    for fp in doc_files:
        for sec_node, _ in doc_prov._split_sections(r, fp):
            if (sec_node.end_line or 0) - (sec_node.start_line or 1) + 1 > MAX_SECTION_LINES:
                long_sections += 1

    total_before_bytes = mcp_eager_bytes + skill_eager_bytes + rule_eager_bytes + mem_eager_bytes
    total_after_default_bytes = mcp_after_bytes + skill_eager_bytes + rule_eager_bytes + mem_after_bytes
    total_after_all_bytes = mcp_after_bytes + 0 + rule_after_bytes + mem_after_bytes

    return {
        "root": str(r),
        "mcp": {
            "hosts": mcp_hosts,
            "total_direct_servers": total_direct_mcp,
            "eager_bytes_before": mcp_eager_bytes,
            "eager_bytes_after": mcp_after_bytes,
        },
        "skill": {
            "eager_dirs": eager_skill_entries,
            "eager_skill_count": sum(x["count"] for x in eager_skill_entries),
            "lazy_skill_count": lazy_skill_count,
            "duplicates": duplicates,
            "eager_bytes_before": skill_eager_bytes,
        },
        "rule": {
            "entries": rule_entries,
            "oversized_splittable_count": oversized_rules,
            "eager_bytes_before": rule_eager_bytes,
            "eager_bytes_after_split": rule_after_bytes,
        },
        "memory": {
            "hosts_loading_full_memory": hosts_needing_bootstrap,
            "hosts_missing_organon_block": hosts_needing_organon,
            "full_memory_bytes": full_mem_bytes,
            "bootstrap_bytes": boot_mem_bytes,
            "claude_repo_memories": claude_match_cnt,
            "claude_other_project_memories": claude_other_cnt,
            "eager_bytes_before": mem_eager_bytes,
            "eager_bytes_after": mem_after_bytes,
        },
        "doc": {
            "active_doc_files": len(doc_files),
            "paginated_long_sections": long_sections,
        },
        "totals": {
            "before_bytes": total_before_bytes,
            "after_apply_bytes": total_after_default_bytes,
            "after_all_bytes": total_after_all_bytes,
            "before_est_tokens": total_before_bytes // 4,
            "after_apply_est_tokens": total_after_default_bytes // 4,
            "after_all_est_tokens": total_after_all_bytes // 4,
        },
    }


def render_audit_report(audit: Dict[str, Any]) -> str:
    tot = audit["totals"]
    mcp = audit["mcp"]
    sk = audit["skill"]
    rl = audit["rule"]
    mem = audit["memory"]
    dc = audit["doc"]

    saved_all = max(0, tot["before_bytes"] - tot["after_all_bytes"])
    pct = int(round(100.0 * saved_all / tot["before_bytes"])) if tot["before_bytes"] > 0 else 0

    lines = [
        f"# Organon Context Slim Audit ({audit['root']})",
        "",
        f"Estimated Startup Eager Context: ~{tot['before_bytes'] / 1024:.1f} KB (~{tot['before_est_tokens']} tokens)"
        f" -> After full slim: ~{tot['after_all_bytes'] / 1024:.1f} KB (~{tot['after_all_est_tokens']} tokens, -{pct}%)",
        "",
        "## 1. [mcp://] Host Direct MCP Servers",
    ]
    if not mcp["hosts"]:
        lines.append("- No host MCP configs detected.")
    else:
        for item in mcp["hosts"]:
            if item["direct_count"] > 0:
                lines.append(
                    f"- [BLOATED] {item['host']}: {item['direct_count']} direct server(s) "
                    f"({', '.join(item['direct_servers'][:6])}{'...' if item['direct_count'] > 6 else ''}) "
                    f"in `{item['path']}` (~{item['est_bytes_before'] // 4} tok -> ~{item['est_bytes_after'] // 4} tok)"
                )
            else:
                lines.append(
                    f"- [SLIM] {item['host']}: already proxied via {', '.join(item['wrappers']) or 'none'} (`{item['path']}`)"
                )

    lines.extend(["", "## 2. [skill://] Host Eager-Injected Skill Catalogs"])
    if sk["eager_dirs"]:
        for entry in sk["eager_dirs"]:
            lines.append(
                f"- [EAGER] {entry['source']}: {entry['count']} skill(s) (~{entry['catalog_bytes'] // 4} tok) in `{entry['path']}`"
            )
    else:
        lines.append(f"- [SLIM] 0 skills in host-eager folders ({sk['lazy_skill_count']} skill(s) in lazy libraries).")
    if sk["duplicates"]:
        dup_names = ", ".join(sorted(sk["duplicates"].keys())[:6])
        lines.append(f"- [SHADOWED] {len(sk['duplicates'])} duplicate skill name(s) across folders: {dup_names}")

    lines.extend(["", "## 3. [rule://] Startup Entry Rule Files"])
    if rl["entries"]:
        for entry in rl["entries"]:
            tag = "[OVERSIZED]" if entry["splittable"] else "[OK]"
            lines.append(
                f"- {tag} {entry['scope']} `{entry['name']}`: {entry['lines']} lines (~{entry['bytes'] // 4} tok)"
                + (f" — {entry['h2_sections']} `##` sections splittable via `--split-rules`" if entry["splittable"] else "")
            )
    else:
        lines.append("- No startup entry rule files found.")

    lines.extend(["", "## 4. [memory://] Startup Memory & Cross-Project Isolation"])
    if mem["hosts_loading_full_memory"]:
        lines.append(
            f"- [BLOATED] Hosts reading full `MEMORY.md` at session start: {', '.join(mem['hosts_loading_full_memory'])}"
        )
    else:
        lines.append("- [SLIM] No host rules force-reading full `MEMORY.md` on startup.")
    if mem["hosts_missing_organon_block"]:
        lines.append(f"- [UNWIRED] Host rule files missing Organon guidance: {', '.join(mem['hosts_missing_organon_block'])}")
    if mem["claude_repo_memories"] or mem["claude_other_project_memories"]:
        lines.append(
            f"- Claude native memories: {mem['claude_repo_memories']} matched current repo, "
            f"{mem['claude_other_project_memories']} isolated from other projects."
        )

    lines.extend(
        [
            "",
            "## 5. [doc://] Repository Documentation",
            f"- Active docs indexed lazily: {dc['active_doc_files']} file(s) "
            f"({dc['paginated_long_sections']} section(s) over {MAX_SECTION_LINES} lines protected by `offset` pagination).",
            "",
            "## Next Commands",
            "- Safe MCP + Bootstrap slimming : `orgn slim --apply`",
            "- Full 5-branch slimming        : `orgn slim --apply --all` (adds `--skills` & `--split-rules`)",
            "- One-command rollback          : `orgn slim --restore`",
        ]
    )
    return "\n".join(lines)


class _BackupRecorder:
    def __init__(self, backup_dir: pathlib.Path, root: pathlib.Path) -> None:
        self.backup_dir = backup_dir
        self.files_dir = backup_dir / "files"
        self.root = root
        self.restores: List[Dict[str, str]] = []
        self._counter = 0
        self._backed_up_paths: set[str] = set()

    def snapshot_before_write(self, path: pathlib.Path) -> None:
        key = str(path.resolve()) if path.exists() else str(path)
        if key in self._backed_up_paths:
            return
        self._backed_up_paths.add(key)
        self.files_dir.mkdir(parents=True, exist_ok=True)
        if path.is_file():
            self._counter += 1
            bak_file = self.files_dir / f"{self._counter:03d}_{path.name}"
            shutil.copy2(path, bak_file)
            self.restores.append(
                {
                    "kind": "file_modified",
                    "original_path": str(path),
                    "backup_file": str(bak_file),
                }
            )
        else:
            self.restores.append(
                {
                    "kind": "file_created",
                    "path": str(path),
                }
            )

    def move_dir(self, src: pathlib.Path, dst: pathlib.Path) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        self.restores.append(
            {
                "kind": "dir_moved",
                "src": str(src),
                "dst": str(dst),
            }
        )

    def save_manifest(self, actions: List[str]) -> pathlib.Path:
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = self.backup_dir / "manifest.json"
        payload = {
            "backup_id": self.backup_dir.name,
            "created_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
            "root": str(self.root),
            "actions": actions,
            "restores": self.restores,
        }
        manifest_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return manifest_path


def apply_slim(
    root: Optional[str | pathlib.Path] = None,
    home: Optional[pathlib.Path] = None,
    include_skills: bool = False,
    split_rules: bool = False,
) -> Dict[str, Any]:
    """Execute reversible context slimming across MCP, Memory/Bootstrap, Skills, and Rules."""
    h = home or pathlib.Path.home()
    r = pathlib.Path(root).expanduser().resolve() if root is not None else pathlib.Path.cwd().resolve()
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S") + f"-{int((time.time() % 1) * 1000):03d}"
    backup_dir = _backups_root(h) / stamp
    recorder = _BackupRecorder(backup_dir=backup_dir, root=r)
    actions: List[str] = []

    organon_bin = shutil.which("organon") or "organon"

    # 1. Migrate direct MCP servers into ~/.config/mcp-meta/servers.json
    #    Seed from ~/.config/magpie/library.json first so creating servers.json never
    #    shadows existing Magpie-managed MCP servers (excluding self-recursive wrappers).
    servers_json_path = h / ".config" / "mcp-meta" / "servers.json"
    existing_pool: Dict[str, Any] = {}
    if servers_json_path.is_file():
        try:
            raw_pool = json.loads(servers_json_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(raw_pool, dict) and isinstance(raw_pool.get("servers"), dict):
                existing_pool = dict(raw_pool["servers"])
        except (OSError, json.JSONDecodeError):
            pass

    magpie_lib_path = h / ".config" / "magpie" / "library.json"
    magpie_seeded = 0
    if magpie_lib_path.is_file():
        try:
            raw_magpie = json.loads(magpie_lib_path.read_text(encoding="utf-8", errors="replace"))
            norm_magpie = _normalize_mcp_config(raw_magpie).get("servers", {})
            for srv_name, spec in norm_magpie.items():
                if str(srv_name) in PROXY_WRAPPERS or str(srv_name) in existing_pool:
                    continue
                if isinstance(spec, dict):
                    cleaned = {
                        k: v for k, v in spec.items() if k not in ("agents", "disabled")
                    }
                    existing_pool[str(srv_name)] = cleaned
                    magpie_seeded += 1
        except (OSError, json.JSONDecodeError, _McpConfigError):
            pass

    pool_dirty = False
    for label, fp, mcp_key in _host_mcp_targets(r, h):
        if not fp.is_file():
            continue
        try:
            doc = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(doc, dict):
            continue
        entries = doc.get(mcp_key)
        if not isinstance(entries, dict) or not entries:
            continue

        direct_items = {
            str(k): v
            for k, v in entries.items()
            if str(k) not in PROXY_WRAPPERS and not (isinstance(v, dict) and v.get("disabled"))
        }
        if not direct_items:
            continue

        for srv_name, spec in direct_items.items():
            if srv_name not in existing_pool:
                existing_pool[srv_name] = spec
                pool_dirty = True

        new_entries: Dict[str, Any] = {}
        for k, v in entries.items():
            if str(k) in PROXY_WRAPPERS or (isinstance(v, dict) and v.get("disabled")):
                new_entries[str(k)] = v
        if mcp_key == "mcp":
            new_entries["organon"] = {
                "type": "local",
                "command": [organon_bin, "serve", "--with-proxy"],
            }
        else:
            new_entries["organon"] = {
                "command": organon_bin,
                "args": ["serve", "--with-proxy"],
            }

        recorder.snapshot_before_write(fp)
        updated_doc = dict(doc)
        updated_doc[mcp_key] = new_entries
        fp.write_text(json.dumps(updated_doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        actions.append(f"[mcp] Migrated {len(direct_items)} direct server(s) from {label} (`{fp}`) -> `organon serve --with-proxy`")

    if pool_dirty or (actions and not servers_json_path.is_file()):
        recorder.snapshot_before_write(servers_json_path)
        servers_json_path.parent.mkdir(parents=True, exist_ok=True)
        pool_text = json.dumps({"servers": existing_pool}, indent=2, ensure_ascii=False) + "\n"
        servers_json_path.write_text(pool_text, encoding="utf-8")
        if _SECRET_KEY_RE.search(pool_text) or _INLINE_SECRET_ARG_RE.search(pool_text):
            try:
                os.chmod(servers_json_path, 0o600)
            except OSError:
                pass
        seed_note = f", seeded {magpie_seeded} from magpie library.json" if magpie_seeded else ""
        actions.append(f"[mcp] Updated lazy upstream pool `{servers_json_path}` ({len(existing_pool)} server(s){seed_note})")

    # 2. Switch MEMORY.md startup -> BOOTSTRAP.md & install Organon block on existing host rule files
    for target in default_host_targets(h):
        if not target.path.is_file():
            continue
        orig = target.path.read_text(encoding="utf-8", errors="replace")
        updated = _apply_to_text(orig)
        if updated != orig:
            recorder.snapshot_before_write(target.path)
            _atomic_write_text(target.path, updated)
            actions.append(f"[memory/host] Slimmed startup instructions in `{target.path}` ({target.name})")

    # 3. Consolidate host-eager skills into lazy pool (when --skills / --all)
    if include_skills:
        global_lazy_pool = h / ".config" / "organon" / "skills"
        repo_lazy_pool = r / ".agents" / "skills"
        dup_stash = backup_dir / "shadowed_skills"

        skill_sources: List[Tuple[str, pathlib.Path, pathlib.Path]] = [
            (host_name, sdir, global_lazy_pool) for host_name, sdir in eager_host_skill_dirs(h)
        ]
        for rel in REPO_EAGER_SKILL_REL_DIRS:
            skill_sources.append((f"repo:{rel}", r / rel, repo_lazy_pool))

        moved_cnt = 0
        dedup_cnt = 0
        for label, sdir, dest_pool in skill_sources:
            if not sdir.is_dir():
                continue
            for child in sorted(sdir.iterdir(), key=lambda p: p.name):
                if child.name.startswith(".") or not (child / "SKILL.md").is_file():
                    continue
                target_dir = dest_pool / child.name
                if not target_dir.exists():
                    recorder.move_dir(child, target_dir)
                    moved_cnt += 1
                else:
                    stash_target = dup_stash / label.replace(":", "_") / child.name
                    recorder.move_dir(child, stash_target)
                    dedup_cnt += 1
        if moved_cnt or dedup_cnt:
            actions.append(
                f"[skill] Consolidated {moved_cnt} eager skill(s) into lazy pool and stashed {dedup_cnt} duplicate(s)"
            )

    # 4. Split oversized repo entry rules (>150 lines) into .agents/rules/ (when --split-rules / --all)
    if split_rules:
        for rname in ("AGENTS.md", "CLAUDE.md", "GEMINI.md", "CODEBUDDY.md", "CURSOR.md"):
            fp = r / rname
            if not fp.is_file():
                continue
            orig_txt = fp.read_text(encoding="utf-8", errors="replace")
            if len(orig_txt.splitlines()) <= RULE_OVERSIZE_LINES:
                continue
            preamble, sections = _split_markdown_h2(orig_txt)
            if len(sections) < 2:
                continue

            rules_dir = r / ".agents" / "rules"
            rules_dir.mkdir(parents=True, exist_ok=True)
            stem = pathlib.Path(rname).stem.lower()
            index_bullets: List[str] = []

            for idx, (heading, sec_body) in enumerate(sections, start=1):
                slug = _slugify(heading)
                out_name = f"{stem}-{idx:02d}-{slug}.md"
                out_path = rules_dir / out_name
                recorder.snapshot_before_write(out_path)
                front = (
                    "---\n"
                    "trigger: on_demand\n"
                    f'description: "{heading.replace(chr(34), chr(39))}"\n'
                    "---\n\n"
                )
                out_path.write_text(front + sec_body + "\n", encoding="utf-8")
                index_bullets.append(f"- `rule://.agents/rules/{out_name}` — {heading}")

            recorder.snapshot_before_write(fp)
            compact_parts = [
                preamble or f"# {rname}",
                "",
                "## On-Demand Rule Modules (Slimmed by Organon)",
                "Activate the specific rule module needed for your current task via `orgn activate <uri>`:",
                *index_bullets,
                "",
                ORGANON_BLOCK,
                "",
            ]
            fp.write_text("\n".join(compact_parts), encoding="utf-8")
            actions.append(
                f"[rule] Split `{fp.name}` ({len(orig_txt.splitlines())} lines) into {len(sections)} lazy modules under `.agents/rules/`"
            )

    if not actions:
        return {
            "status": "already_slim",
            "backup_id": None,
            "manifest": None,
            "actions": [],
        }

    manifest_path = recorder.save_manifest(actions)
    return {
        "status": "applied",
        "backup_id": backup_dir.name,
        "manifest": str(manifest_path),
        "actions": actions,
    }


def restore_slim(
    backup_id: Optional[str] = None,
    home: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    """Roll back a previous `orgn slim --apply` execution using its manifest."""
    b_root = _backups_root(home)
    if not b_root.is_dir():
        return {"status": "error", "message": f"No backups directory found at {b_root}"}

    if backup_id:
        b_dir = b_root / backup_id
    else:
        candidates = sorted(
            (d for d in b_root.iterdir() if d.is_dir() and (d / "manifest.json").is_file()),
            key=lambda p: p.name,
        )
        if not candidates:
            return {"status": "error", "message": "No slim backup manifests found to restore."}
        b_dir = candidates[-1]

    manifest_file = b_dir / "manifest.json"
    if not manifest_file.is_file():
        return {"status": "error", "message": f"Manifest not found: {manifest_file}"}

    data = json.loads(manifest_file.read_text(encoding="utf-8"))
    restores: List[Dict[str, str]] = list(data.get("restores") or [])
    restored_count = 0

    for entry in reversed(restores):
        kind = entry.get("kind")
        if kind == "file_modified":
            orig = pathlib.Path(entry["original_path"])
            bak = pathlib.Path(entry["backup_file"])
            if bak.is_file():
                orig.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(bak, orig)
                restored_count += 1
        elif kind == "file_created":
            created = pathlib.Path(entry["path"])
            if created.is_file():
                created.unlink()
                restored_count += 1
        elif kind == "dir_moved":
            src = pathlib.Path(entry["src"])
            dst = pathlib.Path(entry["dst"])
            if dst.exists() and not src.exists():
                src.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dst), str(src))
                restored_count += 1

    shutil.rmtree(b_dir, ignore_errors=True)
    return {
        "status": "restored",
        "backup_id": b_dir.name,
        "restored_items": restored_count,
    }

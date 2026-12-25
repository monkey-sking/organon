"""Declarative multi-source read-only mounts (`orgn mount`) & safe symlink walkers.

Allows mounting external knowledge directories or files (e.g. Obsidian vaults,
Mnemon docs/memories, DSH rule shards, external retro folders, custom skill pools)
into Organon's 5 cortical branches without copying files or faking host folders.
Global mounts stay visible across every `--root` code repository.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple

VALID_MOUNT_BRANCHES = ("doc", "retro", "rule", "memory", "skill")
ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


@dataclass
class MountSpec:
    branch: str  # "doc" | "retro" | "rule" | "memory" | "skill"
    alias: str
    path: pathlib.Path
    scope: str = "global"  # "global" | "repo"
    context: str = ""


def _serialize_mount(m: MountSpec) -> Dict[str, str]:
    entry = {"branch": m.branch, "alias": m.alias, "path": str(m.path)}
    if m.context:
        entry["context"] = m.context
    return entry


def safe_rel_subpath(base_dir: pathlib.Path, rel_path: str) -> Optional[pathlib.Path]:
    """Resolve `rel_path` lexically inside `base_dir`, blocking `..` escapes while allowing symlinks."""
    if not rel_path or "\x00" in rel_path or "\\" in rel_path:
        return None
    cleaned = rel_path.strip()
    if cleaned.startswith(("/", "~")):
        return None
    parts = [p for p in cleaned.split("/") if p and p != "."]
    if not parts or any(p == ".." for p in parts):
        return None
    return base_dir.joinpath(*parts)


def walk_markdown_files(
    base_path: pathlib.Path,
    excluded_dirs: Set[str],
    extensions: Tuple[str, ...] = (".md", ".markdown"),
) -> List[Tuple[str, pathlib.Path]]:
    """Walk `base_path` following symlinks safely (cycle-guarded by `(st_dev, st_ino)`)."""
    results: List[Tuple[str, pathlib.Path]] = []
    if base_path.is_file():
        if base_path.name.lower().endswith(extensions):
            results.append((base_path.name, base_path))
        return results
    if not base_path.is_dir():
        return results

    seen_dirs: Set[Tuple[int, int]] = set()
    seen_files: Set[Tuple[int, int]] = set()
    try:
        st_root = base_path.stat()
        seen_dirs.add((st_root.st_dev, st_root.st_ino))
    except OSError:
        return results

    for dirpath, dirnames, filenames in os.walk(base_path, followlinks=True):
        cur_dir = pathlib.Path(dirpath)
        kept_dirs: List[str] = []
        for d in sorted(dirnames):
            if d in excluded_dirs or d.startswith("."):
                continue
            cand_dir = cur_dir / d
            try:
                st_d = cand_dir.stat()
            except OSError:
                continue
            d_key = (st_d.st_dev, st_d.st_ino)
            if d_key in seen_dirs:
                continue
            seen_dirs.add(d_key)
            kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for fn in sorted(filenames):
            if fn.startswith(".") or not fn.lower().endswith(extensions):
                continue
            fp = cur_dir / fn
            try:
                st_f = fp.stat()
            except OSError:
                continue
            f_key = (st_f.st_dev, st_f.st_ino)
            if f_key in seen_files:
                continue
            seen_files.add(f_key)
            rel_posix = fp.relative_to(base_path).as_posix()
            results.append((rel_posix, fp))
    return results


def default_mounts_path(home: Optional[pathlib.Path] = None) -> pathlib.Path:
    if home is not None:
        return home / ".config" / "organon" / "mounts.json"
    env_p = os.environ.get("ORGANON_MOUNTS")
    if env_p:
        return pathlib.Path(env_p).expanduser()
    return pathlib.Path.home() / ".config" / "organon" / "mounts.json"


def _parse_mounts_file(fp: pathlib.Path, scope: str) -> List[MountSpec]:
    if not fp.is_file():
        return []
    try:
        raw = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return []
    entries = raw.get("mounts") if isinstance(raw, dict) else raw
    if not isinstance(entries, list):
        return []
    out: List[MountSpec] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        branch = str(item.get("branch") or "").strip().lower()
        alias = str(item.get("alias") or "").strip()
        raw_path = str(item.get("path") or "").strip()
        context = str(item.get("context") or "").strip()
        if branch not in VALID_MOUNT_BRANCHES or not ALIAS_RE.match(alias) or not raw_path:
            continue
        out.append(
            MountSpec(
                branch=branch,
                alias=alias,
                path=pathlib.Path(raw_path).expanduser(),
                scope=scope,
                context=context,
            )
        )
    return out


def load_mounts(
    root: Optional[pathlib.Path] = None,
    home: Optional[pathlib.Path] = None,
    mounts_path: Optional[pathlib.Path] = None,
    include_global: bool = True,
) -> List[MountSpec]:
    """Load global mounts + optional `<repo>/.agents/mounts.json` (repo overrides same alias)."""
    merged: Dict[Tuple[str, str], MountSpec] = {}
    if include_global:
        g_file = mounts_path or default_mounts_path(home)
        for m in _parse_mounts_file(g_file, "global"):
            key_branch = "doc" if m.branch == "retro" else m.branch
            merged[(key_branch, m.alias)] = m
    if root is not None:
        r_file = root / ".agents" / "mounts.json"
        for m in _parse_mounts_file(r_file, "repo"):
            key_branch = "doc" if m.branch == "retro" else m.branch
            merged[(key_branch, m.alias)] = m
    return list(merged.values())


def mounts_for_branch(mounts: List[MountSpec], branch: str) -> List[MountSpec]:
    if branch == "doc":
        return [m for m in mounts if m.branch in ("doc", "retro")]
    return [m for m in mounts if m.branch == branch]


def add_mount(
    branch: str,
    alias: str,
    target_path: str | pathlib.Path,
    repo_root: Optional[pathlib.Path] = None,
    home: Optional[pathlib.Path] = None,
    mounts_path: Optional[pathlib.Path] = None,
    context: str = "",
) -> MountSpec:
    b = branch.strip().lower()
    if b not in VALID_MOUNT_BRANCHES:
        raise ValueError(f"Invalid branch '{branch}'. Expected one of: {', '.join(VALID_MOUNT_BRANCHES)}")
    a = alias.strip()
    if not ALIAS_RE.match(a):
        raise ValueError(f"Invalid alias '{alias}'. Use letters, digits, '.', '_', or '-' (max 64 chars).")
    p = pathlib.Path(target_path).expanduser()
    if not p.exists():
        raise ValueError(f"Target path does not exist: {p}")
    p_abs = p if p.is_absolute() else (pathlib.Path.cwd() / p)

    scope = "repo" if repo_root is not None else "global"
    cfg_file = (repo_root / ".agents" / "mounts.json") if repo_root is not None else (mounts_path or default_mounts_path(home))
    existing = _parse_mounts_file(cfg_file, scope)

    key_b = "doc" if b == "retro" else b
    prev_match = [m for m in existing if (("doc" if m.branch == "retro" else m.branch), m.alias) == (key_b, a)]
    kept = [m for m in existing if (("doc" if m.branch == "retro" else m.branch), m.alias) != (key_b, a)]
    clean_ctx = str(context or "").strip()
    if not clean_ctx and prev_match:
        clean_ctx = prev_match[0].context
    spec = MountSpec(branch=b, alias=a, path=p_abs, scope=scope, context=clean_ctx)
    kept.append(spec)

    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    payload = {"mounts": [_serialize_mount(m) for m in kept]}
    cfg_file.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return spec


def remove_mount(
    alias: str,
    branch: Optional[str] = None,
    repo_root: Optional[pathlib.Path] = None,
    home: Optional[pathlib.Path] = None,
    mounts_path: Optional[pathlib.Path] = None,
) -> int:
    a = alias.strip()
    b = branch.strip().lower() if branch else None
    scope = "repo" if repo_root is not None else "global"
    cfg_file = (repo_root / ".agents" / "mounts.json") if repo_root is not None else (mounts_path or default_mounts_path(home))
    if not cfg_file.is_file():
        return 0
    existing = _parse_mounts_file(cfg_file, scope)
    kept = [
        m for m in existing
        if not (m.alias == a and (b is None or m.branch == b))
    ]
    removed = len(existing) - len(kept)
    if removed > 0:
        payload = {"mounts": [_serialize_mount(m) for m in kept]}
        cfg_file.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return removed

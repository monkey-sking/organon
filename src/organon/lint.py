"""Deterministic asset linter (`orgn lint [--root <path>] [--strict] [--json]`).

Validates:
1. Broken relative Markdown links (`[label](./target.md)`) and `[[wikilinks]]`.
2. Dangling filesystem symlinks across workspace doc/rule/skill directories & mounts.
3. Dead persisted synapses pointing to missing workspace leaves.
4. Deprecation chains (`status: deprecated` in `--strict` mode must resolve to a valid
   active `superseded_by` leaf; circular `supersedes` chains are always flagged).
5. Freshness drift (`verified_at < updated_at` -> `stale_verification`).

Exit codes: `0` clean, `1` lint violations, `2` usage/IO error.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import unquote

from .epistemic import DEPRECATED_STATUSES, build_epistemic_index, resolve_leaf_file_path
from .hygiene import (
    _MD_LINK_RE,
    _WIKILINK_RE,
    _build_root_file_index,
    _is_ignored_wikilink,
    _normalize_wikilink_target,
    _strip_fences_and_inline_code,
)
from .immune import DOC_ROOT_NAMES, EXCLUDED_DIRS as IMMUNE_EXCLUDED_DIRS
from .mounts import load_mounts
from .providers.rules import RULE_EXCLUDED_DIRS

_EXTERNAL_SCHEMES = ("http://", "https://", "mailto:", "tel:", "data:", "javascript:", "skill://", "doc://", "rule://", "mcp://", "memory://")
_SCAN_SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", ".pytest_cache", ".obsidian", ".trash", "dist", "build"}


def _scan_dangling_symlinks(root: pathlib.Path, mounts: List[Any]) -> List[Dict[str, str]]:
    """Find dangling symlinks (`islink` and not `exists`) under workspace doc/rule/skill trees and mounts."""
    dangling: List[Dict[str, str]] = []
    seen_paths: Set[str] = set()

    scan_roots: List[Tuple[str, pathlib.Path]] = []
    wanted_doc_dirs = {d.lower() for d in DOC_ROOT_NAMES}
    try:
        for entry in sorted(root.iterdir(), key=lambda p: p.name):
            key_s = str(entry)
            if os.path.islink(key_s) and not os.path.exists(key_s):
                seen_paths.add(key_s)
                dangling.append(
                    {
                        "code": "dangling_symlink",
                        "severity": "error",
                        "path": entry.relative_to(root).as_posix(),
                        "target": os.readlink(key_s),
                        "message": f"Dangling symlink at '{entry.relative_to(root).as_posix()}' -> '{os.readlink(key_s)}'",
                    }
                )
                continue
            if entry.is_dir() and (entry.name.lower() in wanted_doc_dirs or entry.name in (".agents", ".claude", ".cursor", ".gemini")):
                scan_roots.append(("repo", entry))
    except OSError:
        pass

    for m in mounts:
        mp_s = str(m.path)
        if os.path.islink(mp_s) and not os.path.exists(mp_s):
            if mp_s not in seen_paths:
                seen_paths.add(mp_s)
                dangling.append(
                    {
                        "code": "dangling_symlink",
                        "severity": "error",
                        "path": mp_s,
                        "target": os.readlink(mp_s),
                        "message": f"Mounted '{m.branch}:{m.alias}' points to dangling symlink '{mp_s}'",
                    }
                )
        elif m.path.is_dir():
            scan_roots.append((f"mount:{m.alias}", m.path))

    for scope_label, base_dir in scan_roots:
        for dirpath, dirnames, filenames in os.walk(base_dir, followlinks=False):
            cur = pathlib.Path(dirpath)
            kept_dirs: List[str] = []
            for d in sorted(dirnames):
                if d in _SCAN_SKIP_DIRS:
                    continue
                dp = cur / d
                dp_s = str(dp)
                if os.path.islink(dp_s):
                    if not os.path.exists(dp_s) and dp_s not in seen_paths:
                        seen_paths.add(dp_s)
                        rel = dp.relative_to(root).as_posix() if scope_label == "repo" else f"{scope_label}/{dp.relative_to(base_dir).as_posix()}"
                        dangling.append(
                            {
                                "code": "dangling_symlink",
                                "severity": "error",
                                "path": rel,
                                "target": os.readlink(dp_s),
                                "message": f"Dangling directory symlink '{rel}' -> '{os.readlink(dp_s)}'",
                            }
                        )
                    continue
                if not d.startswith(".") or d in (".agents", ".claude", ".cursor", ".gemini"):
                    kept_dirs.append(d)
            dirnames[:] = kept_dirs

            for fn in sorted(filenames):
                fp = cur / fn
                fp_s = str(fp)
                if os.path.islink(fp_s) and not os.path.exists(fp_s) and fp_s not in seen_paths:
                    seen_paths.add(fp_s)
                    rel = fp.relative_to(root).as_posix() if scope_label == "repo" else f"{scope_label}/{fp.relative_to(base_dir).as_posix()}"
                    dangling.append(
                        {
                            "code": "dangling_symlink",
                            "severity": "error",
                            "path": rel,
                            "target": os.readlink(fp_s),
                            "message": f"Dangling file symlink '{rel}' -> '{os.readlink(fp_s)}'",
                        }
                    )
    return dangling


def _strip_link_target(raw_href: str) -> str:
    href = raw_href.strip()
    if href.startswith("<") and ">" in href:
        href = href[1 : href.index(">")].strip()
    else:
        # Strip optional title: `path/to/doc.md "Title"`
        href = re.split(r'\s+["\']', href, maxsplit=1)[0].strip()
    return href


def lint_assets(
    tree: Any,
    root: Optional[str | pathlib.Path] = None,
    *,
    strict: bool = False,
) -> Dict[str, Any]:
    """Run deterministic epistemic and filesystem lint across `root` and active mounts."""
    r = tree.resolve_root(root)
    if not r.exists() or not r.is_dir():
        raise FileNotFoundError(f"Workspace root directory does not exist: {r}")

    leaves = tree.all_known_leaves(r)
    mounts = load_mounts(root=r, home=tree.home, mounts_path=tree.mounts_path, include_global=tree.include_global_mounts)
    syn = tree.synapses_for_root(r)
    stored_edges = syn.all_stored_edges(include_staged=True)
    epi = build_epistemic_index(tree, root=r, leaves=leaves, stored_edges=stored_edges)

    known_uris: Set[str] = {lf.uri for lf in leaves}
    known_bases: Set[str] = {lf.uri.split("#", 1)[0] for lf in leaves}
    # Also include doc section anchors
    doc_prov = tree.providers.get("doc")
    if doc_prov is not None and hasattr(doc_prov, "_iter_entries"):
        for rel_key, fp in doc_prov._iter_entries(r):
            known_bases.add(f"doc://{rel_key}")
            for sec_node, _ in doc_prov._split_sections_by_key(rel_key, fp):
                known_uris.add(sec_node.uri)

    issues: List[Dict[str, Any]] = []
    excluded_lower = {d.lower() for d in IMMUNE_EXCLUDED_DIRS} | {d.lower() for d in RULE_EXCLUDED_DIRS}

    # 1. Dangling symlinks
    issues.extend(_scan_dangling_symlinks(r, mounts))

    # 2. Broken relative .md links and [[wikilinks]] in workspace doc/rule/skill files
    root_idx_cache: Dict[pathlib.Path, Tuple[Set[str], Set[str], Set[str], Dict[str, List[str]], Dict[str, str]]] = {}
    scanned_files: Set[str] = set()
    mount_by_alias = {m.alias: m for m in mounts}

    for base_u, meta in sorted(epi.meta_by_base.items()):
        if base_u.startswith(("rule://global/", "rule://host/", "memory://", "mcp://")):
            continue
        fp = meta.file_path
        if fp is None or not fp.is_file():
            continue
        fp_key = str(fp)
        if fp_key in scanned_files:
            continue
        scanned_files.add(fp_key)

        rel_tail = base_u.split("://", 1)[-1]
        if any(seg.lower() in excluded_lower for seg in rel_tail.split("/")[:-1]):
            continue

        base_vault = r
        if rel_tail.startswith("mount/"):
            parts = rel_tail.split("/", 2)
            ms = mount_by_alias.get(parts[1] if len(parts) > 1 else "")
            base_vault = ms.path if (ms is not None and ms.path.is_dir()) else fp.parent

        try:
            raw_text = fp.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        stripped = _strip_fences_and_inline_code(raw_text)

        # Relative Markdown links `[text](./foo.md)`
        for lm in _MD_LINK_RE.finditer(stripped):
            href = _strip_link_target(lm.group(1))
            if not href or href.startswith("#") or href.lower().startswith(_EXTERNAL_SCHEMES):
                continue
            path_only = unquote(href.split("#", 1)[0].split("?", 1)[0].strip())
            if not path_only or any(ch in path_only for ch in ("<", ">", "{", "}", "*")):
                continue
            cand = (base_vault / path_only.lstrip("/")) if path_only.startswith("/") else (fp.parent / path_only)
            if not cand.exists():
                # Only enforce on `.md`/`.markdown` links or explicit relative paths (`./` or `../`)
                is_md = path_only.lower().endswith((".md", ".markdown"))
                if is_md or path_only.startswith(("./", "../")):
                    issues.append(
                        {
                            "code": "broken_md_link",
                            "severity": "error",
                            "uri": base_u,
                            "target": path_only,
                            "message": f"Broken relative link in '{base_u}' -> '{path_only}'",
                        }
                    )

        # [[wikilinks]]
        if "[[" in stripped and base_vault.is_dir():
            if base_vault not in root_idx_cache:
                root_idx_cache[base_vault] = _build_root_file_index(base_vault)
            valid_stems, valid_no_ext, valid_exact, _, _ = root_idx_cache[base_vault]
            for wm in _WIKILINK_RE.finditer(stripped):
                target = _normalize_wikilink_target(wm.group(1).strip())
                if _is_ignored_wikilink(target):
                    continue
                tl = target.lower()
                norm = tl[:-3] if tl.endswith(".md") else (tl[:-9] if tl.endswith(".markdown") else tl)
                if (
                    norm in valid_stems
                    or norm in valid_no_ext
                    or tl in valid_exact
                    or (base_vault / target).exists()
                    or (fp.parent / target).exists()
                    or (fp.parent / f"{target}.md").exists()
                ):
                    continue
                issues.append(
                    {
                        "code": "broken_wikilink",
                        "severity": "error",
                        "uri": base_u,
                        "target": target,
                        "message": f"Broken wikilink in '{base_u}' -> '[[{target}]]'",
                    }
                )

    # 3. Dead persisted synapses (for current workspace URIs; ignore foreign repo-local URIs on shared global DB)
    is_dedicated_db = tree._explicit_db or (syn is not tree.synapses)
    seen_dead_edges: Set[Tuple[str, str, str]] = set()
    for row in stored_edges:
        s_u = str(row.get("source_uri") or "")
        t_u = str(row.get("target_uri") or "")
        kind = str(row.get("kind") or "")
        for endpoint in (s_u, t_u):
            if endpoint.startswith(("immune://", "memory://search/", "memory://recall/", "memory://amh/")):
                continue
            ep_base = endpoint.split("#", 1)[0]
            if ep_base in known_bases or endpoint in known_uris:
                continue
            # If running against shared global DB without explicit DB, skip foreign repo-relative edges
            # unless the other endpoint belongs to this workspace
            other = t_u if endpoint == s_u else s_u
            other_in_ws = other.split("#", 1)[0] in known_bases and not other.startswith(("rule://global/", "mcp://", "memory://bootstrap"))
            if not is_dedicated_db and not other_in_ws:
                continue
            dkey = (s_u, t_u, endpoint)
            if dkey not in seen_dead_edges:
                seen_dead_edges.add(dkey)
                issues.append(
                    {
                        "code": "dead_synapse",
                        "severity": "error",
                        "source_uri": s_u,
                        "target_uri": t_u,
                        "missing_uri": endpoint,
                        "kind": kind,
                        "message": f"Dead {kind} synapse '{s_u} -> {t_u}': target '{endpoint}' does not exist",
                    }
                )

    # 4. Epistemic relation targets, deprecation chains, and circular `supersedes`
    for cycle in epi.find_supersedes_cycles():
        chain_str = " -> ".join(cycle)
        issues.append(
            {
                "code": "circular_supersedes",
                "severity": "error" if strict else "warning",
                "chain": cycle,
                "message": f"Circular supersedes chain detected: {chain_str}",
            }
        )

    for base_u, meta in sorted(epi.meta_by_base.items()):
        # Check typed frontmatter epistemic targets exist
        for rel, targets in meta.relations.items():
            for tgt in targets:
                if tgt not in known_bases:
                    issues.append(
                        {
                            "code": "broken_epistemic_target",
                            "severity": "error",
                            "uri": base_u,
                            "relation": rel,
                            "target": tgt,
                            "message": f"Epistemic '{rel}' target '{tgt}' in '{base_u}' does not exist",
                        }
                    )

        # Deprecated leaf checks
        if meta.status in DEPRECATED_STATUSES or meta.superseded_by:
            replacement, chain, has_cycle = epi.resolve_replacement(base_u)
            if has_cycle:
                continue
            if not replacement:
                if strict:
                    issues.append(
                        {
                            "code": "deprecated_missing_replacement",
                            "severity": "error",
                            "uri": base_u,
                            "message": f"Deprecated leaf '{base_u}' is missing a `superseded_by` target (--strict)",
                        }
                    )
                else:
                    issues.append(
                        {
                            "code": "deprecated_missing_replacement",
                            "severity": "warning",
                            "uri": base_u,
                            "message": f"Deprecated leaf '{base_u}' has no `superseded_by` replacement",
                        }
                    )
            else:
                rep_meta = epi.meta_by_base.get(replacement)
                if replacement not in known_bases or rep_meta is None:
                    issues.append(
                        {
                            "code": "deprecated_invalid_replacement",
                            "severity": "error",
                            "uri": base_u,
                            "target": replacement,
                            "message": f"Deprecated leaf '{base_u}' points to missing `superseded_by` leaf '{replacement}'",
                        }
                    )
                elif rep_meta.status in DEPRECATED_STATUSES:
                    issues.append(
                        {
                            "code": "deprecated_terminal_inactive",
                            "severity": "error" if strict else "warning",
                            "uri": base_u,
                            "target": replacement,
                            "chain": chain,
                            "message": f"Deprecation chain from '{base_u}' terminates at deprecated leaf '{replacement}'",
                        }
                    )

        # 5. Freshness drift (`verified_at < updated_at`)
        if meta.verified_at_ts is not None and meta.updated_at_ts is not None:
            if meta.verified_at_ts < meta.updated_at_ts:
                issues.append(
                    {
                        "code": "stale_verification",
                        "severity": "error" if strict else "warning",
                        "uri": base_u,
                        "verified_at": meta.verified_at_raw,
                        "updated_at": meta.updated_at_raw,
                        "message": (
                            f"Freshness drift in '{base_u}': verified_at ({meta.verified_at_raw}) "
                            f"< updated_at ({meta.updated_at_raw})"
                        ),
                    }
                )

    errors = [it for it in issues if it["severity"] == "error"]
    warnings = [it for it in issues if it["severity"] == "warning"]
    # Violations trigger exit code 1: any error, or any warning when `stale_verification`/`circular_supersedes` is flagged
    # Specifically: in default mode, broken links, dangling symlinks, dead synapses, circular chains, and stale_verification
    # are actionable lint violations! Wait: what about non-strict deprecated without superseded_by?
    # Spec: "(a leaf marked `status: deprecated` in `--strict` mode must point to a valid active `superseded_by` leaf; warn on circular `supersedes` chains). Validate freshness drift when timestamps exist (`verified_at < updated_at` -> flag as `stale_verification`). Return deterministic exit codes (`0` clean, `1` lint violations, `2` usage/IO error)"
    blocking_codes = {
        "dangling_symlink",
        "broken_md_link",
        "broken_wikilink",
        "dead_synapse",
        "broken_epistemic_target",
        "deprecated_invalid_replacement",
        "circular_supersedes",
        "stale_verification",
    }
    if strict:
        blocking_codes |= {"deprecated_missing_replacement", "deprecated_terminal_inactive"}

    violations = [it for it in issues if it["severity"] == "error" or it["code"] in blocking_codes]
    by_code: Dict[str, int] = {}
    for it in issues:
        c = str(it["code"])
        by_code[c] = by_code.get(c, 0) + 1

    return {
        "ok": len(violations) == 0,
        "strict": bool(strict),
        "root": str(r),
        "checked_leaves": len(known_bases),
        "checked_synapses": len(stored_edges),
        "error_count": len(errors),
        "warning_count": len(warnings),
        "violation_count": len(violations),
        "counts_by_code": by_code,
        "issues": issues,
    }


def render_lint_report(report: Dict[str, Any]) -> str:
    mode = "strict" if report.get("strict") else "standard"
    status = "CLEAN" if report.get("ok") else "FAILED"
    lines = [
        f"Organon Asset Lint [{mode}] ({report['root']}): {status}",
        (
            f"Checked {report['checked_leaves']} leaves, {report['checked_synapses']} synapses — "
            f"{report['violation_count']} violation(s) "
            f"({report['error_count']} error(s), {report['warning_count']} warning(s))."
        ),
    ]
    for issue in report.get("issues", []):
        sev = str(issue.get("severity", "error")).upper()
        code = str(issue.get("code", "lint"))
        lines.append(f"  [{sev}] ({code}) {issue.get('message')}")
    return "\n".join(lines)


def run_lint_cli(
    tree: Any,
    root: Optional[str | pathlib.Path] = None,
    *,
    strict: bool = False,
    as_json: bool = False,
) -> Tuple[int, str]:
    """Execute `orgn lint` and return `(exit_code, output_text)` (`0` clean, `1` violations, `2` IO error)."""
    try:
        report = lint_assets(tree, root=root, strict=strict)
    except (FileNotFoundError, NotADirectoryError, PermissionError, OSError, ValueError) as exc:
        if as_json:
            return 2, json.dumps({"ok": False, "error": str(exc)}, indent=2, ensure_ascii=False)
        return 2, f"Error: {exc}"

    out = json.dumps(report, indent=2, ensure_ascii=False) if as_json else render_lint_report(report)
    return (0 if report["ok"] else 1), out

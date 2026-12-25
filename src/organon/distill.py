"""Five-stage knowledge distillation ladder & 5-layer problem hierarchy audit.

Ladder: 信息 (Raw) -> 知识 (Docs/Retros) -> 技能 (Skills/Guards) -> 思维模式 (Rules/Antibodies) -> 逻辑推理 (Cross-Layer)
"""

from __future__ import annotations

import os
import pathlib
import re
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import unquote

from .amh_bridge import amh_bridge_status, amh_list_corrections
from .immune import GUARD_RE, _extract_retro_summary, iter_retro_candidates
from .mounts import load_mounts, mounts_for_branch, walk_markdown_files
from .providers.docs import EXCLUDED_DIRS as DOC_EXCLUDED_DIRS
from .providers.rules import RULE_EXCLUDED_DIRS
from .roles import PROBLEM_LAYERS, load_roles
from .synapse import (
    AUTO_PROMOTE_MIN_COACTIVATIONS,
    AUTO_PROMOTE_MIN_SESSIONS,
    is_auto_promote_excluded,
)
from .tree import OrganonTree

HYGIENE_MAX_DOC_BYTES = 20_480  # 20 KB
HYGIENE_MAX_DOC_LINES = 450
HYGIENE_REPORT_CAP = 6

_WIKILINK_RE = re.compile(r"!?\[\[([^\[\]\n]+)\]\]")
_MD_LINK_RE = re.compile(r"(?<!!)\[[^\]\n]+\]\(([^)\n]+)\)")
_INLINE_CODE_RE = re.compile(r"(`+)(?:(?!\1).)+\1")
_LOCAL_SCRIPT_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_/.:])(~/[^\s`\"'()\[\]{}<>,;]+?\.(?:sh|py|bash|zsh|rb|pl|command|mjs|cjs|ts|js))(?=$|[^A-Za-z0-9_])"
)
_POSIX_CHARCLASS_RE = re.compile(r"^:[a-z]+:$")
_NUMBERED_CORE_DIR_RE = re.compile(r"^(?:0[1-9]|[123][0-9])[-_]")
_NUMBERED_INDEX_DIR_RE = re.compile(r"^00[-_]")

_HYGIENE_SKIP_DIRS = {
    "90-模板",
    "template",
    "templates",
    "fixture",
    "fixtures",
    "__pycache__",
}
_OVERSIZED_SKIP_DIRS = _HYGIENE_SKIP_DIRS | {"assets", "examples", "example", "04-截图与证据"}
_OVERSIZED_SKIP_FILENAMES = {
    "changelog.md",
    "changes.md",
    "history.md",
    "releases.md",
    "license.md",
    "notices.md",
    "third_party.md",
    "third-party.md",
}
_INDEX_FILENAMES = {"index.md", "readme.md", "home.md", "moc.md", "_index.md", "00-总索引.md"}
_ORPHAN_SKIP_DIRS = {
    "templates",
    "template",
    "90-模板",
    "examples",
    "example",
    "fixtures",
    "fixture",
    "tests",
    "test",
    "daily",
    "journal",
    "journals",
    "diary",
    "weekly",
    "inbox",
    "drafts",
    "scratch",
    "assets",
    "packages",
}
_NAMED_CORE_DIRS = {
    "docs",
    "doc",
    "guides",
    "rules",
    "decisions",
    "projects",
    "architecture",
    "adr",
    "adrs",
    "specs",
    "rfcs",
    "runbooks",
    "notes",
    "knowledge",
}
_PLACEHOLDER_SEGMENTS = {
    "example",
    "examples",
    "sample",
    "samples",
    "placeholder",
    "foo",
    "bar",
    "baz",
    "dummy",
    "mock",
    "demo",
    "template",
    "templates",
    "xxx",
}
_VAULT_INDEX_SKIP_DIRS = {
    ".git",
    ".obsidian",
    ".trash",
    "node_modules",
    ".build",
    "dist",
    "build",
    "__pycache__",
}


def _strip_fences_and_inline_code(text: str) -> str:
    """Remove fenced code blocks (``` / ~~~) and inline backtick spans while preserving line structure."""
    out: List[str] = []
    in_fence = False
    fence_marker = ""
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            marker = stripped[:3]
            if not in_fence:
                in_fence = True
                fence_marker = marker
            elif stripped.startswith(fence_marker):
                in_fence = False
                fence_marker = ""
            out.append("")
            continue
        if in_fence:
            out.append("")
            continue
        out.append(_INLINE_CODE_RE.sub("code", line))
    return "\n".join(out)


def _expand_tilde_path(raw: str, home_dir: pathlib.Path) -> pathlib.Path:
    if raw == "~":
        return home_dir
    if raw.startswith("~/"):
        return home_dir / raw[2:]
    return pathlib.Path(raw)


def _is_placeholder_script_ref(ref: str) -> bool:
    low = ref.lower()
    if any(ch in ref for ch in ("<", ">", "{", "}", "*", "$")):
        return True
    if "..." in ref or ".." in ref or "path/to/" in low:
        return True
    parts = [p for p in low.split("/") if p and p != "~"]
    for part in parts:
        stem = part.rsplit(".", 1)[0]
        if part in _PLACEHOLDER_SEGMENTS or stem in _PLACEHOLDER_SEGMENTS:
            return True
        if part.startswith(("your-", "your_", "my-example", "my_example")):
            return True
    return False


def _has_dir_segment(rel_posix: str, banned_lower: Set[str]) -> bool:
    parts = [p.lower() for p in rel_posix.split("/")[:-1] if p]
    return any(p in banned_lower for p in parts)


def _build_root_file_index(
    base_dir: pathlib.Path,
) -> Tuple[Set[str], Set[str], Set[str], Dict[str, List[str]], Dict[str, str]]:
    """Build case-insensitive file indexes for a vault or repo root (cycle-guarded symlink walk)."""
    valid_stems: Set[str] = set()
    valid_rel_no_ext: Set[str] = set()
    valid_rel_exact: Set[str] = set()
    rels_by_stem: Dict[str, List[str]] = {}
    rel_by_no_ext: Dict[str, str] = {}

    if not base_dir.is_dir():
        return valid_stems, valid_rel_no_ext, valid_rel_exact, rels_by_stem, rel_by_no_ext

    seen_dirs: Set[Tuple[int, int]] = set()
    try:
        st_root = base_dir.stat()
        seen_dirs.add((st_root.st_dev, st_root.st_ino))
    except OSError:
        return valid_stems, valid_rel_no_ext, valid_rel_exact, rels_by_stem, rel_by_no_ext

    for dirpath, dirnames, filenames in os.walk(base_dir, followlinks=True):
        cur = pathlib.Path(dirpath)
        kept: List[str] = []
        for d in sorted(dirnames):
            if d in _VAULT_INDEX_SKIP_DIRS or d.startswith("."):
                continue
            cand = cur / d
            try:
                st = cand.stat()
            except OSError:
                continue
            dkey = (st.st_dev, st.st_ino)
            if dkey in seen_dirs:
                continue
            seen_dirs.add(dkey)
            kept.append(d)
        dirnames[:] = kept

        for fn in sorted(filenames):
            if fn.startswith("."):
                continue
            fp = cur / fn
            rel_posix = fp.relative_to(base_dir).as_posix()
            rel_l = rel_posix.lower()
            valid_rel_exact.add(rel_l)
            valid_stems.add(fn.lower())
            if fn.lower().endswith((".md", ".markdown")):
                stem_l = fp.stem.lower()
                no_ext_l = fp.relative_to(base_dir).with_suffix("").as_posix().lower()
                valid_stems.add(stem_l)
                valid_rel_no_ext.add(no_ext_l)
                rels_by_stem.setdefault(stem_l, []).append(rel_posix)
                rel_by_no_ext[no_ext_l] = rel_posix

    return valid_stems, valid_rel_no_ext, valid_rel_exact, rels_by_stem, rel_by_no_ext


def _normalize_wikilink_target(raw: str) -> str:
    target = raw.split("|", 1)[0].split("#", 1)[0].strip()
    while target.startswith("./"):
        target = target[2:]
    target = target.lstrip("/")
    return target.strip()


def _is_ignored_wikilink(target: str) -> bool:
    if not target:
        return True
    if _POSIX_CHARCLASS_RE.match(target):
        return True
    if any(ch in target for ch in ("<", ">", "{", "}", "*", "\t")):
        return True
    if target.startswith(("http://", "https://", "mailto:")):
        return True
    return False


def _is_vault_index_file(rel_posix: str) -> bool:
    parts = rel_posix.split("/")
    if len(parts) == 1 and parts[0].lower() in _INDEX_FILENAMES:
        return True
    top = parts[0].lower()
    if _NUMBERED_INDEX_DIR_RE.match(top) or top in ("index", "00-索引", "00-index"):
        return True
    return False


def _is_core_vault_doc(rel_posix: str, has_numbered_core: bool) -> bool:
    if _is_vault_index_file(rel_posix):
        return False
    parts = rel_posix.split("/")
    if len(parts) < 2:
        return False
    top = parts[0]
    top_l = top.lower()
    if top_l in _ORPHAN_SKIP_DIRS or any(seg.lower() in _ORPHAN_SKIP_DIRS for seg in parts[:-1]):
        return False
    if has_numbered_core:
        return _NUMBERED_CORE_DIR_RE.match(top) is not None
    return top_l in _NAMED_CORE_DIRS


def _extract_first_title(text: str, fallback: str) -> str:
    for line in text.splitlines()[:25]:
        s = line.strip()
        if s.startswith("# "):
            cand = s[2:].strip()
            if cand:
                return cand
    return fallback


def scan_knowledge_hygiene(
    tree: OrganonTree,
    root: Optional[str | pathlib.Path] = None,
    *,
    max_doc_bytes: int = HYGIENE_MAX_DOC_BYTES,
    max_doc_lines: int = HYGIENE_MAX_DOC_LINES,
) -> Dict[str, object]:
    """Zero-LLM Knowledge Hygiene / Dreaming Audit across repo & mounted doc:// and rule:// leaves."""
    r = tree.resolve_root(root)
    home_dir = (tree.home or pathlib.Path.home()).expanduser()

    mounts = load_mounts(
        root=r,
        home=tree.home,
        mounts_path=tree.mounts_path,
        include_global=tree.include_global_mounts,
    )
    doc_mounts = {m.alias: m for m in mounts_for_branch(mounts, "doc")}
    rule_mounts = {m.alias: m for m in mounts_for_branch(mounts, "rule")}

    # Collect (uri, rel_key, fp, base_root_for_wikilinks, branch)
    scanned_items: List[Tuple[str, str, pathlib.Path, Optional[pathlib.Path], str]] = []
    seen_uris: Set[str] = set()

    doc_prov = tree.providers.get("doc")
    if doc_prov is not None and hasattr(doc_prov, "_iter_entries"):
        for rel_key, fp in doc_prov._iter_entries(r):  # type: ignore[attr-defined]
            uri = f"doc://{rel_key}"
            if uri in seen_uris:
                continue
            seen_uris.add(uri)
            base_dir: Optional[pathlib.Path] = r
            if rel_key.startswith("mount/"):
                parts = rel_key.split("/", 2)
                alias = parts[1] if len(parts) > 1 else ""
                ms = doc_mounts.get(alias)
                base_dir = ms.path if (ms is not None and ms.path.is_dir()) else fp.parent
            scanned_items.append((uri, rel_key, fp, base_dir, "doc"))

    rule_prov = tree.providers.get("rule")
    if rule_prov is not None and hasattr(rule_prov, "_collect"):
        for rel_key, (_node, fp) in rule_prov._collect(r).items():  # type: ignore[attr-defined]
            uri = f"rule://{rel_key}"
            if uri in seen_uris:
                continue
            seen_uris.add(uri)
            if rel_key.startswith("mount/"):
                parts = rel_key.split("/", 2)
                alias = parts[1] if len(parts) > 1 else ""
                ms = rule_mounts.get(alias)
                base_dir = ms.path if (ms is not None and ms.path.is_dir()) else fp.parent
            elif rel_key.startswith("global/"):
                base_dir = None  # global single host rules aren't a wikilink vault
            else:
                base_dir = r
            scanned_items.append((uri, rel_key, fp, base_dir, "rule"))

    root_index_cache: Dict[
        pathlib.Path, Tuple[Set[str], Set[str], Set[str], Dict[str, List[str]], Dict[str, str]]
    ] = {}

    def _get_root_index(base_dir: pathlib.Path):
        if base_dir not in root_index_cache:
            root_index_cache[base_dir] = _build_root_file_index(base_dir)
        return root_index_cache[base_dir]

    broken_wikilinks: List[Dict[str, str]] = []
    stale_script_refs: List[Dict[str, str]] = []
    oversized_docs: List[Dict[str, object]] = []

    seen_broken: Set[Tuple[str, str]] = set()
    seen_stale: Set[Tuple[str, str]] = set()
    doc_skip_dirs_lower = {d.lower() for d in _HYGIENE_SKIP_DIRS} | {d.lower() for d in DOC_EXCLUDED_DIRS}
    rule_skip_dirs_lower = (
        {d.lower() for d in _HYGIENE_SKIP_DIRS}
        | {d.lower() for d in RULE_EXCLUDED_DIRS}
        | {"05-归档", "archives", "old"}
    )
    doc_oversized_skip_lower = {d.lower() for d in _OVERSIZED_SKIP_DIRS} | {d.lower() for d in DOC_EXCLUDED_DIRS}
    rule_oversized_skip_lower = {d.lower() for d in _OVERSIZED_SKIP_DIRS} | rule_skip_dirs_lower

    for uri, rel_key, fp, base_dir, branch in scanned_items:
        # Strip mount/<alias>/ prefix for folder checks
        local_rel = rel_key.split("/", 2)[2] if rel_key.startswith("mount/") and rel_key.count("/") >= 2 else rel_key
        branch_skip_lower = rule_skip_dirs_lower if branch == "rule" else doc_skip_dirs_lower
        branch_oversized_skip_lower = (
            rule_oversized_skip_lower if branch == "rule" else doc_oversized_skip_lower
        )
        if _has_dir_segment(local_rel, branch_skip_lower):
            continue
        try:
            raw_bytes = fp.read_bytes()
        except OSError:
            continue
        text = raw_bytes.decode("utf-8", errors="replace")
        size_bytes = len(raw_bytes)
        line_count = len(text.splitlines())

        # (d) Oversized "Borges map" doc bloat
        if (
            fp.name.lower() not in _OVERSIZED_SKIP_FILENAMES
            and not _has_dir_segment(local_rel, branch_oversized_skip_lower)
            and (size_bytes > max_doc_bytes or line_count > max_doc_lines)
        ):
            oversized_docs.append(
                {
                    "uri": uri,
                    "bytes": size_bytes,
                    "kb": round(size_bytes / 1024.0, 1),
                    "lines": line_count,
                }
            )

        # (a) Broken [[wikilinks]] (skip code fences & inline code)
        if base_dir is not None and base_dir.is_dir():
            stripped_text = _strip_fences_and_inline_code(text)
            if "[[" in stripped_text:
                valid_stems, valid_rel_no_ext, valid_rel_exact, _, _ = _get_root_index(base_dir)
                for m in _WIKILINK_RE.finditer(stripped_text):
                    raw_inner = m.group(1).strip()
                    target = _normalize_wikilink_target(raw_inner)
                    if _is_ignored_wikilink(target):
                        continue
                    target_l = target.lower()
                    norm = target_l[:-3] if target_l.endswith(".md") else (
                        target_l[:-9] if target_l.endswith(".markdown") else target_l
                    )
                    if (
                        norm in valid_stems
                        or norm in valid_rel_no_ext
                        or target_l in valid_rel_exact
                        or (base_dir / target).exists()
                        or (fp.parent / target).exists()
                        or (fp.parent / f"{target}.md").exists()
                    ):
                        continue
                    key = (uri, target)
                    if key not in seen_broken:
                        seen_broken.add(key)
                        broken_wikilinks.append({"uri": uri, "target": target, "raw": raw_inner})

        # (b) Stale local script/path references (~/.../*.sh, *.py, etc.)
        if "~/" in text:
            for m in _LOCAL_SCRIPT_REF_RE.finditer(text):
                ref = m.group(1).strip()
                if _is_placeholder_script_ref(ref):
                    continue
                resolved = _expand_tilde_path(ref, home_dir)
                if resolved.exists():
                    continue
                key = (uri, ref)
                if key not in seen_stale:
                    seen_stale.add(key)
                    stale_script_refs.append({"uri": uri, "ref": ref})

    # (c) Unlinked orphan docs (vault index gaps) across mounted doc/retro vaults
    orphan_docs: List[Dict[str, str]] = []
    for m in mounts_for_branch(mounts, "doc"):
        if not m.path.is_dir():
            continue
        vault_files = walk_markdown_files(m.path, DOC_EXCLUDED_DIRS)
        if not vault_files:
            continue
        has_index = any(_is_vault_index_file(rel) for rel, _ in vault_files)
        if not has_index:
            continue

        _, _, _, rels_by_stem, rel_by_no_ext = _get_root_index(m.path)
        rel_by_exact_l = {rel.lower(): rel for rel, _ in vault_files}
        has_numbered_core = any(
            _NUMBERED_CORE_DIR_RE.match(rel.split("/")[0]) is not None
            for rel, _ in vault_files
            if "/" in rel
        )

        incoming_sources: Dict[str, Set[str]] = {}
        file_texts: Dict[str, str] = {}

        for rel, fp in vault_files:
            if _has_dir_segment(rel, doc_skip_dirs_lower):
                continue
            try:
                txt = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            file_texts[rel] = txt
            stripped = _strip_fences_and_inline_code(txt)

            # Collect [[wikilink]] targets
            for wm in _WIKILINK_RE.finditer(stripped):
                target = _normalize_wikilink_target(wm.group(1).strip())
                if _is_ignored_wikilink(target):
                    continue
                tl = target.lower()
                norm = tl[:-3] if tl.endswith(".md") else (tl[:-9] if tl.endswith(".markdown") else tl)
                exact = rel_by_exact_l.get(tl) or rel_by_no_ext.get(norm)
                targets = [exact] if exact else rels_by_stem.get(norm, [])
                for resolved_rel in targets:
                    if resolved_rel != rel:
                        incoming_sources.setdefault(resolved_rel, set()).add(rel)

            # Collect Markdown [label](href) targets
            for lm in _MD_LINK_RE.finditer(stripped):
                href = lm.group(1).strip()
                if not href or href.startswith(("#", "http://", "https://", "mailto:", "data:")):
                    continue
                href = href.split("#", 1)[0].split("?", 1)[0].strip()
                if not href:
                    continue
                href = unquote(href)
                try:
                    if href.startswith("/"):
                        cand_p = (m.path / href.lstrip("/")).resolve()
                    else:
                        cand_p = (fp.parent / href).resolve()
                    vault_res = m.path.resolve()
                    cand_rel = cand_p.relative_to(vault_res).as_posix()
                except (OSError, ValueError):
                    cand_rel = href
                    while cand_rel.startswith("./"):
                        cand_rel = cand_rel[2:]
                cand_l = cand_rel.lower()
                cand_norm = cand_l[:-3] if cand_l.endswith(".md") else (
                    cand_l[:-9] if cand_l.endswith(".markdown") else cand_l
                )
                exact = rel_by_exact_l.get(cand_l) or rel_by_no_ext.get(cand_norm)
                targets = [exact] if exact else rels_by_stem.get(pathlib.Path(cand_norm).name, [])
                for resolved_rel in targets:
                    if resolved_rel != rel:
                        incoming_sources.setdefault(resolved_rel, set()).add(rel)

        for rel, fp in vault_files:
            if _has_dir_segment(rel, doc_skip_dirs_lower):
                continue
            if not _is_core_vault_doc(rel, has_numbered_core):
                continue
            if not incoming_sources.get(rel):
                title = _extract_first_title(file_texts.get(rel, ""), fp.stem)
                orphan_docs.append(
                    {
                        "uri": f"doc://mount/{m.alias}/{rel}",
                        "mount": m.alias,
                        "path": rel,
                        "title": title,
                    }
                )

    oversized_docs.sort(key=lambda item: int(item["bytes"]), reverse=True)  # type: ignore[arg-type]

    summary = {
        "broken_wikilinks": len(broken_wikilinks),
        "stale_script_refs": len(stale_script_refs),
        "orphan_docs": len(orphan_docs),
        "oversized_docs": len(oversized_docs),
        "total_issues": (
            len(broken_wikilinks)
            + len(stale_script_refs)
            + len(orphan_docs)
            + len(oversized_docs)
        ),
    }
    return {
        "broken_wikilinks": broken_wikilinks,
        "stale_script_refs": stale_script_refs,
        "orphan_docs": orphan_docs,
        "oversized_docs": oversized_docs,
        "thresholds": {
            "max_bytes": max_doc_bytes,
            "max_lines": max_doc_lines,
        },
        "summary": summary,
    }


def _scan_retros_for_distill(tree: OrganonTree, root: pathlib.Path) -> Dict[str, List[Dict[str, str]]]:
    guarded: List[Dict[str, str]] = []
    unguarded: List[Dict[str, str]] = []

    for doc_uri, fp, text in iter_retro_candidates(
        root,
        home=tree.home,
        mounts_path=tree.mounts_path,
        include_global_mounts=tree.include_global_mounts,
    ):
        title, guards, hazard = _extract_retro_summary(text, fp.stem)
        all_guards = GUARD_RE.findall(text)
        entry = {
            "uri": doc_uri,
            "title": title,
            "hazard": hazard,
            "guards": ", ".join(guards),
        }
        if all_guards:
            guarded.append(entry)
        else:
            unguarded.append(entry)
    return {"guarded": guarded, "unguarded": unguarded}


def _scan_amh_corrections(tree: OrganonTree) -> List[Dict[str, str]]:
    """Extract cross-AI correction memories via AMH bridge (HTTP -> read-only FTS5 -> BOOTSTRAP)."""
    res = amh_list_corrections(limit=30, home=tree.home)
    return list(res["items"])


_GLOBAL_OR_MOUNT_PREFIXES = (
    "doc://mount/",
    "rule://mount/",
    "rule://global/",
    "rule://host/",
)


def _is_uri_in_workspace(uri: str, valid_uris: Set[str]) -> bool:
    """Return True if `uri` is global/mounted, non-doc/rule, or exists in workspace `valid_uris`."""
    if not uri.startswith(("doc://", "rule://")):
        return True
    if uri.startswith(_GLOBAL_OR_MOUNT_PREFIXES):
        return True
    base = uri.split("#", 1)[0]
    return uri in valid_uris or base in valid_uris


def analyze_distillation(tree: OrganonTree, root: Optional[str | pathlib.Path] = None) -> Dict[str, object]:
    r = tree.resolve_root(root)
    syn = tree.synapses_for_root(r)
    ov = tree.overview(r)
    branches: Dict[str, int] = ov["branches"]  # type: ignore[assignment]
    roles = load_roles(r)
    retros = _scan_retros_for_distill(tree, r)

    valid_uris: Set[str] = set()
    for lf in tree.all_known_leaves(r):
        valid_uris.add(lf.uri)
        if "#" in lf.uri:
            valid_uris.add(lf.uri.split("#", 1)[0])

    hebbian_candidates = [
        e
        for e in syn.top_hebbian_edges(min_coactivations=2, limit=40)
        if _is_uri_in_workspace(e.source_uri, valid_uris)
        and _is_uri_in_workspace(e.target_uri, valid_uris)
    ][:8]
    auto_promoted = [
        ap
        for ap in syn.recent_auto_promotions(limit=40)
        if _is_uri_in_workspace(str(ap.get("source_uri") or ""), valid_uris)
        and _is_uri_in_workspace(str(ap.get("target_uri") or ""), valid_uris)
    ][:8]
    amh_corrections = _scan_amh_corrections(tree)
    amh_status = amh_bridge_status(home=tree.home)
    knowledge_hygiene = scan_knowledge_hygiene(tree, r)

    layer_coverage = {
        "L1_L2_philosophy_thought": branches.get("rule", 0),
        "L3_strategy": len(roles),
        "L4_tactics": branches.get("doc", 0) + branches.get("skill", 0),
        "L5_execution": branches.get("mcp", 0),
        "raw_memory": branches.get("memory", 0),
    }
    return {
        "root": str(r),
        "layer_coverage": layer_coverage,
        "guarded_retros": retros["guarded"],
        "unguarded_retros": retros["unguarded"],
        "hebbian_candidates": hebbian_candidates,
        "auto_promoted": auto_promoted,
        "auto_promote_policy": {
            "min_coactivations": AUTO_PROMOTE_MIN_COACTIVATIONS,
            "min_sessions": AUTO_PROMOTE_MIN_SESSIONS,
        },
        "amh_corrections": amh_corrections,
        "amh_bridge": amh_status,
        "knowledge_hygiene": knowledge_hygiene,
        "persisted_synapses": ov["synapse_edges"],
    }


def render_distill_report(tree: OrganonTree, root: Optional[str | pathlib.Path] = None) -> str:
    data = analyze_distillation(tree, root=root)
    cov: Dict[str, int] = data["layer_coverage"]  # type: ignore[assignment]
    guarded: List[Dict[str, str]] = data["guarded_retros"]  # type: ignore[assignment]
    unguarded: List[Dict[str, str]] = data["unguarded_retros"]  # type: ignore[assignment]
    hebbian = data["hebbian_candidates"]  # type: ignore[assignment]
    auto_promoted: List[Dict[str, object]] = data.get("auto_promoted") or []  # type: ignore[assignment]
    amh_corr: List[Dict[str, str]] = data["amh_corrections"]  # type: ignore[assignment]

    lines = [
        f"# Organon Knowledge Distillation & 5-Layer Audit ({data['root']})",
        "",
        "## 1. 五层问题体系覆盖度 (哲学 → 思想 → 战略 → 战术 → 执行)",
    ]
    for name, desc in PROBLEM_LAYERS:
        lines.append(f"- **{name}**: {desc}")
    lines.extend(
        [
            f"- **当前资产映射**: `L1/L2` rule={cov['L1_L2_philosophy_thought']} | "
            f"`L3` roles={cov['L3_strategy']} | `L4` doc+skill={cov['L4_tactics']} | "
            f"`L5` mcp={cov['L5_execution']} | `memory`={cov['raw_memory']}",
            "",
            "## 2. 知识 → 技能晋升候选 (Retros/Postmortems 尚未固化为自动化门禁)",
            f"- 已配门禁复盘: `{len(guarded)}` 篇 | 待晋升为脚本/技能: `{len(unguarded)}` 篇",
        ]
    )
    if unguarded:
        for item in unguarded[:8]:
            lines.append(f"- `{item['uri']}` — {item['title']} (建议: 抽成静态 check 脚本或 skill)")
    else:
        lines.append("- _(所有已扫描复盘均有对应门禁或检查脚本)_")

    lines.extend(
        [
            "",
            f"## 3. 技能/知识 → 思维模式晋升候选 (高频共激活赫布突触 >= 2x · 达 {AUTO_PROMOTE_MIN_COACTIVATIONS}x 且跨 {AUTO_PROMOTE_MIN_SESSIONS} 会话自动固化)",
        ]
    )
    if hebbian:
        for e in hebbian:
            hub_note = " · 全局入口仅手动固化" if (is_auto_promote_excluded(e.source_uri) or is_auto_promote_excluded(e.target_uri)) else ""
            lines.append(
                f"- `{e.source_uri}` <-> `{e.target_uri}` (coactivations={e.coactivations}, sessions={e.distinct_sessions}, weight={e.weight:.2f}{hub_note} — 建议固化为 explicit/antibody 或 rule)"
            )
    else:
        lines.append("- _(暂无达到阈值的共激活突触；随着会话积累将自动浮现)_")
    if auto_promoted:
        lines.append("")
        lines.append("### ✨ 已自动固化的高频跨会话突触")
        for ap in auto_promoted[:8]:
            lines.append(
                f"- `{ap['source_uri']}` <-> `{ap['target_uri']}` (coactivations={ap['coactivations']}, sessions={ap['distinct_sessions']}, weight={float(ap['weight']):.2f})"
            )

    amh_bridge: Dict[str, object] = data.get("amh_bridge") or {}  # type: ignore[assignment]
    lines.extend(
        [
            "",
            f"## 4. 跨 AI 对话纠错 → 规则/抗体晋升候选 (AMH Cross-AI Corrections · bridge={amh_bridge.get('mode', 'unknown')})",
        ]
    )
    if amh_corr:
        for c in amh_corr[:12]:
            lines.append(f"- `{c['uri']}` — {c['summary']}")
        if len(amh_corr) > 12:
            lines.append(f"- _(... 另有 {len(amh_corr) - 12} 条，运行 `orgn activate memory://amh/corrections` 查看全部)_")
    else:
        lines.append("- _(AMH 中暂无待晋升的跨 AI 纠错项)_")

    hygiene: Dict[str, object] = data.get("knowledge_hygiene") or {}  # type: ignore[assignment]
    broken_wl: List[Dict[str, str]] = hygiene.get("broken_wikilinks") or []  # type: ignore[assignment]
    stale_refs: List[Dict[str, str]] = hygiene.get("stale_script_refs") or []  # type: ignore[assignment]
    orphans: List[Dict[str, str]] = hygiene.get("orphan_docs") or []  # type: ignore[assignment]
    oversized: List[Dict[str, object]] = hygiene.get("oversized_docs") or []  # type: ignore[assignment]
    thresholds: Dict[str, int] = hygiene.get("thresholds") or {}  # type: ignore[assignment]
    max_kb = round(thresholds.get("max_bytes", HYGIENE_MAX_DOC_BYTES) / 1024.0)
    max_lines = thresholds.get("max_lines", HYGIENE_MAX_DOC_LINES)

    lines.extend(
        [
            "",
            "## 5. 知识库健康度 / Dreaming 审计 (断链 · 过期脚本 · 孤岛文档 · 博尔赫斯地图膨胀)",
            f"- 断链 wikilinks: `{len(broken_wl)}` | 过期本地脚本引用: `{len(stale_refs)}` | "
            f"孤岛未索引文档: `{len(orphans)}` | 超大膨胀文档 (>{max_kb}KB/{max_lines}L): `{len(oversized)}`",
        ]
    )
    if not (broken_wl or stale_refs or orphans or oversized):
        lines.append("- _(知识库健康，未发现断链、过期脚本引用、孤岛文档或超大膨胀文档)_")
    else:
        if broken_wl:
            lines.append("### 🔗 Broken `[[wikilinks]]`")
            for item in broken_wl[:HYGIENE_REPORT_CAP]:
                lines.append(f"- `{item['uri']}` → `[[{item['target']}]]` (target not found)")
            if len(broken_wl) > HYGIENE_REPORT_CAP:
                lines.append(f"- _(... +{len(broken_wl) - HYGIENE_REPORT_CAP} more)_")
        if stale_refs:
            lines.append("### 🧹 Stale Local Script/Path References")
            for item in stale_refs[:HYGIENE_REPORT_CAP]:
                lines.append(f"- `{item['uri']}` → `{item['ref']}` (missing on disk)")
            if len(stale_refs) > HYGIENE_REPORT_CAP:
                lines.append(f"- _(... +{len(stale_refs) - HYGIENE_REPORT_CAP} more)_")
        if orphans:
            lines.append("### 🏝️ Unlinked Orphan Vault Docs")
            for item in orphans[:HYGIENE_REPORT_CAP]:
                lines.append(f"- `{item['uri']}` — {item['title']} (unlinked from index/docs)")
            if len(orphans) > HYGIENE_REPORT_CAP:
                lines.append(f"- _(... +{len(orphans) - HYGIENE_REPORT_CAP} more)_")
        if oversized:
            lines.append(f"### 📜 Oversized \"Borges Map\" Docs (>{max_kb}KB or >{max_lines}L)")
            for item in oversized[:HYGIENE_REPORT_CAP]:
                lines.append(
                    f"- `{item['uri']}` ({item['kb']} KB / {item['lines']}L — 建议拆分或下沉明细)"
                )
            if len(oversized) > HYGIENE_REPORT_CAP:
                lines.append(f"- _(... +{len(oversized) - HYGIENE_REPORT_CAP} more)_")

    return "\n".join(lines)

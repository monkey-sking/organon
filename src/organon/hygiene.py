"""Zero-LLM Knowledge Hygiene / Dreaming Audit across repo & mounted doc:// and rule:// leaves."""

from __future__ import annotations

import os
import pathlib
import re
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import unquote

from .mounts import load_mounts, mounts_for_branch, walk_markdown_files
from .providers.docs import EXCLUDED_DIRS as DOC_EXCLUDED_DIRS
from .providers.rules import RULE_EXCLUDED_DIRS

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

_HYGIENE_SKIP_DIRS = {"90-模板", "template", "templates", "fixture", "fixtures", "__pycache__"}
_OVERSIZED_SKIP_DIRS = _HYGIENE_SKIP_DIRS | {"assets", "examples", "example", "04-截图与证据"}
_OVERSIZED_SKIP_FILENAMES = {
    "changelog.md", "changes.md", "history.md", "releases.md",
    "license.md", "notices.md", "third_party.md", "third-party.md",
}
_INDEX_FILENAMES = {"index.md", "readme.md", "home.md", "moc.md", "_index.md", "00-总索引.md"}
_ORPHAN_SKIP_DIRS = {
    "templates", "template", "90-模板", "examples", "example", "fixtures", "fixture",
    "tests", "test", "daily", "journal", "journals", "diary", "weekly",
    "inbox", "drafts", "scratch", "assets", "packages",
}
_NAMED_CORE_DIRS = {
    "docs", "doc", "guides", "rules", "decisions", "projects", "architecture",
    "adr", "adrs", "specs", "rfcs", "runbooks", "notes", "knowledge",
}
_PLACEHOLDER_SEGMENTS = {
    "example", "examples", "sample", "samples", "placeholder", "foo", "bar",
    "baz", "dummy", "mock", "demo", "template", "templates", "xxx",
}
_VAULT_INDEX_SKIP_DIRS = {".git", ".obsidian", ".trash", "node_modules", ".build", "dist", "build", "__pycache__"}


def _strip_fences_and_inline_code(text: str) -> str:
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
    if any(ch in ref for ch in ("<", ">", "{", "}", "*", "$")) or "..." in ref or ".." in ref or "path/to/" in low:
        return True
    for part in (p for p in low.split("/") if p and p != "~"):
        stem = part.rsplit(".", 1)[0]
        if part in _PLACEHOLDER_SEGMENTS or stem in _PLACEHOLDER_SEGMENTS:
            return True
        if part.startswith(("your-", "your_", "my-example", "my_example")):
            return True
    return False


def _has_dir_segment(rel_posix: str, banned_lower: Set[str]) -> bool:
    return any(p.lower() in banned_lower for p in rel_posix.split("/")[:-1] if p)


def _build_root_file_index(
    base_dir: pathlib.Path,
) -> Tuple[Set[str], Set[str], Set[str], Dict[str, List[str]], Dict[str, str]]:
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
            try:
                st = (cur / d).stat()
            except OSError:
                continue
            dkey = (st.st_dev, st.st_ino)
            if dkey not in seen_dirs:
                seen_dirs.add(dkey)
                kept.append(d)
        dirnames[:] = kept

        for fn in sorted(filenames):
            if fn.startswith("."):
                continue
            fp = cur / fn
            rel_posix = fp.relative_to(base_dir).as_posix()
            valid_rel_exact.add(rel_posix.lower())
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
    return target.lstrip("/").strip()


def _is_ignored_wikilink(target: str) -> bool:
    if not target or _POSIX_CHARCLASS_RE.match(target):
        return True
    if any(ch in target for ch in ("<", ">", "{", "}", "*", "\t")):
        return True
    return target.startswith(("http://", "https://", "mailto:"))


def _is_vault_index_file(rel_posix: str) -> bool:
    parts = rel_posix.split("/")
    if len(parts) == 1 and parts[0].lower() in _INDEX_FILENAMES:
        return True
    top = parts[0].lower()
    return bool(_NUMBERED_INDEX_DIR_RE.match(top) or top in ("index", "00-索引", "00-index"))


def _is_core_vault_doc(rel_posix: str, has_numbered_core: bool) -> bool:
    if _is_vault_index_file(rel_posix):
        return False
    parts = rel_posix.split("/")
    if len(parts) < 2:
        return False
    top = parts[0]
    if top.lower() in _ORPHAN_SKIP_DIRS or any(seg.lower() in _ORPHAN_SKIP_DIRS for seg in parts[:-1]):
        return False
    return (_NUMBERED_CORE_DIR_RE.match(top) is not None) if has_numbered_core else (top.lower() in _NAMED_CORE_DIRS)


def _extract_first_title(text: str, fallback: str) -> str:
    for line in text.splitlines()[:25]:
        s = line.strip()
        if s.startswith("# ") and s[2:].strip():
            return s[2:].strip()
    return fallback


def scan_knowledge_hygiene(
    tree: Any,
    root: Optional[str | pathlib.Path] = None,
    *,
    max_doc_bytes: int = HYGIENE_MAX_DOC_BYTES,
    max_doc_lines: int = HYGIENE_MAX_DOC_LINES,
) -> Dict[str, object]:
    """Zero-LLM Knowledge Hygiene / Dreaming Audit across repo & mounted doc:// and rule:// leaves."""
    r = tree.resolve_root(root)
    home_dir = (tree.home or pathlib.Path.home()).expanduser()
    mounts = load_mounts(root=r, home=tree.home, mounts_path=tree.mounts_path, include_global=tree.include_global_mounts)
    doc_mounts = {m.alias: m for m in mounts_for_branch(mounts, "doc")}
    rule_mounts = {m.alias: m for m in mounts_for_branch(mounts, "rule")}

    scanned_items: List[Tuple[str, str, pathlib.Path, Optional[pathlib.Path], str]] = []
    seen_uris: Set[str] = set()

    doc_prov = tree.providers.get("doc")
    if doc_prov is not None and hasattr(doc_prov, "_iter_entries"):
        for rel_key, fp in doc_prov._iter_entries(r):
            uri = f"doc://{rel_key}"
            if uri in seen_uris:
                continue
            seen_uris.add(uri)
            base_dir: Optional[pathlib.Path] = r
            if rel_key.startswith("mount/"):
                parts = rel_key.split("/", 2)
                ms = doc_mounts.get(parts[1] if len(parts) > 1 else "")
                base_dir = ms.path if (ms is not None and ms.path.is_dir()) else fp.parent
            scanned_items.append((uri, rel_key, fp, base_dir, "doc"))

    rule_prov = tree.providers.get("rule")
    if rule_prov is not None and hasattr(rule_prov, "_collect"):
        for rel_key, (_node, fp) in rule_prov._collect(r).items():
            uri = f"rule://{rel_key}"
            if uri in seen_uris:
                continue
            seen_uris.add(uri)
            if rel_key.startswith("mount/"):
                parts = rel_key.split("/", 2)
                ms = rule_mounts.get(parts[1] if len(parts) > 1 else "")
                base_dir = ms.path if (ms is not None and ms.path.is_dir()) else fp.parent
            elif rel_key.startswith("global/"):
                base_dir = None
            else:
                base_dir = r
            scanned_items.append((uri, rel_key, fp, base_dir, "rule"))

    root_index_cache: Dict[pathlib.Path, Tuple[Set[str], Set[str], Set[str], Dict[str, List[str]], Dict[str, str]]] = {}

    def _get_root_index(bd: pathlib.Path):
        if bd not in root_index_cache:
            root_index_cache[bd] = _build_root_file_index(bd)
        return root_index_cache[bd]

    broken_wikilinks: List[Dict[str, str]] = []
    stale_script_refs: List[Dict[str, str]] = []
    oversized_docs: List[Dict[str, object]] = []
    seen_broken: Set[Tuple[str, str]] = set()
    seen_stale: Set[Tuple[str, str]] = set()

    doc_skip_lower = {d.lower() for d in _HYGIENE_SKIP_DIRS} | {d.lower() for d in DOC_EXCLUDED_DIRS}
    rule_skip_lower = {d.lower() for d in _HYGIENE_SKIP_DIRS} | {d.lower() for d in RULE_EXCLUDED_DIRS} | {"05-归档", "archives", "old"}
    doc_over_skip = {d.lower() for d in _OVERSIZED_SKIP_DIRS} | {d.lower() for d in DOC_EXCLUDED_DIRS}
    rule_over_skip = {d.lower() for d in _OVERSIZED_SKIP_DIRS} | rule_skip_lower

    for uri, rel_key, fp, base_dir, branch in scanned_items:
        local_rel = rel_key.split("/", 2)[2] if rel_key.startswith("mount/") and rel_key.count("/") >= 2 else rel_key
        if _has_dir_segment(local_rel, rule_skip_lower if branch == "rule" else doc_skip_lower):
            continue
        try:
            raw_bytes = fp.read_bytes()
        except OSError:
            continue
        text = raw_bytes.decode("utf-8", errors="replace")
        size_bytes = len(raw_bytes)
        line_count = len(text.splitlines())

        if (
            fp.name.lower() not in _OVERSIZED_SKIP_FILENAMES
            and not _has_dir_segment(local_rel, rule_over_skip if branch == "rule" else doc_over_skip)
            and (size_bytes > max_doc_bytes or line_count > max_doc_lines)
        ):
            oversized_docs.append({"uri": uri, "bytes": size_bytes, "kb": round(size_bytes / 1024.0, 1), "lines": line_count})

        if base_dir is not None and base_dir.is_dir():
            stripped_text = _strip_fences_and_inline_code(text)
            if "[[" in stripped_text:
                valid_stems, valid_rel_no_ext, valid_rel_exact, _, _ = _get_root_index(base_dir)
                for m in _WIKILINK_RE.finditer(stripped_text):
                    raw_inner = m.group(1).strip()
                    target = _normalize_wikilink_target(raw_inner)
                    if _is_ignored_wikilink(target):
                        continue
                    tl = target.lower()
                    norm = tl[:-3] if tl.endswith(".md") else (tl[:-9] if tl.endswith(".markdown") else tl)
                    if (
                        norm in valid_stems or norm in valid_rel_no_ext or tl in valid_rel_exact
                        or (base_dir / target).exists() or (fp.parent / target).exists() or (fp.parent / f"{target}.md").exists()
                    ):
                        continue
                    if (uri, target) not in seen_broken:
                        seen_broken.add((uri, target))
                        broken_wikilinks.append({"uri": uri, "target": target, "raw": raw_inner})

        if "~/" in text:
            for m in _LOCAL_SCRIPT_REF_RE.finditer(text):
                ref = m.group(1).strip()
                if not _is_placeholder_script_ref(ref) and not _expand_tilde_path(ref, home_dir).exists():
                    if (uri, ref) not in seen_stale:
                        seen_stale.add((uri, ref))
                        stale_script_refs.append({"uri": uri, "ref": ref})

    orphan_docs: List[Dict[str, str]] = []
    for m in mounts_for_branch(mounts, "doc"):
        if not m.path.is_dir():
            continue
        vault_files = walk_markdown_files(m.path, DOC_EXCLUDED_DIRS)
        if not vault_files or not any(_is_vault_index_file(rel) for rel, _ in vault_files):
            continue
        _, _, _, rels_by_stem, rel_by_no_ext = _get_root_index(m.path)
        rel_by_exact_l = {rel.lower(): rel for rel, _ in vault_files}
        has_num_core = any(_NUMBERED_CORE_DIR_RE.match(rel.split("/")[0]) is not None for rel, _ in vault_files if "/" in rel)

        incoming_sources: Dict[str, Set[str]] = {}
        file_texts: Dict[str, str] = {}
        for rel, fp in vault_files:
            if _has_dir_segment(rel, doc_skip_lower):
                continue
            try:
                txt = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            file_texts[rel] = txt
            stripped = _strip_fences_and_inline_code(txt)
            for wm in _WIKILINK_RE.finditer(stripped):
                target = _normalize_wikilink_target(wm.group(1).strip())
                if _is_ignored_wikilink(target):
                    continue
                tl = target.lower()
                norm = tl[:-3] if tl.endswith(".md") else (tl[:-9] if tl.endswith(".markdown") else tl)
                exact = rel_by_exact_l.get(tl) or rel_by_no_ext.get(norm)
                for resolved_rel in ([exact] if exact else rels_by_stem.get(norm, [])):
                    if resolved_rel != rel:
                        incoming_sources.setdefault(resolved_rel, set()).add(rel)
            for lm in _MD_LINK_RE.finditer(stripped):
                href = lm.group(1).strip()
                if not href or href.startswith(("#", "http://", "https://", "mailto:", "data:")):
                    continue
                href = unquote(href.split("#", 1)[0].split("?", 1)[0].strip())
                if not href:
                    continue
                try:
                    cand_p = ((m.path / href.lstrip("/")) if href.startswith("/") else (fp.parent / href)).resolve()
                    cand_rel = cand_p.relative_to(m.path.resolve()).as_posix()
                except (OSError, ValueError):
                    cand_rel = href.lstrip("./")
                cl = cand_rel.lower()
                cn = cl[:-3] if cl.endswith(".md") else (cl[:-9] if cl.endswith(".markdown") else cl)
                exact = rel_by_exact_l.get(cl) or rel_by_no_ext.get(cn)
                for resolved_rel in ([exact] if exact else rels_by_stem.get(pathlib.Path(cn).name, [])):
                    if resolved_rel != rel:
                        incoming_sources.setdefault(resolved_rel, set()).add(rel)

        for rel, fp in vault_files:
            if not _has_dir_segment(rel, doc_skip_lower) and _is_core_vault_doc(rel, has_num_core) and not incoming_sources.get(rel):
                orphan_docs.append({
                    "uri": f"doc://mount/{m.alias}/{rel}",
                    "mount": m.alias,
                    "path": rel,
                    "title": _extract_first_title(file_texts.get(rel, ""), fp.stem),
                })

    oversized_docs.sort(key=lambda item: int(item["bytes"]), reverse=True)  # type: ignore[arg-type]
    return {
        "broken_wikilinks": broken_wikilinks,
        "stale_script_refs": stale_script_refs,
        "orphan_docs": orphan_docs,
        "oversized_docs": oversized_docs,
        "thresholds": {"max_bytes": max_doc_bytes, "max_lines": max_doc_lines},
        "summary": {
            "broken_wikilinks": len(broken_wikilinks),
            "stale_script_refs": len(stale_script_refs),
            "orphan_docs": len(orphan_docs),
            "oversized_docs": len(oversized_docs),
            "total_issues": len(broken_wikilinks) + len(stale_script_refs) + len(orphan_docs) + len(oversized_docs),
        },
    }

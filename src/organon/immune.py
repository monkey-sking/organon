"""Human-body immune layer: extract protective antibodies from retros/postmortems & mounted retro dirs."""

from __future__ import annotations

import json
import pathlib
import re
from typing import List, Optional, Sequence, Tuple

from .models import SynapseEdge
from .mounts import load_mounts, walk_markdown_files
from .providers.text_utils import parse_frontmatter, score_text, tokenize_query

DOC_ROOT_NAMES = (
    "Docs",
    "docs",
    "doc",
    "documentation",
    "specs",
    "rfcs",
    "adr",
    "adrs",
    "retro",
    "retros",
    "postmortems",
    "incidents",
)
RETRO_DIR_NAMES = {
    "retro",
    "retros",
    "postmortem",
    "postmortems",
    "incident",
    "incidents",
    "pitfall",
    "pitfalls",
    "复盘",
    "事故",
}
EXCLUDED_DIRS = {
    "Archive",
    "archive",
    "archives",
    "deprecated",
    "legacy",
    "old",
    "05-归档",
    ".git",
    "node_modules",
    ".build",
    ".obsidian",
    ".trash",
}
RETRO_FILE_RE = re.compile(r"^(?:retro|postmortem|incident|pitfall).*\.(?:md|markdown)$", re.IGNORECASE)
GUARD_RE = re.compile(
    r"(?:[A-Za-z0-9_.\-/]*(?:scripts|Scripts|bin|tools)/[A-Za-z0-9_.\-/]+\.(?:py|sh|js|ts|rb)|"
    r"(?:check|verify|gate|lint|test)-[A-Za-z0-9_.-]+\.(?:py|sh|js|ts))"
)
SOURCE_FILE_RE = re.compile(
    r"\b([A-Za-z0-9_+.-]+)\.(?:py|ts|tsx|js|rs|go|swift|sh|rb|java|kt|c|cpp|html|css|vue|svelte|sql)\b"
)
MARKER_KEYWORDS = (
    "真实根因",
    "用户看到的现象",
    "被哪一层挡住",
    "新增机制",
    "root cause",
    "symptom",
    "impact",
    "prevention",
    "guard",
    "mechanism",
    "fix",
)
RETRO_FRONTMATTER_TYPES = {"retro", "postmortem", "incident", "pitfall", "antibody"}


def is_retro_document(rel_posix: str, file_path: pathlib.Path, text: str = "", force_retro: bool = False) -> bool:
    """Identify a retro/postmortem by mount kind, filename prefix, parent folder name, or frontmatter."""
    if force_retro:
        return True
    if RETRO_FILE_RE.match(file_path.name):
        return True
    parts = [p.lower() for p in rel_posix.split("/")[:-1] if p]
    if any(p in RETRO_DIR_NAMES for p in parts):
        return True
    if text.startswith("---"):
        meta, _ = parse_frontmatter(text[:1000])
        for key in ("type", "kind", "category"):
            val = str(meta.get(key) or "").strip().lower()
            if val in RETRO_FRONTMATTER_TYPES:
                return True
    return False


def _read_retro_if_matching(
    rel_posix: str,
    file_path: pathlib.Path,
    force_retro: bool = False,
) -> Optional[str]:
    """Check path/dir/force before opening; otherwise inspect <=1,024 header bytes before full read."""
    if is_retro_document(rel_posix, file_path, text="", force_retro=force_retro):
        try:
            return file_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
    try:
        with file_path.open("rb") as f:
            head_bytes = f.read(1024)
    except OSError:
        return None
    header = head_bytes.decode("utf-8", errors="replace")
    if not header.startswith("---"):
        return None
    if not is_retro_document(rel_posix, file_path, text=header, force_retro=False):
        return None
    try:
        return file_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def iter_retro_candidates(
    root: Optional[pathlib.Path],
    home: Optional[pathlib.Path] = None,
    mounts_path: Optional[pathlib.Path] = None,
    include_global_mounts: bool = True,
) -> List[Tuple[str, pathlib.Path, str]]:
    """Yield `(doc_uri, file_path, text)` for all active repo & mounted retro documents."""
    found: List[Tuple[str, pathlib.Path, str]] = []
    seen_inodes: set[tuple[int, int]] = set()
    wanted_dirs = {n.lower() for n in DOC_ROOT_NAMES}

    if root is not None and root.is_dir():
        try:
            doc_dirs = sorted(
                (p for p in root.iterdir() if p.is_dir() and p.name.lower() in wanted_dirs),
                key=lambda p: p.name,
            )
        except OSError:
            doc_dirs = []

        for docs_dir in doc_dirs:
            dir_prefix = docs_dir.relative_to(root).as_posix()
            is_top_retro_dir = docs_dir.name.lower() in RETRO_DIR_NAMES
            for sub_rel, fp in walk_markdown_files(docs_dir, EXCLUDED_DIRS):
                try:
                    st = fp.stat()
                except OSError:
                    continue
                key = (st.st_dev, st.st_ino)
                if key in seen_inodes:
                    continue
                full_rel = f"{dir_prefix}/{sub_rel}"
                text = _read_retro_if_matching(full_rel, fp, force_retro=is_top_retro_dir)
                if text is None:
                    continue
                seen_inodes.add(key)
                found.append((f"doc://{full_rel}", fp, text))

    mounts = load_mounts(
        root=root,
        home=home,
        mounts_path=mounts_path,
        include_global=include_global_mounts,
    )
    for m in mounts:
        if m.branch not in ("retro", "doc"):
            continue
        force_retro = m.branch == "retro"
        if m.path.is_file():
            items = [(m.path.name, m.path)]
        elif m.path.is_dir():
            items = walk_markdown_files(m.path, EXCLUDED_DIRS)
        else:
            continue
        for sub_rel, fp in items:
            try:
                st = fp.stat()
            except OSError:
                continue
            key = (st.st_dev, st.st_ino)
            if key in seen_inodes:
                continue
            text = _read_retro_if_matching(sub_rel, fp, force_retro=force_retro)
            if text is None:
                continue
            seen_inodes.add(key)
            found.append((f"doc://mount/{m.alias}/{sub_rel}", fp, text))

    return found


def _extract_retro_summary(text: str, fallback_title: str) -> Tuple[str, List[str], str]:
    lines = text.splitlines()
    title = fallback_title
    for ln in lines[:20]:
        s = ln.strip()
        if s.startswith("## ") or s.startswith("# "):
            cand = s.lstrip("#").strip()
            if cand and cand not in ("复盘回填", "Postmortem", "Incident Report"):
                title = cand
                break

    guards: List[str] = []
    for g in GUARD_RE.findall(text):
        if g not in guards:
            guards.append(g)

    hazard = ""
    capture_next = False
    for ln in lines:
        s = ln.strip()
        s_lower = s.lower()
        if any(mk in s_lower for mk in MARKER_KEYWORDS):
            cleaned = re.sub(r"^[-*]\s*(?:\*\*[^*]+\*\*|[A-Za-z ]+)\s*[：:]?\s*", "", s).strip()
            if cleaned and len(cleaned) > 10:
                hazard = cleaned
                break
            capture_next = True
            continue
        if capture_next and s and not s.startswith("#"):
            hazard = re.sub(r"^[-*\d.\s]+", "", s).strip()
            break

    if not hazard:
        for ln in lines:
            s = ln.strip()
            if s.startswith("- ") and len(s) > 10:
                hazard = s[2:].strip()
                break

    return title[:80], guards[:3], hazard[:140]


def _scan_declarative_antibodies(root: pathlib.Path, query_text: str) -> List[Tuple[int, SynapseEdge]]:
    ab_file = root / ".agents" / "antibodies.json"
    if not ab_file.is_file():
        return []
    try:
        items = json.loads(ab_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(items, list):
        return []

    terms, cjk_chars, phrase = tokenize_query(query_text)
    out: List[Tuple[int, SynapseEdge]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        target = str(item.get("target") or item.get("uri") or "")
        hazard = str(item.get("hazard") or "")
        guard = str(item.get("guard") or "declarative-antibody")
        keywords = str(item.get("keywords") or "")
        if not target or not hazard:
            continue
        s = score_text(terms, cjk_chars, phrase, f"{target} {keywords}", f"{hazard} {guard}")
        if s >= 25:
            out.append(
                (
                    s + 20,
                    SynapseEdge(
                        source_uri="immune://declarative",
                        target_uri=target,
                        kind="antibody",
                        weight=round(min(1.9, 1.15 + s / 250.0), 3),
                        coactivations=0,
                        reason=f"🛡️ {hazard[:90]} | guard: {guard}",
                    ),
                )
            )
    return out


_IMMUNE_STOPWORDS_EN = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "did", "do",
    "does", "for", "from", "had", "has", "have", "how", "if", "in", "into",
    "is", "it", "me", "my", "no", "not", "of", "on", "or", "our", "so",
    "that", "the", "this", "to", "up", "was", "we", "were", "what", "when",
    "where", "who", "why", "will", "with", "you", "your",
}


def scan_retro_antibodies(
    root: Optional[pathlib.Path],
    query_text: str,
    limit: int = 4,
    home: Optional[pathlib.Path] = None,
    mounts_path: Optional[pathlib.Path] = None,
    include_global_mounts: bool = True,
    retro_candidates: Optional[Sequence[Tuple[str, pathlib.Path, str]]] = None,
) -> List[SynapseEdge]:
    """Scan active repo & mounted retro/postmortem/incident docs + .agents/antibodies.json."""
    raw_terms, cjk_chars, phrase = tokenize_query(query_text)
    terms = [t for t in raw_terms if t not in _IMMUNE_STOPWORDS_EN]
    if not terms and not cjk_chars:
        return []

    query_files = {m.lower() for m in SOURCE_FILE_RE.findall(query_text)}
    scored: List[Tuple[int, SynapseEdge]] = (
        _scan_declarative_antibodies(root.resolve(), query_text) if root is not None else []
    )

    root_resolved = root.resolve() if root is not None else None
    candidates = (
        retro_candidates
        if retro_candidates is not None
        else iter_retro_candidates(
            root_resolved,
            home=home,
            mounts_path=mounts_path,
            include_global_mounts=include_global_mounts,
        )
    )
    for doc_uri, fp, text in candidates:
        title, guards, hazard = _extract_retro_summary(text, fp.stem)
        s = score_text(terms, cjk_chars, phrase, f"{doc_uri} {title}", text[:3500])

        retro_files = {m.lower() for m in SOURCE_FILE_RE.findall(text)}
        overlap_files = query_files.intersection(retro_files)
        if overlap_files:
            s += 45 * len(overlap_files)

        if s < 35:
            continue

        guard_label = ", ".join(guards) if guards else "retro-backfill"
        reason = f"🛡️ {title} | guard: {guard_label}"
        if hazard:
            reason = f"{reason} | {hazard[:90]}"

        edge = SynapseEdge(
            source_uri="immune://retro",
            target_uri=doc_uri,
            kind="antibody",
            weight=round(min(1.8, 1.0 + s / 250.0), 3),
            coactivations=0,
            reason=reason,
        )
        scored.append((s, edge))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [edge for _, edge in scored[:limit]]

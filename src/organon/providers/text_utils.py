"""Shared text helpers for frontmatter parsing and bilingual (EN + CJK) search."""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

EN_TOKEN_RE = re.compile(r"[a-z0-9_.-]+")
CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")


def parse_frontmatter(content: str) -> Tuple[Dict[str, str], str]:
    """Parse YAML frontmatter including folded/literal multiline values (> / |)."""
    meta: Dict[str, str] = {}
    body = content
    if not content.startswith("---"):
        return meta, body
    parts = content.split("---", 2)
    if len(parts) < 3:
        return meta, body

    raw_meta = parts[1]
    body = parts[2].strip()
    current_key: Optional[str] = None
    multiline_buf: List[str] = []

    for raw_line in raw_meta.split("\n"):
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            if current_key and multiline_buf:
                multiline_buf.append("")
            continue
        if raw_line[0].isspace() and current_key is not None:
            multiline_buf.append(raw_line.strip())
            continue
        if current_key is not None:
            meta[current_key] = " ".join(p for p in multiline_buf if p).strip()
            current_key = None
            multiline_buf = []
        if ":" in raw_line:
            k, v = raw_line.split(":", 1)
            k = k.strip()
            v = v.strip()
            if v in (">", "|", ">-", "|-"):
                current_key = k
                multiline_buf = []
            else:
                meta[k] = v.strip("\"'")

    if current_key is not None:
        meta[current_key] = " ".join(p for p in multiline_buf if p).strip()
    return meta, body


def parse_frontmatter_list(raw: str) -> List[str]:
    """Parse a YAML inline list (`[a, b, "c"]`) or comma-separated string into deduplicated items."""
    text = (raw or "").strip()
    if not text:
        return []
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    items: List[str] = []
    seen = set()
    for part in text.split(","):
        cleaned = part.strip().strip("\"'").strip()
        if not cleaned:
            continue
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            items.append(cleaned)
    return items


def tokenize_query(query: str) -> Tuple[List[str], List[str], str]:
    q_lower = query.strip().lower()
    terms: List[str] = []
    cjk_chars: List[str] = []

    for raw_tok in EN_TOKEN_RE.findall(q_lower):
        tok = raw_tok.strip(".-_")
        if tok and tok not in terms:
            terms.append(tok)
        if "-" in tok:
            for sub in tok.split("-"):
                sub = sub.strip("._")
                if len(sub) >= 3 and sub not in terms:
                    terms.append(sub)

    for run in CJK_RUN_RE.findall(q_lower):
        if len(run) >= 2:
            for i in range(len(run) - 1):
                bg = run[i : i + 2]
                if bg not in terms:
                    terms.append(bg)
            if len(run) > 2 and run not in terms:
                terms.append(run)
        for ch in run:
            if ch not in cjk_chars:
                cjk_chars.append(ch)

    return terms, cjk_chars, q_lower


def score_text(
    terms: List[str],
    cjk_chars: List[str],
    phrase: str,
    title: str,
    body: str,
    heading: str = "",
) -> int:
    if not phrase:
        return 0
    title_l = title.lower()
    head_l = heading.lower()
    body_l = body.lower()
    score = 0

    if phrase in title_l:
        score += 45
    if head_l and phrase in head_l:
        score += 40
    elif phrase in body_l:
        score += 20

    for t in terms:
        if t in title_l:
            score += 30
        if head_l and t in head_l:
            score += 20
        if t in body_l:
            score += 6

    if not terms and cjk_chars:
        for ch in cjk_chars:
            if ch in title_l:
                score += 15
            if head_l and ch in head_l:
                score += 10
            if ch in body_l:
                score += 3
    elif terms and score == 0 and cjk_chars:
        if all(ch in (title_l + head_l + body_l) for ch in cjk_chars):
            score += 8

    return score

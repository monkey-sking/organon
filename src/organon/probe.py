"""Harness²-inspired counterfactual probe evaluator for candidate retro antibodies.

Implements a zero-dependency `Propose–Probe–Compose` evaluation gate:
copies the target repository into an isolated temporary directory (never
mutating the input repo or live Organon SQLite DB), evaluates baseline vs.
with-candidate recall across `target_queries` and `noise_queries`, and emits
a `"promote"` or `"hold"` verdict with explicit reasons.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re
import shutil
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .immune import scan_retro_antibodies
from .mounts import safe_rel_subpath
from .tap import _extract_recall_signals, run_hook_recall
from .tree import OrganonTree

PROBE_IGNORE_DIRS = {
    ".git",
    "node_modules",
    ".build",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "DerivedData",
    "Pods",
    "dist",
    "target",
    "artifacts",
    ".DS_Store",
}

_CONTENT_TOKEN_RE = re.compile(r"[a-z0-9_]{2,}|[\u4e00-\u9fff]{2,}", re.IGNORECASE)


def _est_tokens(text: str) -> int:
    """Transparent ~4 bytes/token estimate matching `organon.slim`."""
    return len(text.encode("utf-8", errors="replace")) // 4


def _normalized_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _token_set(text: str) -> Set[str]:
    return {tok.lower() for tok in _CONTENT_TOKEN_RE.findall(text)}


def _is_equivalent_retro_doc(candidate_text: str, existing_text: str) -> bool:
    """Return True when an existing baseline retro doc already conveys the same rule."""
    c_norm = _normalized_text(candidate_text)
    e_norm = _normalized_text(existing_text)
    if not c_norm or not e_norm:
        return False
    if c_norm == e_norm:
        return True
    if hashlib.sha256(c_norm.encode("utf-8")).digest() == hashlib.sha256(e_norm.encode("utf-8")).digest():
        return True
    c_toks = _token_set(c_norm)
    e_toks = _token_set(e_norm)
    if not c_toks or not e_toks:
        return False
    overlap = len(c_toks & e_toks)
    union = len(c_toks | e_toks)
    return (overlap / max(1, union)) >= 0.85


def _extract_hook_message(raw_hook_out: str) -> str:
    """Unwrap Antigravity PreInvocation JSON output to its injected text message."""
    stripped = (raw_hook_out or "").strip()
    if not stripped or stripped == "{}":
        return ""
    try:
        payload = json.loads(stripped)
        if isinstance(payload, dict):
            steps = payload.get("injectSteps")
            if isinstance(steps, list) and steps:
                msg = steps[0].get("systemMessage", {}).get("systemMessage", "")
                if isinstance(msg, str):
                    return msg
    except json.JSONDecodeError:
        pass
    return stripped


def _uri_matches(uri: str, target_uri: str) -> bool:
    return uri == target_uri or uri.startswith(f"{target_uri}#")


def _message_hits_uri(msg: str, target_uri: str) -> bool:
    if not msg:
        return False
    return (
        f" {target_uri} " in msg
        or f" {target_uri}(" in msg
        or f" {target_uri}#" in msg
        or f" {target_uri}\n" in msg
        or msg.endswith(f" {target_uri}")
        or target_uri in msg
    )


def _ignore_dirs(_dirpath: str, names: List[str]) -> Set[str]:
    return {n for n in names if n in PROBE_IGNORE_DIRS}


def _copy_isolated_repo(src_root: pathlib.Path, dst_root: pathlib.Path) -> None:
    shutil.copytree(
        src_root,
        dst_root,
        symlinks=True,
        ignore=_ignore_dirs,
        ignore_dangling_symlinks=True,
    )


def _doc_path_from_uri(repo_root: pathlib.Path, doc_uri: str) -> Optional[pathlib.Path]:
    if not doc_uri.startswith("doc://") or doc_uri.startswith("doc://mount/"):
        return None
    rel = doc_uri[len("doc://") :].split("#", 1)[0]
    p = safe_rel_subpath(repo_root, rel)
    if p is not None and p.is_file():
        return p
    return None


@dataclass
class QueryDelta:
    kind: str  # "target" | "noise"
    query: str
    before_hit: bool
    after_hit: bool
    delta: int
    before_hook_hit: bool
    after_hook_hit: bool
    before_antibody_hit: bool
    after_antibody_hit: bool
    before_search_rank: Optional[int]
    after_search_rank: Optional[int]
    duplicate_of: Optional[str] = None
    hook_injected_tokens: int = 0


@dataclass
class ProbeResult:
    target_uri: str
    target_rel_path: str
    repo_root: str
    target_hit_rate_before: float
    target_hit_rate_after: float
    net_recall_gain: float
    noise_false_positives: int
    noise_total: int
    target_total: int
    activated_token_est: int
    recall_injected_token_est: int
    verdict: str  # "promote" | "hold"
    reason: str
    per_query_deltas: List[Dict[str, Any]] = field(default_factory=list)
    elapsed_ms: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _resolve_candidate(
    candidate_path: Optional[str | pathlib.Path],
    candidate_text: Optional[str],
    target_rel_path: Optional[str],
) -> Tuple[str, str]:
    if candidate_path is None and candidate_text is None:
        raise ValueError("Either candidate_path or candidate_text is required.")
    if candidate_path is not None and candidate_text is not None:
        raise ValueError("Pass only one of candidate_path or candidate_text, not both.")

    if candidate_path is not None:
        cp = pathlib.Path(candidate_path).expanduser().resolve()
        if not cp.is_file():
            raise FileNotFoundError(f"Candidate antibody file not found: {cp}")
        text = cp.read_text(encoding="utf-8", errors="replace")
        rel = target_rel_path or f"docs/retro/{cp.name}"
    else:
        assert candidate_text is not None
        if not target_rel_path:
            raise ValueError("target_rel_path is required when using candidate_text.")
        text = candidate_text
        rel = target_rel_path

    rel_norm = pathlib.PurePosixPath(rel.replace("\\", "/")).as_posix()
    probe_base = pathlib.Path("/_probe_root")
    if safe_rel_subpath(probe_base, rel_norm) is None:
        raise ValueError(f"Invalid relative target path: {target_rel_path!r}")
    return text, rel_norm


def _eval_single_query(
    *,
    tree: OrganonTree,
    repo_root: pathlib.Path,
    db_path: pathlib.Path,
    home: pathlib.Path,
    target_uri: str,
    candidate_text: str,
    query: str,
    session_tag: str,
    limit: int,
    tier: Optional[str],
    min_score: Optional[int],
    include_global_mounts: bool,
    check_duplicates: bool,
) -> Tuple[bool, bool, Optional[int], Optional[str], int]:
    """Return `(hook_hit, ab_hit, search_rank, duplicate_of, hook_injected_tokens)`."""
    en_signals, cjk_signals = _extract_recall_signals(query)
    clean_query = " ".join(en_signals + cjk_signals).strip() or query.strip()

    ab_edges = scan_retro_antibodies(
        repo_root,
        clean_query,
        limit=max(limit, 6),
        home=home,
        include_global_mounts=include_global_mounts,
    )
    ab_hit = any(_uri_matches(e.target_uri, target_uri) for e in ab_edges)
    duplicate_of: Optional[str] = None
    if check_duplicates and not ab_hit:
        for e in ab_edges:
            existing_fp = _doc_path_from_uri(repo_root, e.target_uri)
            if existing_fp is None:
                continue
            try:
                existing_txt = existing_fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if _is_equivalent_retro_doc(candidate_text, existing_txt):
                duplicate_of = e.target_uri
                break

    hook_in = json.dumps(
        {
            "hookEventName": "PreInvocation",
            "invocationNum": 1,
            "conversationId": session_tag,
            "workspacePaths": [str(repo_root)],
            "lastUserInput": query,
        },
        ensure_ascii=False,
    )
    _, raw_hook_out = run_hook_recall(
        source="probe",
        root=repo_root,
        db_path=db_path,
        raw_stdin=hook_in,
        limit=limit,
        home=home,
        tier=tier,
        min_score=min_score,
    )
    hook_msg = _extract_hook_message(raw_hook_out)
    hook_hit = _message_hits_uri(hook_msg, target_uri)
    if check_duplicates and not hook_hit and duplicate_of and _message_hits_uri(hook_msg, duplicate_of):
        hook_hit = True
    injected_tok = _est_tokens(hook_msg) if hook_msg else 0

    search_hits = tree.search(query, root=repo_root, limit=limit)
    search_rank: Optional[int] = None
    for idx, (_, leaf) in enumerate(search_hits, start=1):
        if _uri_matches(leaf.uri, target_uri):
            search_rank = idx
            break

    return hook_hit, ab_hit, search_rank, duplicate_of, injected_tok


def probe_antibody(
    root: str | pathlib.Path,
    *,
    target_queries: Sequence[str],
    noise_queries: Sequence[str] = (),
    candidate_path: Optional[str | pathlib.Path] = None,
    candidate_text: Optional[str] = None,
    target_rel_path: Optional[str] = None,
    home: Optional[pathlib.Path] = None,
    limit: int = 5,
    tier: Optional[str] = None,
    min_score: Optional[int] = None,
    include_global_mounts: bool = False,
) -> ProbeResult:
    """Run an isolated counterfactual baseline-vs-candidate antibody probe."""
    t0 = time.perf_counter()
    src_root = pathlib.Path(root).expanduser().resolve()
    if not src_root.is_dir():
        raise FileNotFoundError(f"Repository root not found: {src_root}")

    clean_targets = [str(q).strip() for q in target_queries if str(q).strip()]
    clean_noise = [str(q).strip() for q in noise_queries if str(q).strip()]
    if not clean_targets:
        raise ValueError("At least one non-empty target query is required.")

    cand_text, rel_norm = _resolve_candidate(candidate_path, candidate_text, target_rel_path)
    target_uri = f"doc://{rel_norm}"

    with tempfile.TemporaryDirectory(prefix="organon-probe-") as tmp:
        tmp_dir = pathlib.Path(tmp).resolve()
        base_repo = tmp_dir / "baseline"
        cand_repo = tmp_dir / "candidate"
        probe_home = (home.resolve() if home is not None else (tmp_dir / "probe-home"))
        probe_home.mkdir(parents=True, exist_ok=True)

        _copy_isolated_repo(src_root, base_repo)
        _copy_isolated_repo(src_root, cand_repo)

        dest_file = cand_repo / rel_norm
        dest_file.parent.mkdir(parents=True, exist_ok=True)
        dest_file.write_text(cand_text, encoding="utf-8")

        base_db = tmp_dir / "baseline.db"
        cand_db = tmp_dir / "candidate.db"
        base_tree = OrganonTree(
            db_path=base_db,
            home=probe_home,
            include_global_mounts=include_global_mounts,
        )
        cand_tree = OrganonTree(
            db_path=cand_db,
            home=probe_home,
            include_global_mounts=include_global_mounts,
        )

        deltas: List[QueryDelta] = []
        target_hits_before = 0
        target_hits_after = 0
        injected_toks: List[int] = []

        for idx, q in enumerate(clean_targets):
            b_hook, b_ab, b_rank, dup_of, _ = _eval_single_query(
                tree=base_tree,
                repo_root=base_repo,
                db_path=base_db,
                home=probe_home,
                target_uri=target_uri,
                candidate_text=cand_text,
                query=q,
                session_tag=f"probe-base-t-{idx}",
                limit=limit,
                tier=tier,
                min_score=min_score,
                include_global_mounts=include_global_mounts,
                check_duplicates=True,
            )
            a_hook, a_ab, a_rank, _, a_inj = _eval_single_query(
                tree=cand_tree,
                repo_root=cand_repo,
                db_path=cand_db,
                home=probe_home,
                target_uri=target_uri,
                candidate_text=cand_text,
                query=q,
                session_tag=f"probe-cand-t-{idx}",
                limit=limit,
                tier=tier,
                min_score=min_score,
                include_global_mounts=include_global_mounts,
                check_duplicates=False,
            )
            b_hit = b_hook or b_ab or (dup_of is not None)
            a_hit = a_hook or a_ab
            if b_hit:
                target_hits_before += 1
            if a_hit:
                target_hits_after += 1
            if a_hook and a_inj > 0:
                injected_toks.append(a_inj)
            deltas.append(
                QueryDelta(
                    kind="target",
                    query=q,
                    before_hit=b_hit,
                    after_hit=a_hit,
                    delta=int(a_hit) - int(b_hit),
                    before_hook_hit=b_hook,
                    after_hook_hit=a_hook,
                    before_antibody_hit=b_ab,
                    after_antibody_hit=a_ab,
                    before_search_rank=b_rank,
                    after_search_rank=a_rank,
                    duplicate_of=dup_of,
                    hook_injected_tokens=a_inj if a_hook else 0,
                )
            )

        noise_fps = 0
        for idx, q in enumerate(clean_noise):
            b_hook, b_ab, b_rank, _, _ = _eval_single_query(
                tree=base_tree,
                repo_root=base_repo,
                db_path=base_db,
                home=probe_home,
                target_uri=target_uri,
                candidate_text=cand_text,
                query=q,
                session_tag=f"probe-base-n-{idx}",
                limit=limit,
                tier=tier,
                min_score=min_score,
                include_global_mounts=include_global_mounts,
                check_duplicates=False,
            )
            a_hook, a_ab, a_rank, _, a_inj = _eval_single_query(
                tree=cand_tree,
                repo_root=cand_repo,
                db_path=cand_db,
                home=probe_home,
                target_uri=target_uri,
                candidate_text=cand_text,
                query=q,
                session_tag=f"probe-cand-n-{idx}",
                limit=limit,
                tier=tier,
                min_score=min_score,
                include_global_mounts=include_global_mounts,
                check_duplicates=False,
            )
            b_hit = b_hook or b_ab
            a_hit = a_hook or a_ab
            if a_hit:
                noise_fps += 1
            deltas.append(
                QueryDelta(
                    kind="noise",
                    query=q,
                    before_hit=b_hit,
                    after_hit=a_hit,
                    delta=int(a_hit) - int(b_hit),
                    before_hook_hit=b_hook,
                    after_hook_hit=a_hook,
                    before_antibody_hit=b_ab,
                    after_antibody_hit=a_ab,
                    before_search_rank=b_rank,
                    after_search_rank=a_rank,
                    hook_injected_tokens=a_inj if a_hook else 0,
                )
            )

    n_targets = len(clean_targets)
    rate_before = round(target_hits_before / n_targets, 4)
    rate_after = round(target_hits_after / n_targets, 4)
    net_gain = round(rate_after - rate_before, 4)
    avg_inj_tok = int(round(sum(injected_toks) / len(injected_toks))) if injected_toks else 0

    if net_gain > 0 and noise_fps == 0:
        verdict = "promote"
        reason = (
            f"Net recall gain +{net_gain:.2f} "
            f"({target_hits_before}/{n_targets} -> {target_hits_after}/{n_targets}) "
            f"with 0/{len(clean_noise)} noise false positives."
        )
    else:
        reasons: List[str] = []
        if noise_fps > 0:
            reasons.append(f"triggered {noise_fps}/{len(clean_noise)} noise false positive(s)")
        if net_gain <= 0:
            dup_hits = sorted({d.duplicate_of for d in deltas if d.duplicate_of})
            if dup_hits:
                reasons.append(
                    f"zero net recall gain ({net_gain:+.2f}); already covered by {', '.join(dup_hits)}"
                )
            else:
                reasons.append(
                    f"zero net recall gain ({target_hits_before}/{n_targets} -> {target_hits_after}/{n_targets})"
                )
        verdict = "hold"
        reason = "Hold: " + "; ".join(reasons) + "."

    return ProbeResult(
        target_uri=target_uri,
        target_rel_path=rel_norm,
        repo_root=str(src_root),
        target_hit_rate_before=rate_before,
        target_hit_rate_after=rate_after,
        net_recall_gain=net_gain,
        noise_false_positives=noise_fps,
        noise_total=len(clean_noise),
        target_total=n_targets,
        activated_token_est=_est_tokens(cand_text),
        recall_injected_token_est=avg_inj_tok,
        verdict=verdict,
        reason=reason,
        per_query_deltas=[asdict(d) for d in deltas],
        elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
    )


def render_probe_report(result: ProbeResult) -> str:
    lines = [
        f"Organon Antibody Probe: {result.target_uri}",
        f"  Verdict         : {result.verdict.upper()} ({result.reason})",
        f"  Target Recall   : {result.target_hit_rate_before:.2f} -> {result.target_hit_rate_after:.2f} (net {result.net_recall_gain:+.2f})",
        f"  Noise FP        : {result.noise_false_positives}/{result.noise_total}",
        f"  Token Estimate  : ~{result.activated_token_est} tok activated, ~{result.recall_injected_token_est} tok/recall",
        f"  Elapsed         : {result.elapsed_ms:.1f} ms",
    ]
    if result.per_query_deltas:
        lines.append("  Per-query deltas:")
        for d in result.per_query_deltas:
            mark = f"{d['delta']:+d}"
            dup = f" [dup of {d['duplicate_of']}]" if d.get("duplicate_of") else ""
            lines.append(
                f"    - [{d['kind']:<6}] ({mark}) before={d['before_hit']} after={d['after_hit']} "
                f"rank={d['before_search_rank']}->{d['after_search_rank']}{dup} :: {d['query']}"
            )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="organon-probe",
        description="Counterfactual Propose–Probe–Compose evaluator for candidate retro antibodies.",
    )
    parser.add_argument("--root", default=".", help="Repository root path (never modified).")
    parser.add_argument("--candidate", required=True, help="Path to candidate antibody Markdown file.")
    parser.add_argument(
        "--target-rel",
        help="Relative destination path in temp copy (default: docs/retro/<candidate_filename>).",
    )
    parser.add_argument(
        "--target-query",
        dest="target_queries",
        action="append",
        default=[],
        help="Incident query that SHOULD recall this antibody (repeatable).",
    )
    parser.add_argument(
        "--noise-query",
        dest="noise_queries",
        action="append",
        default=[],
        help="Unrelated prompt that MUST NOT fire this antibody (repeatable).",
    )
    parser.add_argument("--limit", type=int, default=5, help="Search/antibody candidate limit.")
    parser.add_argument("--tier", choices=("frontier", "standard"), default=None, help="Recall gating tier.")
    parser.add_argument("--min-score", type=int, default=None, help="Optional minimum passive recall score.")
    parser.add_argument("--include-global-mounts", action="store_true", help="Include global mounts during probe.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    parser.add_argument(
        "--require-promote",
        action="store_true",
        help="Exit non-zero (1) when verdict is 'hold'.",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        res = probe_antibody(
            args.root,
            candidate_path=args.candidate,
            target_rel_path=args.target_rel,
            target_queries=args.target_queries,
            noise_queries=args.noise_queries,
            limit=args.limit,
            tier=args.tier,
            min_score=args.min_score,
            include_global_mounts=args.include_global_mounts,
        )
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(res.to_dict(), indent=2, ensure_ascii=False))
    else:
        print(render_probe_report(res))

    if args.require_promote and res.verdict != "promote":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

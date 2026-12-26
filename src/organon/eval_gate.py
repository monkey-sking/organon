"""Asymmetric Rollback Gate for `orgn distill` & Antibody Proposals (`eval_gate.py`).

Validates candidate distilled leaves (`rule`/`skill`/`doc`/`antibody`) and staged
antibody synapses BEFORE mutating the active organ tree:
1. **Duplicate & Conflict Check**: Runs in-memory BM25 duplicate detection and scans
   for unacknowledged overlap/contradiction with active `rule`/`skill`/`antibody` leaves.
2. **Asymmetric Rollback Check** (in an isolated `TemporaryDirectory` fixture):
   - Counterfactual Retrieval: Verifies the candidate resolves/retrieves top-rank
     for its target failure trace or query.
   - Lint Non-Regression: Verifies adding the candidate does NOT introduce any new
     `orgn lint --strict` violations (broken links, circular supersedes, dead synapses).
   - Canonical Non-Shadowing: Verifies the candidate does NOT shadow an active
     non-deprecated canonical leaf on its own primary title query unless an explicit
     `supersedes` relation is declared.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .bm25 import InMemoryBM25Index, execute_hybrid_query
from .epistemic import parse_frontmatter_epistemic_fields
from .immune import _extract_retro_summary
from .lint import lint_assets
from .providers.text_utils import parse_frontmatter
from .tree import OrganonTree

_NEGATION_RE = re.compile(r"\b(?:never|do\s+not|don't|must\s+not|forbid|prohibit|禁止|切勿|严禁|不得)\b", re.IGNORECASE)
_AFFIRM_RE = re.compile(r"\b(?:always|must|require|prefer|必须|务必|优先)\b", re.IGNORECASE)


@dataclass
class CandidateProposal:
    """A proposed leaf file and/or antibody synapse to verify against an existing workspace."""

    content: str = ""
    target_rel: str = ""  # e.g., "docs/retro/retro-foo.md" or ".agents/rules/foo.md"
    target_query: str = ""
    source_uri: str = ""  # optional synapse/antibody source_uri
    target_uri: str = ""  # optional synapse/antibody target_uri
    hazard: str = ""
    guard: str = ""
    kind: str = "antibody"  # "leaf" | "antibody"


@dataclass
class GateVerdict:
    passed: bool
    status: str  # "passed" | "quarantined" | "rejected"
    checks: Dict[str, bool]
    reasons: List[str] = field(default_factory=list)
    duplicates: List[Dict[str, Any]] = field(default_factory=list)
    conflicts: List[Dict[str, Any]] = field(default_factory=list)
    lint_regressions: List[Dict[str, Any]] = field(default_factory=list)
    shadowed_leaves: List[Dict[str, Any]] = field(default_factory=list)
    target_query: str = ""
    achieved_rank: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.passed,
            "status": self.status,
            "checks": self.checks,
            "reasons": self.reasons,
            "target_query": self.target_query,
            "achieved_rank": self.achieved_rank,
            "duplicates": self.duplicates,
            "conflicts": self.conflicts,
            "lint_regressions": self.lint_regressions,
            "shadowed_leaves": self.shadowed_leaves,
        }


def _infer_target_query(proposal: CandidateProposal) -> str:
    if proposal.target_query.strip():
        return proposal.target_query.strip()
    if proposal.hazard.strip():
        return proposal.hazard.strip()
    text = proposal.content or ""
    fm, body = parse_frontmatter(text) if text.startswith("---") else ({}, text)
    if fm.get("triggers") or fm.get("hazard") or fm.get("description"):
        parts = [fm.get("title", ""), fm.get("description", ""), fm.get("hazard", ""), fm.get("triggers", "")]
        return " ".join(p.strip() for p in parts if p and p.strip())[:200]
    title, _, hazard = _extract_retro_summary(text, pathlib.PurePosixPath(proposal.target_rel or "candidate").stem)
    return f"{title} {hazard}".strip()[:200] or body[:160].strip()


def _copy_workspace_lightweight(src_root: pathlib.Path, dst_root: pathlib.Path) -> None:
    """Copy markdown/config/script tree into isolated temp fixture without `.git`/`node_modules`/`.venv`."""
    skip = {".git", "node_modules", ".venv", "__pycache__", ".pytest_cache", ".mypy_cache", "dist", "build"}
    dst_root.mkdir(parents=True, exist_ok=True)
    for dirpath, dirnames, filenames in os.walk(src_root, followlinks=False):
        cur = pathlib.Path(dirpath)
        rel_dir = cur.relative_to(src_root)
        dirnames[:] = [d for d in dirnames if d not in skip]
        target_dir = dst_root / rel_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        for d in list(dirnames):
            src_d = cur / d
            if os.path.islink(str(src_d)):
                os.symlink(os.readlink(str(src_d)), str(target_dir / d))
                dirnames.remove(d)
        for fn in filenames:
            if fn.endswith((".pyc", ".sqlite", ".db", ".db-wal", ".db-shm")):
                continue
            src_f = cur / fn
            dst_f = target_dir / fn
            if os.path.islink(str(src_f)):
                os.symlink(os.readlink(str(src_f)), str(dst_f))
            else:
                try:
                    if src_f.stat().st_size <= 2 * 1024 * 1024:
                        shutil.copy2(src_f, dst_f)
                except OSError:
                    pass


def _infer_expected_uri(target_rel: str) -> str:
    clean = target_rel.strip().lstrip("./")
    if not clean:
        return ""
    if clean.startswith(".agents/skills/") or clean.endswith("/SKILL.md"):
        parts = pathlib.PurePosixPath(clean).parts
        if len(parts) >= 2 and parts[-1].upper() == "SKILL.MD":
            return f"skill://{parts[-2]}"
    if clean in ("AGENTS.md", "CLAUDE.md", "GEMINI.md", "CURSOR.md", "CODEBUDDY.md") or clean.startswith(
        (".agents/rules/", ".claude/rules/", ".cursor/rules/")
    ):
        return f"rule://{clean}"
    return f"doc://{clean}"


def evaluate_proposal(
    tree: OrganonTree,
    proposal: CandidateProposal,
    *,
    root: Optional[str | pathlib.Path] = None,
    duplicate_threshold: float = 0.42,
    top_k_rank: int = 2,
) -> GateVerdict:
    """Run offline Duplicate/Conflict Check + Asymmetric Rollback Gate on `proposal`."""
    r = tree.resolve_root(root)
    syn = tree.synapses_for_root(r)
    stored_edges = syn.all_stored_edges()
    base_idx = InMemoryBM25Index.build(tree, root=r, stored_edges=stored_edges)

    fm = parse_frontmatter(proposal.content)[0] if proposal.content.startswith("---") else {}
    _, _, rels_raw, _, _, _, _ = parse_frontmatter_epistemic_fields(fm)
    declared_supersedes: Set[str] = set(rels_raw.get("supersedes", []))
    declared_contradicts: Set[str] = set(rels_raw.get("contradicts", []))
    acknowledged_targets = declared_supersedes | declared_contradicts

    expected_uri = proposal.target_uri or _infer_expected_uri(proposal.target_rel)
    probe_text = proposal.content or f"{proposal.hazard} {proposal.guard}".strip()

    # 1. Duplicate & Unacknowledged Conflict Check
    dup_report = base_idx.check_duplicates(
        probe_text,
        threshold=duplicate_threshold,
        limit=5,
        exclude_uris={expected_uri} if expected_uri else None,
    )
    unacknowledged_dups: List[Dict[str, Any]] = []
    for m in dup_report["matches"]:
        m_base = str(m["uri"]).split("#", 1)[0]
        m_stem = pathlib.PurePosixPath(m_base.split("://", 1)[-1]).stem
        if m_base in declared_supersedes or m_stem in declared_supersedes:
            continue
        unacknowledged_dups.append(m)

    conflicts: List[Dict[str, Any]] = []
    cand_has_neg = bool(_NEGATION_RE.search(probe_text))
    cand_has_aff = bool(_AFFIRM_RE.search(probe_text))
    overlap_probe = _infer_target_query(proposal)
    for sc, doc in base_idx.score_query(overlap_probe)[:5]:
        if doc.leaf.branch not in ("rule", "skill") and not doc.is_retro:
            continue
        if base_idx.epi.is_deprecated(doc.base_uri):
            continue
        doc_stem = pathlib.PurePosixPath(doc.base_uri.split("://", 1)[-1]).stem
        if doc.base_uri in acknowledged_targets or doc_stem in acknowledged_targets:
            continue
        if expected_uri and doc.base_uri == expected_uri.split("#", 1)[0]:
            continue
        # High lexical overlap with opposite polarity directive -> unacknowledged conflict
        doc_sample = f"{doc.leaf.title} {doc.leaf.summary} {doc.hazard}"
        doc_neg = bool(_NEGATION_RE.search(doc_sample))
        doc_aff = bool(_AFFIRM_RE.search(doc_sample))
        if sc >= 8.5 and ((cand_has_neg and doc_aff and not doc_neg) or (cand_has_aff and not cand_has_neg and doc_neg)):
            conflicts.append(
                {
                    "uri": doc.uri,
                    "title": doc.leaf.title,
                    "bm25_overlap": round(sc, 3),
                    "reason": "Opposite directive polarity on overlapping domain terms without explicit `supersedes`/`contradicts`",
                }
            )

    dup_ok = len(unacknowledged_dups) == 0
    conflict_ok = len(conflicts) == 0

    # Baseline strict lint invariants and canonical top-1 probes BEFORE mutation
    base_lint = lint_assets(tree, root=r, strict=True)
    base_issue_keys = {
        (str(it.get("code")), str(it.get("uri") or it.get("path") or it.get("source_uri")), str(it.get("target") or it.get("missing_uri") or ""))
        for it in base_lint["issues"]
    }

    canonical_probes: List[Tuple[str, str]] = []
    for doc in base_idx.docs:
        if doc.leaf.branch not in ("rule", "skill") or base_idx.epi.is_deprecated(doc.base_uri):
            continue
        if doc.base_uri.startswith("rule://global/"):
            continue
        doc_stem = pathlib.PurePosixPath(doc.base_uri.split("://", 1)[-1]).stem
        if doc.base_uri in declared_supersedes or doc_stem in declared_supersedes:
            continue
        q_canon = f"{doc.leaf.title} {doc_stem}".strip()
        base_q = execute_hybrid_query(tree, q_canon, root=r, expand_hops=1, limit=1)
        if base_q["results"] and str(base_q["results"][0]["uri"]).split("#", 1)[0] == doc.base_uri:
            canonical_probes.append((doc.base_uri, q_canon))
        if len(canonical_probes) >= 12:
            break

    # 2. Counterfactual Sandbox Evaluation in an isolated TemporaryDirectory
    target_query = _infer_target_query(proposal)
    achieved_rank: Optional[int] = None
    lint_regressions: List[Dict[str, Any]] = []
    shadowed: List[Dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="organon-eval-gate-") as td:
        td_path = pathlib.Path(td)
        sandbox_repo = td_path / r.name
        sandbox_home = td_path / "home"
        sandbox_home.mkdir(parents=True, exist_ok=True)
        sandbox_db = td_path / "eval-synapses.db"
        _copy_workspace_lightweight(r, sandbox_repo)
        if syn.db_path.is_file():
            try:
                shutil.copy2(syn.db_path, sandbox_db)
            except OSError:
                pass

        sandbox_tree = OrganonTree(
            db_path=sandbox_db,
            home=sandbox_home,
            mounts_path=tree.mounts_path,
            include_global_mounts=tree.include_global_mounts,
        )
        sandbox_syn = sandbox_tree.synapses_for_root(sandbox_repo)

        # Apply candidate leaf and/or synapse in sandbox ONLY
        if proposal.content and proposal.target_rel:
            rel_clean = proposal.target_rel.strip().lstrip("./")
            dest_fp = sandbox_repo / rel_clean
            dest_fp.parent.mkdir(parents=True, exist_ok=True)
            dest_fp.write_text(proposal.content, encoding="utf-8")

        if proposal.source_uri and (proposal.target_uri or expected_uri):
            eff_target = proposal.target_uri or expected_uri
            if proposal.kind == "antibody":
                sandbox_syn.add_antibody(
                    proposal.source_uri,
                    eff_target,
                    hazard=proposal.hazard or target_query[:120],
                    guard=proposal.guard,
                    staging=False,
                )
            else:
                sandbox_syn.connect(proposal.source_uri, eff_target, reason=proposal.hazard or "distilled synapse")

        # (a) Lint non-regression (`orgn lint --strict`)
        after_lint = lint_assets(sandbox_tree, root=sandbox_repo, strict=True)
        for it in after_lint["issues"]:
            ikey = (
                str(it.get("code")),
                str(it.get("uri") or it.get("path") or it.get("source_uri")),
                str(it.get("target") or it.get("missing_uri") or ""),
            )
            if ikey not in base_issue_keys:
                lint_regressions.append(it)

        # (b) Retrieval effectiveness for target failure trace / query
        q_res = execute_hybrid_query(sandbox_tree, target_query, root=sandbox_repo, expand_hops=1, limit=8)
        want_targets = {u.split("#", 1)[0] for u in (expected_uri, proposal.source_uri, proposal.target_uri) if u}
        for hit in q_res["results"]:
            hit_base = str(hit["uri"]).split("#", 1)[0]
            ab_uris = {str(w["antibody_uri"]).split("#", 1)[0] for w in (hit.get("antibody_warnings") or [])}
            if hit_base in want_targets or (want_targets & ab_uris):
                achieved_rank = int(hit["rank"])
                break

        # (c) Non-shadowing of active canonical leaves without explicit `supersedes`
        cand_base = expected_uri.split("#", 1)[0] if expected_uri else ""
        for canon_base, q_canon in canonical_probes:
            after_q = execute_hybrid_query(sandbox_tree, q_canon, root=sandbox_repo, expand_hops=1, limit=2)
            if after_q["results"]:
                top_after = str(after_q["results"][0]["uri"]).split("#", 1)[0]
                if top_after != canon_base and (not cand_base or top_after == cand_base):
                    shadowed.append(
                        {
                            "canonical_uri": canon_base,
                            "probe_query": q_canon,
                            "displaced_by": top_after,
                        }
                    )

    lint_ok = len(lint_regressions) == 0
    retrieval_ok = achieved_rank is not None and achieved_rank <= top_k_rank
    shadow_ok = len(shadowed) == 0

    reasons: List[str] = []
    if not dup_ok:
        top_d = unacknowledged_dups[0]
        reasons.append(f"Near-duplicate of active leaf '{top_d['uri']}' (similarity={top_d['similarity']:.3f}) without `supersedes`")
    if not conflict_ok:
        reasons.append(f"Unacknowledged directive conflict with '{conflicts[0]['uri']}'")
    if not lint_ok:
        reasons.append(f"Regresses `orgn lint --strict` with {len(lint_regressions)} new violation(s): {lint_regressions[0]['message']}")
    if not retrieval_ok:
        reasons.append(
            f"Candidate failed top-{top_k_rank} retrieval check for target query '{target_query[:80]}' (rank={achieved_rank})"
        )
    if not shadow_ok:
        reasons.append(
            f"Candidate shadows canonical leaf '{shadowed[0]['canonical_uri']}' on '{shadowed[0]['probe_query']}' without explicit `supersedes`"
        )

    passed = dup_ok and conflict_ok and lint_ok and retrieval_ok and shadow_ok
    status = "passed" if passed else ("rejected" if not lint_ok else "quarantined")
    return GateVerdict(
        passed=passed,
        status=status,
        checks={
            "no_duplicate": dup_ok,
            "no_unacknowledged_conflict": conflict_ok,
            "lint_strict_clean": lint_ok,
            "top_rank_retrieval": retrieval_ok,
            "no_canonical_shadowing": shadow_ok,
        },
        reasons=reasons,
        duplicates=unacknowledged_dups,
        conflicts=conflicts,
        lint_regressions=lint_regressions,
        shadowed_leaves=shadowed,
        target_query=target_query,
        achieved_rank=achieved_rank,
    )


def verify_staged_proposals(tree: OrganonTree, root: Optional[str | pathlib.Path] = None) -> Dict[str, Any]:
    """Evaluate all pending staged `candidate_antibody` synapses in `synapses.db` (non-destructive dry run)."""
    r = tree.resolve_root(root)
    syn = tree.synapses_for_root(r)
    staged = syn.list_candidate_antibodies()
    reports: List[Dict[str, Any]] = []
    for edge in staged:
        clean_hz = edge.reason.replace("🧪 [staged] ", "").split("| guard:", 1)[0].strip()
        guard = edge.reason.split("| guard:", 1)[1].strip() if "| guard:" in edge.reason else ""
        prop = CandidateProposal(
            source_uri=edge.source_uri,
            target_uri=edge.target_uri,
            hazard=clean_hz,
            guard=guard,
            target_query=clean_hz,
            kind="antibody",
        )
        verdict = evaluate_proposal(tree, prop, root=r)
        reports.append(
            {
                "source_uri": edge.source_uri,
                "target_uri": edge.target_uri,
                "verdict": verdict.to_dict(),
            }
        )
    all_ok = all(item["verdict"]["ok"] for item in reports)
    return {
        "ok": all_ok,
        "root": str(r),
        "evaluated_count": len(reports),
        "passed_count": sum(1 for item in reports if item["verdict"]["ok"]),
        "quarantined_count": sum(1 for item in reports if not item["verdict"]["ok"]),
        "proposals": reports,
    }


def render_gate_verdict(verdict_or_batch: Dict[str, Any]) -> str:
    if "proposals" in verdict_or_batch:
        cnt = verdict_or_batch["evaluated_count"]
        status = "PASSED" if verdict_or_batch["ok"] else "QUARANTINED"
        lines = [
            f"Organon Distill Asymmetric Rollback Gate ({verdict_or_batch['root']}): {status} "
            f"({verdict_or_batch['passed_count']}/{cnt} staged proposal(s) passed)"
        ]
        if cnt == 0:
            lines.append("  (No pending staged candidate antibodies; pass `--candidate <file>` to verify a new leaf proposal.)")
        for item in verdict_or_batch["proposals"]:
            v = item["verdict"]
            tag = "PASS" if v["ok"] else v["status"].upper()
            lines.append(f"  [{tag}] {item['source_uri']} -> {item['target_uri']} (rank={v['achieved_rank']})")
            for r_msg in v["reasons"]:
                lines.append(f"         - {r_msg}")
        return "\n".join(lines)

    v = verdict_or_batch
    lines = [
        f"Organon Distill Proposal Gate: {str(v['status']).upper()} "
        f"(query='{v['target_query'][:70]}', rank={v['achieved_rank']})"
    ]
    for cname, cok in (v.get("checks") or {}).items():
        lines.append(f"  [{'✓' if cok else '✗'}] {cname}")
    for r_msg in v.get("reasons") or []:
        lines.append(f"  -> {r_msg}")
    return "\n".join(lines)

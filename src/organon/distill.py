"""Five-stage knowledge distillation ladder & 5-layer problem hierarchy audit.

Ladder: 信息 (Raw) -> 知识 (Docs/Retros) -> 技能 (Skills/Guards) -> 思维模式 (Rules/Antibodies) -> 逻辑推理 (Cross-Layer)
"""

from __future__ import annotations

import os
import pathlib
from typing import Dict, List, Optional

from .immune import (
    DOC_ROOT_NAMES,
    EXCLUDED_DIRS,
    GUARD_RE,
    RETRO_FILE_RE,
    _extract_retro_summary,
)
from .roles import PROBLEM_LAYERS, load_roles
from .tree import OrganonTree


def _scan_retros_for_distill(root: pathlib.Path) -> Dict[str, List[Dict[str, str]]]:
    guarded: List[Dict[str, str]] = []
    unguarded: List[Dict[str, str]] = []
    seen_inodes: set[tuple[int, int]] = set()
    wanted_dirs = {n.lower() for n in DOC_ROOT_NAMES}

    try:
        doc_dirs = sorted(
            (p for p in root.iterdir() if p.is_dir() and p.name.lower() in wanted_dirs),
            key=lambda p: p.name,
        )
    except OSError:
        doc_dirs = []

    for docs_dir in doc_dirs:
        for dirpath, dirnames, filenames in os.walk(docs_dir):
            dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_DIRS)
            for fn in sorted(filenames):
                if not RETRO_FILE_RE.match(fn):
                    continue
                fp = pathlib.Path(dirpath) / fn
                try:
                    st = fp.stat()
                except OSError:
                    continue
                key = (st.st_dev, st.st_ino)
                if key in seen_inodes:
                    continue
                seen_inodes.add(key)

                try:
                    text = fp.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                rel = fp.relative_to(root).as_posix()
                title, guards, hazard = _extract_retro_summary(text, fp.stem)
                all_guards = GUARD_RE.findall(text)
                entry = {
                    "uri": f"doc://{rel}",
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
    """Extract cross-AI correction memories from BOOTSTRAP.md as rule/guard promotion candidates."""
    mem_prov = tree.providers.get("memory")
    bp: Optional[pathlib.Path] = None
    if hasattr(mem_prov, "_bootstrap_path"):
        bp = mem_prov._bootstrap_path()  # type: ignore[attr-defined]
    if bp is None or not bp.is_file():
        return []
    corrections: List[Dict[str, str]] = []
    try:
        lines = bp.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    for idx, line in enumerate(lines, start=1):
        if line.startswith("- [") and "/correction " in line:
            corrections.append(
                {
                    "uri": f"memory://bootstrap#L{idx}",
                    "summary": line[2:].strip()[:160],
                }
            )
    return corrections


def analyze_distillation(tree: OrganonTree, root: Optional[str | pathlib.Path] = None) -> Dict[str, object]:
    r = tree.resolve_root(root)
    ov = tree.overview(r)
    branches: Dict[str, int] = ov["branches"]  # type: ignore[assignment]
    roles = load_roles(r)
    retros = _scan_retros_for_distill(r)
    hebbian_candidates = tree.synapses.top_hebbian_edges(min_coactivations=2, limit=8)
    amh_corrections = _scan_amh_corrections(tree)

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
        "amh_corrections": amh_corrections,
        "persisted_synapses": ov["synapse_edges"],
    }


def render_distill_report(tree: OrganonTree, root: Optional[str | pathlib.Path] = None) -> str:
    data = analyze_distillation(tree, root=root)
    cov: Dict[str, int] = data["layer_coverage"]  # type: ignore[assignment]
    guarded: List[Dict[str, str]] = data["guarded_retros"]  # type: ignore[assignment]
    unguarded: List[Dict[str, str]] = data["unguarded_retros"]  # type: ignore[assignment]
    hebbian = data["hebbian_candidates"]  # type: ignore[assignment]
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
            "## 3. 技能/知识 → 思维模式晋升候选 (高频共激活赫布突触 >= 2x)",
        ]
    )
    if hebbian:
        for e in hebbian:
            lines.append(
                f"- `{e.source_uri}` <-> `{e.target_uri}` (coactivations={e.coactivations}, weight={e.weight:.2f} — 建议固化为 explicit/antibody 或 rule)"
            )
    else:
        lines.append("- _(暂无达到阈值的共激活突触；随着会话积累将自动浮现)_")

    lines.extend(
        [
            "",
            "## 4. 跨 AI 对话纠错 → 规则/抗体晋升候选 (AMH Cross-AI Corrections)",
        ]
    )
    if amh_corr:
        for c in amh_corr[:8]:
            lines.append(f"- `{c['uri']}` — {c['summary']}")
    else:
        lines.append("- _(BOOTSTRAP.md 中暂无待晋升的跨 AI 纠错项)_")

    return "\n".join(lines)

"""Five-stage knowledge distillation ladder & 5-layer problem hierarchy audit.

Ladder: 信息 (Raw) -> 知识 (Docs/Retros) -> 技能 (Skills/Guards) -> 思维模式 (Rules/Antibodies) -> 逻辑推理 (Cross-Layer)
"""

from __future__ import annotations

import pathlib
from typing import Dict, List, Optional

from .amh_bridge import amh_bridge_status, amh_list_corrections
from .immune import GUARD_RE, _extract_retro_summary, iter_retro_candidates
from .roles import PROBLEM_LAYERS, load_roles
from .tree import OrganonTree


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


def analyze_distillation(tree: OrganonTree, root: Optional[str | pathlib.Path] = None) -> Dict[str, object]:
    r = tree.resolve_root(root)
    ov = tree.overview(r)
    branches: Dict[str, int] = ov["branches"]  # type: ignore[assignment]
    roles = load_roles(r)
    retros = _scan_retros_for_distill(tree, r)
    hebbian_candidates = tree.synapses.top_hebbian_edges(min_coactivations=2, limit=8)
    amh_corrections = _scan_amh_corrections(tree)
    amh_status = amh_bridge_status(home=tree.home)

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
        "amh_bridge": amh_status,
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

    return "\n".join(lines)

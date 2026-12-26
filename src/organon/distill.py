"""Five-stage knowledge distillation ladder & 5-layer problem hierarchy audit.

Ladder: 信息 (Raw) -> 知识 (Docs/Retros) -> 技能 (Skills/Guards) -> 思维模式 (Rules/Antibodies) -> 逻辑推理 (Cross-Layer)
"""

from __future__ import annotations

import pathlib
from typing import Dict, List, Optional, Set

from .amh_bridge import amh_bridge_status, amh_list_corrections
from .hygiene import (
    HYGIENE_MAX_DOC_BYTES,
    HYGIENE_MAX_DOC_LINES,
    HYGIENE_REPORT_CAP,
    scan_knowledge_hygiene,
)
from .immune import GUARD_RE, _extract_retro_summary, iter_retro_candidates
from .roles import PROBLEM_LAYERS, load_roles
from .synapse import (
    AUTO_PROMOTE_MIN_COACTIVATIONS,
    AUTO_PROMOTE_MIN_SESSIONS,
    is_auto_promote_excluded,
)
from .tree import OrganonTree

__all__ = [
    "HYGIENE_MAX_DOC_BYTES",
    "HYGIENE_MAX_DOC_LINES",
    "HYGIENE_REPORT_CAP",
    "analyze_distillation",
    "render_distill_report",
    "scan_knowledge_hygiene",
]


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
    res = amh_list_corrections(limit=30, home=tree.home)
    return list(res["items"])


_GLOBAL_OR_MOUNT_PREFIXES = (
    "doc://mount/",
    "rule://mount/",
    "rule://global/",
    "rule://host/",
)


def _is_uri_in_workspace(uri: str, valid_uris: Set[str]) -> bool:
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
            hub_note = (
                " · 全局入口仅手动固化"
                if (is_auto_promote_excluded(e.source_uri) or is_auto_promote_excluded(e.target_uri))
                else ""
            )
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
                lines.append(f"- `{item['uri']}` ({item['kb']} KB / {item['lines']}L — 建议拆分或下沉明细)")
            if len(oversized) > HYGIENE_REPORT_CAP:
                lines.append(f"- _(... +{len(oversized) - HYGIENE_REPORT_CAP} more)_")

    return "\n".join(lines)

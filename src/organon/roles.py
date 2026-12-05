"""Social-organization layer: 5 problem layers, role specialization & sleep autonomy."""

from __future__ import annotations

import json
import pathlib
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .immune import scan_retro_antibodies
from .tree import OrganonTree

PROBLEM_LAYERS: Tuple[Tuple[str, str], ...] = (
    ("L1 哲学层 (Philosophy)", "终极价值与存在判据（不可违背的北极星，永不衰减）"),
    ("L2 思想层 (Thought)", "第一性原理与核心准则（rule:// 核心宪法与三权分立）"),
    ("L3 战略层 (Strategy)", "架构边界、取舍与岗位分工（role://、doc:// 架构规划；禁止在执行层偷改战略层）"),
    ("L4 战术层 (Tactics)", "场景打法、规范章节、流程与防坑（skill://、doc://#section、⚡ 突触、🛡️ 免疫抗体）"),
    ("L5 执行层 (Execution)", "具体工具调用、代码编辑与 0-Token 脊髓反射门禁（mcp://、Hooks、静态检查脚本）"),
)

AUTHORITY_LAYER_BOUNDS: Dict[str, Tuple[str, str]] = {
    "builder": ("L4 战术层 + L5 执行层", "L1–L3（哲学/思想/战略取舍与结构重写须暂停并上报人类拍板）"),
    "verifier": ("L4 战术层 + L5 执行层（独立验收）", "L1–L3（标准争议/豁免须由人类裁决）"),
    "auditor": ("L2 思想层 + L3 战略层（客观审计）", "L1 哲学层 & 外部发布动作（须人类最终拍板）"),
    "investigator": ("L3 战略分析 + L4 战术定位", "L1–L3 结构性重写（先写最小失败回归测试再请示立项）"),
}


@dataclass
class AutonomyPolicy:
    """Unattended sleep-autonomy contract (when human is asleep / away)."""

    on_ambiguity: str = (
        "涉及战略/思想层取舍时严禁在战术/执行层瞎猜或偷改架构，记录候选方案并停在决策边界。"
    )
    on_failure: str = (
        "先跑 0-Token 脊髓反射门禁与免疫抗体自检，在限定次数（<=2 次）内局部修复，禁止掩盖报错。"
    )
    on_blocked: str = (
        "保持工作区干净可回滚（不破坏他人改动、不强推远端），输出清晰断点简报等待人类醒来拍板。"
    )


@dataclass
class RoleProfile:
    """Bounded role slice with 5-layer authority, separation of powers, and sleep autonomy."""

    name: str
    title: str
    authority: str  # "builder" | "verifier" | "auditor" | "investigator"
    separation_of_powers: str
    seed_uris: List[str] = field(default_factory=list)
    reflex_gates: List[str] = field(default_factory=list)
    domain_keywords: str = ""
    allowed_layers: str = ""
    escalate_layers: str = ""
    mcp_groups: List[str] = field(default_factory=list)
    autonomy: AutonomyPolicy = field(default_factory=AutonomyPolicy)


DEFAULT_ROLES: Dict[str, RoleProfile] = {
    "builder": RoleProfile(
        name="builder",
        title="Scoped Implementation Builder",
        authority="builder",
        separation_of_powers="Builder implements within bounded file ownership and cannot self-certify completion; hand off to verifier.",
        domain_keywords="build implementation architecture conventions lint format",
        mcp_groups=["organon", "git", "memory", "docs", "skill", "context", "exa"],
    ),
    "verifier": RoleProfile(
        name="verifier",
        title="Independent Behavior & Gate Verifier",
        authority="verifier",
        separation_of_powers="Verifier must remain independent from the builder; never certify compile-only changes without runtime/test evidence.",
        domain_keywords="test verification assertion regression e2e coverage",
        mcp_groups=["organon", "chrome", "browser", "playwright", "git", "memory"],
    ),
    "auditor": RoleProfile(
        name="auditor",
        title="Security, Compliance & Release Auditor",
        authority="auditor",
        separation_of_powers="Auditor flags security, privacy, dependency, and release blockers objectively; external publish requires human approval.",
        domain_keywords="security privacy secret compliance release dependency license",
        mcp_groups=["organon", "git", "github", "security", "memory"],
    ),
    "investigator": RoleProfile(
        name="investigator",
        title="Root-Cause & Postmortem Investigator",
        authority="investigator",
        separation_of_powers="Investigator traces root cause, writes a failing regression test first, and feeds findings back into retro/antibodies.",
        domain_keywords="root cause postmortem incident retro regression crash",
        mcp_groups=["organon", "git", "memory", "exa", "chrome", "log"],
    ),
}


def filter_mcp_servers_for_role(role_name: str, server_names: List[str], root: Optional[pathlib.Path] = None) -> List[str]:
    """Filter MCP server names to a role's curated Tool Group (MCPJungle-style tool scoping)."""
    roles = load_roles(root or pathlib.Path.cwd())
    prof = roles.get(role_name)
    if prof is None or not prof.mcp_groups:
        return list(server_names)
    kws = [k.lower() for k in prof.mcp_groups]
    matched = [s for s in server_names if any(k in s.lower() for k in kws)]
    return matched if matched else list(server_names)


def _auto_detect_seeds(tree: OrganonTree, root: pathlib.Path, authority: str) -> List[str]:
    known = tree.all_known_leaves(root)
    by_uri = {lf.uri: lf for lf in known}
    seeds: List[str] = []

    for rule_uri in (
        "rule://AGENTS.md",
        "rule://CLAUDE.md",
        "rule://GEMINI.md",
        "rule://CODEBUDDY.md",
        "rule://.cursorrules",
        "rule://.github/copilot-instructions.md",
    ):
        if rule_uri in by_uri:
            seeds.append(rule_uri)

    for lf in known:
        if lf.branch == "rule" and not lf.uri.startswith("rule://global/") and lf.uri not in seeds:
            if len(seeds) < 4:
                seeds.append(lf.uri)

    if authority == "investigator" and "memory://bootstrap" in by_uri:
        seeds.append("memory://bootstrap")
    if "doc://README.md" in by_uri and len(seeds) < 5:
        seeds.append("doc://README.md")
    return seeds


def _auto_detect_reflex_gates(root: pathlib.Path, authority: str) -> List[str]:
    gates: List[str] = []

    for script_dir in ("Scripts", "scripts"):
        d = root / script_dir
        if not d.is_dir():
            continue
        gate_sh = d / "gate.sh"
        if gate_sh.is_file():
            gates.append(f"./{script_dir}/gate.sh {'full' if authority == 'verifier' else 'fast'}")
        for chk in sorted(d.glob("check-*.py"))[:3]:
            gates.append(f"python3 {script_dir}/{chk.name}")

    if (root / "pyproject.toml").is_file() and (root / "tests").is_dir():
        gates.append("python3 -m unittest discover -s tests -v")
    if (root / "package.json").is_file():
        gates.append("npm test")
    if (root / "Cargo.toml").is_file():
        gates.append("cargo test")
    if (root / "go.mod").is_file():
        gates.append("go test ./...")
    if (root / "Makefile").is_file() and not gates:
        gates.append("make test")
    return gates[:5]


def load_roles(root: Optional[pathlib.Path] = None) -> Dict[str, RoleProfile]:
    roles = dict(DEFAULT_ROLES)
    if root is None:
        return roles
    override_file = root.resolve() / ".agents" / "roles.json"
    if not override_file.is_file():
        return roles
    try:
        raw = json.loads(override_file.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for name, spec in raw.items():
                if not isinstance(spec, dict):
                    continue
                aut_raw = spec.get("autonomy") if isinstance(spec.get("autonomy"), dict) else {}
                aut = AutonomyPolicy(
                    on_ambiguity=str(aut_raw.get("on_ambiguity") or AutonomyPolicy.on_ambiguity),
                    on_failure=str(aut_raw.get("on_failure") or AutonomyPolicy.on_failure),
                    on_blocked=str(aut_raw.get("on_blocked") or AutonomyPolicy.on_blocked),
                )
                roles[name] = RoleProfile(
                    name=name,
                    title=str(spec.get("title") or name),
                    authority=str(spec.get("authority") or "builder"),
                    separation_of_powers=str(spec.get("separation_of_powers") or ""),
                    seed_uris=[str(u) for u in spec.get("seed_uris", [])],
                    reflex_gates=[str(g) for g in spec.get("reflex_gates", [])],
                    domain_keywords=str(spec.get("domain_keywords") or ""),
                    allowed_layers=str(spec.get("allowed_layers") or ""),
                    escalate_layers=str(spec.get("escalate_layers") or ""),
                    autonomy=aut,
                )
    except (OSError, json.JSONDecodeError):
        pass
    return roles


def render_role_brief(tree: OrganonTree, role_name: str, root: Optional[str | pathlib.Path] = None) -> Optional[str]:
    r = tree.resolve_root(root)
    roles = load_roles(r)
    profile = roles.get(role_name)
    if profile is None:
        return None

    known_by_uri = {lf.uri: lf for lf in tree.all_known_leaves(r)}
    seed_uris = profile.seed_uris or _auto_detect_seeds(tree, r, profile.authority)
    reflex_gates = profile.reflex_gates or _auto_detect_reflex_gates(r, profile.authority)
    default_allowed, default_escalate = AUTHORITY_LAYER_BOUNDS.get(
        profile.authority,
        ("L4 战术层 + L5 执行层", "L1–L3 哲学/思想/战略层"),
    )
    allowed_layers = profile.allowed_layers or default_allowed
    escalate_layers = profile.escalate_layers or default_escalate

    lines = [
        f"# Role Brief: `{profile.name}` — {profile.title}",
        f"- **Authority**: `{profile.authority}`",
        f"- **Separation of Powers**: {profile.separation_of_powers}",
        "",
        "## 0. Five-Layer Authority & Unattended Sleep Policy",
        f"- **Allowed Layers**: {allowed_layers}",
        f"- **Escalate Upward**: {escalate_layers}",
        f"- **拿不准时 (`on_ambiguity`)**: {profile.autonomy.on_ambiguity}",
        f"- **做错时 (`on_failure`)**: {profile.autonomy.on_failure}",
        f"- **卡住时 (`on_blocked`)**: {profile.autonomy.on_blocked}",
        "",
        "## 1. Mounted Cortical Leaves (activate on demand)",
    ]
    if seed_uris:
        for uri in seed_uris:
            leaf = known_by_uri.get(uri)
            if leaf is not None:
                lines.append(f"- `{uri}` — {leaf.summary[:100]}")
            else:
                lines.append(f"- `{uri}`")
    else:
        lines.append("- _(none detected; run `orgn search` to mount relevant leaves)_")

    if reflex_gates:
        lines.extend(["", "## 2. Spinal Reflex Gates (0-token mandatory checks)"])
        for gate in reflex_gates:
            lines.append(f"- `{gate}`")

    if profile.mcp_groups:
        all_mcp = [lf.uri.split("://", 1)[1] for lf in tree.all_known_leaves(r) if lf.branch == "mcp"]
        scoped = filter_mcp_servers_for_role(profile.name, all_mcp, root=r)
        if scoped:
            lines.extend(["", "## 2.5. Scoped MCP Tool Group (`mcp_tools(role=...)`)"])
            lines.append("- " + ", ".join(f"`mcp://{s}`" for s in scoped[:10]))

    antibodies = scan_retro_antibodies(
        r,
        f"{profile.title} {profile.domain_keywords}",
        limit=3,
        home=tree.home,
        mounts_path=tree.mounts_path,
        include_global_mounts=tree.include_global_mounts,
    )
    if antibodies:
        lines.extend(["", "## 3. 🛡️ Immune Antibodies (historical pitfalls in this domain)"])
        for ab in antibodies:
            lines.append(f"- `{ab.target_uri}` — {ab.reason}")

    return "\n".join(lines)

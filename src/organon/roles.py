"""Social-organization layer: universal role specialization & separation of powers."""

from __future__ import annotations

import json
import pathlib
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .immune import scan_retro_antibodies
from .tree import OrganonTree


@dataclass
class RoleProfile:
    """Bounded role slice with explicit authority & separation-of-powers contract."""

    name: str
    title: str
    authority: str  # "builder" | "verifier" | "auditor" | "investigator"
    separation_of_powers: str
    seed_uris: List[str] = field(default_factory=list)
    reflex_gates: List[str] = field(default_factory=list)
    domain_keywords: str = ""


DEFAULT_ROLES: Dict[str, RoleProfile] = {
    "builder": RoleProfile(
        name="builder",
        title="Scoped Implementation Builder",
        authority="builder",
        separation_of_powers="Builder implements within bounded file ownership and cannot self-certify completion; hand off to verifier.",
        seed_uris=[],
        reflex_gates=[],
        domain_keywords="build implementation architecture conventions lint format",
    ),
    "verifier": RoleProfile(
        name="verifier",
        title="Independent Behavior & Gate Verifier",
        authority="verifier",
        separation_of_powers="Verifier must remain independent from the builder; never certify compile-only changes without runtime/test evidence.",
        seed_uris=[],
        reflex_gates=[],
        domain_keywords="test verification assertion regression e2e coverage",
    ),
    "auditor": RoleProfile(
        name="auditor",
        title="Security, Compliance & Release Auditor",
        authority="auditor",
        separation_of_powers="Auditor flags security, privacy, dependency, and release blockers objectively; external publish requires human approval.",
        seed_uris=[],
        reflex_gates=[],
        domain_keywords="security privacy secret compliance release dependency license",
    ),
    "investigator": RoleProfile(
        name="investigator",
        title="Root-Cause & Postmortem Investigator",
        authority="investigator",
        separation_of_powers="Investigator traces root cause, writes a failing regression test first, and feeds findings back into retro/antibodies.",
        seed_uris=[],
        reflex_gates=[],
        domain_keywords="root cause postmortem incident retro regression crash",
    ),
}


def _auto_detect_seeds(tree: OrganonTree, root: pathlib.Path, authority: str) -> List[str]:
    known = tree.all_known_leaves(root)
    by_uri = {lf.uri: lf for lf in known}
    seeds: List[str] = []

    for rule_uri in ("rule://AGENTS.md", "rule://CLAUDE.md", "rule://GEMINI.md"):
        if rule_uri in by_uri:
            seeds.append(rule_uri)

    for lf in known:
        if lf.branch == "rule" and lf.uri.startswith("rule://.agents/rules/") and lf.uri not in seeds:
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

    if (root / "pyproject.toml").is_file():
        if (root / "tests").is_dir():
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
                roles[name] = RoleProfile(
                    name=name,
                    title=str(spec.get("title") or name),
                    authority=str(spec.get("authority") or "builder"),
                    separation_of_powers=str(spec.get("separation_of_powers") or ""),
                    seed_uris=[str(u) for u in spec.get("seed_uris", [])],
                    reflex_gates=[str(g) for g in spec.get("reflex_gates", [])],
                    domain_keywords=str(spec.get("domain_keywords") or ""),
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

    lines = [
        f"# Role Brief: `{profile.name}` — {profile.title}",
        f"- **Authority**: `{profile.authority}`",
        f"- **Separation of Powers**: {profile.separation_of_powers}",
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

    antibodies = scan_retro_antibodies(r, f"{profile.title} {profile.domain_keywords}", limit=3)
    if antibodies:
        lines.extend(["", "## 3. 🛡️ Immune Antibodies (historical pitfalls in this domain)"])
        for ab in antibodies:
            lines.append(f"- `{ab.target_uri}` — {ab.reason}")

    return "\n".join(lines)

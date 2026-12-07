# Organon (`orgn`)

English | [简体中文](./README.zh-CN.md) | [Changelog](./CHANGELOG.md)

**Organ (Brain & Immune) · Organism (Reflex & Sleep) · Organization (Roles & Separation of Powers)**  
A zero-dependency, local-first Context OS (`v0.6.0`) for AI coding agents (Antigravity, Claude Code, Codex, Cursor, OpenCode) and headless runners.

> **Triple Etymology**: **Organ** (cortical sparse tree & immune antibodies) · **Organism** (0-token spinal reflexes & sleep consolidation) · **Organization** (scoped roles & separation of powers)—while paying homage to Aristotle's *Organon* (*instrument of thought*).

![Organon Knowledge Map Web UI](./docs/assets/ui-knowledge-map.png)

---

## Why Organon?

Stuffing 200 MCP tools, 80 skills, 300 docs, and 60 KB of historical memory into every system prompt is equivalent to forcing **100% of a brain's neurons to fire at once**—causing attention rot, silent rule truncation, runaway token costs, and repeated regressions.

Pure lazy loaders (`mcp-meta`, `skill-meta`, `docs-meta`) cut idle tokens by ~90%, but isolated lazy loaders create **knowledge silos**: reading a UI spec does not remind the agent which static gate checks that rule, or which bug broke that screen last week.

Organon unifies lazy meta-tools, associative memory, passive lifecycle hooks, role governance, a local Web UI (`orgn ui`), and **reversible legacy context slimming (`orgn slim`)** into one pure-Python, zero-dependency engine:

1. **Organ · Brain & Immune System**: Sparse cortical activation (`L0 → L1 → L2`) with **SQLite FTS5 BM25 hybrid search (EN + CJK)** + lateral synapses (`⚡` innate cross-references, Hebbian co-activation, and **bi-temporal soft invalidation**) + automatic **immune antibodies (`🛡️`)** extracted from `retro*.md` / `postmortem*.md` / `incident*.md`.
2. **Organism · Instincts, Passive Hooks & Sleep**: Zero-token spinal reflex gate auto-detection (`gate.sh`, `check-*.py`, `Makefile`, `package.json`, `pyproject.toml`, `Cargo.toml`, `go.mod`) + **passive hooks** (`orgn tap` & `orgn hook recall`) + `orgn prune` offline sleep consolidation + `orgn slim` bloat doctor & reversible slimmer.
3. **Organization · Separation of Powers**: Language-agnostic built-in roles (`builder`, `verifier`, `auditor`, `investigator`) extensible via `<repo>/.agents/roles.json`, enforcing `builder != verifier` by contract, role-scoped MCP tool groups, and an unattended sleep-autonomy policy.

---

## 1. Three-Layer Architecture

```mermaid
flowchart TB
    Host["Agent / Headless Runner (Antigravity · Claude · Codex · Cursor · CI)"]

    subgraph Organization["Organization Layer (Roles & Separation of Powers)"]
        Role["orgn role / organon_role"]
        Contract["Separation of Powers (Builder != Verifier != Auditor)"]
    end

    subgraph Brain["Organ · Brain (L0/L1/L2 Sparse Tree + FTS5 + Lateral Synapses)"]
        Trunk["L0 Tree Trunk (organon_tree) + FTS5 BM25 (EN/CJK)"]
        B1["skill:// (SKILL.md + scripts/references)"]
        B2["doc:// (docs/specs/rfcs/adr + mounts, archives excluded)"]
        B3["rule:// (AGENTS.md / CLAUDE.md / .agents/rules + mounts)"]
        B4["mcp:// (Single-entry mcp_tools + mcp_call)"]
        B5["memory:// (BOOTSTRAP, host memory & mounts)"]
        Synapse["⚡ Bi-Temporal Synapses (Innate + Hebbian 14d Half-Life)"]
    end

    subgraph Organism["Organism, Immune & Observability Layer"]
        Reflex["⚡ Spinal Reflex (0-Token Hooks / Test & Lint Gates)"]
        Tap["🔌 Passive Hooks (orgn tap / orgn hook recall)"]
        Immune["🛡️ Immune Antibodies (retro/postmortem/incident + SQLite)"]
        Prune["🌙 Sleep Consolidation (orgn prune & orgn slim)"]
        UI["🖥️ Local Web UI (orgn ui · SSE Live Flow · Star Graph · Replay)"]
    end

    Host --> Role
    Role --> Contract
    Role --> Trunk
    Host --> Trunk
    Host -.-> Tap
    Tap --> Synapse
    Trunk --> B1 & B2 & B3 & B4 & B5
    B1 <--> Synapse
    B2 <--> Synapse
    B3 <--> Synapse
    B4 <--> Synapse
    B5 <--> Synapse
    B2 -.-> Immune
    B3 -.-> Immune
    Role --> Reflex
    Synapse --> Prune
    Synapse -.-> UI
```

---

## 2. Core Workflow: `L0 → L1 → L2` & Associative Activation

```mermaid
sequenceDiagram
    autonumber
    participant A as Agent / Headless
    participant T as OrganonTree (L0/L1/L2)
    participant S as SynapseGraph (SQLite + FTS5)
    participant I as Immune Scanner (retro/postmortem)

    A->>T: L0 organon_tree(root)
    T-->>A: Counts across 5 branches, active mounts & synapse count
    A->>T: L1 organon_search(query="auth token")
    T->>S: FTS5 BM25 (EN + CJK) hybrid ranking
    T-->>A: Matched leaf URIs + 1-line summaries only
    A->>T: L2 organon_activate(uri, session_id, offset=1)
    T->>S: record_activation + telemetry_events (reinforces Hebbian edges)
    T->>S: spread(uri, content) computes innate refs + decayed Hebbian weights
    T->>I: scan_retro_antibodies(root, content) surfaces historical incident antibodies
    T-->>A: Bounded paginated section (<=200 lines) + [⚡ Organon Synapses] + [🛡️ Immune Antibodies]
```

### Four Lateral Synapse Mechanisms

| Kind | Tag | How It Forms | Lifecycle |
| --- | --- | --- | --- |
| **Innate Structural Synapse** | `innate` | Automatically extracted from `skill://` / `doc://` / `rule://` URIs, file paths, skill names, and shared domain concepts | Computed live as docs and rules evolve |
| **Hebbian Co-Activation Synapse** | `hebbian` | Bidirectionally reinforced whenever the same `session_id` activates two leaves within a 30-minute window (via `orgn activate` or passive `orgn tap`) | 14-day exponential half-life; weak edges pruned via `orgn prune` |
| **Explicit Domain Synapse** | `explicit` | Manually wired via `orgn synapses A --connect B` or promoted from the Web UI | Persistent; soft-invalidated via `--disconnect` (`invalid_at` / `invalid_reason` preserved for audit) |
| **Immune Antibody Synapse** | `antibody` | Auto-scanned from `retro*` / `postmortem*` / `incident*` / `.agents/antibodies.json` or registered via `orgn antibody` | Permanent immune memory; never deleted during sleep pruning (retired by archiving retro or `--disconnect`) |

---

## 3. Social Governance, Five Problem Layers & Unattended Sleep Contract

### 1. Five Levels of a Problem (Top-Down Authority Boundaries)

- **L1 Philosophy**: Non-negotiable product truths and invariants (never decays).
- **L2 Mental Model**: Core principles, reasoning axioms, and separation of powers (`rule://`).
- **L3 Strategy**: Architectural boundaries, trade-offs, and role ownership (`role://`, `doc://`).
- **L4 Tactics**: Domain specs, section-level workflows, and known pitfalls (`skill://`, `doc://#section`, `⚡` synapses, `🛡️` antibodies).
- **L5 Execution**: Concrete tool calls, edits, and 0-token spinal reflex gates (`mcp://`, hooks, static checks).

> **Core Invariant**: Tactical/execution roles (`L4–L5`) **must never guess or silently rewrite** philosophical, mental-model, or strategic boundaries (`L1–L3`). **Humans set direction while awake (`L1–L3`); agents advance safely while humans sleep (`L4–L5`)**—halting cleanly at ambiguous strategic boundaries (`on_ambiguity`), self-correcting within bounded attempts via reflex gates (`on_failure`), and leaving a clean, rollback-safe checkpoint if blocked (`on_blocked`).

### 2. Five-Stage Upward Distillation Ladder (`orgn distill`)

```mermaid
flowchart LR
    I["1. Information (Raw Turns)"] --> K["2. Knowledge (doc:// / retro*)"]
    K -->|"orgn distill flags ungated retros"| S["3. Skill (skill:// / Gate Scripts)"]
    S -->|"High-frequency Hebbian co-activation"| M["4. Mental Model (rule:// / 🛡️ Antibody)"]
    M --> R["5. Cross-Layer Reasoning"]
```

`orgn distill` also scans AMH `BOOTSTRAP.md` `/correction` entries for candidates ready to be promoted into durable rules or automated guards.

### 3. Separation of Powers Workflow

```mermaid
flowchart LR
    U["Task / Issue"] --> B["builder (orgn role builder)"]
    B --> R["Spinal Reflex 0-Token (tests / lint / gate)"]
    R -- "Pass" --> V["verifier (orgn role verifier)"]
    R -- "Fail" --> B
    V --> G["Independent Assertions & Gate"]
    G -- "Pass" --> A["auditor (orgn role auditor)"]
    G -- "Rejected" --> D["investigator (orgn role investigator)"]
    D -. "retro / postmortem feeds immune layer" .-> AB["🛡️ New Immune Antibody"]
    AB -.-> B
    A --> H["Human Approval / Release"]
```

Organon ships 4 language-agnostic built-in roles (auto-detecting `Scripts/` or `scripts/gate.sh`, `check-*.py`, `pyproject.toml`, `package.json`, `Cargo.toml`, `go.mod`, and `Makefile`), each with scoped MCP tool groups (`mcp_groups`):

| Built-in Role | Authority | Responsibility & Boundary |
| --- | --- | --- |
| `builder` | `builder` | Implements changes within scoped file ownership; **cannot self-certify completion**—must hand off to `verifier` |
| `verifier` | `verifier` | Runs independent tests, behavioral assertions, and gate scripts; never accepts compile-only checks as verification |
| `auditor` | `auditor` | Audits security, privacy, dependencies, compliance, and release readiness; external publishing requires human sign-off |
| `investigator` | `investigator` | Traces root causes, writes a failing regression test first, and turns findings into `postmortem`/`retro` antibodies |

---

## 4. Unified URI Address Space

| Branch Prefix | Auto-Discovered Sources | Example URI |
| --- | --- | --- |
| `skill://` | `<repo>/.{agents,claude,cursor,codex,gemini}/skills`, `skill` mounts, `~/.config/organon/skills`, `~/.config/magpie/library/skills`, `~/.agents/skills`, `~/.gemini/{config/skills,config/plugins/*/skills,antigravity/builtin/skills}`, `~/.claude/{skills,plugins/*/skills}`, `~/.codex/skills`, `~/.cursor/skills`, `~/.codebuddy/skills`, `~/.workbuddy/skills`, `~/.config/opencode/skills`, `~/.dsh/skills` (lists bundled `scripts/`, `references/`, `assets/`, `templates/`; 250-line `--offset` pagination) | `skill://code-review` |
| `doc://` | `<repo>/{docs,Docs,doc,documentation,specs,rfcs,adr,adrs,wiki,design}/`, monorepo `{packages,apps,crates,services}/*/docs/`, top-level `README*.md`, `ARCHITECTURE.md`, `DESIGN.md`, `CONTRIBUTING.md`, `CHANGELOG.md`, `retro/`/`postmortems/`/`incidents/`, plus `doc`/`retro` mounts (auto-skips `archive`/`deprecated`/`legacy`; 200-line `--offset` pagination) | `doc://docs/architecture.md#Auth`<br>`doc://mount/vault/arch.md` |
| `rule://` | `<repo>/{AGENTS,CLAUDE,GEMINI,CODEBUDDY,CURSOR}.md` (canonically owned by `rule://` with `#heading` slicing & 200-line pagination), `.cursorrules`, `.windsurfrules`, `.clinerules` (file or dir), `.github/copilot-instructions.md`, `<repo>/.{agents,claude,cursor,windsurf,roo}/rules/*.{md,mdc}`, global host rule files & `~/.{gemini/config,claude,cursor}/rules`, plus `rule` mounts | `rule://CLAUDE.md#Security`<br>`rule://mount/dsh/policy.md` |
| `mcp://` | `<repo>/.mcp.json`, `<repo>/.cursor/mcp.json`, `~/.config/magpie/library.json`, `~/.config/mcp-meta/servers.json`, plus standalone host MCP configs in Antigravity, Cursor, Claude, CodeBuddy (`.codebuddy/mcp.json` & `.codebuddy/.mcp.json`), WorkBuddy, and OpenCode (auto-redacts secrets/tokens) | `mcp://github` |
| `memory://` | `~/.ai-memory/BOOTSTRAP.md` (`memory://bootstrap[#L<n>]`), `ai-memory-hub search` (`memory://search/<q>`), `ai-memory-hub capture recall` (`memory://recall/<q>`), native host memory (`~/.claude/projects/*/memory/*.md` repo-scoped, plus WorkBuddy, Cursor, CodeBuddy, Antigravity under `memory://host/<host>/...`), and `memory` mounts | `memory://bootstrap`<br>`memory://recall/auth`<br>`memory://mount/mnemon/hot.md` |

---

## 5. Real-World Benchmark

Evaluated in a zero-prior-context `codex exec` run against a production codebase containing **313 context leaves** (`104` skills, `173` docs, `7` rule files, `20` MCP servers, `9` memory topics; **~561 KB** of raw markdown/config):

- **End-to-end lookup latency (`role` + `search` + `activate`)**: **`569 ms`**
- **Total context read**: **~80 lines** (`10` lines of target spec body vs. hundreds of KB upfront)
- **Zero-prompt safety recall**: Automatically surfaced the `builder != verifier` rule, all 4 repo reflex gate scripts, and 6 historical `retro-*.md` antibodies
- **Distillation audit (`orgn distill`)**: Automatically separated **58** gated postmortems from **49** historical incidents still awaiting automated guards

---

## 6. Installation, Setup & Usage

### 1. Install, Multi-Host Integration (`orgn hosts`) & Context Slimming (`orgn slim`)

One package installs `organon`, `orgn`, and backward-compatible `mcp-meta`, `skill-meta`, and `docs-meta` CLIs:

```bash
# Quick 1-line install via uv (Python 3.10+, zero third-party dependencies)
uv tool install git+https://github.com/monkey-sking/organon.git

# Or install editable from source
git clone https://github.com/monkey-sking/organon.git
cd organon
python3 -m unittest discover -s tests -v
pip install -e .

# 1) Inspect or install Organon guidance, BOOTSTRAP.md startup & passive hooks across local hosts
orgn hosts
orgn hosts --install

# 2) Read-only bloat audit across all 5 branches (mcp, skill, rule, memory, doc)
orgn slim --root /path/to/repo
orgn slim --root /path/to/repo --json

# 3) Safe migration (manifest-backed): move direct host MCPs into lazy pool + switch MEMORY.md -> BOOTSTRAP.md
orgn slim --apply --root /path/to/repo

# 4) Granular or full 5-branch slimming (--skills consolidates eager host skills; --split-rules splits >150-line entry rules)
orgn slim --apply --skills --split-rules --root /path/to/repo
orgn slim --apply --all --root /path/to/repo

# 5) Instant byte-for-byte rollback anytime (latest or specific backup)
orgn slim --restore
orgn slim --restore --backup-id <id>
```

### 2. Zero-Copy External Mounts (`orgn mount`)

Mount external Obsidian vaults, shared rules, retro folders, memory stores, or skill libraries without copying files. Global mounts live in `~/.config/organon/mounts.json` (visible across all `--root` repos); pass `--repo` to scope a mount to `<root>/.agents/mounts.json`.

```bash
orgn mount add doc vault ~/Obsidian/Vault
orgn mount add memory mnemon ~/mnemon/hot
orgn mount add rule dsh ~/.dsh/rules
orgn mount add retro retros ~/retros/candidates
orgn mount add skill team-skills ~/team/skills
orgn mount add doc specs ~/shared-specs --repo --root /path/to/repo

orgn mount list --root /path/to/repo [--json]
orgn mount remove vault [--branch doc] [--repo --root /path/to/repo]
```

### 3. Common CLI Commands (`organon` / short alias `orgn`)

```bash
# L0: Inspect cortical tree leaf counts, mounts & persisted synapses (/tmp probe roots auto-isolated)
orgn tree --root /path/to/repo

# L1: Sparse FTS5 BM25 hybrid search across all 5 branches (active --root + global mounts)
orgn search "auth token" --root /path/to/repo --limit 8
orgn search "architecture" --branch doc --root /path/to/repo

# L2: Activate a bounded leaf section (supports mount URIs, symlinks, --offset pagination & --no-record)
orgn activate "doc://docs/architecture.md#Auth" --root /path/to/repo --session auth-fix --offset 1
orgn activate "doc://mount/vault/architecture.md#Sync" --root /path/to/repo --no-record

# Inspect, wire, or soft-disconnect domain synapses & immune antibodies
orgn synapses "doc://docs/api.md" --root /path/to/repo
orgn synapses "doc://docs/api.md" --connect "rule://AGENTS.md" --reason "API contract rule"
orgn antibody "rule://AGENTS.md" --target "doc://docs/postmortem-auth.md" --hazard "Token leak in logs" --guard "npm test"
orgn synapses "doc://docs/api.md" --disconnect "rule://AGENTS.md" [--one-way]

# Role onboarding brief (5-layer authority bounds, scoped MCP groups & sleep-autonomy contract)
orgn role --root /path/to/repo
orgn role builder --root /path/to/repo

# Upward distillation audit (ungated retros, AMH /correction promotions & co-activated leaf pairs)
orgn distill --root /path/to/repo

# Offline sleep consolidation (prune decayed Hebbian edges, probe sessions, or dead orphan URIs; keep antibodies)
orgn prune --min-weight 0.15 --max-age-days 14
orgn prune --session probe- --prune-orphans --root /path/to/repo

# Built-in MCP proxy & backward-compatible standalone CLIs
orgn mcp list                                    # alias for mcp-meta list|serve|call|import
mcp-meta import ~/.cursor/mcp.json --stdout      # convert host MCP config to lazy pool
skill-meta search "review"                       # skill-meta list|search|show|serve
docs-meta search "auth" --root /path/to/repo     # docs-meta list|search|section|serve
```

### 4. Passive Lifecycle Hooks (`orgn tap` & `orgn hook recall`)

Running `orgn hosts --install` automatically wires passive hooks for **Antigravity** (`~/.gemini/config/plugins/organon-tap/{plugin.json,hooks.json}`) and **Claude Code** (`~/.claude/settings.json`):

- **`orgn tap --source <host> --event post-tool|pre-compact`**: Reads hook JSON from stdin after native file reads or MCP tool calls, mapping them into canonical Organon URIs so Hebbian synapses, Live Flow, and Firing Replay stay alive with **zero extra tool calls**. On `pre-compact`, records a `memory://pre-compact` checkpoint of active URIs.
- **`orgn hook recall --source <host> [--root <repo>]`**: Runs on `UserPromptSubmit` to inject concise `[Organon Auto-Recall]` hints (`🛡️` matching antibodies + `⚡` relevant rules/docs/skills) before the agent even starts its turn.

### 5. Local Context OS Web UI (`orgn ui`)

```bash
orgn ui --root /path/to/repo
orgn ui --root /path/to/repo --port 8765 --no-open
```

Launches a zero-dependency local web console (`127.0.0.1`, EN/ZH & Light/Dark/Auto themes) with three tabs:

- **Knowledge Map**: Interactive 2D force-directed **Star Graph** paired with a **collapsible scope-grouped directory sidebar** (`Repo` / `Global Always-On` / `External Mounts`), live item counts on every branch chip, dynamic **LOD labels** to prevent macro hairballs, **Real Firing Replay** (`15m` / `30m` / `2h` / `24h` / `All` windows + session filter), Timelapse growth animation, and a slide-over **Content Inspector Drawer**.
- **Live Flow**: Langfuse-style **master-detail trace stream** powered by SQLite WAL SSE (`/api/events`), showing deduplicated `activate` / `recall` / `checkpoint` events on the left and a 3-part Context Inspector (trigger metadata, auto-recalled synapses & `🛡️` shields, live slice preview & 0-token gates) on the right.
- **Distill**: Upward distillation workbench with the 5-layer ladder, one-click **Hebbian Promotion**, **Unguarded Retro Guard Bar**, **Active Immune Antibodies Inventory** (inspect / unbind), **AMH Cross-AI Corrections Stream**, and **Sleep Prune**.

| Live Flow (Master-Detail Trace & Slice Preview) | Distill (Ladder, Guard Status & Active Shields) |
| --- | --- |
| ![Organon Live Flow UI](./docs/assets/ui-live-flow.png) | ![Organon Distill UI](./docs/assets/ui-distill.png) |

### 6. Single-Entry MCP Host Connection (`organon serve`)

```bash
organon serve --with-proxy [--config /path/to/servers.json]
```

Keep **only `organon`** in your host's `mcp_config.json`:

```json
{
  "mcpServers": {
    "organon": {
      "command": "organon",
      "args": ["serve", "--with-proxy"]
    }
  }
}
```

- When `~/.config/mcp-meta/servers.json` exists (or `--with-proxy` is passed), `organon serve` exposes all 7 context meta-tools **plus** the 2 upstream MCP lazy proxy tools (`mcp_tools`, `mcp_call`) in a single process:
  - `organon_tree`, `organon_search`, `organon_activate` (supports `offset`), `organon_synapses` (supports `connect_to`, `kind="explicit"|"antibody"`, `disconnect`, `reason`, `guard`), `organon_role`, `organon_prune` (supports `min_weight`, `session`, `prune_orphans`), `organon_distill`.
- If you already run Magpie Hub separately, `organon serve` (or `--no-proxy`) exposes only the 7 context meta-tools without tool-name collisions.

### 7. Custom Repository Roles (`<repo>/.agents/roles.json`)

```json
{
  "backend-api": {
    "title": "Backend API Engineer",
    "authority": "builder",
    "separation_of_powers": "Builder writes contract tests; verifier validates schema diff.",
    "seed_uris": ["rule://AGENTS.md", "doc://docs/api.md"],
    "reflex_gates": ["pytest", "ruff check ."],
    "domain_keywords": "API schema auth rate-limit",
    "allowed_layers": ["L4", "L5"],
    "escalate_layers": ["L1", "L2", "L3"],
    "autonomy": {
      "on_ambiguity": "Pause and request human decision at L1-L3 boundary.",
      "on_failure": "Self-correct up to 3 attempts via reflex gates.",
      "on_blocked": "Leave a clean, rollback-safe checkpoint and report blocker."
    }
  }
}
```

### 8. Optional Companion Protocol: Organon × AI Memory Hub (AMH)

Organon works 100% standalone. When [AI Memory Hub (`amh`)](https://github.com/monkey-sking/ai-memory-hub) is present locally, the two split responsibilities cleanly without coupling repositories:

- **Organon = Read & Attention Plane** (sparse `L0→L1→L2` routing, synapses, immune antibodies, lazy `mcp-meta` proxy).
- **AMH = State & Coordination Plane** (durable cross-AI memory ledger, turn capture, Radio, tasks, workflows, dispatch).
- **Zero-subprocess fast path**: `memory://search/<q>`, `memory://recall/<q>`, `memory://amh/corrections`, and `orgn distill` query AMH via `GET /api/fts` → read-only `search-index.db` → CLI fallback, and automatically deduplicate native host memory files already merged into AMH.
- **Sanctioned write-back**: `orgn antibody ... --sync-amh` and `POST /api/amh/record` write validated rules/antibodies back through AMH's `/api/record` API or CLI (never editing `~/.ai-memory/` files directly).

### 9. Environment Variables

- `ORGANON_DB`: Custom SQLite path for the synapse, FTS5, telemetry & antibody database (default: `~/.config/organon/synapses.db`; automatically falls back to a temp path in read-only sandboxes).
- `ORGANON_MOUNTS`: Custom global external mounts registry path (default: `~/.config/organon/mounts.json`).
- `MCP_META_CONFIG`: Custom upstream MCP proxy config path (default: `~/.config/mcp-meta/servers.json`).
- `ORGANON_AMH_URL`: Optional AMH local HTTP daemon URL (default: `http://127.0.0.1:38787`; set `ORGANON_AMH_HTTP=0` to disable HTTP probing).

---

## License

MIT

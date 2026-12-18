# Changelog

All notable changes to Organon (`orgn`) are documented in this file.

## v0.6.2

- **Three.js 3D Knowledge Map & Dual-Mode Visualization (`orgn ui`)**:
  - Added seamless **`2D | 3D`** switching powered by a tree-shaken offline Three.js r187 bundle (`/assets/three.organon.min.js`, MIT, gzip ~144 KB, zero external CDNs, automatic 2D fallback when WebGL is unavailable).
  - Added two 3D spatial topologies: **🌌 Galaxy** (3D force-directed neural constellation) and **🧬 Strata** (3-tier cortical layers separating *Rules & Immune Shields*, *Docs & Skills*, and *Memory & MCP* vertically so cross-layer synapses bridge cleanly across strata).
  - Rendered all star bodies via single-draw-call `InstancedMesh` with Dark Obsidian & Light Alabaster studio lighting, 3-tier translucent synaptic filaments, dashed fading Hebbian edges, 3D traveling action-potential comet bolts, 3D somatic shockwave rings, orbital selection reticle, `OrbitControls` + view-plane 3D node dragging, optional 3D Auto-Orbit, and a zero-reflow Retina 2D HUD label projection overlay.
- **Cross-Session Hebbian Auto-Promotion & Closeness Weighting (`synapse`, `distill`, `orgn ui`)**:
  - Tracked distinct co-activation sessions per Hebbian edge and automatically consolidated recurring cross-session pairs (`>= 5` co-activations across `>= 3` sessions, skipping global hub entrypoints) into permanent explicit links with one-click Undo in `orgn ui` Distill and sleep consolidation.
  - Added continuous closeness weighting (`computeEdgeCloseness`), midpoint `✦ ×N` edge badges on focused hubs, and strongest-link bars inside the Star Inspector Card.

## v0.6.1

- **Safe MCP Pool Seeding & Inline Header Redaction (`orgn slim`, `mcp://`)**: `orgn slim --apply` now seeds non-wrapper entries from `~/.config/magpie/library.json` before creating `~/.config/mcp-meta/servers.json` (preventing shadowing), enforces `0600` permissions when credentials are present, and redacts inline CLI header keys (`X-Goog-Api-Key: ...`, `Authorization: ...`).
- **Antigravity Native Lifecycle Hooks (`orgn tap`, `orgn hook recall`, `orgn hosts`)**:
  - Added full support for Antigravity camelCase `PostToolUse` (`toolCall.name`/`args`, `conversationId`, `workspacePaths`) and `PreInvocation` (`lastUserInput`, `injectSteps` JSON output) payloads alongside Claude Code schemas.
  - Canonicalized tapped URIs to live Star Graph nodes (`rule://global/...`, `memory://bootstrap`, `doc://mount/<alias>/...`, unwrapped `mcp://<server>`) and expanded matchers to include file edits/writes with resolved absolute `orgn` paths.
- **High-Precision Auto-Recall & Per-Turn Deduplication**: Added `prompt_hash` per-session deduplication in `telemetry_events`, bilingual stopword filtering, higher multi-signal thresholds for external mounts, and direct matching against persisted `🛡️` immune antibodies in `synapses.db`.

## v0.6.0

- **Local Context OS Web UI (`orgn ui`)**: Zero-dependency `127.0.0.1` HTTP + SSE console with 3 tabs (`Live Flow`, `Knowledge Map`, `Distill`), EN/ZH localization, and Light/Dark/Auto themes.
  - Real-time SQLite WAL SSE streaming (`/api/events`).
  - 2D Obsidian-style force-directed Star Graph with Real Firing Replay dock (`15m`/`30m`/`2h`/`24h`/`All`, session/agent filters, speed control, scrub slider), Timelapse growth animation, Repo Focus vs. Full Vault toggle, Workspace switcher, health filters, and Content Inspector Drawer.
  - Interactive Distill actions: Promote Hebbian pair (`POST /api/promote`), Bind Immune Antibody (`POST /api/antibody`), and Sleep Prune (`POST /api/prune`).
- **Passive Lifecycle Hooks (`orgn tap` & `orgn hook recall`)**:
  - `orgn tap --source <host> --event post-tool|pre-compact` maps native file reads and MCP calls from stdin hook JSON into canonical Organon URIs and `telemetry_events` with zero extra tool calls, and writes `memory://pre-compact` checkpoints on compaction.
  - `orgn hook recall --source <host> [--root]` injects concise `[Organon Auto-Recall]` antibodies and relevant leaves on `UserPromptSubmit`.
  - `orgn hosts --install` idempotently installs passive hooks for Antigravity (`~/.gemini/config/plugins/organon-tap/`) and Claude Code (`~/.claude/settings.json`).
- **SQLite FTS5 BM25 Hybrid Search**: Added FTS5 full-text search with English + CJK bigram tokenization in `SynapseGraph` and `OrganonTree`.
- **Bi-Temporal Soft Invalidation**: `disconnect()` now records `invalid_at` and `invalid_reason` by default instead of hard-deleting edges, preserving audit history.
- **Role-Scoped MCP Tool Groups**: Built-in roles define `mcp_groups` surfaced in `orgn role` briefs for scoped `mcp_tools(role=...)` discovery.

## v0.5.0

- **Zero-Copy External Mounts (`orgn mount`)**: Mount external read-only `doc`, `retro`, `rule`, `memory`, and `skill` folders/files globally (`~/.config/organon/mounts.json`, overrideable via `ORGANON_MOUNTS`) or per-repo (`--repo` -> `<root>/.agents/mounts.json`).
- **Cycle-Guarded Symlink Traversal**: Safely follow valid symlinks across docs, rules, and mounts without infinite loops.
- **Probe Isolation & Orphan Pruning**: Auto-isolate `/tmp` probe roots from the primary synapse DB; added `orgn prune --session <prefix>` and `--prune-orphans`.

## v0.4.0

- **Reversible Context Slimmer (`orgn slim`)**: 5-branch startup bloat audit (`--json`), manifest-backed reversible migration (`--apply`, `--skills`, `--split-rules`, `--all`), and byte-for-byte rollback (`--restore [--backup-id]`).
- **Single-Entry MCP Proxy (`organon serve --with-proxy`)**: Unified 7 `organon_*` context meta-tools with built-in `mcp_tools` / `mcp_call` upstream lazy proxy in one process.
- **Expanded Cross-Host Discovery**: Broadened discovery across Antigravity, Claude Code, Codex, Cursor, CodeBuddy, WorkBuddy, OpenCode, and DSH with automatic MCP secret redaction and repo-scoped memory ranking.

## v0.3.0

- **Five-Layer Problem Hierarchy (`L1–L5`) & Unattended Sleep Contract**: Added `allowed_layers`, `escalate_layers`, and `AutonomyPolicy` (`on_ambiguity`, `on_failure`, `on_blocked`) to role briefs.
- **Upward Distillation Ladder (`orgn distill`)**: Read-only audit flagging ungated retros, AMH `BOOTSTRAP.md` `/correction` candidates, and high-frequency Hebbian co-activated pairs.
- **Bilingual Documentation**: Added `README.md` (English) and `README.zh-CN.md` (Simplified Chinese).

## v0.2.0

- **Initial Unified Context OS**: 5-branch sparse cortical tree (`skill://`, `doc://`, `rule://`, `mcp://`, `memory://`), innate + Hebbian + explicit + immune antibody synapse graph, 4 built-in roles (`builder`, `verifier`, `auditor`, `investigator`), `orgn hosts`, and backward-compatible `mcp-meta`, `skill-meta`, and `docs-meta` CLIs.

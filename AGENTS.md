# Organon Repository Guardrails

Repo-scoped invariants for `organon` (`orgn`). Keep changes zero-dependency (Python `>=3.10` stdlib only) and preserve the `AMH = write plane` / `Organon = read plane` split.

## 1. Test Runner & Verification
- Always run tests with the repo virtualenv (`>=3.10`), NOT macOS system `/usr/bin/python3` (`3.9.6` hangs `test_organon.py` and fails version requirements):
  - Full suite: `.venv/bin/python -m unittest discover -s tests -v`
  - Benchmark: `.venv/bin/python benchmarks/compare_baselines.py`
  - Inline UI JS syntax (when touching `src/organon/ui_assets/index.html`): extract non-`src` `<script>` blocks and run `node --check`.
- After editing `src/organon/ui_assets/index.html` or `src/organon/ui_server.py`, run `uv tool install --editable --force "$(pwd)" && orgn ui service restart` and verify `curl -sf http://127.0.0.1:8765/api/health` plus `curl -sN --max-time 1 http://127.0.0.1:8765/api/events` (must emit `event: hello` with matching `ui_build_id`).

## 2. Docs Contract & Privacy Gate
- `tests/test_docs_contract.py` enforces 1:1 parity between `cli.py:build_parser()` (every subcommand/flag) and fenced bash commands in both `README.md` and `README.zh-CN.md`.
- Keep both `README.md` and `README.zh-CN.md` strictly `< 445` lines (`distill.py` flags docs `> 450` lines as oversized).
- Before committing or pushing, run a bounded privacy scan (`git grep -I -i -E "/Users/<user>|private-repo-names" > /tmp/organon-privacy.log 2>&1`) and confirm `0` hits; never commit local absolute paths or personal project names into this public MIT repo.

## 3. Global `synapses.db` & Hebbian Safety
- NEVER run `orgn prune --prune-orphans --root <single-repo>` against the live shared `~/.config/organon/synapses.db` — it treats valid repo-relative `doc://`/`rule://` edges from other workspaces as orphans and deletes them. Enforce cross-repo isolation at read time in `distill.py` and `ui_server.py` (filtering repo-local URIs against the current root's `by_uri` / `valid_uris`, while preserving `mount/`, `global/`, and `host/`).
- In `synapse.py`, guard against **consecutive same-URI** spam (`A -> M -> M -> ...`) without breaking **alternating** co-activation (`A -> B -> A -> B`, asserted by `test_hebbian_auto_promotion_requires_cross_session_and_skips_global_hubs`).
- Keep `leaf_fts` sync incremental per-URI (`fts_uri_digests` + `fts_last_batch_digest`) so concurrent multi-repo sessions do not thrash full-table rewrites.

## 4. Knowledge Map & SSE Auto-Update Invariants
- **Homogeneous physics & true rest**: In `stepGraphPhysics`, scale every force (center, repel, Hooke spring, 3D strata, collision push) by `alpha` and keep `floorAlpha = 0.0` when not dragging — never clamp spring/strata pull above `alpha`.
- **Zero spurious reheat / zoom jumps**: Passive SSE refreshes with zero new nodes (`addedCount === 0`) must keep `alpha` untouched; `pointerdown` must not raise `alpha` until drag exceeds threshold (`> 3.5px`); clicking nodes/directory items or switching branch filters must preserve user camera zoom (`fitGraphCamera` runs only on initial load after snapshot arrives, explicit `⌖`, or workspace switch).
- **Real-time SSE completeness**: `_SSEBroadcaster._read_data_sig` must track in-place `synapses` updates (`COUNT`, `SUM(coactivations)`, `MAX(last_fired_ts)`, `MAX(invalid_at)`) and `activations` `MAX(rowid)` alongside `telemetry_events` `MAX(id)` (while ignoring pure `leaf_fts` writes). Poll bounded filesystem signatures (`fs_change`) only when `sse_clients > 0`, and emit named `event: hello` / `event: ping` frames carrying `ui_build_id` (browser `EventSource` does not expose `: comment` keepalives to JS watchdogs).
- When editing `/api/events` framing, update SSE client assertions (e.g. `test_sse_streams_cross_connection_wal_activation_under_two_seconds`) to read past `event: hello`.

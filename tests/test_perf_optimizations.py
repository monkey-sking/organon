"""Unit and regression tests for P2 performance optimizations."""

from __future__ import annotations

import dataclasses
import http.client
import json
import pathlib
import re
import sqlite3
import sys
import tempfile
import threading
import unittest
from contextlib import contextmanager
from typing import Dict, List, Optional, Tuple
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from organon import immune as immune_mod
from organon import synapse as synapse_mod
from organon import tree as tree_mod
from organon import ui_server as ui_server_mod
from organon.mcp_proxy.config import ServerSpec
from organon.mcp_proxy.server import MetaServer
from organon.models import LeafNode, SynapseEdge
from organon.synapse import (
    DOC_PATH_RE,
    RULE_PATH_RE,
    SCHEMA_VERSION,
    URI_REF_RE,
    InnateSynapseIndex,
    SynapseGraph,
    _salient_concepts,
    extract_innate_synapses,
)
from organon.tree import OrganonTree
from organon.ui_server import (
    OrganonUIHTTPServer,
    _build_static_root_data,
    build_replay_timeline,
    build_ui_snapshot,
)


def _reference_extract_innate_synapses(
    leaf_uri: str,
    content: str,
    known_leaves: List[LeafNode],
    source_tags: Optional[List[str]] = None,
) -> List[SynapseEdge]:
    """Unindexed reference implementation matching pre-optimization extract_innate_synapses."""
    if not content and not source_tags:
        return []

    leaves = list(known_leaves)
    by_uri: Dict[str, LeafNode] = {lf.uri: lf for lf in leaves}
    content_lower = content.lower()
    src_tag_set = {t.lower() for t in (source_tags or []) if t}
    src_concepts = _salient_concepts(content[:2500])

    edges: Dict[str, SynapseEdge] = {}

    def add_edge(target: str, weight: float, reason: str) -> None:
        if target == leaf_uri or not target:
            return
        prev = edges.get(target)
        if prev is None or weight > prev.weight:
            edges[target] = SynapseEdge(
                source_uri=leaf_uri,
                target_uri=target,
                kind="innate",
                weight=weight,
                coactivations=0,
                reason=reason,
            )

    for m in URI_REF_RE.findall(content):
        cleaned = m.rstrip(".,;:!?")
        if cleaned in by_uri or cleaned.split("#", 1)[0] in by_uri:
            add_edge(cleaned, 0.90, "explicit URI reference")

    for rp in RULE_PATH_RE.findall(content):
        cand = f"rule://{rp}"
        if cand in by_uri:
            add_edge(cand, 0.80, f"mentions {rp}")

    for dp in DOC_PATH_RE.findall(content):
        for lf in leaves:
            if lf.branch == "doc" and (lf.uri == f"doc://{dp}" or lf.uri.startswith(f"doc://{dp}#")):
                add_edge(lf.uri, 0.78, f"mentions {dp}")
                break

    for lf in leaves:
        if lf.uri == leaf_uri:
            continue
        if lf.branch == "skill":
            name = lf.uri[len("skill://") :]
            if len(name) >= 4 and re.search(rf"(?<![a-z0-9_-]){re.escape(name.lower())}(?![a-z0-9_-])", content_lower):
                add_edge(lf.uri, 0.75, f"mentions skill '{name}'")
        elif lf.branch == "rule":
            fname = pathlib.Path(lf.uri[len("rule://") :]).name.lower()
            if fname and fname in content_lower:
                add_edge(lf.uri, 0.75, f"mentions rule '{fname}'")
        elif lf.branch == "mcp":
            srv = lf.uri[len("mcp://") :]
            if len(srv) >= 4 and re.search(rf"(?<![a-z0-9_-]){re.escape(srv.lower())}(?![a-z0-9_-])", content_lower):
                add_edge(lf.uri, 0.72, f"mentions MCP '{srv}'")

        if src_tag_set and lf.tags:
            overlap = src_tag_set.intersection(t.lower() for t in lf.tags)
            if overlap:
                add_edge(lf.uri, 0.55 + 0.05 * min(3, len(overlap)), f"shared tags: {', '.join(sorted(overlap))}")

        if lf.branch in ("rule", "skill") and src_concepts:
            leaf_concepts = _salient_concepts(f"{lf.title} {lf.summary}")
            matched = sorted(src_concepts.intersection(leaf_concepts))
            if len(matched) >= 2:
                add_edge(lf.uri, 0.68, f"concept match ({', '.join(matched[:3])})")

    return list(edges.values())


class PerfOptimizationsTestCase(unittest.TestCase):
    def test_schema_v4_to_v5_migration_creates_fired_ts_index_and_query_plans_use_it(self) -> None:
        self.assertEqual(SCHEMA_VERSION, 5)
        with tempfile.TemporaryDirectory() as tmp:
            db_path = pathlib.Path(tmp) / "synapses.db"
            # Seed a v4 database without idx_act_fired_ts
            conn = sqlite3.connect(str(db_path))
            conn.execute(
                "CREATE TABLE activations (session_id TEXT NOT NULL, uri TEXT NOT NULL, fired_ts REAL NOT NULL)"
            )
            conn.execute("CREATE INDEX idx_act_session_ts ON activations(session_id, fired_ts DESC)")
            conn.execute("CREATE INDEX idx_act_uri_session ON activations(uri, session_id)")
            conn.execute("PRAGMA user_version = 4")
            conn.commit()
            conn.close()

            syn = SynapseGraph(db_path=db_path)
            with syn._connect() as c:
                ver = int(c.execute("PRAGMA user_version").fetchone()[0])
                self.assertEqual(ver, 5)
                idx_row = c.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index' AND name = 'idx_act_fired_ts'"
                ).fetchone()
                self.assertIsNotNone(idx_row)

                plan_since = "\n".join(
                    str(r[3])
                    for r in c.execute(
                        "EXPLAIN QUERY PLAN SELECT rowid AS id, fired_ts AS ts, session_id, uri "
                        "FROM activations WHERE fired_ts >= 100.0 ORDER BY fired_ts ASC, rowid ASC LIMIT 300"
                    ).fetchall()
                )
                self.assertIn("idx_act_fired_ts", plan_since)
                self.assertNotIn("SCAN activations\n", plan_since + "\n")

                plan_zero = "\n".join(
                    str(r[3])
                    for r in c.execute(
                        "EXPLAIN QUERY PLAN SELECT id, ts, session_id, uri FROM ("
                        "SELECT rowid AS id, fired_ts AS ts, session_id, uri "
                        "FROM activations ORDER BY fired_ts DESC, rowid DESC LIMIT 300"
                        ") ORDER BY ts ASC, id ASC"
                    ).fetchall()
                )
                self.assertIn("idx_act_fired_ts", plan_zero)

                plan_prune = "\n".join(
                    str(r[3])
                    for r in c.execute(
                        "EXPLAIN QUERY PLAN DELETE FROM activations WHERE fired_ts < 100.0"
                    ).fetchall()
                )
                self.assertIn("idx_act_fired_ts", plan_prune)

    def test_batch_pair_distinct_sessions_parity_and_batched_prune(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            syn = SynapseGraph(db_path=pathlib.Path(tmp) / "synapses.db")
            base_ts = 1_700_000_000.0
            with syn._connect() as conn:
                # Pair 1: recorded in synapse_sessions (2 sessions) + raw activations (1 overlapping + 1 extra)
                conn.executemany(
                    "INSERT INTO synapse_sessions (uri_a, uri_b, session_id, first_seen_ts) VALUES (?, ?, ?, ?)",
                    [
                        ("doc://a.md", "doc://b.md", "s1", base_ts),
                        ("doc://a.md", "doc://b.md", "s2", base_ts + 100),
                        ("doc://c.md", "doc://d.md", "s1", base_ts),
                    ],
                )
                conn.executemany(
                    "INSERT INTO activations (session_id, uri, fired_ts) VALUES (?, ?, ?)",
                    [
                        # Overlapping s2 for (a, b)
                        ("s2", "doc://a.md", base_ts + 100),
                        ("s2", "doc://b.md", base_ts + 110),
                        # Extra s3 within window for (a, b)
                        ("s3", "doc://a.md", base_ts + 200),
                        ("s3", "doc://b.md", base_ts + 250),
                        # Out of window s4 for (a, b) (> 1800s apart)
                        ("s4", "doc://a.md", base_ts + 300),
                        ("s4", "doc://b.md", base_ts + 5000),
                        # Raw-only pair (e, f) across 3 sessions
                        ("s1", "doc://e.md", base_ts),
                        ("s1", "doc://f.md", base_ts + 5),
                        ("s2", "doc://e.md", base_ts + 100),
                        ("s2", "doc://f.md", base_ts + 105),
                        ("s3", "doc://e.md", base_ts + 200),
                        ("s3", "doc://f.md", base_ts + 205),
                    ],
                )
                conn.commit()

                pairs = [
                    ("doc://b.md", "doc://a.md"),  # non-canonical order
                    ("doc://c.md", "doc://d.md"),
                    ("doc://e.md", "doc://f.md"),
                    ("doc://missing1.md", "doc://missing2.md"),
                ]
                batched = syn._batch_pair_distinct_sessions(conn, pairs)
                self.assertEqual(syn._batch_pair_distinct_sessions(conn, []), {})
                for a, b in pairs:
                    expected = syn._pair_distinct_sessions(conn, a, b)
                    canon = (a, b) if a <= b else (b, a)
                    self.assertEqual(batched[canon], expected)

                self.assertEqual(batched[("doc://a.md", "doc://b.md")], 3)
                self.assertEqual(batched[("doc://c.md", "doc://d.md")], 1)
                self.assertEqual(batched[("doc://e.md", "doc://f.md")], 3)
                self.assertEqual(batched[("doc://missing1.md", "doc://missing2.md")], 0)

            # Test batched prune of decayed + orphaned edges while preserving antibodies
            syn.connect("doc://keep.md", "doc://orphan.md", now=base_ts)
            syn.add_antibody("doc://keep.md", "doc://ab.md", hazard="never break", now=base_ts)
            with syn._connect() as conn:
                conn.execute(
                    "INSERT INTO synapses (source_uri, target_uri, kind, base_weight, coactivations, last_fired_ts, reason) "
                    "VALUES ('doc://old1.md', 'doc://old2.md', 'hebbian', 0.2, 1, ?, 'old')",
                    (base_ts - 90 * 86400,),
                )
                conn.execute(
                    "INSERT INTO synapse_sessions (uri_a, uri_b, session_id, first_seen_ts) "
                    "VALUES ('doc://old1.md', 'doc://old2.md', 's-old', ?)",
                    (base_ts - 90 * 86400,),
                )
                conn.commit()

            stats = syn.prune(now=base_ts, valid_uris={"doc://keep.md"})
            self.assertGreaterEqual(stats["pruned_synapses"], 3)
            self.assertEqual(stats["pruned_orphans"], 2)
            remaining = syn.all_stored_edges(now=base_ts)
            self.assertEqual(len(remaining), 1)
            self.assertEqual(remaining[0]["kind"], "antibody")

    def test_read_session_consolidates_snapshot_and_replay_to_one_connection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp) / "repo"
            home = pathlib.Path(tmp) / "home"
            (root / "docs").mkdir(parents=True)
            (root / "docs" / "guide.md").write_text("# Guide\n\nDetails here.\n", encoding="utf-8")
            tree = OrganonTree(db_path=pathlib.Path(tmp) / "syn.db", home=home, include_global_mounts=False)
            syn = tree.synapses_for_root(root)
            syn.record_activation_and_telemetry("sess1", "doc://docs/guide.md", kind="activate", root=str(root))

            # Pre-warm static cache so snapshot measures SQLite reads cleanly
            build_ui_snapshot(tree, root=root)

            orig_connect = syn._connect
            open_conns: List[sqlite3.Connection] = []

            @contextmanager
            def counting_connect():
                with orig_connect() as c:
                    open_conns.append(c)
                    yield c

            with mock.patch.object(syn, "_connect", side_effect=counting_connect):
                snap = build_ui_snapshot(tree, root=root)
            self.assertIn("meta", snap)
            self.assertEqual(len(open_conns), 1, f"Expected 1 SQLite connection for snapshot, got {len(open_conns)}")
            # Connection must be closed after read_session exits (WAL checkpoint safety)
            with self.assertRaises(sqlite3.ProgrammingError):
                open_conns[0].execute("SELECT 1")

            # Replay timeline with minutes=0: 1 connection, no duplicate activations_since / recent_telemetry_events
            open_conns.clear()
            with mock.patch.object(syn, "_connect", side_effect=counting_connect), mock.patch.object(
                syn, "activations_since", wraps=syn.activations_since
            ) as act_spy, mock.patch.object(
                syn, "recent_telemetry_events", wraps=syn.recent_telemetry_events
            ) as telem_spy:
                replay = build_replay_timeline(tree, root=root, minutes=0)
            self.assertEqual(len(open_conns), 1)
            self.assertEqual(act_spy.call_count, 1)
            self.assertEqual(telem_spy.call_count, 1)
            self.assertEqual(replay["total_recorded"], max(1, replay["total_count"]))

            # Replay timeline with minutes=30: still 1 connection
            open_conns.clear()
            with mock.patch.object(syn, "_connect", side_effect=counting_connect):
                build_replay_timeline(tree, root=root, minutes=30)
            self.assertEqual(len(open_conns), 1)

    def test_meta_server_reuses_synapse_graph_and_uses_atomic_write(self) -> None:
        spec = ServerSpec(name="demo", command="echo")
        srv = MetaServer({"demo": spec})

        fake_session = mock.MagicMock()
        fake_session.call_tool.return_value = {"content": [{"type": "text", "text": "ok"}], "isError": False}

        @contextmanager
        def fake_session_use(_name: str):
            yield fake_session

        fake_syn = mock.MagicMock()
        with mock.patch.object(srv, "_session_use", side_effect=fake_session_use), mock.patch(
            "organon.synapse.SynapseGraph", return_value=fake_syn
        ) as syn_cls:
            res1 = srv.tool_mcp_call_result({"server": "demo", "tool": "ping", "arguments": {}})
            res2 = srv.tool_mcp_call_result({"server": "demo", "tool": "ping", "arguments": {}})

        self.assertFalse(res1["isError"])
        self.assertFalse(res2["isError"])
        self.assertEqual(syn_cls.call_count, 1)
        self.assertEqual(fake_syn.record_activation_and_telemetry.call_count, 2)
        self.assertEqual(fake_syn.record_activation.call_count, 0)
        self.assertEqual(fake_syn.record_telemetry_event.call_count, 0)

    def test_single_pass_provider_reads_and_header_only_retro_filtering(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp) / "repo"
            home = pathlib.Path(tmp) / "home"
            (root / "docs" / "postmortems").mkdir(parents=True)
            (root / ".agents" / "rules").mkdir(parents=True)
            (root / ".agents" / "skills" / "deploy-helper").mkdir(parents=True)
            (home / ".ai-memory").mkdir(parents=True)
            (home / ".claude" / "projects" / "repo" / "memory").mkdir(parents=True)

            doc_plain = root / "docs" / "architecture.md"
            doc_plain.write_text("# Architecture\n\nNormal architecture design doc about caching.\n", encoding="utf-8")
            doc_non_retro_fm = root / "docs" / "handbook.md"
            doc_non_retro_fm.write_text(
                "---\ntype: guide\n---\n# Handbook\n\nGeneral engineering handbook.\n", encoding="utf-8"
            )
            retro_by_name = root / "docs" / "retro-cache-outage.md"
            retro_by_name.write_text("# Retro Cache Outage\n\n- root cause: cache stampede\n", encoding="utf-8")
            retro_by_dir = root / "docs" / "postmortems" / "db-lock.md"
            retro_by_dir.write_text("# DB Lock\n\n- root cause: long transaction\n", encoding="utf-8")
            retro_by_fm = root / "docs" / "lesson.md"
            retro_by_fm.write_text(
                "---\ntype: postmortem\n---\n# Lesson\n\n- root cause: missing index\n", encoding="utf-8"
            )
            rule_file = root / ".agents" / "rules" / "caching.md"
            rule_file.write_text("---\ndescription: Caching rule\n---\nAlways bound caches.\n", encoding="utf-8")
            skill_file = root / ".agents" / "skills" / "deploy-helper" / "SKILL.md"
            skill_file.write_text("---\ndescription: Deploy helper\n---\nRuns deploy checks.\n", encoding="utf-8")
            bootstrap_file = home / ".ai-memory" / "BOOTSTRAP.md"
            bootstrap_file.write_text("- [fact] caching architecture notes\n", encoding="utf-8")
            mem_file = home / ".claude" / "projects" / "repo" / "memory" / "notes.md"
            mem_file.write_text("Remember caching invariants.\n", encoding="utf-8")

            tree = OrganonTree(db_path=pathlib.Path(tmp) / "syn.db", home=home, include_global_mounts=False)

            read_counts: Dict[pathlib.Path, int] = {}
            orig_read_text = pathlib.Path.read_text

            def tracked_read_text(self_path: pathlib.Path, *args, **kwargs):
                res = self_path.resolve()
                read_counts[res] = read_counts.get(res, 0) + 1
                return orig_read_text(self_path, *args, **kwargs)

            with mock.patch.object(pathlib.Path, "read_text", tracked_read_text):
                hits = tree.search("caching", root=root, limit=10)
            self.assertTrue(hits)
            for tracked_fp in (doc_plain, rule_file, skill_file, bootstrap_file, mem_file):
                self.assertEqual(
                    read_counts.get(tracked_fp.resolve(), 0),
                    1,
                    f"Expected 1 read_text for {tracked_fp.name}, got {read_counts.get(tracked_fp.resolve(), 0)}",
                )

            # Header-only retro filtering: non-retro docs must not trigger full read_text()
            read_counts.clear()
            with mock.patch.object(pathlib.Path, "read_text", tracked_read_text):
                retros = immune_mod.iter_retro_candidates(root, home=home, include_global_mounts=False)
            retro_uris = {u for u, _, _ in retros}
            self.assertEqual(
                retro_uris,
                {
                    "doc://docs/retro-cache-outage.md",
                    "doc://docs/postmortems/db-lock.md",
                    "doc://docs/lesson.md",
                },
            )
            self.assertEqual(read_counts.get(doc_plain.resolve(), 0), 0)
            self.assertEqual(read_counts.get(doc_non_retro_fm.resolve(), 0), 0)
            self.assertEqual(read_counts.get(retro_by_name.resolve(), 0), 1)
            self.assertEqual(read_counts.get(retro_by_dir.resolve(), 0), 1)
            self.assertEqual(read_counts.get(retro_by_fm.resolve(), 0), 1)

    def test_activate_batch_shares_scans_and_inspect_calls_activate_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp) / "repo"
            home = pathlib.Path(tmp) / "home"
            (root / "docs").mkdir(parents=True)
            uris: List[str] = []
            for i in range(10):
                p = root / "docs" / f"doc_{i}.md"
                p.write_text(f"# Doc {i}\n\nContent for document {i}.\n", encoding="utf-8")
                uris.append(f"doc://docs/doc_{i}.md")

            tree = OrganonTree(db_path=pathlib.Path(tmp) / "syn.db", home=home, include_global_mounts=False)

            with mock.patch.object(tree, "all_known_leaves", wraps=tree.all_known_leaves) as leaves_spy, mock.patch.object(
                tree_mod, "iter_retro_candidates", wraps=tree_mod.iter_retro_candidates
            ) as retro_spy:
                nodes, _rendered, _edges = tree.activate_batch(uris, root=root, record_hebbian=False)

            self.assertEqual(len(nodes), 10)
            self.assertEqual(leaves_spy.call_count, 1)
            self.assertEqual(retro_spy.call_count, 1)

            # GET /api/inspect must invoke tree.activate() once instead of twice
            server = OrganonUIHTTPServer(("127.0.0.1", 0), tree=tree, default_root=root)
            port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                with mock.patch.object(tree, "activate", wraps=tree.activate) as act_spy:
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.request("GET", "/api/inspect?uri=doc://docs/doc_0.md")
                    resp = conn.getresponse()
                    body = json.loads(resp.read().decode("utf-8"))
                    conn.close()
                self.assertEqual(resp.status, 200)
                self.assertEqual(body["uri"], "doc://docs/doc_0.md")
                self.assertIsNotNone(body["flow"])
                self.assertEqual(act_spy.call_count, 1)
            finally:
                server.shutdown()
                server.server_close()
                t.join(timeout=2)

    def test_innate_synapse_index_exact_parity_and_single_concept_pass_guard(self) -> None:
        leaves = [
            LeafNode(uri="doc://docs/guide.md#intro", branch="doc", title="Guide :: Intro", summary="Intro"),
            LeafNode(uri="doc://docs/guide.md#deep", branch="doc", title="Guide :: Deep", summary="Deep"),
            LeafNode(uri="doc://docs/plain.md", branch="doc", title="Plain", summary="Plain doc", tags=["alpha", "beta"]),
            LeafNode(
                uri="rule://.agents/rules/security.md",
                branch="rule",
                title="security",
                summary="Enforce authentication token validation and 性能优化 内存缓存",
                tags=["alpha", "security"],
            ),
            LeafNode(
                uri="skill://deploy-tool",
                branch="skill",
                title="deploy-tool",
                summary="Automates kubernetes deployment rollback and 性能优化 内存缓存",
                tags=["beta", "ops"],
            ),
            LeafNode(
                uri="skill://org/release.v2",
                branch="skill",
                title="org/release.v2",
                summary="Non-identifier skill name with slash and dot",
            ),
            LeafNode(uri="skill://abc", branch="skill", title="abc", summary="Short skill name under 4 chars"),
            LeafNode(uri="mcp://github-api", branch="mcp", title="github-api", summary="GitHub MCP"),
            LeafNode(uri="mcp://corp.db/v1", branch="mcp", title="corp.db/v1", summary="Non-identifier MCP"),
        ]

        idx = InnateSynapseIndex.from_leaves(leaves)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            idx.valid_uris = frozenset()  # type: ignore[misc]

        test_cases: List[Tuple[str, str, Optional[List[str]]]] = [
            (
                "doc://docs/source.md",
                (
                    "See doc://docs/plain.md, .agents/rules/security.md, docs/guide.md, "
                    "use deploy-tool and org/release.v2, call github-api and corp.db/v1, "
                    "mentions security.md and abc, plus authentication token validation 性能优化 内存缓存."
                ),
                ["alpha", "beta", "security"],
            ),
            (
                "skill://deploy-tool",
                "Self reference deploy-tool and kubernetes deployment rollback with security.md.",
                ["beta"],
            ),
            (
                "doc://docs/empty.md",
                "",
                ["alpha"],
            ),
            (
                "doc://docs/nothing.md",
                "",
                None,
            ),
        ]

        for src_uri, content, src_tags in test_cases:
            ref_edges = _reference_extract_innate_synapses(src_uri, content, leaves, source_tags=src_tags)
            idx_edges = extract_innate_synapses(src_uri, content, leaves, source_tags=src_tags, index=idx)
            ref_map = {e.target_uri: (e.kind, e.weight, e.reason) for e in ref_edges}
            idx_map = {e.target_uri: (e.kind, e.weight, e.reason) for e in idx_edges}
            self.assertEqual(idx_map, ref_map, f"Mismatch for {src_uri}")

        # Regression guard: _salient_concepts called at most once per rule/skill leaf metadata
        # across _build_static_root_data and activate_batch
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp) / "repo"
            home = pathlib.Path(tmp) / "home"
            (root / "docs").mkdir(parents=True)
            (root / ".agents" / "rules").mkdir(parents=True)
            (root / ".agents" / "skills" / "perf-skill").mkdir(parents=True)
            for i in range(6):
                (root / "docs" / f"d{i}.md").write_text(
                    f"# Doc {i}\n\nDiscusses authentication validation and deployment rollback.\n",
                    encoding="utf-8",
                )
            (root / ".agents" / "rules" / "r1.md").write_text(
                "---\ndescription: authentication validation policy\n---\nEnforce checks.\n",
                encoding="utf-8",
            )
            (root / ".agents" / "skills" / "perf-skill" / "SKILL.md").write_text(
                "---\ndescription: deployment rollback automation\n---\nAutomates rollbacks.\n",
                encoding="utf-8",
            )

            tree = OrganonTree(db_path=pathlib.Path(tmp) / "syn.db", home=home, include_global_mounts=False)
            seen_meta_calls: List[str] = []
            orig_salient = synapse_mod._salient_concepts

            def spy_salient(text: str):
                seen_meta_calls.append(text)
                return orig_salient(text)

            with mock.patch.object(synapse_mod, "_salient_concepts", side_effect=spy_salient):
                _build_static_root_data(tree, root, ("sig",))
            rule_skill_meta_calls = [t for t in seen_meta_calls if "r1.md" in t or "perf-skill" in t]
            self.assertEqual(len(rule_skill_meta_calls), 2)

            seen_meta_calls.clear()
            batch_uris = [f"doc://docs/d{i}.md" for i in range(6)]
            with mock.patch.object(synapse_mod, "_salient_concepts", side_effect=spy_salient):
                tree.activate_batch(batch_uris, root=root, record_hebbian=False)
            rule_skill_meta_calls = [t for t in seen_meta_calls if "r1.md" in t or "perf-skill" in t]
            self.assertEqual(len(rule_skill_meta_calls), 2)


if __name__ == "__main__":
    unittest.main()

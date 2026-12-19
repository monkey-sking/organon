"""Regression tests for SQLite fallback/retry, connection lifecycle, shared MetaServer synapses, and stdio RPC boundaries."""

from __future__ import annotations

import io
import json
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from organon import synapse as synapse_mod
from organon.mcp_proxy.config import ServerSpec
from organon.mcp_proxy.rpc import StdioTransport, UpstreamError
from organon.mcp_proxy.server import MetaServer, serve as proxy_serve
from organon.mcp_server import build_optional_proxy, serve_stdio
from organon.synapse import SynapseGraph
from organon.tree import OrganonTree


class _TrackingConnection:
    """Proxy around sqlite3.Connection that records close/commit/rollback calls."""

    def __init__(self, real_conn: sqlite3.Connection) -> None:
        self._real = real_conn
        self.closed = False
        self.committed = 0
        self.rolled_back = 0

    def commit(self) -> None:
        self.committed += 1
        self._real.commit()

    def rollback(self) -> None:
        self.rolled_back += 1
        self._real.rollback()

    def close(self) -> None:
        self.closed = True
        self._real.close()

    def __getattr__(self, name: str):
        return getattr(self._real, name)

    def __setattr__(self, name: str, value) -> None:
        if name in ("_real", "closed", "committed", "rolled_back"):
            object.__setattr__(self, name, value)
        else:
            setattr(self._real, name, value)


class _BrokenPipeStdout:
    """Fake stdout stream that raises BrokenPipeError on write."""

    def write(self, _data: str) -> int:
        raise BrokenPipeError("client closed pipe")

    def flush(self) -> None:
        raise BrokenPipeError("client closed pipe")


class ReliabilityBoundariesTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "repo"
        self.root.mkdir(parents=True)
        self.home = pathlib.Path(self.tmp.name) / "home"
        self.home.mkdir(parents=True)
        self.db_path = self.root / "synapses.db"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_init_schema_transient_lock_retries_without_fallback(self) -> None:
        attempts = {"count": 0}
        real_connect = sqlite3.connect

        def flaky_connect(*args, **kwargs):
            attempts["count"] += 1
            if attempts["count"] <= 2:
                raise sqlite3.OperationalError("database is locked")
            return real_connect(*args, **kwargs)

        with mock.patch("organon.synapse.sqlite3.connect", side_effect=flaky_connect), mock.patch(
            "organon.synapse.time.sleep"
        ) as mock_sleep:
            graph = SynapseGraph(db_path=self.db_path)

        self.assertFalse(graph.fallback_used)
        self.assertEqual(graph.db_path, self.db_path)
        self.assertEqual(attempts["count"], 3)
        self.assertEqual(mock_sleep.call_count, 2)

    def test_init_schema_exhausted_lock_raises_without_fallback(self) -> None:
        with mock.patch(
            "organon.synapse.sqlite3.connect",
            side_effect=sqlite3.OperationalError("database is locked"),
        ), mock.patch("organon.synapse.time.sleep") as mock_sleep:
            with self.assertRaises(sqlite3.OperationalError):
                SynapseGraph(db_path=self.db_path)

        self.assertEqual(mock_sleep.call_count, synapse_mod._LOCK_RETRY_ATTEMPTS - 1)

    def test_run_write_transient_lock_retries_without_fallback(self) -> None:
        graph = SynapseGraph(db_path=self.db_path)
        calls = {"count": 0}

        def flaky_write(conn: sqlite3.Connection) -> str:
            calls["count"] += 1
            if calls["count"] <= 2:
                raise sqlite3.OperationalError("database is locked")
            conn.execute(
                "INSERT OR REPLACE INTO kv_meta (key, value) VALUES (?, ?)",
                ("lock_test", "ok"),
            )
            return "written"

        with mock.patch("organon.synapse.time.sleep") as mock_sleep:
            res = graph._run_write(flaky_write)

        self.assertEqual(res, "written")
        self.assertEqual(calls["count"], 3)
        self.assertEqual(mock_sleep.call_count, 2)
        self.assertFalse(graph.fallback_used)
        self.assertEqual(graph.db_path, self.db_path)

    def test_run_write_exhausted_lock_raises_and_never_switches_fallback(self) -> None:
        graph = SynapseGraph(db_path=self.db_path)

        def always_locked(_conn: sqlite3.Connection) -> None:
            raise sqlite3.OperationalError("database is busy")

        with mock.patch("organon.synapse.time.sleep") as mock_sleep:
            with self.assertRaises(sqlite3.OperationalError):
                graph._run_write(always_locked)

        self.assertEqual(mock_sleep.call_count, synapse_mod._LOCK_RETRY_ATTEMPTS - 1)
        self.assertFalse(graph.fallback_used)
        self.assertEqual(graph.db_path, self.db_path)

    def test_readonly_startup_fallback_logs_to_stderr_only(self) -> None:
        ro_dir = self.root / "ro_startup"
        ro_dir.mkdir()
        ro_dir.chmod(0o555)
        fake_out = io.StringIO()
        fake_err = io.StringIO()
        try:
            with mock.patch.object(sys, "stdout", fake_out), mock.patch.object(sys, "stderr", fake_err):
                graph = SynapseGraph(db_path=ro_dir / "nested" / "synapses.db")
            self.assertTrue(graph.fallback_used)
            self.assertEqual(fake_out.getvalue(), "")
            self.assertIn("falling back", fake_err.getvalue())
        finally:
            ro_dir.chmod(0o755)

    def test_connections_closed_on_reads_writes_errors_and_prune_with_context(self) -> None:
        tracked: list[_TrackingConnection] = []
        real_connect = sqlite3.connect

        def tracking_connect(*args, **kwargs):
            wrapper = _TrackingConnection(real_connect(*args, **kwargs))
            tracked.append(wrapper)
            return wrapper

        with mock.patch("organon.synapse.sqlite3.connect", side_effect=tracking_connect):
            tree = OrganonTree(db_path=self.db_path, home=self.home)
            tree.synapses.record_activation("s1", "skill://alpha")
            tree.synapses.record_activation("s1", "rule://.agents/rules/beta.md")
            self.assertGreaterEqual(tree.synapses.count_edges(), 1)
            tree.prune_with_context(prune_orphans=True, root=None)

            # Verify rollback + close on error inside _connect
            with self.assertRaises(RuntimeError):
                with tree.synapses._connect() as conn:
                    conn.execute(
                        "INSERT OR REPLACE INTO kv_meta (key, value) VALUES (?, ?)",
                        ("should_rollback", "1"),
                    )
                    raise RuntimeError("boom")

        self.assertGreater(len(tracked), 0)
        self.assertTrue(all(c.closed for c in tracked), "every opened sqlite3.Connection must be closed")
        self.assertEqual(tracked[-1].rolled_back, 1)

        with sqlite3.connect(str(self.db_path)) as verify_conn:
            row = verify_conn.execute(
                "SELECT value FROM kv_meta WHERE key = 'should_rollback'"
            ).fetchone()
            self.assertIsNone(row)

    def test_meta_server_reuses_shared_synapse_graph(self) -> None:
        tree = OrganonTree(db_path=self.db_path, home=self.home)
        cfg = self.home / ".config" / "mcp-meta" / "servers.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text('{"servers": {"demo": {"command": "echo", "args": ["ok"]}}}', encoding="utf-8")

        proxy = build_optional_proxy(with_proxy=True, home=self.home, synapses=tree.synapses)
        self.assertIsNotNone(proxy)
        assert proxy is not None
        try:
            self.assertIs(proxy._synapses, tree.synapses)

            fake_session = mock.MagicMock()
            fake_session.call_tool.return_value = {
                "content": [{"type": "text", "text": "hello world"}],
                "isError": False,
            }
            proxy._sessions["demo"] = fake_session

            with mock.patch("organon.synapse.SynapseGraph", side_effect=AssertionError("must not instantiate")):
                res1 = proxy.tool_mcp_call_result({"server": "demo", "tool": "ping", "arguments": {}})
                res2 = proxy.tool_mcp_call_result({"server": "demo", "tool": "ping", "arguments": {}})

            self.assertFalse(res1["isError"])
            self.assertFalse(res2["isError"])
            events = tree.synapses.recent_telemetry_events(limit=10)
            self.assertEqual(len([e for e in events if e["uri"] == "mcp://demo"]), 2)
        finally:
            proxy.close()

    def test_meta_server_standalone_lazy_creates_one_synapse_graph(self) -> None:
        spec = ServerSpec(name="demo", command="echo", args=("ok",))
        proxy = MetaServer({"demo": spec})
        fake_session = mock.MagicMock()
        fake_session.call_tool.return_value = {
            "content": [{"type": "text", "text": "ok"}],
            "isError": False,
        }
        proxy._sessions["demo"] = fake_session
        created: list[SynapseGraph] = []

        def make_graph():
            g = SynapseGraph(db_path=self.db_path)
            created.append(g)
            return g

        try:
            with mock.patch("organon.synapse.SynapseGraph", side_effect=make_graph):
                proxy.tool_mcp_call_result({"server": "demo", "tool": "t1", "arguments": {}})
                proxy.tool_mcp_call_result({"server": "demo", "tool": "t2", "arguments": {}})
            self.assertEqual(len(created), 1)
        finally:
            proxy.close()

    def test_stdio_transport_broken_pipe_raises_upstream_error_and_proxy_stays_alive(self) -> None:
        # Spawn a real short-lived subprocess and kill it to trigger UpstreamError on write
        spec = ServerSpec(
            name="dead-srv",
            command=sys.executable,
            args=("-c", "import time; time.sleep(60)"),
            timeout=2.0,
        )
        transport = StdioTransport(spec)
        try:
            transport.process.kill()
            transport.process.wait(timeout=2)
            with self.assertRaises(UpstreamError) as ctx:
                transport._send({"jsonrpc": "2.0", "id": 1, "method": "ping"})
            self.assertIn("dead-srv", str(ctx.exception))
        finally:
            transport.close()
            if transport.process.stdin is not None:
                transport.process.stdin.close()
            if transport.process.stdout is not None:
                transport.process.stdout.close()

        # Also test direct BrokenPipeError and ValueError inside stdin.write while poll() is None
        fake_proc = mock.MagicMock(spec=subprocess.Popen)
        fake_proc.poll.side_effect = [None, -9, None, -9]
        fake_stdin = mock.MagicMock()
        fake_stdin.write.side_effect = [BrokenPipeError("broken pipe"), ValueError("I/O operation on closed file")]
        fake_proc.stdin = fake_stdin

        t2 = object.__new__(StdioTransport)
        t2.name = "flaky-srv"
        t2.process = fake_proc
        import threading

        t2._write_lock = threading.Lock()

        with self.assertRaises(UpstreamError) as ctx1:
            t2._send({"jsonrpc": "2.0", "id": 1, "method": "ping"})
        self.assertIn("flaky-srv", str(ctx1.exception))
        self.assertIn("-9", str(ctx1.exception))

        with self.assertRaises(UpstreamError) as ctx2:
            t2._send({"jsonrpc": "2.0", "id": 2, "method": "ping"})
        self.assertIn("flaky-srv", str(ctx2.exception))
        self.assertIn("-9", str(ctx2.exception))

        # Verify MetaServer converts UpstreamError into isError: True and stays alive
        dead_spec = ServerSpec(
            name="dead-srv",
            command=sys.executable,
            args=("-c", "import sys; sys.exit(7)"),
            timeout=2.0,
        )
        proxy = MetaServer({"dead-srv": dead_spec}, synapses=SynapseGraph(db_path=self.db_path))
        try:
            res = proxy.tool_mcp_call_result({"server": "dead-srv", "tool": "ping", "arguments": {}})
            self.assertTrue(res["isError"])
            self.assertIn("dead-srv", res["content"][0]["text"])
            # Proxy still handles subsequent requests normally
            ping_resp = proxy.handle({"jsonrpc": "2.0", "id": 99, "method": "ping"})
            self.assertEqual(ping_resp, {"jsonrpc": "2.0", "id": 99, "result": {}})
        finally:
            proxy.close()

    def test_serve_stdio_handles_malformed_args_and_internal_errors_without_exiting(self) -> None:
        tree = OrganonTree(db_path=self.db_path, home=self.home)
        requests = [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "organon_search", "arguments": {"query": "x", "limit": "not-an-int"}},
            },
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "organon_activate", "arguments": {"uri": "doc://a", "offset": "bad"}},
            },
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "organon_search", "arguments": {"query": "x", "since_days": "nan-ish"}},
            },
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "organon_prune", "arguments": {"min_weight": "bad-float"}},
            },
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "organon_tree", "arguments": "not-a-dict"},
            },
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "ping",
            },
        ]
        fake_in = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
        fake_out = io.StringIO()
        fake_err = io.StringIO()

        with mock.patch.object(sys, "stdin", fake_in), mock.patch.object(
            sys, "stdout", fake_out
        ), mock.patch.object(sys, "stderr", fake_err):
            serve_stdio(tree=tree, with_proxy=False)

        responses = [json.loads(line) for line in fake_out.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(responses), 6)
        for idx in range(5):
            self.assertEqual(responses[idx]["id"], idx + 1)
            self.assertEqual(responses[idx]["error"]["code"], -32602)
        self.assertEqual(responses[5], {"jsonrpc": "2.0", "id": 6, "result": {}})
        self.assertIn("invalid params", fake_err.getvalue())

    def test_serve_stdio_handles_internal_error_and_broken_pipe(self) -> None:
        tree = OrganonTree(db_path=self.db_path, home=self.home)
        requests = [
            {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "organon_tree", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 11, "method": "ping"},
        ]
        fake_in = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
        fake_out = io.StringIO()
        fake_err = io.StringIO()

        with mock.patch.object(tree, "overview", side_effect=RuntimeError("db exploded")), mock.patch.object(
            sys, "stdin", fake_in
        ), mock.patch.object(sys, "stdout", fake_out), mock.patch.object(sys, "stderr", fake_err):
            serve_stdio(tree=tree, with_proxy=False)

        responses = [json.loads(line) for line in fake_out.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(responses), 2)
        self.assertEqual(responses[0]["id"], 10)
        self.assertEqual(responses[0]["error"]["code"], -32603)
        self.assertEqual(responses[1], {"jsonrpc": "2.0", "id": 11, "result": {}})
        self.assertIn("internal error", fake_err.getvalue())

        # BrokenPipeError on stdout exits cleanly
        fake_in_bp = io.StringIO(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}) + "\n")
        with mock.patch.object(sys, "stdin", fake_in_bp), mock.patch.object(
            sys, "stdout", _BrokenPipeStdout()
        ):
            serve_stdio(tree=tree, with_proxy=False)

    def test_proxy_serve_handles_errors_and_broken_pipe(self) -> None:
        spec = ServerSpec(name="demo", command="echo", args=("ok",))
        requests = [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "mcp_tools", "arguments": "not-a-dict"},
            },
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/list",
            },
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "ping",
            },
        ]
        stream = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
        fake_out = io.StringIO()
        fake_err = io.StringIO()

        with mock.patch.object(MetaServer, "tools_spec", side_effect=RuntimeError("boom")), mock.patch.object(
            sys, "stdout", fake_out
        ), mock.patch.object(sys, "stderr", fake_err):
            rc = proxy_serve({"demo": spec}, stream=stream, synapses=SynapseGraph(db_path=self.db_path))

        self.assertEqual(rc, 0)
        responses = [json.loads(line) for line in fake_out.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(responses), 3)
        self.assertEqual(responses[0]["id"], 1)
        self.assertEqual(responses[0]["error"]["code"], -32602)
        self.assertEqual(responses[1]["id"], 2)
        self.assertEqual(responses[1]["error"]["code"], -32603)
        self.assertEqual(responses[2], {"jsonrpc": "2.0", "id": 3, "result": {}})
        self.assertIn("invalid params", fake_err.getvalue())
        self.assertIn("internal error", fake_err.getvalue())

        # BrokenPipeError on stdout exits cleanly with rc=0
        bp_stream = io.StringIO(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}) + "\n")
        with mock.patch.object(sys, "stdout", _BrokenPipeStdout()):
            rc_bp = proxy_serve({"demo": spec}, stream=bp_stream, synapses=SynapseGraph(db_path=self.db_path))
        self.assertEqual(rc_bp, 0)


if __name__ == "__main__":
    unittest.main()

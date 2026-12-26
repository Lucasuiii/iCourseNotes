"""Regression tests for serial stdio JSON-RPC protocol in windows-tauri/packaging/smoke_verify.py."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import textwrap
import time
import unittest

SMOKE_VERIFY_PATH = Path(__file__).resolve().parents[1] / 'windows-tauri' / 'packaging' / 'smoke_verify.py'


def _load_smoke_verify():
    spec = importlib.util.spec_from_file_location('smoke_verify', SMOKE_VERIFY_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


smoke_verify = _load_smoke_verify()


def _py_cmd(script: str) -> list[str]:
    return [sys.executable, '-u', '-c', textwrap.dedent(script)]


class WindowsSmokeProtocolTests(unittest.TestCase):
    def test_serial_ignores_notifications_handles_large_stderr_and_delays_shutdown(self) -> None:
        script = """
            import json, sys, time

            events = []
            # Write >200 KiB to stderr to ensure non-blocking draining avoids pipe deadlocks.
            sys.stderr.write(("diag-" * 16 + "\\n") * 2600)
            sys.stderr.flush()

            for raw in sys.stdin:
                req = json.loads(raw)
                method = req["method"]
                rid = req["id"]
                events.append(f"recv:{method}:{rid}")

                if method == "slow.setup":
                    # Emit notifications with no id and with null id + method, plus a blank line.
                    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "method": "progress", "params": {"pct": 10}}) + "\\n")
                    sys.stdout.write("\\n")
                    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": None, "method": "progress", "params": {"pct": 50}}) + "\\n")
                    sys.stdout.flush()
                    time.sleep(0.2)
                    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"ready": True}}) + "\\n")
                    sys.stdout.flush()
                    events.append(f"sent:{method}:{rid}")
                elif method == "rpc.shutdown":
                    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"events": events}}) + "\\n")
                    sys.stdout.flush()
                    break
                else:
                    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"ok": True}}) + "\\n")
                    sys.stdout.flush()
                    events.append(f"sent:{method}:{rid}")
        """
        reqs = [
            {'jsonrpc': '2.0', 'id': 1, 'method': 'rpc.ping'},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'slow.setup'},
        ]
        shutdown_req = {'jsonrpc': '2.0', 'id': 3, 'method': 'rpc.shutdown'}

        res, stderr_text = smoke_verify.run_rpc_sequence(
            _py_cmd(script),
            reqs,
            timeout=5.0,
            shutdown_request=shutdown_req,
        )

        self.assertEqual(set(res.keys()), {1, 2, 3})
        self.assertEqual(res[1]['result'], {'ok': True})
        self.assertEqual(res[2]['result'], {'ready': True})
        self.assertEqual(
            res[3]['result']['events'],
            [
                'recv:rpc.ping:1',
                'sent:rpc.ping:1',
                'recv:slow.setup:2',
                'sent:slow.setup:2',
                'recv:rpc.shutdown:3',
            ],
        )
        self.assertGreater(len(stderr_text), 200_000)

    def test_rejects_out_of_order_response_id(self) -> None:
        script = """
            import json, sys
            _ = sys.stdin.readline()
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"wrong": True}}) + "\\n")
            sys.stdout.flush()
        """
        with self.assertRaisesRegex(RuntimeError, r'Unexpected RPC response id=2, expected 1'):
            smoke_verify.run_rpc_sequence(
                _py_cmd(script),
                [{'jsonrpc': '2.0', 'id': 1, 'method': 'rpc.ping'}],
                timeout=3.0,
                shutdown_request={'jsonrpc': '2.0', 'id': 2, 'method': 'rpc.shutdown'},
            )

    def test_rejects_rpc_error_response(self) -> None:
        script = """
            import json, sys
            req = json.loads(sys.stdin.readline())
            sys.stdout.write(json.dumps({
                "jsonrpc": "2.0",
                "id": req["id"],
                "error": {"code": -32000, "message": "boom"},
            }) + "\\n")
            sys.stdout.flush()
        """
        with self.assertRaisesRegex(RuntimeError, r'RPC req 1 failed'):
            smoke_verify.run_rpc_sequence(
                _py_cmd(script),
                [{'jsonrpc': '2.0', 'id': 1, 'method': 'env.doctor'}],
                timeout=3.0,
                shutdown_request={'jsonrpc': '2.0', 'id': 2, 'method': 'rpc.shutdown'},
            )

    def test_rejects_early_eof_before_response(self) -> None:
        script = """
            import sys
            _ = sys.stdin.readline()
            sys.exit(0)
        """
        with self.assertRaisesRegex(RuntimeError, r'closed stdout before responding to id=1'):
            smoke_verify.run_rpc_sequence(
                _py_cmd(script),
                [{'jsonrpc': '2.0', 'id': 1, 'method': 'rpc.ping'}],
                timeout=3.0,
                shutdown_request={'jsonrpc': '2.0', 'id': 2, 'method': 'rpc.shutdown'},
            )

    def test_timeout_aborts_and_cleans_up_child(self) -> None:
        script = """
            import sys, time
            _ = sys.stdin.readline()
            time.sleep(5.0)
        """
        start = time.monotonic()
        with self.assertRaisesRegex(TimeoutError, r'timed out waiting for response id=1'):
            smoke_verify.run_rpc_sequence(
                _py_cmd(script),
                [{'jsonrpc': '2.0', 'id': 1, 'method': 'slow.hang'}],
                timeout=0.35,
                shutdown_request={'jsonrpc': '2.0', 'id': 2, 'method': 'rpc.shutdown'},
            )
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, 3.0)

    def test_does_not_send_shutdown_when_request_fails(self) -> None:
        script = """
            import json, sys
            req = json.loads(sys.stdin.readline())
            sys.stdout.write(json.dumps({
                "jsonrpc": "2.0",
                "id": req["id"],
                "error": {"code": -32000, "message": "fail"},
            }) + "\\n")
            sys.stdout.flush()
            # Record whether a second request (shutdown) was ever sent before EOF.
            extra = sys.stdin.readline()
            if extra.strip():
                sys.stderr.write("UNEXPECTED_SHUTDOWN:" + extra)
                sys.stderr.flush()
        """
        with self.assertRaises(RuntimeError) as ctx:
            smoke_verify.run_rpc_sequence(
                _py_cmd(script),
                [{'jsonrpc': '2.0', 'id': 1, 'method': 'rpc.ping'}],
                timeout=3.0,
                shutdown_request={'jsonrpc': '2.0', 'id': 2, 'method': 'rpc.shutdown'},
            )
        self.assertNotIn('UNEXPECTED_SHUTDOWN', str(ctx.exception))


if __name__ == '__main__':
    unittest.main()

import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

from windows_app import materials, rpc
from windows_app.settings import ClientError


class FakeController:
    def __init__(self, workspace: Path):
        self.workspace = workspace
        self.closed = False
        self.calls: list[tuple] = []
        self.materials = types.SimpleNamespace(
            references=lambda: {'101': [{'id': 'f1', 'path': '/tmp/a.pdf', 'digest': 'abc'}]},
            save=lambda course, files: self.calls.append(('materials.save', course, files)),
            generate=lambda ctrl, note_id, plan: self.calls.append(('materials.generate', note_id, plan)),
            restore=lambda note_id: self.calls.append(('materials.restore', note_id)),
        )

    def close(self):
        self.closed = True

    def status(self):
        return {'jobs': [], 'paused': False, 'ready': []}

    def hardware_sample(self):
        return {'gpu_util': 42, 'power_w': 115.0}

    def list_notes(self):
        return [{'id': 'n1', 'course_title': '数据结构', 'title': '图与网络流'}]

    def read_note(self, note_id):
        if note_id == 'missing':
            raise ClientError('未找到该笔记。')
        if note_id == 'boom':
            raise RuntimeError('secret-token-should-not-leak')
        return {'id': note_id, 'summary': '# Hello'}

    def display_note(self, note_id):
        return self.read_note(note_id)

    def resume(self, confirmed=None):
        if not confirmed:
            raise ClientError('SummaryReviewBlocked: 请确认')
        return {'ok': True}


class RpcServerTests(unittest.TestCase):
    def _make_server(self, tmpdir: str):
        return rpc.RpcServer(FakeController, Path(tmpdir), max_workers=4)

    def test_ping_info_and_method_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = self._make_server(tmp)
            try:
                ping = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'rpc.ping'})
                self.assertTrue(ping['result']['pong'])
                info = server.dispatch({'jsonrpc': '2.0', 'id': 2, 'method': 'rpc.info'})
                self.assertEqual(info['result']['protocol'], rpc.PROTOCOL_VERSION)
                notes = server.dispatch({'jsonrpc': '2.0', 'id': 3, 'method': 'notes.list'})
                self.assertEqual(notes['result'][0]['id'], 'n1')
            finally:
                server.close()

    def test_error_handling_and_secret_sanitization(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = self._make_server(tmp)
            try:
                unknown = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'no.such.method'})
                self.assertEqual(unknown['error']['code'], rpc.METHOD_NOT_FOUND)

                bad_req = server.dispatch({'id': 2, 'method': 'rpc.ping'})
                self.assertEqual(bad_req['error']['code'], rpc.INVALID_REQUEST)

                client_err = server.dispatch({'jsonrpc': '2.0', 'id': 3, 'method': 'notes.read', 'params': {'note_id': 'missing'}})
                self.assertEqual(client_err['error']['code'], rpc.APP_ERROR)
                self.assertEqual(client_err['error']['message'], '未找到该笔记。')

                review_err = server.dispatch({'jsonrpc': '2.0', 'id': 4, 'method': 'queue.resume'})
                self.assertEqual(review_err['error']['code'], rpc.REVIEW_BLOCKED)

                leaked = server.dispatch({'jsonrpc': '2.0', 'id': 5, 'method': 'notes.read', 'params': {'note_id': 'boom'}})
                self.assertEqual(leaked['error']['code'], rpc.APP_ERROR)
                self.assertNotIn('secret-token', json.dumps(leaked))
                self.assertEqual(leaked['error']['data']['error_type'], 'RuntimeError')
            finally:
                server.close()

    def test_concurrent_dispatch_and_stdio_framing(self):
        with tempfile.TemporaryDirectory() as tmp:
            started = threading.Event()

            class SlowController(FakeController):
                def sync_notes(self):
                    started.set()
                    time.sleep(0.15)
                    return {'synced': True}

            server = rpc.RpcServer(SlowController, Path(tmp), max_workers=4)
            lines = [
                json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'sync.notes'}),
                'not-valid-json',
                json.dumps({'jsonrpc': '2.0', 'id': 2, 'method': 'rpc.ping'}),
                json.dumps({'jsonrpc': '2.0', 'id': 3, 'method': 'rpc.shutdown'}),
            ]
            out = io.StringIO()
            server.serve(io.StringIO('\n'.join(lines) + '\n'), out)
            responses = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
            by_id = {r['id']: r for r in responses}
            self.assertEqual(by_id[None]['error']['code'], rpc.PARSE_ERROR)
            self.assertTrue(by_id[2]['result']['pong'])
            self.assertTrue(by_id[3]['result']['ok'])
            self.assertTrue(by_id[1]['result']['synced'])
            self.assertTrue(started.is_set())

    def test_preferences_and_reader_state_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = self._make_server(tmp)
            try:
                saved = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 1,
                    'method': 'ui.save_preferences',
                    'params': {'appearance': 'dark', 'accent': 'linear', 'unknown_key': 'ignored'},
                })
                self.assertEqual(saved['result']['appearance'], 'dark')
                self.assertEqual(saved['result']['accent'], 'linear')
                self.assertNotIn('unknown_key', saved['result'])

                loaded = server.dispatch({'jsonrpc': '2.0', 'id': 2, 'method': 'ui.get_preferences'})
                self.assertEqual(loaded['result']['accent'], 'linear')

                state = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 3,
                    'method': 'ui.save_reader_state',
                    'params': {'last_note': 'n1', 'positions': {'n1': {'scrollY': 120}}, 'course_order': {'2026': ['c1']}},
                })
                self.assertEqual(state['result']['last_note'], 'n1')
                self.assertEqual(state['result']['positions']['n1']['scrollY'], 120)
                self.assertEqual(state['result']['course_order']['2026'], ['c1'])
            finally:
                server.close()

    def test_materials_render_page_graceful_error_without_backends(self):
        with patch.dict(sys.modules, {'pypdfium2': None, 'PySide6': None, 'PySide6.QtCore': None, 'PySide6.QtPdf': None}):
            with self.assertRaises(ClientError) as ctx:
                materials.render_page('/nonexistent.pdf', 1)
            self.assertIn('pypdfium2', str(ctx.exception))


if __name__ == '__main__':
    unittest.main()

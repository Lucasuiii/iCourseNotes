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
                def sync_notes(self, *, share_titles=False, update_shared_titles=False):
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

    def test_schema_normalizers_and_forwarded_options(self):
        with tempfile.TemporaryDirectory() as tmp:
            class ContractController(FakeController):
                def list_notes(self):
                    return [{
                        'id': 'local:42',
                        'title': '图论',
                        'course_title': '数据结构',
                        'term_label': '2026 秋',
                        'date': '2026-12-22',
                        'review_version': 'rv1',
                        'status': 'awaiting_content_review',
                        'approved': False,
                    }]

                def hardware_sample(self):
                    return {
                        'time': 123.0,
                        'gpu_percent': 77.4,
                        'gpu_watts': 182.6,
                        'vram_used': 6.42,
                        'vram_total': 12.0,
                        'ram_used': 10.5,
                        'ram_total': 32.0,
                        'cpu_percent': 23.1,
                        'gpu_temp': 61.2,
                    }

                def attention(self):
                    return [{'id': 'a1', 'kind': 'publication', 'title': '待推送', 'detail': '第 9 讲'}]

                def summary_prompts(self):
                    return {
                        'active_profile': 'default',
                        'profiles': [{'id': 'default', 'name': '默认', 'instructions': '严谨', 'builtin': True}],
                        'course_instructions': {'101': {'course_title': '数据结构', 'instructions': '重证明'}},
                    }

                def keep_remote(self, note_id, *, remote_sha256):
                    self.calls.append(('keep_remote', note_id, remote_sha256))
                    return {'ok': True}

                def publish(self, note_id, *, overwrite_sha256=None, expected_sha256=None, email=False, dry_run=False):
                    self.calls.append(('publish', note_id, overwrite_sha256, expected_sha256, email, dry_run))
                    return {'ok': True}

                def export_markdown(self, note_id, path, *, include_annotations=True, **options):
                    self.calls.append(('export_markdown', note_id, path, include_annotations, options))

            ctrl_holder = []

            def factory(ws):
                c = ContractController(ws)
                ctrl_holder.append(c)
                return c

            server = rpc.RpcServer(factory, Path(tmp), max_workers=2)
            try:
                notes = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'notes.list'})['result']
                self.assertEqual(notes[0]['source'], 'local')
                self.assertEqual(notes[0]['lecture_date'], '2026-12-22')
                self.assertEqual(notes[0]['term'], '2026 秋')
                self.assertEqual(notes[0]['version'], 'rv1')
                self.assertEqual(notes[0]['status'], 'awaiting_review')

                hw = server.dispatch({'jsonrpc': '2.0', 'id': 2, 'method': 'hardware.sample'})['result']
                self.assertEqual(hw['gpu_util'], 77)
                self.assertEqual(hw['gpu_power_w'], 182.6)
                self.assertEqual(hw['vram_used_gb'], 6.4)
                self.assertEqual(hw['temp_c'], 61)

                att = server.dispatch({'jsonrpc': '2.0', 'id': 3, 'method': 'attention.list'})['result']
                self.assertEqual(att[0]['kind'], 'push')
                self.assertEqual(att[0]['target_section'], 'workbench')
                self.assertEqual(att[0]['target_tab'], 'sync')
                self.assertEqual(att[0]['subtitle'], '第 9 讲')

                prm = server.dispatch({'jsonrpc': '2.0', 'id': 4, 'method': 'prompts.get'})['result']
                self.assertEqual(prm['active_profile_id'], 'default')
                self.assertEqual(prm['courses']['101'], '重证明')

                status = server.dispatch({'jsonrpc': '2.0', 'id': 5, 'method': 'status.get'})['result']
                self.assertIn('ready', status)

                server.dispatch({
                    'jsonrpc': '2.0', 'id': 6, 'method': 'sync.keep_remote',
                    'params': {'note_id': 'local:42', 'remote_sha256': 'abc123'},
                })
                server.dispatch({
                    'jsonrpc': '2.0', 'id': 7, 'method': 'sync.publish',
                    'params': {'note_id': 'local:42', 'overwrite_sha256': 'abc123', 'email': True},
                })
                server.dispatch({
                    'jsonrpc': '2.0', 'id': 8, 'method': 'notes.export_markdown',
                    'params': {'note_id': 'local:42', 'path': '/tmp/out.md', 'include_annotations': False, 'transcript': True},
                })
                self.assertEqual(ctrl_holder[0].calls[0], ('keep_remote', 'local:42', 'abc123'))
                self.assertEqual(ctrl_holder[0].calls[1], ('publish', 'local:42', 'abc123', None, True, False))
                self.assertEqual(ctrl_holder[0].calls[2][3], False)
                self.assertEqual(ctrl_holder[0].calls[2][4]['transcript'], True)
            finally:
                server.close()

    def test_enrollment_strips_secret_after_saving(self):
        with tempfile.TemporaryDirectory() as tmp:
            saved = []

            class SavingController(FakeController):
                def save_settings(self, payload):
                    saved.append(payload)

            class FakeEnrollment:
                session = types.SimpleNamespace(close=lambda: None)
                def step(self, action, value=''):
                    return {'stage': 'done', 'secret': 'TOPSECRETBASE32'}

            server = rpc.RpcServer(SavingController, Path(tmp), max_workers=1)
            try:
                server._enrollment = FakeEnrollment()
                resp = server.dispatch({
                    'jsonrpc': '2.0', 'id': 1, 'method': 'enrollment.step',
                    'params': {'action': 'bind', 'value': '123456'},
                })
                self.assertTrue(resp['result']['bound'])
                self.assertNotIn('secret', resp['result'])
                self.assertNotIn('TOPSECRETBASE32', json.dumps(resp))
                self.assertEqual(saved, [{'UIS_OTP_SECRET': 'TOPSECRETBASE32'}])
            finally:
                server.close()


if __name__ == '__main__':
    unittest.main()

import io
import json
from pathlib import Path
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

from windows_app import rpc, rpc_contracts as contracts
from windows_app.settings import ClientError

if __package__:
    from .windows_rpc_support import FakeController, RpcTestCase
else:
    from windows_rpc_support import FakeController, RpcTestCase


class RpcServerTests(RpcTestCase):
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
                self.assertEqual(ctrl_holder[0].calls[1], ('publish', 'local:42', 'abc123', None, False, False))
                self.assertEqual(ctrl_holder[0].calls[2][3], False)
                self.assertEqual(ctrl_holder[0].calls[2][4]['transcript'], True)
            finally:
                server.close()

    def test_review_blocked_error_code_contract(self):
        self.assertEqual(rpc.REVIEW_BLOCKED, -32010)

    def test_normalize_helpers_prefer_term_label_over_raw_term_code(self):
        raw_term = '2025-20262'
        label = '2025-2026 春季学期'
        note = contracts.normalize_note({'id': 'n1', 'term': raw_term, 'term_label': label, 'title': '第 1 讲'})
        ready = contracts.normalize_ready_lecture({'id': 'r1', 'term': raw_term, 'term_label': label, 'title': '第 1 讲'})
        course = contracts.normalize_course({'id': '101', 'term': raw_term, 'term_label': label, 'title': '数据结构'})
        self.assertEqual(note['term'], label)
        self.assertEqual(ready['term'], label)
        self.assertEqual(course['term'], label)

    def test_rpc_server_and_controller_reject_operations_after_close(self):
        import io
        from windows_app.controller import Controller

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Pipelined requests sent alongside rpc.shutdown must drain cleanly before close().
            batched = rpc.RpcServer(FakeController, root, max_workers=2)
            reqs = [
                {'jsonrpc': '2.0', 'id': 1, 'method': 'notes.list'},
                {'jsonrpc': '2.0', 'id': 2, 'method': 'notes.list'},
                {'jsonrpc': '2.0', 'id': 3, 'method': 'rpc.shutdown'},
            ]
            out = io.StringIO()
            batched.serve(io.StringIO('\n'.join(json.dumps(r) for r in reqs) + '\n'), out)
            responses = {obj['id']: obj for obj in (json.loads(line) for line in out.getvalue().splitlines() if line.strip())}
            for rid in (1, 2, 3):
                self.assertIn('result', responses.get(rid, {}), f'Expected result for req {rid}, got {responses.get(rid)}')
            with self.assertRaises(ClientError):
                batched.controller()

            server = rpc.RpcServer(FakeController, root, max_workers=1)
            server.close()
            with self.assertRaises(ClientError):
                server.controller()

            ctrl = Controller(root)
            ctrl.close()
            with self.assertRaises(ClientError):
                with ctrl._idle_operation('settings'):
                    pass
            with self.assertRaises(ClientError):
                ctrl.approve('local:missing')

    def test_domain_errors_surface_real_messages_and_codes(self):
        from scripts.mac_otp_enrollment import EnrollmentError
        from src.ai.handouts import InvalidHandout

        with tempfile.TemporaryDirectory() as tmp:
            class ErrorController(FakeController):
                def __init__(self, ws):
                    super().__init__(ws)
                    self.materials = types.SimpleNamespace(
                        generate=self._gen,
                        references=lambda: {},
                    )

                def _gen(self, _ctrl, _note_id, _plan):
                    raise InvalidHandout('补充位置、引用或排版未通过检查，保留原文。')

                def save_summary_prompts(self, _payload):
                    raise ValueError('课程提示词不能超过 2000 个字符')

            server = rpc.RpcServer(ErrorController, Path(tmp), max_workers=2)
            try:
                # EnrollmentError on start & step
                with patch('scripts.mac_otp_enrollment.Enrollment') as mock_cls:
                    mock_cls.return_value.step.side_effect = EnrollmentError('短信验证码错误或已过期。')
                    start_res = server.dispatch({
                        'jsonrpc': '2.0',
                        'id': 1,
                        'method': 'enrollment.start',
                        'params': {'stuid': '2026001', 'password': 'secret'},
                    })
                    self.assertEqual(start_res['error']['code'], rpc.APP_ERROR)
                    self.assertEqual(start_res['error']['message'], '短信验证码错误或已过期。')
                    self.assertEqual(start_res['error']['data']['error_type'], 'EnrollmentError')

                    server._enrollment = mock_cls.return_value
                    step_res = server.dispatch({
                        'jsonrpc': '2.0',
                        'id': 2,
                        'method': 'enrollment.step',
                        'params': {'action': 'bind', 'value': '123456'},
                    })
                    self.assertEqual(step_res['error']['message'], '短信验证码错误或已过期。')
                    self.assertEqual(step_res['error']['data']['error_type'], 'EnrollmentError')

                # InvalidHandout on materials.generate
                gen_res = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 3,
                    'method': 'materials.generate',
                    'params': {'note_id': 'local:1', 'plan': {'file': {'path': 'a.pdf', 'id': '1', 'digest': 'd'}}},
                })
                self.assertEqual(gen_res['error']['code'], rpc.APP_ERROR)
                self.assertIn('补充位置', gen_res['error']['message'])
                self.assertEqual(gen_res['error']['data']['error_type'], 'InvalidHandout')

                # ValueError on prompts.save
                prm_res = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 4,
                    'method': 'prompts.save',
                    'params': {'payload': {'active_profile_id': 'default', 'profiles': [], 'courses': {'101': 'x'}}},
                })
                self.assertEqual(prm_res['error']['code'], rpc.INVALID_PARAMS)
                self.assertIn('2000', prm_res['error']['message'])
                self.assertEqual(prm_res['error']['data']['error_type'], 'ValueError')
            finally:
                server.close()

    def test_controller_close_blocks_concurrent_resume(self):
        from windows_app.controller import Controller

        with tempfile.TemporaryDirectory() as tmp:
            ctrl = Controller(Path(tmp))
            ctrl._state = {'paused': True, 'jobs': []}
            ctrl._save()
            ctrl.close()
            with self.assertRaisesRegex(ClientError, '正在关闭'):
                ctrl.resume()
            self.assertIsNone(ctrl._thread)


if __name__ == '__main__':
    unittest.main()

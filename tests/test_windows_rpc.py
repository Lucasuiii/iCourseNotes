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

from windows_app import materials, rpc, rpc_contracts as contracts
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
        with patch.dict(sys.modules, {'pypdfium2': None}):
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
                self.assertEqual(ctrl_holder[0].calls[1], ('publish', 'local:42', 'abc123', None, False, False))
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

    def test_env_doctor_and_settings_sanitize_ai_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            secret_key = 'sk-super-secret-value-12345'
            ai_cfg = {
                'primary': 'srv1',
                'services': [
                    {'id': 'srv1', 'name': 'DeepSeek', 'kind': 'deepseek', 'model': 'deepseek-chat', 'key': secret_key},
                ],
                'tasks': {
                    'summary': {'service': 'srv1', 'model': 'deepseek-reasoner'},
                    'review': {'service': 'srv1'},
                },
            }

            class SecretController(FakeController):
                def __init__(self, ws):
                    super().__init__(ws)
                    self.work = types.SimpleNamespace(load=lambda: {'values': {}, 'ai': ai_cfg})

                def settings(self):
                    return {'missing': [], 'repository': 'Lucasuiii/iCourseNotes', 'ai': ai_cfg}

            doctor_calls = []

            def fake_diag(_values, *, check_gpu=True, ai=None):
                doctor_calls.append(check_gpu)
                return {'missing': ['cuda'], 'gpu': None, 'repository': 'Lucasuiii/iCourseNotes'}

            server = rpc.RpcServer(SecretController, Path(tmp), max_workers=1)
            try:
                with patch('windows_app.settings.diagnostic', fake_diag):
                    doc = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'env.doctor'})['result']
                self.assertEqual(doctor_calls, [False])
                self.assertNotIn(secret_key, json.dumps(doc))
                self.assertNotIn('key', doc['ai']['services'][0])
                self.assertTrue(doc['ai']['services'][0]['has_key'])

                stg = server.dispatch({'jsonrpc': '2.0', 'id': 2, 'method': 'settings.get'})['result']
                self.assertNotIn(secret_key, json.dumps(stg))
                self.assertNotIn('key', stg['ai']['services'][0])
                self.assertTrue(stg['ai']['services'][0]['has_key'])
                self.assertEqual(stg['ai']['tasks']['summary']['model'], 'deepseek-reasoner')
            finally:
                server.close()

    def test_ai_tasks_model_override_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            saved_ai = []

            class RoundTripController(FakeController):
                def settings(self):
                    return {
                        'ai': {
                            'primary': 's1',
                            'services': [{'id': 's1', 'name': 'Main', 'kind': 'openai', 'model': 'gpt-4.1', 'key': 'sk-x'}],
                            'tasks': {
                                'summary': {'service': 's1', 'model': 'deepseek-reasoner'},
                                'vision': {'service': 's2', 'model': 'gemini-2.5-pro'},
                            },
                        }
                    }

                def save_settings(self, payload):
                    saved_ai.append(payload['ai_profiles'])
                    return {'ai': payload['ai_profiles']}

            server = rpc.RpcServer(RoundTripController, Path(tmp), max_workers=1)
            try:
                loaded = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'settings.get'})['result']['ai']
                # User edits another task's service without touching summary's model override.
                edited = dict(loaded, tasks={**loaded['tasks'], 'review': {'service': 's2'}})
                resp = server.dispatch({
                    'jsonrpc': '2.0', 'id': 2, 'method': 'settings.save',
                    'params': {'payload': {'ai_profiles': edited}},
                })['result']['ai']
                self.assertEqual(saved_ai[0]['tasks']['summary'], {'service': 's1', 'model': 'deepseek-reasoner'})
                self.assertEqual(saved_ai[0]['tasks']['vision'], {'service': 's2', 'model': 'gemini-2.5-pro'})
                self.assertEqual(saved_ai[0]['tasks']['review'], {'service': 's2'})
                self.assertEqual(resp['tasks']['summary']['model'], 'deepseek-reasoner')
                self.assertNotIn('routes', resp)
            finally:
                server.close()

    def test_legacy_accounts_discovery_and_migration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'ws'
            uid_reg = '0123456789abcdef0123456789abcdef'
            uid_disk = 'fedcba9876543210fedcba9876543210'
            (root / 'Accounts' / uid_disk).mkdir(parents=True)
            (root / 'accounts.json').write_text(json.dumps({uid_reg: '已编辑名称'}), encoding='utf-8')

            server = rpc.RpcServer(FakeController, root, max_workers=1)
            try:
                with patch('windows_app.rpc.default_workspace', return_value=root), \
                     patch('windows_app.rpc._discover_legacy_accounts', return_value={uid_reg: '旧名称', uid_disk: f'账号 · {uid_disk[:6]}'}):
                    res = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'accounts.list'})['result']
                by_id = {a['id']: a for a in res['accounts']}
                self.assertTrue(res['legacy_migrated'])
                self.assertEqual(by_id[uid_reg]['name'], '已编辑名称')
                self.assertIn(uid_disk, by_id)
                persisted = json.loads((root / 'accounts.json').read_text(encoding='utf-8'))
                self.assertIn(uid_disk, persisted)
            finally:
                server.close()

    def test_compare_remote_normalization(self):
        with tempfile.TemporaryDirectory() as tmp:
            class CompareController(FakeController):
                def compare_remote(self, note_id):
                    return {
                        'local': {'course_title': '数据结构', 'title': '第 8 讲', 'summary': '本地摘要', 'summary_model': 'm-local', 'figures': {'figures': [{}, {}]}},
                        'remote': {'summary': '云端', 'summary_model': 'm-remote', 'figures': [{}], 'emailed_at': '2026-12-20'},
                        'local_sha256': 'local-sha-1',
                        'remote_sha256': 'remote-sha-1',
                        'blocked': False,
                        'conflict': True,
                    }

            server = rpc.RpcServer(CompareController, Path(tmp), max_workers=1)
            try:
                cmp = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'sync.compare_remote', 'params': {'note_id': 'local:1'}})['result']
                self.assertEqual(cmp['local_sha'], 'local-sha-1')
                self.assertEqual(cmp['remote_sha'], 'remote-sha-1')
                self.assertEqual(cmp['local_figures'], 2)
                self.assertEqual(cmp['remote_figures'], 1)
                self.assertTrue(cmp['conflict'])
                self.assertNotIn('remote_emailed', cmp)
            finally:
                server.close()

    def test_note_capabilities_and_strict_status_mapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            class MixedNotesController(FakeController):
                def list_notes(self):
                    return [
                        {'id': 'local:1', 'status': 'failed', 'publishable': False, 'approved': False},
                        {'id': 'local:2', 'status': 'blocked', 'publishable': False, 'approved': False},
                        {'id': 'local:3', 'status': 'complete', 'publishable': False, 'approved': False},
                        {'id': 'local:4', 'status': 'awaiting_content_review', 'publishable': True, 'can_reprocess': True, 'review_version': 'v4'},
                        {'id': 'local:5', 'status': 'awaiting_publication', 'publishable': True, 'approved': True, 'review_version': 'v5'},
                    ]

            server = rpc.RpcServer(MixedNotesController, Path(tmp), max_workers=1)
            try:
                rows = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'notes.list'})['result']
                by_id = {r['id']: r for r in rows}
                self.assertEqual(by_id['local:1']['status'], 'failed')
                self.assertFalse(by_id['local:1']['publishable'])
                self.assertEqual(by_id['local:2']['status'], 'failed')
                self.assertEqual(by_id['local:3']['status'], 'local_only')
                self.assertFalse(by_id['local:3']['publishable'])
                self.assertEqual(by_id['local:4']['status'], 'awaiting_review')
                self.assertTrue(by_id['local:4']['can_reprocess'])
                self.assertTrue(by_id['local:4']['publishable'])
                self.assertEqual(by_id['local:5']['status'], 'approved')
                self.assertTrue(by_id['local:5']['approved'])
            finally:
                server.close()

    def test_prompts_round_trip_matches_normalize_config(self):
        from src.ai.summary_prompts import normalize_config

        with tempfile.TemporaryDirectory() as tmp:
            stored = []

            class PromptsController(FakeController):
                def summary_prompts(self):
                    return {
                        'active_profile': 'default',
                        'profiles': [{'id': 'default', 'name': '默认笔记', 'content': '', 'builtin': True}],
                        'course_instructions': {'101': {'course_title': '数据结构', 'instructions': '重证明'}},
                    }

                def save_summary_prompts(self, payload):
                    normalized = normalize_config(payload)
                    stored.append(normalized)
                    return {
                        'active_profile': normalized['active_profile'],
                        'profiles': [{'id': 'default', 'name': '默认笔记', 'content': '', 'builtin': True}, *normalized['profiles']],
                        'course_instructions': normalized['course_instructions'],
                    }

            server = rpc.RpcServer(PromptsController, Path(tmp), max_workers=1)
            try:
                ui_snap = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'prompts.get'})['result']
                ui_snap['profiles'].append({'id': 'exam', 'name': '考前速览', 'instructions': '突出定理结论'})
                ui_snap['active_profile_id'] = 'exam'
                ui_snap['courses']['103'] = '强调协议状态机'
                res = server.dispatch({'jsonrpc': '2.0', 'id': 2, 'method': 'prompts.save', 'params': {'payload': ui_snap}})
                self.assertIn('result', res)
                self.assertEqual(stored[0]['active_profile'], 'exam')
                self.assertEqual(stored[0]['profiles'], [{'id': 'exam', 'name': '考前速览', 'content': '突出定理结论'}])
                self.assertEqual(stored[0]['course_instructions']['103']['instructions'], '强调协议状态机')
                self.assertEqual(res['result']['active_profile_id'], 'exam')
            finally:
                server.close()

    def test_materials_add_computes_real_digest_and_enriches_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / 'handout.pdf'
            pdf_path.write_bytes(b'%PDF-1.4\n%%EOF\n')
            refs_db: dict[str, list[dict]] = {}

            class MatController(FakeController):
                def __init__(self, ws):
                    super().__init__(ws)
                    self.materials = types.SimpleNamespace(
                        references=lambda: {k: list(v) for k, v in refs_db.items()},
                        save=lambda course, files: refs_db.__setitem__(course, list(files)),
                        generate=lambda *_a: None,
                        restore=lambda *_a: None,
                    )

            server = rpc.RpcServer(MatController, Path(tmp), max_workers=1)
            try:
                added = server.dispatch({
                    'jsonrpc': '2.0', 'id': 1, 'method': 'materials.add',
                    'params': {'course': '101', 'path': str(pdf_path)},
                })['result']
                self.assertTrue(added['added'])
                item = added['references']['101'][0]
                self.assertEqual(item['name'], 'handout.pdf')
                self.assertEqual(item['status'], 'ok')
                self.assertEqual(len(item['digest']), 64)

                # Mutate file on disk -> status reports changed.
                pdf_path.write_bytes(b'%PDF-1.4\n%modified\n%%EOF\n')
                listed = server.dispatch({'jsonrpc': '2.0', 'id': 2, 'method': 'materials.references'})['result']
                self.assertEqual(listed['101'][0]['status'], 'changed')

                # Remove file -> status reports missing.
                pdf_path.unlink()
                listed2 = server.dispatch({'jsonrpc': '2.0', 'id': 3, 'method': 'materials.references'})['result']
                self.assertEqual(listed2['101'][0]['status'], 'missing')
            finally:
                server.close()

    def test_materials_generate_page_range_and_numbers_validation(self):
        with self.assertRaisesRegex(ClientError, '最多 24 页'):
            materials.page_numbers('1-20, 21-25, bad')

        with tempfile.TemporaryDirectory() as tmp:
            server = self._make_server(tmp)
            self.addCleanup(server.close)
            calls = server.controller().calls

            def generate(**plan):
                return server.dispatch({
                    'jsonrpc': '2.0', 'id': 1, 'method': 'materials.generate',
                    'params': {'note_id': 'n1', 'plan': plan},
                })

            self.assertIn('result', generate(page_range='1-3，2–4, 7'))
            self.assertEqual(calls[-1], ('materials.generate', 'n1', {'numbers': [1, 2, 3, 4, 7]}))
            for plan in ({'numbers': []}, {'numbers': [1, 3, 5]}, {'course': '101'}):
                self.assertIn('result', generate(**plan))
                self.assertEqual(calls[-1][2], plan)

            calls.clear()
            invalid = [{'page_range': v} for v in ('', '   ', None, 123, [1], 'abc', '0', '5-2', '1-20,21-25')]
            invalid += [{'numbers': v} for v in ('1-2', None, [True], [False], [0], [-1], ['1'], [1.5], list(range(1, 26)))]
            invalid += [{'page_range': '1-2', 'numbers': v} for v in ([], [1, 2])]
            for plan in invalid:
                with self.subTest(plan=plan):
                    self.assertEqual(generate(**plan)['error']['code'], rpc.APP_ERROR)
            self.assertEqual(calls, [])

    def test_materials_add_to_generate_end_to_end(self):
        """Exercise real Materials.generate reference/digest/model checks with enriched UI refs."""
        from windows_app.materials import Materials, destination

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf_path = root / 'lecture.pdf'
            pdf_path.write_bytes(b'%PDF-1.4\n%%EOF\n')

            class PlainStore:
                def __init__(self, store_root, _key):
                    self.root = Path(store_root)
                    self.root.mkdir(parents=True, exist_ok=True)
                    self._data: dict[str, dict] = {}

                def exists(self, name):
                    return (self.root / name).is_file()

                def read(self, name):
                    return json.loads((self.root / name).read_text(encoding='utf-8'))

                def save(self, name, payload):
                    (self.root / name).write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')

            service = {
                'id': 'srv1',
                'kind': 'openai',
                'base': 'https://api.example.com/v1',
                'model': 'm1',
                'effort': 'medium',
                'maxTokens': 4096,
                'key': 'sk-test',
            }
            base_note = {
                'id': 'local:10',
                'course_id': '101',
                'sub_id': 'sub-10',
                'title': '图论基础',
                'date': '2026-12-22',
                'summary': '# Original',
                'transcript': 'hello',
                'figures': {'figures': []},
                'summary_model': 'm0',
                'status': 'awaiting_content_review',
                'publishable': True,
            }

            class RealMatController(FakeController):
                def __init__(self, ws):
                    super().__init__(ws)
                    with patch('windows_app.materials.Store', PlainStore):
                        self.materials = Materials(ws, 'k' * 64)
                    self.work = types.SimpleNamespace(load=lambda: {
                        'ai': {'primary': 'srv1', 'services': [service], 'tasks': {'handout': {'service': 'srv1'}}}
                    })

                def read_note(self, note_id):
                    return dict(base_note, id=note_id)

                def display_note(self, note_id):
                    return self.materials.display(self.read_note(note_id))

            def fake_supplement(note, plan, _files, _turn):
                from src.ai.handouts import identity
                return dict(
                    identity(note),
                    summary='# Supplemented',
                    summary_model=plan['model'],
                    citations=plan['pages'],
                )

            server = rpc.RpcServer(RealMatController, root, max_workers=1)
            try:
                added = server.dispatch({
                    'jsonrpc': '2.0', 'id': 1, 'method': 'materials.add',
                    'params': {'course': '101', 'path': str(pdf_path)},
                })['result']
                enriched_ref = added['references']['101'][0]
                self.assertIn('name', enriched_ref)
                self.assertIn('status', enriched_ref)

                # Pass enriched UI reference straight back into materials.generate.
                plan = {
                    'course': '101',
                    'file': enriched_ref,
                    'numbers': [1],
                    'textOnly': True,
                    'api': destination(service),
                }
                with patch('windows_app.materials.extract', return_value=([{'id': enriched_ref['id'], 'number': 1, 'digest': enriched_ref['digest']}], {'page-1.txt': b'text'})), \
                     patch('windows_app.materials.supplement', side_effect=fake_supplement):
                    gen = server.dispatch({
                        'jsonrpc': '2.0', 'id': 2, 'method': 'materials.generate',
                        'params': {'note_id': 'local:10', 'plan': plan},
                    })
                self.assertIn('result', gen, f'Expected success, got: {gen}')
                self.assertTrue(gen['result']['note']['handout_edition'])
                self.assertEqual(gen['result']['note']['summary'], '# Supplemented')

                # Restore original note.
                restored = server.dispatch({
                    'jsonrpc': '2.0', 'id': 3, 'method': 'materials.restore',
                    'params': {'note_id': 'local:10'},
                })['result']['note']
                self.assertFalse(restored.get('handout_edition', False))
                self.assertEqual(restored['summary'], '# Original')
            finally:
                server.close()

    def test_prompts_real_save_config_preserves_default_profile(self):
        from src.ai import summary_prompts

        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / 'summary-prompts.json'

            class RealPromptsController(FakeController):
                def summary_prompts(self):
                    return summary_prompts.prompt_snapshot(cfg_file)

                def save_summary_prompts(self, payload):
                    summary_prompts.save_config(payload, cfg_file)
                    return summary_prompts.prompt_snapshot(cfg_file)

            server = rpc.RpcServer(RealPromptsController, Path(tmp), max_workers=1)
            try:
                initial = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'prompts.get'})['result']
                self.assertEqual(initial['profiles'][0]['id'], 'default')
                self.assertTrue(initial['profiles'][0]['builtin'])

                # Add custom profile and activate it.
                initial['profiles'].append({'id': 'exam', 'name': '考前速览', 'instructions': '突出定理'})
                initial['active_profile_id'] = 'exam'
                initial['courses']['101'] = '强调复杂度'
                saved = server.dispatch({
                    'jsonrpc': '2.0', 'id': 2, 'method': 'prompts.save',
                    'params': {'payload': initial},
                })['result']
                ids = [p['id'] for p in saved['profiles']]
                self.assertEqual(ids[0], 'default')
                self.assertIn('exam', ids)
                self.assertEqual(saved['active_profile_id'], 'exam')

                # Switch back to default while keeping custom profile.
                saved['active_profile_id'] = 'default'
                reloaded = server.dispatch({
                    'jsonrpc': '2.0', 'id': 3, 'method': 'prompts.save',
                    'params': {'payload': saved},
                })['result']
                self.assertEqual(reloaded['active_profile_id'], 'default')
                self.assertEqual([p['id'] for p in reloaded['profiles']], ['default', 'exam'])
                self.assertEqual(reloaded['courses']['101'], '强调复杂度')
            finally:
                server.close()

    def test_ai_services_full_lifecycle_all_six_kinds(self):
        """Exercise real windows_app.ai_services + src.ai.desktop_api validators across all 6 kinds."""
        from windows_app import ai_services

        with tempfile.TemporaryDirectory() as tmp:
            state = {'ai': {'primary': None, 'services': [], 'tasks': {}}}

            class RealAIController(FakeController):
                def __init__(self, ws):
                    super().__init__(ws)
                    self.work = types.SimpleNamespace(load=lambda: {'values': {}, 'ai': state['ai']})

                def settings(self):
                    return {'missing': [], 'repository': 'Lucasuiii/iCourseNotes', 'ai': ai_services.public_profiles(state['ai'])}

                def save_settings(self, payload):
                    if 'ai_profiles' in payload:
                        state['ai'] = ai_services.profiles(payload['ai_profiles'], state['ai'])
                    return {'ok': True, 'ai': ai_services.public_profiles(state['ai'])}

                def list_models(self, draft):
                    return ai_services.available_models(draft, state['ai'])

            server = rpc.RpcServer(RealAIController, Path(tmp), max_workers=1)
            try:
                all_six = [
                    {'id': 's-openai', 'name': 'OpenAI', 'kind': 'openai', 'base': 'https://api.openai.com/v1', 'model': 'gpt-4.1', 'effort': None, 'maxTokens': 8192, 'key': 'sk-openai-1'},
                    {'id': 's-anth', 'name': 'Anthropic', 'kind': 'anthropic', 'base': 'https://api.anthropic.com', 'model': 'claude-sonnet-4-20250514', 'effort': None, 'maxTokens': 16384, 'key': 'sk-anth-1'},
                    {'id': 's-ds', 'name': 'DeepSeek', 'kind': 'deepseek', 'base': 'https://api.deepseek.com/v1', 'model': 'deepseek-reasoner', 'effort': 'high', 'maxTokens': 8192, 'key': 'sk-ds-1'},
                    {'id': 's-agy', 'name': 'Antigravity', 'kind': 'antigravity', 'base': '', 'model': 'gemini-4-neon-medium', 'effort': None, 'maxTokens': 8192, 'key': ''},
                    {'id': 's-claude', 'name': 'Claude Code', 'kind': 'claude', 'base': '', 'model': 'claude-sonnet-4', 'effort': 'medium', 'maxTokens': 8192, 'key': ''},
                    {'id': 's-codex', 'name': 'Codex', 'kind': 'codex', 'base': '', 'model': 'gpt-5-codex', 'effort': 'high', 'maxTokens': 8192, 'key': ''},
                ]
                saved = server.dispatch({
                    'jsonrpc': '2.0', 'id': 1, 'method': 'settings.save',
                    'params': {'payload': {'ai_profiles': {
                        'primary': 's-ds',
                        'services': all_six,
                        'tasks': {'handout': {'service': 's-ds', 'model': 'deepseek-chat'}},
                    }}},
                })
                self.assertIn('result', saved, f'Expected save success, got: {saved}')
                ai_pub = saved['result']['ai']
                self.assertEqual(len(ai_pub['services']), 6)
                self.assertNotIn('routes', ai_pub)
                self.assertEqual(ai_pub['tasks']['handout'], {'service': 's-ds', 'model': 'deepseek-chat'})
                for svc in ai_pub['services']:
                    self.assertNotIn('key', svc)
                self.assertNotIn('sk-ds-1', json.dumps(saved))

                # settings.get, settings.save, and env.doctor MUST agree on has_key even though
                # controller.settings() returns ai_services.public_profiles() (which strips 'key').
                got = server.dispatch({'jsonrpc': '2.0', 'id': 11, 'method': 'settings.get'})['result']['ai']
                with patch('windows_app.settings.diagnostic', return_value={'missing': []}):
                    doc_initial = server.dispatch({'jsonrpc': '2.0', 'id': 12, 'method': 'env.doctor'})['result']['ai']
                for label, snapshot in (('save', ai_pub), ('get', got), ('doctor', doc_initial)):
                    by_id = {s['id']: s for s in snapshot['services']}
                    self.assertTrue(by_id['s-openai']['has_key'], f'{label} lost has_key for openai')
                    self.assertTrue(by_id['s-anth']['has_key'], f'{label} lost has_key for anthropic')
                    self.assertTrue(by_id['s-ds']['has_key'], f'{label} lost has_key for deepseek')
                    self.assertFalse(by_id['s-agy']['has_key'], f'{label} should not report key for local agy')
                    self.assertNotIn('sk-openai-1', json.dumps(snapshot))
                    self.assertNotIn('sk-ds-1', json.dumps(snapshot))

                # DeepSeek rejects 'medium' effort.
                bad_ds = [dict(s, effort='medium') if s['id'] == 's-ds' else s for s in ai_pub['services']]
                err_effort = server.dispatch({
                    'jsonrpc': '2.0', 'id': 2, 'method': 'settings.save',
                    'params': {'payload': {'ai_profiles': {**ai_pub, 'services': bad_ds}}},
                })
                self.assertIn('error', err_effort)

                # DeepSeek rejects wrong base URL.
                bad_base = [dict(s, base='https://api.deepseek.com', key='sk-ds-1') if s['id'] == 's-ds' else s for s in ai_pub['services']]
                err_base = server.dispatch({
                    'jsonrpc': '2.0', 'id': 3, 'method': 'settings.save',
                    'params': {'payload': {'ai_profiles': {**ai_pub, 'services': bad_base}}},
                })
                self.assertIn('error', err_base)

                # Rejects out-of-range maxTokens.
                bad_tok = [dict(s, maxTokens=100) if s['id'] == 's-openai' else s for s in ai_pub['services']]
                err_tok = server.dispatch({
                    'jsonrpc': '2.0', 'id': 4, 'method': 'settings.save',
                    'params': {'payload': {'ai_profiles': {**ai_pub, 'services': bad_tok}}},
                })
                self.assertIn('error', err_tok)

                # Edit without key preserves secret when kind & base unchanged.
                edited_openai = [dict(s, name='OpenAI Renamed', maxTokens=12288) if s['id'] == 's-openai' else s for s in ai_pub['services']]
                res_edit = server.dispatch({
                    'jsonrpc': '2.0', 'id': 5, 'method': 'settings.save',
                    'params': {'payload': {'ai_profiles': {**ai_pub, 'services': edited_openai}}},
                })
                self.assertIn('result', res_edit)
                stored_openai = next(s for s in state['ai']['services'] if s['id'] == 's-openai')
                self.assertEqual(stored_openai['key'], 'sk-openai-1')
                self.assertEqual(stored_openai['maxTokens'], 12288)

                # Changing base without key must fail.
                moved_openai = [dict(s, base='https://proxy.example.com/v1') if s['id'] == 's-openai' else s for s in res_edit['result']['ai']['services']]
                err_moved = server.dispatch({
                    'jsonrpc': '2.0', 'id': 6, 'method': 'settings.save',
                    'params': {'payload': {'ai_profiles': {**res_edit['result']['ai'], 'services': moved_openai}}},
                })
                self.assertIn('error', err_moved)

                # ai.list_models normalizes backend dict[str, str] into [{id, label}].
                with patch('src.ai.desktop_api.model_catalog', return_value={'deepseek-chat': 'DeepSeek Chat', 'deepseek-reasoner': 'DeepSeek Reasoner'}):
                    models = server.dispatch({
                        'jsonrpc': '2.0', 'id': 7, 'method': 'ai.list_models',
                        'params': {'service': next(s for s in ai_pub['services'] if s['id'] == 's-ds')},
                    })['result']
                self.assertEqual(models, [
                    {'id': 'deepseek-chat', 'label': 'DeepSeek Chat'},
                    {'id': 'deepseek-reasoner', 'label': 'DeepSeek Reasoner'},
                ])

                # Delete service + switch primary cleanly.
                remaining = [s for s in res_edit['result']['ai']['services'] if s['id'] != 's-codex']
                res_del = server.dispatch({
                    'jsonrpc': '2.0', 'id': 8, 'method': 'settings.save',
                    'params': {'payload': {'ai_profiles': {'primary': 's-agy', 'services': remaining, 'tasks': {'handout': {'service': 's-ds', 'model': 'deepseek-chat'}}}}},
                })
                self.assertIn('result', res_del)
                self.assertEqual(len(res_del['result']['ai']['services']), 5)
                self.assertEqual(res_del['result']['ai']['primary'], 's-agy')
                self.assertEqual(ai_services.task_service(state['ai'], 'handout')['model'], 'deepseek-chat')

                # env.doctor must also sanitize keys.
                with patch('windows_app.settings.diagnostic', return_value={'missing': []}):
                    doc = server.dispatch({'jsonrpc': '2.0', 'id': 9, 'method': 'env.doctor'})['result']
                self.assertNotIn('sk-ds-1', json.dumps(doc))
                self.assertNotIn('sk-openai-1', json.dumps(doc))
            finally:
                server.close()

    def test_materials_generate_uses_handout_task_model_override(self):
        """Verify plan.api built with tasks.handout.model override passes real Materials.generate."""
        from windows_app import ai_services
        from windows_app.materials import Materials, destination

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf_path = root / 'slides.pdf'
            pdf_path.write_bytes(b'%PDF-1.4\n%%EOF\n')

            class PlainStore:
                def __init__(self, store_root, _key):
                    self.root = Path(store_root)
                    self.root.mkdir(parents=True, exist_ok=True)
                def exists(self, name):
                    return (self.root / name).is_file()
                def read(self, name):
                    return json.loads((self.root / name).read_text(encoding='utf-8'))
                def save(self, name, payload):
                    (self.root / name).write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')

            ai_cfg = {
                'primary': 'srv1',
                'services': [{
                    'id': 'srv1',
                    'name': 'DeepSeek',
                    'kind': 'deepseek',
                    'base': 'https://api.deepseek.com/v1',
                    'model': 'deepseek-reasoner',
                    'effort': 'high',
                    'maxTokens': 8192,
                    'key': 'sk-test',
                }],
                'tasks': {'handout': {'service': 'srv1', 'model': 'deepseek-chat'}},
            }
            base_note = {
                'id': 'local:22',
                'course_id': '101',
                'sub_id': 'sub-22',
                'title': '图论',
                'date': '2026-12-22',
                'summary': '# Orig',
                'transcript': 'text',
                'figures': {'figures': []},
                'summary_model': 'm0',
                'status': 'awaiting_content_review',
                'publishable': True,
            }

            class OverrideController(FakeController):
                def __init__(self, ws):
                    super().__init__(ws)
                    with patch('windows_app.materials.Store', PlainStore):
                        self.materials = Materials(ws, 'k' * 64)
                    self.work = types.SimpleNamespace(load=lambda: {'ai': ai_cfg})
                def read_note(self, note_id):
                    return dict(base_note, id=note_id)
                def display_note(self, note_id):
                    return self.materials.display(self.read_note(note_id))

            used_models = []
            def fake_supplement(note, plan, _files, _turn):
                from src.ai.handouts import identity
                used_models.append(plan['model'])
                return dict(identity(note), summary='# With Override', summary_model=plan['model'], citations=plan['pages'])

            server = rpc.RpcServer(OverrideController, root, max_workers=1)
            try:
                added = server.dispatch({
                    'jsonrpc': '2.0', 'id': 1, 'method': 'materials.add',
                    'params': {'course': '101', 'path': str(pdf_path)},
                })['result']
                ref = added['references']['101'][0]
                # Same shape produced by frontend resolveHandoutDestination(ai).
                handout_api = {
                    'id': 'srv1',
                    'kind': 'deepseek',
                    'base': 'https://api.deepseek.com/v1',
                    'model': 'deepseek-chat',
                    'effort': 'high',
                }
                self.assertEqual(handout_api, destination(ai_services.task_service(ai_cfg, 'handout')))
                with patch('windows_app.materials.extract', return_value=([{'id': ref['id'], 'number': 1, 'digest': ref['digest']}], {'page-1.txt': b't'})), \
                     patch('windows_app.materials.supplement', side_effect=fake_supplement):
                    gen = server.dispatch({
                        'jsonrpc': '2.0', 'id': 2, 'method': 'materials.generate',
                        'params': {'note_id': 'local:22', 'plan': {'course': '101', 'file': ref, 'numbers': [1], 'textOnly': True, 'api': handout_api}},
                    })
                self.assertIn('result', gen, f'Expected success, got: {gen}')
                self.assertEqual(used_models, ['deepseek-chat'])
                self.assertEqual(gen['result']['note']['summary_model'], 'deepseek-chat')
            finally:
                server.close()

    def test_cuda_setup_status_tiers_and_unified_pip_guard(self):
        from windows_app import cuda_setup

        def fake_probe(values):
            return lambda _site, **_kw: values

        with patch('windows_app.cuda_setup.ensure_managed_paths'), \
             patch('windows_app.cuda_setup._probe_environment_subprocess', side_effect=fake_probe({
                 'torch_version': None, 'cuda_version': None, 'qwen_asr_version': None, 'gpu_name': None, 'gpu_error': None,
             })):
            st = cuda_setup.cuda_status(check_gpu=False)
            self.assertEqual(st['state'], 'not_installed')
            self.assertFalse(st['deps_installed'])
            self.assertFalse(st['cuda_build'])
            self.assertFalse(st['gpu_available'])

        with patch('windows_app.cuda_setup.ensure_managed_paths'), \
             patch('windows_app.cuda_setup._probe_environment_subprocess', side_effect=fake_probe({
                 'torch_version': '2.11.0', 'cuda_version': None, 'qwen_asr_version': '0.0.6', 'gpu_name': None, 'gpu_error': None,
             })):
            st = cuda_setup.cuda_status(check_gpu=False)
            self.assertEqual(st['state'], 'cpu_torch_mismatch')
            self.assertFalse(st['cuda_build'])

        # Strict version check: cu126 or qwen-asr 0.0.1 MUST NOT be treated as ready even if GPU is present.
        with patch('windows_app.cuda_setup.ensure_managed_paths'), \
             patch('windows_app.cuda_setup._probe_environment_subprocess', side_effect=fake_probe({
                 'torch_version': '2.11.0+cu126', 'cuda_version': '12.6', 'qwen_asr_version': '0.0.1', 'gpu_name': 'RTX 4090', 'gpu_error': None,
             })):
            st = cuda_setup.cuda_status(check_gpu=True)
            self.assertEqual(st['state'], 'incomplete')
            self.assertFalse(st['deps_installed'])
            self.assertFalse(st['cuda_build'])
            self.assertFalse(st['gpu_available'])
            self.assertIn('12.6', st['message'])
            self.assertIn('0.0.1', st['message'])

        with patch('windows_app.cuda_setup.ensure_managed_paths'), \
             patch('windows_app.cuda_setup._probe_environment_subprocess', side_effect=fake_probe({
                 'torch_version': '2.11.0+cu128', 'cuda_version': '12.8', 'qwen_asr_version': '0.0.6', 'gpu_name': None, 'gpu_error': 'no gpu',
             })):
            st = cuda_setup.cuda_status(check_gpu=True)
            self.assertEqual(st['state'], 'cuda_build_no_gpu')
            self.assertTrue(st['deps_installed'])
            self.assertTrue(st['cuda_build'])
            self.assertFalse(st['gpu_available'])

        with patch('windows_app.cuda_setup.ensure_managed_paths'), \
             patch('windows_app.cuda_setup._probe_environment_subprocess', side_effect=fake_probe({
                 'torch_version': '2.11.0+cu128', 'cuda_version': '12.8', 'qwen_asr_version': '0.0.6', 'gpu_name': 'RTX 4090', 'gpu_error': None,
             })):
            st = cuda_setup.cuda_status(check_gpu=True)
            self.assertEqual(st['state'], 'ready')
            self.assertTrue(st['gpu_available'])
            self.assertEqual(st['gpu_name'], 'RTX 4090')

    def test_cuda_setup_repair_failure_preserves_existing_env_and_locks(self):
        from windows_app import cuda_setup

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'app'
            site = root / 'cuda-site'
            cache = root / 'pip-cache'
            site.mkdir(parents=True)
            sentinel = site / 'existing-torch.txt'
            sentinel.write_text('keep-me', encoding='utf-8')
            calls = []

            # 1. Network failure during repair=True MUST leave existing cuda-site untouched.
            def fake_fail(cmd, **_kwargs):
                calls.append(cmd)
                return types.SimpleNamespace(returncode=1, stdout='', stderr='network down')

            with patch('windows_app.cuda_setup.app_data_root', return_value=root), \
                 patch('windows_app.cuda_setup.cuda_site_dir', return_value=site), \
                 patch('windows_app.cuda_setup.pip_cache_dir', return_value=cache), \
                 patch('windows_app.cuda_setup.time.sleep'):
                with self.assertRaises(ClientError) as ctx:
                    cuda_setup.install_cuda(mirror='cn', repair=True, runner=fake_fail)
            self.assertIn('原有环境已保留', str(ctx.exception))
            self.assertEqual(sentinel.read_text(encoding='utf-8'), 'keep-me')
            self.assertEqual(list(root.glob('cuda-site.staging-*')), [])
            pip_cmd = calls[0]
            self.assertIn('torch==2.11.0+cu128', pip_cmd)
            self.assertIn('https://download.pytorch.org/whl/cu128', pip_cmd)
            self.assertIn('https://pypi.tuna.tsinghua.edu.cn/simple', pip_cmd)
            self.assertIn('-c', pip_cmd)
            self.assertIn('only-if-needed', pip_cmd)

            # 2. CPU torch returned by subprocess probe MUST be rejected without replacing old env.
            def fake_cpu(cmd, **_kwargs):
                if '-m' in cmd and 'pip' in cmd:
                    return types.SimpleNamespace(returncode=0, stdout='', stderr='')
                return types.SimpleNamespace(
                    returncode=0,
                    stdout=json.dumps({
                        'torch_version': '2.11.0',
                        'cuda_version': None,
                        'torch_from_staging': True,
                        'qwen_asr_version': '0.0.6',
                        'qwen_from_staging': True,
                        'qwen_import_ok': True,
                        'error': None,
                    }),
                    stderr='',
                )

            with patch('windows_app.cuda_setup.app_data_root', return_value=root), \
                 patch('windows_app.cuda_setup.cuda_site_dir', return_value=site), \
                 patch('windows_app.cuda_setup.pip_cache_dir', return_value=cache):
                with self.assertRaises(ClientError) as ctx:
                    cuda_setup.install_cuda(mirror='cn', repair=True, runner=fake_cpu)
            self.assertIn('CPU', str(ctx.exception))
            self.assertEqual(sentinel.read_text(encoding='utf-8'), 'keep-me')

            # 3. Simulated Windows PermissionError during swap MUST preserve old env.
            def fake_ok(cmd, **_kwargs):
                if '-m' in cmd and 'pip' in cmd:
                    return types.SimpleNamespace(returncode=0, stdout='', stderr='')
                return types.SimpleNamespace(
                    returncode=0,
                    stdout=json.dumps({
                        'torch_version': '2.11.0+cu128',
                        'cuda_version': '12.8',
                        'torch_from_staging': True,
                        'qwen_asr_version': '0.0.6',
                        'qwen_from_staging': True,
                        'qwen_import_ok': True,
                        'gpu_name': 'RTX 4090',
                        'gpu_error': None,
                        'error': None,
                    }),
                    stderr='',
                )

            with patch('windows_app.cuda_setup.app_data_root', return_value=root), \
                 patch('windows_app.cuda_setup.cuda_site_dir', return_value=site), \
                 patch('windows_app.cuda_setup.pip_cache_dir', return_value=cache), \
                 patch('windows_app.cuda_setup.os.replace', side_effect=PermissionError('file locked')):
                with self.assertRaises(ClientError) as ctx:
                    cuda_setup.install_cuda(mirror='cn', repair=True, runner=fake_ok)
            self.assertIn('被占用', str(ctx.exception))
            self.assertEqual(sentinel.read_text(encoding='utf-8'), 'keep-me')
            self.assertEqual(list(root.glob('cuda-site.staging-*')), [])

            # 4. Active lock file from another alive PID rejects overlapping install.
            lock_path = root / 'cuda-setup.lock'
            import os
            lock_path.write_text(str(os.getpid()), encoding='ascii')
            try:
                with patch('windows_app.cuda_setup.app_data_root', return_value=root), \
                     patch('windows_app.cuda_setup.cuda_site_dir', return_value=site), \
                     patch('windows_app.cuda_setup.pip_cache_dir', return_value=cache):
                    with self.assertRaises(ClientError) as ctx:
                        cuda_setup.install_cuda(mirror='cn', repair=False, runner=fake_ok)
                self.assertIn('正在安装', str(ctx.exception))
            finally:
                lock_path.unlink(missing_ok=True)

            # 5. Successful swap replaces old env cleanly.
            with patch('windows_app.cuda_setup.app_data_root', return_value=root), \
                 patch('windows_app.cuda_setup.cuda_site_dir', return_value=site), \
                 patch('windows_app.cuda_setup.pip_cache_dir', return_value=cache):
                res = cuda_setup.install_cuda(mirror='cn', repair=True, runner=fake_ok)
            self.assertEqual(res['state'], 'ready')
            self.assertFalse(sentinel.exists())

    def test_plan_export_paths_protects_existing_files_and_reserved_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            # Pre-existing PDF matching the first note's name.
            (out_dir / '2026-12-24 · 数据结构 · 第 1 讲.pdf').write_bytes(b'%PDF-existing')
            server = rpc.RpcServer(FakeController, out_dir, max_workers=1)
            try:
                res = server.dispatch({
                    'jsonrpc': '2.0', 'id': 1, 'method': 'notes.plan_export_paths',
                    'params': {
                        'directory': str(out_dir),
                        'suffix': '.pdf',
                        'notes': [
                            {'date': '2026-12-24', 'course_title': '数据结构', 'title': '第 1 讲'},
                            {'date': '2026-12-24', 'course_title': '数据结构', 'title': '第 1 讲'},
                            {'title': 'CON'},
                        ],
                    },
                })['result']
                names = [Path(p).name for p in res['paths']]
                self.assertEqual(names[0], '2026-12-24 · 数据结构 · 第 1 讲 (2).pdf')
                self.assertEqual(names[1], '2026-12-24 · 数据结构 · 第 1 讲 (3).pdf')
                self.assertEqual(names[2], '_CON.pdf')
            finally:
                server.close()

    def test_env_doctor_preserves_subscription_and_settings_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            class SubController(FakeController):
                def __init__(self, ws):
                    super().__init__(ws)
                    self.work = types.SimpleNamespace(load=lambda: {
                        'values': {'GITHUB_REPOSITORY': 'owner/notes', 'COURSE_IDS': '101,102'},
                        'local_course_mode': 'custom',
                        'cloud_courses': {'owner/notes': '101'},
                        'ai': {'primary': 's1', 'services': [{'id': 's1', 'name': 'DS', 'kind': 'deepseek', 'model': 'deepseek-chat', 'key': 'sk-1'}], 'tasks': {}},
                    })

            def fake_diag(_values, *, check_gpu=True, ai=None):
                self.assertFalse(check_gpu)
                return {'missing': [], 'gpu': None, 'repository': 'owner/notes', 'course_ids': '101,102'}

            fake_cuda = {'state': 'not_installed', 'deps_installed': False, 'cuda_build': False, 'gpu_available': False, 'site_dir': '/tmp', 'message': 'none'}
            server = rpc.RpcServer(SubController, Path(tmp), max_workers=1)
            try:
                with patch('windows_app.settings.diagnostic', fake_diag), \
                     patch('windows_app.cuda_setup.cuda_status', return_value=fake_cuda):
                    doc = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'env.doctor'})['result']
                self.assertEqual(doc['local_course_mode'], 'custom')
                self.assertEqual(doc['cloud_courses'], '101')
                self.assertEqual(doc['course_ids'], '101,102')
                self.assertTrue(doc['ai']['services'][0]['has_key'])
                self.assertNotIn('key', doc['ai']['services'][0])
                self.assertEqual(doc['cuda_env']['state'], 'not_installed')
                self.assertIn('ffmpeg_path', doc)
            finally:
                server.close()

    def test_cuda_staging_verification_real_subprocess_isolation(self):
        """Real subprocess + real SITECUSTOMIZE_CODE regression tests (never mocks verification)."""
        import importlib.util
        import os
        import subprocess as real_subprocess
        from windows_app import cuda_setup

        stage_path = Path(__file__).resolve().parents[1] / 'windows-tauri' / 'packaging' / 'stage_tauri.py'
        spec = importlib.util.spec_from_file_location('stage_tauri_mod', stage_path)
        stage_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(stage_mod)

        def write_synth_site(target: Path, *, marker: str, torch_ver: str = '2.11.0+cu128', cuda_ver: str = '12.8', qwen_ver: str = '0.0.6', qwen_broken: bool = False):
            target.mkdir(parents=True, exist_ok=True)
            (target / marker).write_text(marker, encoding='utf-8')
            torch_dir = target / 'torch'
            torch_dir.mkdir(exist_ok=True)
            (torch_dir / '__init__.py').write_text(
                f'import types\n__version__ = {torch_ver!r}\nversion = types.SimpleNamespace(cuda={cuda_ver!r})\n',
                encoding='utf-8',
            )
            qwen_dir = target / 'qwen_asr'
            qwen_dir.mkdir(exist_ok=True)
            if qwen_broken:
                (qwen_dir / '__init__.py').write_text('raise RuntimeError("corrupt qwen_asr module")\n', encoding='utf-8')
            else:
                (qwen_dir / '__init__.py').write_text(f'__version__ = {qwen_ver!r}\n', encoding='utf-8')
            dist_dir = target / f'qwen_asr-{qwen_ver}.dist-info'
            dist_dir.mkdir(exist_ok=True)
            (dist_dir / 'METADATA').write_text(
                f'Metadata-Version: 2.1\nName: qwen-asr\nVersion: {qwen_ver}\n',
                encoding='utf-8',
            )

        with tempfile.TemporaryDirectory() as tmp:
            local_appdata = Path(tmp) / 'localappdata'
            root = local_appdata / 'iCourseNotes'
            site = root / 'cuda-site'
            cache = root / 'pip-cache'
            bootstrap = Path(tmp) / 'site_bootstrap'
            bootstrap.mkdir(parents=True)
            # Write the exact SITECUSTOMIZE_CODE shipped in the Windows installer.
            (bootstrap / 'sitecustomize.py').write_text(stage_mod.SITECUSTOMIZE_CODE, encoding='utf-8')
            write_synth_site(site, marker='old-env-marker.txt')

            def make_runner(populate_staging):
                def runner(cmd, **kwargs):
                    if '-m' in cmd and 'pip' in cmd:
                        target_idx = cmd.index('--target') + 1
                        populate_staging(Path(cmd[target_idx]))
                        return types.SimpleNamespace(returncode=0, stdout='', stderr='')
                    env = dict(kwargs.pop('env', None) or os.environ)
                    env['LOCALAPPDATA'] = str(local_appdata)
                    existing_pp = env.get('PYTHONPATH', '')
                    env['PYTHONPATH'] = str(bootstrap) + (os.pathsep + existing_pp if existing_pp else '')
                    return real_subprocess.run(cmd, env=env, **kwargs)
                return runner

            # 1. Empty staging MUST fail even though sitecustomize.py auto-mounts valid old cuda-site.
            with patch('windows_app.cuda_setup.app_data_root', return_value=root), \
                 patch('windows_app.cuda_setup.cuda_site_dir', return_value=site), \
                 patch('windows_app.cuda_setup.pip_cache_dir', return_value=cache):
                with self.assertRaises(ClientError):
                    cuda_setup.install_cuda(mirror='cn', repair=True, runner=make_runner(lambda _s: None))
            self.assertTrue((site / 'old-env-marker.txt').is_file())
            self.assertEqual(list(root.glob('cuda-site.staging-*')), [])
            self.assertEqual(list(root.glob('cuda-site.backup-*')), [])

            # 2. Valid metadata + broken qwen_asr module MUST fail and preserve old cuda-site.
            with patch('windows_app.cuda_setup.app_data_root', return_value=root), \
                 patch('windows_app.cuda_setup.cuda_site_dir', return_value=site), \
                 patch('windows_app.cuda_setup.pip_cache_dir', return_value=cache):
                with self.assertRaises(ClientError) as ctx:
                    cuda_setup.install_cuda(
                        mirror='cn',
                        repair=True,
                        runner=make_runner(lambda s: write_synth_site(s, marker='bad-new.txt', qwen_broken=True)),
                    )
            self.assertIn('qwen_asr', str(ctx.exception))
            self.assertTrue((site / 'old-env-marker.txt').is_file())
            self.assertFalse((site / 'bad-new.txt').exists())

            # 3. Valid staging, second os.replace fails -> rollback restores old cuda-site.
            real_replace = cuda_setup.os.replace
            replace_calls = []

            def fail_second_replace(src, dst):
                if 'cuda-site' not in str(dst):
                    return real_replace(src, dst)
                replace_calls.append((src, dst))
                if len(replace_calls) == 2:
                    raise OSError('disk busy on second move')
                return real_replace(src, dst)

            with patch('windows_app.cuda_setup.app_data_root', return_value=root), \
                 patch('windows_app.cuda_setup.cuda_site_dir', return_value=site), \
                 patch('windows_app.cuda_setup.pip_cache_dir', return_value=cache), \
                 patch('windows_app.cuda_setup.os.replace', side_effect=fail_second_replace):
                with self.assertRaises(ClientError) as ctx:
                    cuda_setup.install_cuda(
                        mirror='cn',
                        repair=True,
                        runner=make_runner(lambda s: write_synth_site(s, marker='rollback-new.txt')),
                    )
            self.assertIn('回滚', str(ctx.exception))
            self.assertTrue((site / 'old-env-marker.txt').is_file())
            self.assertEqual(list(root.glob('cuda-site.backup-*')), [])

            # 4. Both second os.replace AND rollback fail -> backup preserved & path reported!
            rb_calls = []

            def fail_swap_and_rollback(src, dst):
                if 'cuda-site' not in str(dst):
                    return real_replace(src, dst)
                rb_calls.append((str(src), str(dst)))
                if len(rb_calls) >= 2:
                    raise OSError('simulated rollback error')
                return real_replace(src, dst)

            with patch('windows_app.cuda_setup.app_data_root', return_value=root), \
                 patch('windows_app.cuda_setup.cuda_site_dir', return_value=site), \
                 patch('windows_app.cuda_setup.pip_cache_dir', return_value=cache), \
                 patch('windows_app.cuda_setup.os.replace', side_effect=fail_swap_and_rollback):
                with self.assertRaises(ClientError) as ctx:
                    cuda_setup.install_cuda(
                        mirror='cn',
                        repair=True,
                        runner=make_runner(lambda s: write_synth_site(s, marker='rb-fail-new.txt')),
                    )
            backups = list(root.glob('cuda-site.backup-*'))
            self.assertEqual(len(backups), 1)
            self.assertIn(str(backups[0]), str(ctx.exception))
            self.assertTrue((backups[0] / 'old-env-marker.txt').is_file())
            # Restore manually for test 5.
            real_replace(backups[0], site)

            # 5. Valid staging install succeeds cleanly without requiring a GPU.
            with patch('windows_app.cuda_setup.app_data_root', return_value=root), \
                 patch('windows_app.cuda_setup.cuda_site_dir', return_value=site), \
                 patch('windows_app.cuda_setup.pip_cache_dir', return_value=cache):
                res = cuda_setup.install_cuda(
                    mirror='cn',
                    repair=True,
                    runner=make_runner(lambda s: write_synth_site(s, marker='new-env-marker.txt')),
                )
            self.assertTrue((site / 'new-env-marker.txt').is_file())
            self.assertFalse((site / 'old-env-marker.txt').exists())
            self.assertEqual(list(root.glob('cuda-site.backup-*')), [])
            self.assertEqual(list(root.glob('cuda-site.staging-*')), [])
            self.assertTrue(res['deps_installed'])
            self.assertTrue(res['cuda_build'])
            self.assertEqual(res['state'], 'cuda_build_no_gpu')

    def test_export_payload_and_merge_pdf_rpc_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            class ExportController(FakeController):
                def display_note(self, note_id):
                    return {
                        'id': note_id,
                        'course_title': '数据结构',
                        'title': '第 1 讲',
                        'date': '2026-12-24',
                        'summary': '正文内容 [图 1]\n\n讲义补充',
                        'transcript': '转录片段',
                        'figures': {'figures': [{'id': 'f1', 'caption': '图'}]},
                    }

                def read_note(self, note_id):
                    return {
                        'id': note_id,
                        'course_title': '数据结构',
                        'title': '第 1 讲',
                        'date': '2026-12-24',
                        'summary': '正文内容 [图 1]',
                        'transcript': '转录片段',
                        'figures': {'figures': [{'id': 'f1', 'caption': '图'}]},
                    }

                def annotations_for_note(self, note_id, _note):
                    return [{'id': 'a1', 'note_id': note_id, 'text': '重点标记'}]

            server = rpc.RpcServer(ExportController, root, max_workers=1)
            try:
                full = server.dispatch({
                    'jsonrpc': '2.0', 'id': 1, 'method': 'notes.export_payload',
                    'params': {'note_id': 'local:1', 'handouts': True, 'images': True, 'transcript': True, 'include_annotations': True},
                })['result']
                self.assertIn('讲义补充', full['note']['summary'])
                self.assertEqual(full['note']['transcript'], '转录片段')
                self.assertEqual(len(full['note']['figures']['figures']), 1)
                self.assertEqual(len(full['annotations']), 1)

                clean = server.dispatch({
                    'jsonrpc': '2.0', 'id': 2, 'method': 'notes.export_payload',
                    'params': {'note_id': 'local:1', 'handouts': False, 'images': False, 'transcript': False, 'include_annotations': False},
                })['result']
                self.assertNotIn('讲义补充', clean['note']['summary'])
                self.assertNotIn('transcript', clean['note'])
                self.assertEqual(clean['note']['figures'], {'figures': []})
                self.assertEqual(clean['annotations'], [])

                # Create two tiny valid PDFs and merge via RPC dict-item shape.
                from pypdf import PdfReader, PdfWriter
                p1, p2, merged = root / 'a.pdf', root / 'b.pdf', root / 'merged.pdf'
                for p in (p1, p2):
                    w = PdfWriter()
                    w.add_blank_page(width=200, height=200)
                    w.write(str(p))

                res = server.dispatch({
                    'jsonrpc': '2.0', 'id': 3, 'method': 'notes.merge_pdf',
                    'params': {
                        'items': [
                            {'note': {'title': '第一讲', 'date': '2026-12-20'}, 'path': str(p1)},
                            {'note': {'title': '第二讲', 'date': '2026-12-22'}, 'path': str(p2)},
                        ],
                        'output_path': str(merged),
                    },
                })
                self.assertIn('result', res, f'Expected merge success, got: {res}')
                reader = PdfReader(str(merged))
                self.assertEqual(len(reader.pages), 2)
                self.assertEqual(len(reader.outline), 2)
            finally:
                server.close()


class RealControllerRpcContractTests(unittest.TestCase):
    """End-to-end RPC contract tests backed by a real Controller (no FakeController)."""

    def test_real_controller_scan_enqueue_and_all_job_statuses_contract(self):
        from scripts.local_history.storage import Store
        from windows_app.controller import Controller

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctrl = Controller(root)
            server = rpc.RpcServer(lambda _ws: ctrl, root, max_workers=2)
            try:
                scan_rows = [
                    {
                        'id': '2001',
                        'sub_id': '2001',
                        'course_id': '101',
                        'date': '2026-12-24',
                        'title': '图与网络流',
                        'course_title': '数据结构',
                    },
                    {
                        'id': '2002',
                        'sub_id': '2002',
                        'course_id': '102',
                        'date': '2026-12-23',
                        'title': '虚拟内存',
                        'course_title': '操作系统',
                    },
                ]
                with patch.object(ctrl, '_request', return_value=scan_rows):
                    scan_res = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'queue.scan'})['result']
                self.assertEqual(scan_res['found'][0]['lecture_date'], '2026-12-24')
                self.assertEqual(scan_res['found'][0]['date'], '2026-12-24')
                self.assertIn('2026', scan_res['found'][0]['term'])
                self.assertTrue(scan_res['last_scan'])

                # Verify status.get before any sync reports unknown sync_state.
                before = server.dispatch({'jsonrpc': '2.0', 'id': 2, 'method': 'status.get'})['result']
                self.assertEqual(len(before['ready']), 2)
                self.assertEqual(before['ready'][0]['lecture_date'], '2026-12-24')
                self.assertEqual(before['sync_state'], 'unknown')
                self.assertIsNone(before['sync_local_sha'])
                self.assertIsNone(before['sync_remote_sha'])

                # Seed jobs covering all real backend statuses + real progress snapshots.
                now = time.time()
                ctrl._state['paused'] = True
                ctrl._state['jobs'] = [
                    {'id': '1', 'kind': 'campus', 'course_id': '101', 'sub_id': '1', 'course_title': '数据结构', 'title': '排队课', 'date': '2026-12-20', 'status': 'queued'},
                    {'id': '2', 'kind': 'campus', 'course_id': '101', 'sub_id': '2', 'course_title': '数据结构', 'title': '识别课', 'date': '2026-12-21', 'status': 'running', 'attempt_started_at': now - 310.2},
                    {'id': '3', 'kind': 'campus', 'course_id': '101', 'sub_id': '3', 'course_title': '数据结构', 'title': '暂停课', 'date': '2026-12-22', 'status': 'paused', 'attempt_started_at': now - 120, 'attempt_finished_at': now - 60},
                    {'id': '4', 'kind': 'campus', 'course_id': '101', 'sub_id': '4', 'course_title': '数据结构', 'title': '阻塞课', 'date': '2026-12-22', 'status': 'blocked', 'error': '云端课堂任务正在运行。'},
                    {'id': '5', 'kind': 'campus', 'course_id': '101', 'sub_id': '5', 'course_title': '数据结构', 'title': '失败课', 'date': '2026-12-22', 'status': 'failed', 'error': 'SummaryReviewBlocked: 请确认'},
                    {'id': '6', 'kind': 'campus', 'course_id': '101', 'sub_id': '6', 'course_title': '数据结构', 'title': '待审核课', 'date': '2026-12-23', 'status': 'awaiting_content_review'},
                    {'id': '7', 'kind': 'campus', 'course_id': '101', 'sub_id': '7', 'course_title': '数据结构', 'title': '待推送课', 'date': '2026-12-23', 'status': 'awaiting_publication'},
                    {'id': '8', 'kind': 'file', 'course_title': '本机导入', 'title': '录音.mp3', 'date': '2026-12-24', 'status': 'complete', 'attempt_started_at': now - 90, 'attempt_finished_at': now - 10},
                    {'id': '9', 'kind': 'campus', 'course_id': '101', 'sub_id': '9', 'course_title': '数据结构', 'title': '已发布课', 'date': '2026-12-19', 'status': 'published'},
                    {'id': '10', 'kind': 'campus', 'course_id': '101', 'sub_id': '10', 'course_title': '数据结构', 'title': '保留云端课', 'date': '2026-12-18', 'status': 'superseded'},
                    {'id': '11', 'kind': 'campus', 'course_id': '101', 'sub_id': '11', 'course_title': '数据结构', 'title': '无内容课', 'date': '2026-12-17', 'status': 'no_content'},
                ]
                ctrl._save()

                job2_root = root / 'jobs' / '2'
                job2_root.mkdir(parents=True, exist_ok=True)
                (job2_root / 'stage.json').write_text(json.dumps({
                    'stage': 'asr',
                    'time': now - 30,
                    'stage_started_at': now - 200,
                    'checkpoint_at': now - 8,
                    'saved_blocks': 6,
                    'planned_blocks': 20,
                    'eta_seconds': 125.4,
                    'progress': 0.3,
                }), encoding='utf-8')
                (job2_root / 'resume-state.json').write_text(json.dumps({'resuming': False}), encoding='utf-8')

                # Ensure Controller.status() raw contract stays untouched.
                raw_status = ctrl.status()
                raw_by_id = {j['id']: j for j in raw_status['jobs']}
                self.assertEqual(raw_by_id['1']['status'], 'queued')
                self.assertEqual(raw_by_id['2']['date'], '2026-12-21')
                self.assertEqual(raw_by_id['2']['saved_blocks'], 6)
                self.assertIn('elapsed_seconds', raw_by_id['2'])
                self.assertEqual(raw_by_id['6']['status'], 'awaiting_content_review')

                # Verify RPC normalized contract.
                norm = server.dispatch({'jsonrpc': '2.0', 'id': 3, 'method': 'status.get'})['result']
                by_id = {j['id']: j for j in norm['jobs']}
                self.assertTrue(norm['running'])
                self.assertTrue(norm['paused'])
                self.assertTrue(norm['pausing'])

                self.assertEqual(by_id['1']['status'], 'queued')
                self.assertEqual(by_id['1']['status_label'], '排队中')
                self.assertEqual(by_id['2']['status'], 'running')
                self.assertEqual(by_id['2']['stage_index'], 3)
                self.assertEqual(by_id['2']['stage_total'], 7)
                self.assertEqual(by_id['2']['done_blocks'], 6)
                self.assertEqual(by_id['2']['total_blocks'], 20)
                self.assertIsNotNone(by_id['2']['elapsed_s'])
                self.assertAlmostEqual(by_id['2']['eta_s'], 125.4, places=1)
                self.assertIsNotNone(by_id['2']['checkpoint_age_s'])
                self.assertEqual(by_id['3']['status'], 'paused')
                self.assertEqual(by_id['4']['status'], 'blocked')
                self.assertEqual(by_id['4']['status_label'], '等待云端任务')
                self.assertEqual(by_id['5']['status'], 'failed')
                self.assertTrue(by_id['5']['review_blocked'])
                self.assertEqual(by_id['6']['status'], 'awaiting_review')
                self.assertEqual(by_id['6']['note_id'], 'local:6')
                self.assertEqual(by_id['7']['status'], 'awaiting_publication')
                self.assertEqual(by_id['7']['note_id'], 'local:7')
                self.assertEqual(by_id['8']['status'], 'completed')
                self.assertEqual(by_id['8']['kind'], 'file')
                self.assertEqual(by_id['8']['stage_total'], 4)
                self.assertEqual(by_id['8']['stage_index'], 3)
                self.assertEqual(by_id['9']['status_label'], '已推送')
                self.assertEqual(by_id['10']['status_label'], '已保留云端')
                self.assertEqual(by_id['11']['status_label'], '无有效内容')
                self.assertIsNone(by_id['11']['note_id'])
                for job in norm['jobs']:
                    self.assertTrue(0 <= job['stage_index'] < job['stage_total'])
                    self.assertTrue(isinstance(job['lecture_date'], str))
                    self.assertFalse(job['elapsed_s'] is not None and job['elapsed_s'] != job['elapsed_s'])

                # Verify queue.enqueue normalizes result and prunes cached ready list.
                enq = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 4,
                    'method': 'queue.enqueue',
                    'params': {'lecture_ids': ['2001']},
                })['result']
                self.assertEqual([r['id'] for r in enq['ready']], ['2002'])
                self.assertTrue(any(j['title'] == '图与网络流' and j['status'] == 'queued' for j in enq['jobs']))

                # Verify queue.pause returns normalized QueueStatus.
                paused = server.dispatch({'jsonrpc': '2.0', 'id': 5, 'method': 'queue.pause'})['result']
                self.assertTrue(paused['paused'])
                self.assertIn('sync_state', paused)
                # Touch Store import check for encrypted queue persistence.
                self.assertTrue(Store(root / 'queue', ctrl._key).exists('queue.enc'))
            finally:
                server.close()

    def test_real_controller_export_markdown_batch_dedup_and_no_overwrite(self):
        from windows_app.controller import Controller

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_dir = root / 'exports'
            out_dir.mkdir()
            ctrl = Controller(root)
            server = rpc.RpcServer(lambda _ws: ctrl, root, max_workers=2)
            try:
                notes_seed = [
                    ('1', {'id': 'local:1', 'sub_id': '1', 'course_id': '101', 'course_title': '数据结构', 'date': '2026-12-24', 'title': '图论', 'term_label': '2026–2027 秋季学期', 'summary': '# 第一份图论笔记', 'source': 'local', 'publishable': True}),
                    ('2', {'id': 'local:2', 'sub_id': '2', 'course_id': '101', 'course_title': '数据结构', 'date': '2026-12-24', 'title': '图论', 'term_label': '2026–2027 秋季学期', 'summary': '# 第二份同名图论笔记', 'source': 'local', 'publishable': True}),
                    ('3', {'id': 'local:3', 'sub_id': '3', 'course_id': '', 'course_title': '', 'date': '', 'title': 'CON', 'term_label': '本机导入', 'summary': '# 保留文件名测试', 'source': 'local', 'publishable': False}),
                ]
                for jid, payload in notes_seed:
                    ctrl._state['jobs'].append({'id': jid, 'kind': 'campus' if jid != '3' else 'file', 'course_id': payload.get('course_id', ''), 'sub_id': payload.get('sub_id', ''), 'course_title': payload['course_title'], 'title': payload['title'], 'date': payload['date'], 'status': 'awaiting_content_review' if jid != '3' else 'complete'})
                    ctrl._job_store(jid).save('note.enc', payload)
                ctrl._save()

                existing = out_dir / '2026-12-24 · 数据结构 · 图论.md'
                existing.write_text('do-not-overwrite', encoding='utf-8')

                res = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 1,
                    'method': 'notes.export_markdown_batch',
                    'params': {
                        'note_ids': ['local:1', 'local:2', 'local:3'],
                        'directory': str(out_dir),
                        'include_annotations': True,
                        'handouts': False,
                        'images': False,
                        'transcript': False,
                    },
                })
                self.assertIn('result', res, f'Expected batch export success, got {res}')
                paths = [Path(p) for p in res['result']['paths']]
                self.assertEqual(res['result']['count'], 3)
                self.assertEqual(len(set(paths)), 3)
                self.assertEqual(existing.read_text(encoding='utf-8'), 'do-not-overwrite')
                self.assertTrue(paths[0].name.endswith('(2).md'))
                self.assertTrue(paths[1].name.endswith('(3).md'))
                self.assertTrue(paths[2].name.startswith('_CON'))
                self.assertIn('第一份图论笔记', paths[0].read_text(encoding='utf-8'))
                self.assertIn('第二份同名图论笔记', paths[1].read_text(encoding='utf-8'))
                self.assertIn('保留文件名测试', paths[2].read_text(encoding='utf-8'))
            finally:
                server.close()

    def test_real_controller_local_titles_courses_and_sync_state(self):
        from scripts.local_history.storage import Store
        from windows_app.controller import Controller

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctrl = Controller(root)
            server = rpc.RpcServer(lambda _ws: ctrl, root, max_workers=2)
            try:
                notes_store = Store(root / 'notes-cache', ctrl._key)
                notes_store.save('index.enc', {
                    'generation': 'a' * 32,
                    'revision': 'abcdef1234567890',
                    'synced_at': 1766540000.0,
                    'lectures': [
                        {
                            'id': 'data:501',
                            'sub_id': '501',
                            'course_id': '101',
                            'course_title': '数据结构',
                            'date': '2026-12-20',
                            'title': '原始标题',
                            'term_label': '2026–2027 秋季学期',
                            'source': 'remote',
                            'publishable': False,
                        }
                    ],
                })
                notes_store.save('shared-titles.enc', {
                    'schema': 1,
                    'items': {
                        '501': {'course_id': '101', 'date': '2026-12-20', 'title': '原始标题', 'topic': '云端共享主题'}
                    },
                })
                notes_store.save('titles.enc', {
                    'schema': 1,
                    'items': {
                        '501': {'course_id': '101', 'date': '2026-12-20', 'title': '原始标题', 'topic': '本机自定义主题'}
                    },
                })

                titles = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'sync.local_titles'})['result']
                self.assertEqual(len(titles), 1)
                self.assertEqual(titles[0]['lecture_date'], '2026-12-20')
                self.assertEqual(titles[0]['date'], '2026-12-20')
                self.assertEqual(titles[0]['title'], '原始标题')
                self.assertEqual(titles[0]['shared_topic'], '云端共享主题')
                self.assertEqual(titles[0]['local_topic'], '本机自定义主题')

                server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 2,
                    'method': 'sync.save_local_title',
                    'params': {'sub_id': '501', 'topic': '新课次主题'},
                })
                updated = server.dispatch({'jsonrpc': '2.0', 'id': 3, 'method': 'sync.local_titles'})['result']
                self.assertEqual(updated[0]['local_topic'], '新课次主题')

                # courses.list receives raw personal_courses shape without term.
                raw_courses = [{'id': '101', 'title': '数据结构', 'teacher': '王教授', 'count': 12}]
                with patch.object(ctrl, '_request', return_value=raw_courses):
                    courses = server.dispatch({'jsonrpc': '2.0', 'id': 4, 'method': 'courses.list'})['result']
                self.assertEqual(courses[0]['id'], '101')
                self.assertEqual(courses[0]['count'], 12)
                self.assertTrue(courses[0]['term'])

                # Before sync.notes: local SHA known, remote SHA unknown => sync_state must be 'unknown'.
                st_before = server.dispatch({'jsonrpc': '2.0', 'id': 5, 'method': 'status.get'})['result']
                self.assertEqual(st_before['sync_local_sha'], 'abcdef1234567890')
                self.assertIsNone(st_before['sync_remote_sha'])
                self.assertEqual(st_before['sync_state'], 'unknown')

                # After successful sync.notes: both SHAs match => 'up_to_date'.
                sync_reply = {
                    'ok': True,
                    'partial_failure': False,
                    'revision': 'abcdef1234567890',
                    'notes': {'ok': True, 'status': 'unchanged', 'revision': 'abcdef1234567890'},
                    'message': '笔记已是最新（1 堂）',
                }
                with patch.object(ctrl, '_request', return_value=sync_reply):
                    server.dispatch({'jsonrpc': '2.0', 'id': 6, 'method': 'sync.notes'})
                st_after = server.dispatch({'jsonrpc': '2.0', 'id': 7, 'method': 'status.get'})['result']
                self.assertEqual(st_after['sync_state'], 'up_to_date')
                self.assertEqual(st_after['sync_local_sha'], 'abcdef1234567890')
                self.assertEqual(st_after['sync_remote_sha'], 'abcdef1234567890')

                # Dry-run publish must NOT invalidate cached remote SHA.
                with patch.object(ctrl, 'publish', return_value={'status': 'published', 'message': '检查通过'}):
                    server.dispatch({
                        'jsonrpc': '2.0',
                        'id': 8,
                        'method': 'sync.publish',
                        'params': {'note_id': 'local:1', 'dry_run': True},
                    })
                st_dry = server.dispatch({'jsonrpc': '2.0', 'id': 9, 'method': 'status.get'})['result']
                self.assertEqual(st_dry['sync_state'], 'up_to_date')
                self.assertEqual(st_dry['sync_remote_sha'], 'abcdef1234567890')

                # Real publish invalidates cached remote SHA so UI reports 'unknown' instead of stale 'up_to_date'.
                with patch.object(ctrl, 'publish', return_value={'status': 'published', 'message': '已推送'}):
                    server.dispatch({
                        'jsonrpc': '2.0',
                        'id': 10,
                        'method': 'sync.publish',
                        'params': {'note_id': 'local:1', 'dry_run': False},
                    })
                st_pub = server.dispatch({'jsonrpc': '2.0', 'id': 11, 'method': 'status.get'})['result']
                self.assertEqual(st_pub['sync_state'], 'unknown')
                self.assertIsNone(st_pub['sync_remote_sha'])

                # Spring/fall academic-year code mapping matches note_cache.term_label.
                with patch('src.api.personal_courses.terms', return_value=[(2026, 'spring')]):
                    self.assertEqual(contracts.current_term_label(), '2025–2026 春季学期')
                with patch('src.api.personal_courses.terms', return_value=[(2026, 'fall')]):
                    self.assertEqual(contracts.current_term_label(), '2026–2027 秋季学期')
            finally:
                server.close()

    def test_real_controller_persisted_queued_restart_and_settings_save_clears_ready(self):
        from windows_app.controller import Controller

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = Controller(root)
            try:
                first._state = {
                    'paused': False,
                    'jobs': [
                        {
                            'id': '9001',
                            'kind': 'campus',
                            'course_id': '101',
                            'sub_id': '9001',
                            'course_title': '数据结构',
                            'title': '异常退出前排队课',
                            'date': '2026-12-24',
                            'status': 'queued',
                        }
                    ],
                }
                first._save()
            finally:
                first.close()

            # Simulate abnormal exit where paused=False stayed persisted alongside a queued job.
            restarted = Controller(root)
            restarted._state['paused'] = False
            restarted._save()
            server = rpc.RpcServer(lambda _ws: restarted, root, max_workers=2)
            try:
                st = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'status.get'})['result']
                self.assertFalse(st['running'])
                self.assertFalse(st['paused'])
                self.assertEqual(len(st['jobs']), 1)
                self.assertEqual(st['jobs'][0]['status'], 'queued')

                # Resume restarts the persisted queued job cleanly.
                with patch.object(restarted, '_start') as mock_start:
                    resumed = server.dispatch({'jsonrpc': '2.0', 'id': 2, 'method': 'queue.resume'})['result']
                mock_start.assert_called_once()
                self.assertFalse(resumed['paused'])
                self.assertEqual(resumed['jobs'][0]['status'], 'queued')

                # Scan populates ready; settings.save invalidates both Controller._found and RPC _last_ready.
                scan_rows = [
                    {
                        'id': '3001',
                        'sub_id': '3001',
                        'course_id': '101',
                        'date': '2026-12-24',
                        'title': '旧扫描课次',
                        'course_title': '数据结构',
                    }
                ]
                with patch.object(restarted, '_request', return_value=scan_rows):
                    scanned = server.dispatch({'jsonrpc': '2.0', 'id': 3, 'method': 'queue.scan'})['result']
                self.assertEqual(len(scanned['found']), 1)

                fake_doctor = {'configured': [], 'missing': [], 'gpu': None, 'repository': 'Lucasuiii/iCourseNotes'}
                with patch.object(restarted, '_request', return_value=fake_doctor):
                    save_res = server.dispatch({
                        'jsonrpc': '2.0',
                        'id': 4,
                        'method': 'settings.save',
                        'params': {'payload': {'agy_enabled': True}},
                    })
                self.assertIn('result', save_res)

                after = server.dispatch({'jsonrpc': '2.0', 'id': 5, 'method': 'status.get'})['result']
                self.assertEqual(after['ready'], [])

                enq_err = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 6,
                    'method': 'queue.enqueue',
                    'params': {'lecture_ids': ['3001']},
                })
                self.assertIn('error', enq_err)
                self.assertIn('课次列表已变化', enq_err['error']['message'])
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

    def test_real_controller_annotations_round_trip_and_validation_errors(self):
        from windows_app.controller import Controller

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            ctrl = Controller(ws)
            server = rpc.RpcServer(lambda _ws: ctrl, ws, max_workers=2)
            try:
                created = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 1,
                    'method': 'annotations.upsert',
                    'params': {
                        'payload': {
                            'id': 'ann_stage3_01',
                            'note_id': 'local:2026122401',
                            'lecture_key': '556677',
                            'course_id': '101',
                            'course_title': '数据结构',
                            'lecture_title': '第 08 讲 图与网络流',
                            'date': '2026-12-24',
                            'term_label': '2026-2027 秋季学期',
                            'kind': 'highlight',
                            'heading': '三、最大流最小割定理',
                            'quote': '最大流等于最小割容量',
                            'note': '期末重点证明',
                            'tag': '考试重点',
                            'priority': 1,
                        }
                    },
                })
                self.assertIn('result', created)
                ann = created['result']
                self.assertEqual(ann['lecture_key'], '556677')
                self.assertIsInstance(ann['created_at'], (int, float))
                self.assertIsInstance(ann['updated_at'], (int, float))

                # Matching by sub_id works identically for local: and data: note IDs.
                for_local = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 2,
                    'method': 'annotations.for_note',
                    'params': {'note_id': 'local:2026122401', 'note': {'sub_id': '556677'}},
                })['result']
                for_remote = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 3,
                    'method': 'annotations.for_note',
                    'params': {'note_id': 'data:556677', 'note': {'sub_id': '556677'}},
                })['result']
                self.assertEqual([a['id'] for a in for_local], ['ann_stage3_01'])
                self.assertEqual([a['id'] for a in for_remote], ['ann_stage3_01'])

                # Validation error for overly long note body surfaces INVALID_PARAMS + Chinese message.
                too_long = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 4,
                    'method': 'annotations.upsert',
                    'params': {
                        'payload': {
                            'note_id': 'local:2026122401',
                            'kind': 'highlight',
                            'quote': '摘录',
                            'note': 'x' * 8001,
                        }
                    },
                })
                self.assertEqual(too_long['error']['code'], rpc.INVALID_PARAMS)
                self.assertIn('8000', too_long['error']['message'])

                # Validation error for missing quote/formula_tex surfaces INVALID_PARAMS.
                missing_quote = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 5,
                    'method': 'annotations.upsert',
                    'params': {
                        'payload': {
                            'note_id': 'local:2026122401',
                            'kind': 'highlight',
                            'quote': '',
                        }
                    },
                })
                self.assertEqual(missing_quote['error']['code'], rpc.INVALID_PARAMS)
                self.assertIn('quote', missing_quote['error']['message'])

                # Invalid delete ID surfaces INVALID_PARAMS.
                bad_del = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 6,
                    'method': 'annotations.delete',
                    'params': {'id': ''},
                })
                self.assertEqual(bad_del['error']['code'], rpc.INVALID_PARAMS)

                # Deleting existing annotation removes it from active list.
                deleted = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 7,
                    'method': 'annotations.delete',
                    'params': {'id': 'ann_stage3_01'},
                })
                self.assertTrue(deleted['result'])
                remaining = server.dispatch({'jsonrpc': '2.0', 'id': 8, 'method': 'annotations.list'})['result']
                self.assertEqual(remaining, [])
            finally:
                server.close()

    def test_real_controller_export_annotations_markdown_filtered_and_title(self):
        from windows_app.controller import Controller

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            ctrl = Controller(ws)
            server = rpc.RpcServer(lambda _ws: ctrl, ws, max_workers=2)
            try:
                first = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 1,
                    'method': 'annotations.upsert',
                    'params': {'payload': {
                        'id': 'ann_keep_01',
                        'note_id': 'data:1001',
                        'course_id': '101',
                        'course_title': '数据结构',
                        'lecture_title': '最大流',
                        'date': '2026-12-20',
                        'kind': 'highlight',
                        'quote': 'KEEP-TOKEN-111',
                        'tag': '考试重点',
                    }},
                })['result']
                server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 2,
                    'method': 'annotations.upsert',
                    'params': {'payload': {
                        'id': 'ann_skip_02',
                        'note_id': 'data:1002',
                        'course_id': '102',
                        'course_title': '操作系统',
                        'lecture_title': '分页',
                        'date': '2026-12-21',
                        'kind': 'highlight',
                        'quote': 'SKIP-TOKEN-222',
                        'tag': '已掌握',
                    }},
                })

                filtered_path = ws / 'filtered.md'
                res_filtered = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 3,
                    'method': 'annotations.export_markdown',
                    'params': {'path': str(filtered_path), 'items': [first], 'title': '数据结构 · 考前清单'},
                })
                self.assertTrue(res_filtered['result']['ok'])
                text_filtered = filtered_path.read_text(encoding='utf-8')
                self.assertIn('数据结构 · 考前清单', text_filtered)
                self.assertIn('KEEP-TOKEN-111', text_filtered)
                self.assertNotIn('SKIP-TOKEN-222', text_filtered)

                all_path = ws / 'all.md'
                server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 4,
                    'method': 'annotations.export_markdown',
                    'params': {'path': str(all_path)},
                })
                text_all = all_path.read_text(encoding='utf-8')
                self.assertIn('KEEP-TOKEN-111', text_all)
                self.assertIn('SKIP-TOKEN-222', text_all)

                bad_items = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 5,
                    'method': 'annotations.export_markdown',
                    'params': {'path': str(ws / 'bad.md'), 'items': 'not-a-list'},
                })
                self.assertEqual(bad_items['error']['code'], rpc.INVALID_PARAMS)
            finally:
                server.close()

    def test_real_controller_related_corpus_accepts_normalized_catalog_and_default(self):
        from scripts.local_history.storage import Store
        from windows_app.controller import Controller

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            ctrl = Controller(ws)
            Store(ws / 'jobs' / '2026122401', ctrl._key).save('note.enc', {
                'id': 'local:2026122401',
                'course_id': '101',
                'course_title': '数据结构',
                'term_label': '2026-2027 秋季学期',
                'title': '第 08 讲 图与网络流',
                'date': '2026-12-24',
                'source': 'local',
                'publishable': True,
                'summary': '## 最大流最小割\n\n残差网络增广路径定理。',
                'figures': {'figures': []},
            })
            ctrl._state = {
                'paused': False,
                'jobs': [{
                    'id': '2026122401',
                    'kind': 'file',
                    'title': '第 08 讲 图与网络流',
                    'course_title': '数据结构',
                    'date': '2026-12-24',
                    'status': 'awaiting_content_review',
                }],
            }
            ctrl._save()
            server = rpc.RpcServer(lambda _ws: ctrl, ws, max_workers=2)
            try:
                listed = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'notes.list'})['result']
                normalized_meta = [{
                    'id': row['id'],
                    'course_id': row['course_id'],
                    'course_title': row['course_title'],
                    'title': row['title'],
                    'lecture_date': row['lecture_date'],
                    'term': row['term'],
                } for row in listed]

                corpus = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 2,
                    'method': 'notes.related_corpus',
                    'params': {'catalog': normalized_meta},
                })['result']
                self.assertEqual(len(corpus), 1)
                self.assertEqual(corpus[0]['id'], 'local:2026122401')
                self.assertEqual(corpus[0]['date'], '2026-12-24')
                self.assertEqual(corpus[0]['term'], '2026-2027 秋季学期')
                self.assertIn('残差网络', corpus[0]['summary'])

                default_corpus = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 3,
                    'method': 'notes.related_corpus',
                    'params': {},
                })['result']
                self.assertEqual(len(default_corpus), 1)
                self.assertEqual(default_corpus[0]['term'], '2026-2027 秋季学期')
            finally:
                server.close()

    def test_real_controller_notes_list_preserves_sub_id_and_matches_display(self):
        from windows_app.controller import Controller

        cases = [
            ('1001', 'campus', '43', '5001', '5001'),
            ('1002', 'campus', '43', None, '43'),
            ('1003', 'file', '1003', None, None),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            ctrl = Controller(ws)
            raw_notes = {}
            for jid, kind, job_sub, note_sub, _ in cases:
                job = {
                    'id': jid, 'kind': kind, 'course_id': '101', 'title': f'课{jid}',
                    'course_title': '数据结构', 'date': '2026-12-22',
                    'status': 'awaiting_content_review' if kind == 'campus' else 'complete',
                }
                if job_sub is not None:
                    job['sub_id'] = job_sub
                ctrl._state['jobs'].append(job)
                note = {
                    'id': f'local:{jid}', 'course_id': '101', 'title': f'课{jid}',
                    'course_title': '数据结构', 'term_label': '2026 秋', 'date': '2026-12-22',
                    'source': 'local', 'publishable': kind == 'campus',
                    'summary': f'# {jid}', 'figures': {'figures': []},
                }
                if note_sub is not None:
                    note['sub_id'] = note_sub
                raw_notes[f'local:{jid}'] = note
                ctrl._job_store(jid).save('note.enc', note)
            ctrl._save()

            server = rpc.RpcServer(lambda _ws: ctrl, ws, max_workers=1)
            try:
                by_id = {row['id']: row for row in server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'notes.list'})['result']}
                for idx, (jid, _kind, _job_sub, _note_sub, expected) in enumerate(cases, start=2):
                    nid = f'local:{jid}'
                    row = by_id[nid]
                    display = server.dispatch({'jsonrpc': '2.0', 'id': idx, 'method': 'notes.display', 'params': {'note_id': nid}})['result']
                    expected_ver = Controller._review_version(raw_notes[nid])
                    self.assertEqual(row.get('sub_id'), expected)
                    self.assertEqual(display.get('sub_id'), expected)
                    if expected is None:
                        self.assertNotIn('sub_id', row)
                        self.assertNotIn('sub_id', ctrl.read_note(nid))
                    self.assertEqual(row['version'], expected_ver)
                    self.assertEqual(ctrl.read_note(nid)['review_version'], expected_ver)
            finally:
                server.close()


class Stage2IsolationAndLifecycleTests(unittest.TestCase):
    def test_tauri_nsis_default_install_dir_isolated_from_user_data_and_pyside6(self):
        repo_root = Path(__file__).resolve().parents[1]
        conf = json.loads((repo_root / 'windows-tauri' / 'src-tauri' / 'tauri.conf.json').read_text(encoding='utf-8'))
        product_name = conf['productName']
        nsis = conf['bundle']['windows']['nsis']
        self.assertEqual(nsis['installMode'], 'currentUser')

        # 1.x used Inno Setup under Programs. Neither location may become the NSIS target.
        self.assertEqual(product_name, 'iCourseNotes Desktop')
        tauri_default = f'%LOCALAPPDATA%\\{product_name}'.casefold()
        user_data = r'%LOCALAPPDATA%\iCourseNotes'.casefold()
        pyside6_default = r'%LOCALAPPDATA%\Programs\iCourseNotes'.casefold()
        self.assertNotEqual(tauri_default, user_data)
        self.assertNotEqual(tauri_default, pyside6_default)

    def test_env_doctor_never_imports_torch_in_process_and_reconciles_cuda_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            class DiagController(FakeController):
                def __init__(self, ws):
                    super().__init__(ws)
                    self.work = types.SimpleNamespace(load=lambda: {'values': {}, 'ai': {}})

            server = rpc.RpcServer(DiagController, Path(tmp), max_workers=1)
            try:
                seen_check_gpu = []

                def fake_diag(_values, *, check_gpu=True, ai=None):
                    seen_check_gpu.append(check_gpu)
                    return {'missing': ['ffmpeg', 'cuda', 'qwen_asr'], 'recognition_missing': ['ffmpeg', 'cuda', 'qwen_asr'], 'gpu': None, 'repository': 'owner/repo'}

                ready_cuda = {
                    'state': 'ready',
                    'deps_installed': True,
                    'cuda_build': True,
                    'gpu_available': True,
                    'gpu_name': 'RTX 4070',
                    'site_dir': '/tmp/cuda-site',
                    'message': 'ready',
                }
                with patch('windows_app.settings.diagnostic', fake_diag), \
                     patch('windows_app.cuda_setup.cuda_status', return_value=ready_cuda) as mock_cuda:
                    doc = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'env.doctor'})['result']
                self.assertEqual(seen_check_gpu, [False])
                mock_cuda.assert_called_once_with(check_gpu=True)
                self.assertEqual(doc['gpu'], 'RTX 4070')
                self.assertEqual(doc['missing'], ['ffmpeg'])
                self.assertEqual(doc['recognition_missing'], ['ffmpeg'])

                missing_cuda = {
                    'state': 'not_installed',
                    'deps_installed': False,
                    'cuda_build': False,
                    'gpu_available': False,
                    'gpu_name': None,
                    'site_dir': '/tmp/cuda-site',
                    'message': 'missing',
                }
                with patch('windows_app.settings.diagnostic', lambda _v, *, check_gpu=True, ai=None: {'missing': [], 'recognition_missing': [], 'gpu': None, 'repository': 'owner/repo'}), \
                     patch('windows_app.cuda_setup.cuda_status', return_value=missing_cuda):
                    doc2 = server.dispatch({'jsonrpc': '2.0', 'id': 2, 'method': 'env.doctor'})['result']
                self.assertIsNone(doc2['gpu'])
                self.assertIn('cuda', doc2['missing'])
                self.assertIn('qwen_asr', doc2['missing'])
                self.assertIn('cuda', doc2['recognition_missing'])
                self.assertIn('qwen_asr', doc2['recognition_missing'])
            finally:
                server.close()

    def test_prepare_model_passes_mirror_without_mutating_process_env(self):
        import os

        with tempfile.TemporaryDirectory() as tmp:
            seen_mirrors = []

            class MirrorController(FakeController):
                def prepare_model(self, mirror=None):
                    seen_mirrors.append((mirror, os.environ.get('HF_ENDPOINT')))
                    return {'model_path': '/models/qwen'}

            server = rpc.RpcServer(MirrorController, Path(tmp), max_workers=1)
            prev = os.environ.get('HF_ENDPOINT')
            try:
                os.environ.pop('HF_ENDPOINT', None)
                res = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'env.prepare_model', 'params': {'mirror': 'cn'}})
                self.assertIn('result', res)
                self.assertEqual(seen_mirrors, [('cn', None)])
                self.assertIsNone(os.environ.get('HF_ENDPOINT'))

                bad = server.dispatch({'jsonrpc': '2.0', 'id': 2, 'method': 'env.prepare_model', 'params': {'mirror': 'evil'}})
                self.assertEqual(bad['error']['code'], rpc.INVALID_PARAMS)
            finally:
                if prev is not None:
                    os.environ['HF_ENDPOINT'] = prev
                server.close()

    def test_cuda_setup_pid_alive_exact_csv_match(self):
        from windows_app import cuda_setup

        csv_out = '"python.exe","1234","Console","1","12,340 K"\n'
        with patch.object(cuda_setup.os, 'name', 'nt'), \
             patch('windows_app.cuda_setup.subprocess.run', return_value=types.SimpleNamespace(returncode=0, stdout=csv_out)):
            self.assertFalse(cuda_setup._pid_alive(12))
            self.assertFalse(cuda_setup._pid_alive(340))
            self.assertTrue(cuda_setup._pid_alive(1234))


class Stage4RpcGovernanceTests(unittest.TestCase):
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

    def test_prompts_save_preserves_existing_course_metadata(self):
        from src.ai import summary_prompts

        with tempfile.TemporaryDirectory() as tmp:
            prompt_file = Path(tmp) / 'summary-prompts.json'
            summary_prompts.save_config({
                'active_profile': 'default',
                'profiles': [],
                'course_instructions': {
                    '101': {
                        'instructions': '旧指令',
                        'course_title': '数据结构与算法',
                        'term_label': '2026-2027 秋季学期',
                    }
                },
            }, path=prompt_file)

            class PromptController(FakeController):
                def summary_prompts(self):
                    return summary_prompts.load_config(prompt_file)

                def save_summary_prompts(self, payload):
                    return summary_prompts.save_config(payload, path=prompt_file)

            server = rpc.RpcServer(PromptController, Path(tmp), max_workers=1)
            try:
                got = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'prompts.get'})['result']
                self.assertEqual(got['course_meta']['101']['course_title'], '数据结构与算法')
                self.assertEqual(got['course_meta']['101']['term_label'], '2026-2027 秋季学期')

                # Simulate UI sending only edited course text without course_meta.
                saved = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 2,
                    'method': 'prompts.save',
                    'params': {'payload': {
                        'active_profile_id': 'default',
                        'profiles': got['profiles'],
                        'courses': {'101': '新指令：强化证明过程'},
                    }},
                })['result']
                self.assertEqual(saved['courses']['101'], '新指令：强化证明过程')
                self.assertEqual(saved['course_meta']['101']['course_title'], '数据结构与算法')
                self.assertEqual(saved['course_meta']['101']['term_label'], '2026-2027 秋季学期')

                persisted = summary_prompts.load_config(prompt_file)
                self.assertEqual(persisted['course_instructions']['101']['course_title'], '数据结构与算法')
                self.assertEqual(persisted['course_instructions']['101']['term_label'], '2026-2027 秋季学期')
            finally:
                server.close()

    def test_materials_generate_does_not_hold_materials_lock(self):
        import threading

        with tempfile.TemporaryDirectory() as tmp:
            entered = threading.Event()
            release = threading.Event()

            class ConcurrentMaterialsController(FakeController):
                def __init__(self, ws):
                    super().__init__(ws)
                    self.materials = types.SimpleNamespace(
                        generate=self._gen,
                        references=lambda: {'101': []},
                    )

                def _gen(self, _ctrl, _note_id, _plan):
                    entered.set()
                    release.wait(timeout=3)

                def display_note(self, note_id):
                    return {'id': note_id, 'title': 'ok', 'course_id': '101', 'date': '2026-12-24'}

            server = rpc.RpcServer(ConcurrentMaterialsController, Path(tmp), max_workers=2)
            try:
                gen_result = {}

                def run_gen():
                    gen_result['res'] = server.dispatch({
                        'jsonrpc': '2.0',
                        'id': 1,
                        'method': 'materials.generate',
                        'params': {'note_id': 'local:1', 'plan': {}},
                    })

                t = threading.Thread(target=run_gen)
                t.start()
                self.assertTrue(entered.wait(timeout=2))

                # Concurrent materials.references must return immediately without waiting for LLM generation.
                refs_res = server.dispatch({'jsonrpc': '2.0', 'id': 2, 'method': 'materials.references'})
                self.assertEqual(refs_res['result'], {'101': []})

                release.set()
                t.join(timeout=2)
                self.assertTrue(gen_result['res']['result']['ok'])
            finally:
                release.set()
                server.close()


class Stage5PackagingAndBoundaryTests(unittest.TestCase):
    def test_tauri_backend_imports_without_pyside6(self):
        import importlib.util
        import subprocess
        import sys

        repo_root = Path(__file__).resolve().parents[1]
        modules = [
            'windows_app.rpc',
            'windows_app.materials',
            'windows_app.note_features',
            'windows_app.ai_services',
            'windows_app.cuda_setup',
            'windows_app.telemetry',
        ]
        if importlib.util.find_spec('Crypto') is not None:
            modules.extend(['windows_app.controller', 'windows_app.library', 'windows_app.worker'])
        code = (
            "import importlib, sys\n"
            "sys.modules['PySide6'] = None\n"
            "sys.modules['shiboken6'] = None\n"
            f"for mod in {modules!r}:\n"
            "    importlib.import_module(mod)\n"
        )
        proc = subprocess.run(
            [sys.executable, '-c', code],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)

    def test_stage_tauri_omits_frontend_pyside6_ui_and_script_tests(self):
        import subprocess
        import sys

        repo_root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / 'bundle'
            proc = subprocess.run(
                [sys.executable, str(repo_root / 'windows-tauri' / 'packaging' / 'stage_tauri.py'), '--output', str(out_dir)],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)

            # Required runtime files stay intact.
            for rel in (
                'windows_app/rpc.py',
                'windows_app/controller.py',
                'windows_app/materials.py',
                'src/ai/handouts.py',
                'scripts/local_history/annotations.py',
                'prompts/lecture_summary_contract.md',
                'install_cuda.ps1',
                'RUNTIME_INFO.txt',
            ):
                self.assertTrue((out_dir / rel).is_file(), f'missing staged file: {rel}')

            # Duplicate frontend assets, legacy PySide6 UI modules, and script tests are excluded.
            self.assertFalse((out_dir / 'frontend').exists())
            for rel in (
                'windows_app/ui.py',
                'windows_app/reader_view.py',
                'windows_app/recognize_view.py',
                'windows_app/setup_ui.py',
                'scripts/test_frontend_annotations.cjs',
                'scripts/retrieval_eval_main.swift',
                'scripts/ci_local.sh',
            ):
                self.assertFalse((out_dir / rel).exists(), f'unexpected staged artifact: {rel}')

    def test_ci_workflows_cover_bridge_tests_and_tauri_contract_paths(self):
        repo_root = Path(__file__).resolve().parents[1]
        ci_text = (repo_root / '.github' / 'workflows' / 'ci.yml').read_text(encoding='utf-8')
        tauri_text = (repo_root / '.github' / 'workflows' / 'windows-tauri.yml').read_text(encoding='utf-8')

        self.assertIn('macos-app/bridge/tests', ci_text)
        self.assertIn('ruff==', ci_text)

        for entry in (
            'windows_app/*.py',
            'frontend/reader/**',
            'scripts/local_history/**',
            'requirements/constraints.txt',
            'PROD_BUNDLE_DEMO_FREE_OK',
        ):
            self.assertIn(entry, tauri_text)
        self.assertNotIn('feat/windows-tauri', tauri_text)


class AuditRemediationTests(unittest.TestCase):
    def test_review_blocked_error_code_contract(self):
        self.assertEqual(rpc.REVIEW_BLOCKED, -32010)

    def test_cuda_pid_alive_uses_utf8_replace_and_catches_unicode_error(self):
        from windows_app import cuda_setup

        with patch('windows_app.cuda_setup.os.name', 'nt'), \
             patch('windows_app.cuda_setup.subprocess.run') as mock_run:
            mock_run.return_value = types.SimpleNamespace(stdout='"python.exe","12345","Console","1","100 K"\n')
            self.assertTrue(cuda_setup._pid_alive(12345))
            _, kwargs = mock_run.call_args
            self.assertEqual(kwargs.get('encoding'), 'utf-8')
            self.assertEqual(kwargs.get('errors'), 'replace')

            mock_run.side_effect = UnicodeDecodeError('gbk', b'\xff', 0, 1, 'illegal multibyte')
            self.assertFalse(cuda_setup._pid_alive(12345))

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

    def test_enrollment_step_retains_pending_otp_secret_on_save_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls: list[dict[str, str]] = []

            class FlakySaveController(FakeController):
                def save_settings(self, payload, *, prompts=None):
                    calls.append(dict(payload))
                    if len(calls) == 1:
                        raise ClientError('请等当前任务完成或暂停后重试。')
                    return {'saved': True}

            class FakeEnrollment:
                def __init__(self):
                    self.session = types.SimpleNamespace(close=lambda: None)

                def step(self, action, value):
                    return {'secret': 'JBSWY3DPEHPK3PXP', 'stage': 'bound'}

            server = rpc.RpcServer(FlakySaveController, Path(tmp), max_workers=1)
            try:
                server._enrollment = FakeEnrollment()
                server._last_ready = [{'id': 'stale'}]
                first = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 1,
                    'method': 'enrollment.step',
                    'params': {'action': 'bind', 'value': '123456'},
                })
                self.assertIn('error', first)
                self.assertEqual(server._pending_otp_secret, 'JBSWY3DPEHPK3PXP')

                retry = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 2,
                    'method': 'enrollment.step',
                    'params': {'action': 'save'},
                })
                self.assertEqual(retry['result'], {'stage': 'done', 'bound': True})
                self.assertIsNone(server._pending_otp_secret)
                self.assertEqual(server._last_ready, [])
                self.assertEqual(calls, [
                    {'UIS_OTP_SECRET': 'JBSWY3DPEHPK3PXP'},
                    {'UIS_OTP_SECRET': 'JBSWY3DPEHPK3PXP'},
                ])
            finally:
                server.close()

    def test_settings_import_project_clears_scan_cache_and_enriches_snapshot(self):
        from windows_app.controller import Controller

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctrl = Controller(root)
            server = rpc.RpcServer(lambda _ws: ctrl, root, max_workers=1)
            try:
                ctrl._found = {'2001': {'id': '2001', 'title': '旧课次'}}
                server._last_ready = [{'id': '2001', 'title': '旧课次'}]

                def fake_import(_path):
                    return None

                fake_cuda = {'state': 'not_installed', 'deps_installed': False, 'cuda_build': False, 'gpu_available': False, 'site_dir': str(root), 'message': 'none'}
                with patch.object(ctrl.work, 'import_project', side_effect=fake_import), \
                     patch('windows_app.cuda_setup.cuda_status', return_value=fake_cuda):
                    res = server.dispatch({
                        'jsonrpc': '2.0',
                        'id': 1,
                        'method': 'settings.import_project',
                        'params': {'path': str(root)},
                    })
                self.assertIn('result', res, f'Expected enriched result, got: {res}')
                self.assertEqual(ctrl._found, {})
                self.assertEqual(server._last_ready, [])
                self.assertIn('cuda_env', res['result'])
                self.assertIn('ai', res['result'])
            finally:
                server.close()


class EnvProgressAndLocalCliTests(unittest.TestCase):
    def test_env_progress_roundtrip_and_rpc_handler(self):
        from windows_app import cuda_setup

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch('windows_app.cuda_setup.app_data_root', return_value=root):
                idle = cuda_setup.read_env_progress()
                self.assertFalse(idle['active'])
                self.assertEqual(idle['stage'], 'idle')

                cuda_setup.write_env_progress(
                    'cuda',
                    active=True,
                    stage='downloading',
                    stage_label='正在下载 PyTorch CUDA 与 Qwen3-ASR…',
                    percent=42.5,
                    downloaded_bytes=120 * 1024 * 1024,
                    total_bytes=300 * 1024 * 1024,
                    detail='torch-2.11.0+cu128.whl',
                )
                server = rpc.RpcServer(FakeController, root, max_workers=1)
                try:
                    resp = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'env.progress'})
                    self.assertIn('result', resp)
                    self.assertEqual(resp['result']['task'], 'cuda')
                    self.assertTrue(resp['result']['active'])
                    self.assertEqual(resp['result']['percent'], 42.5)
                    self.assertEqual(resp['result']['detail'], 'torch-2.11.0+cu128.whl')
                finally:
                    server.close()

    def test_install_cuda_and_ffmpeg_emit_progress_stages(self):
        from windows_app import cuda_setup

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site = root / 'cuda-site'
            cache = root / 'pip-cache'
            bin_dir = root / 'bin'
            snapshots: list[dict] = []
            orig_write = cuda_setup.write_env_progress

            def capture(*args, **kwargs):
                snap = orig_write(*args, **kwargs)
                snapshots.append(snap)
                return snap

            def fake_ok(cmd, **_kwargs):
                if '-m' in cmd and 'pip' in cmd:
                    return types.SimpleNamespace(returncode=0, stdout='', stderr='')
                return types.SimpleNamespace(
                    returncode=0,
                    stdout=json.dumps({
                        'torch_version': '2.11.0+cu128',
                        'cuda_version': '12.8',
                        'torch_from_staging': True,
                        'qwen_asr_version': '0.0.6',
                        'qwen_from_staging': True,
                        'qwen_import_ok': True,
                        'gpu_name': None,
                        'gpu_error': None,
                        'error': None,
                    }),
                    stderr='',
                )

            with patch('windows_app.cuda_setup.app_data_root', return_value=root), \
                 patch('windows_app.cuda_setup.cuda_site_dir', return_value=site), \
                 patch('windows_app.cuda_setup.pip_cache_dir', return_value=cache), \
                 patch('windows_app.cuda_setup.managed_bin_dir', return_value=bin_dir), \
                 patch('windows_app.cuda_setup.write_env_progress', side_effect=capture):
                cuda_setup.install_cuda(mirror='cn', repair=False, runner=fake_ok)

            stages = [s['stage'] for s in snapshots if s['task'] == 'cuda']
            self.assertIn('preparing', stages)
            self.assertIn('verifying', stages)
            self.assertIn('swapping', stages)
            self.assertEqual(stages[-1], 'done')
            self.assertEqual(snapshots[-1]['percent'], 100.0)
            self.assertFalse(snapshots[-1]['active'])

            # Failure path emits error snapshot.
            snapshots.clear()

            def fake_fail(cmd, **_kwargs):
                return types.SimpleNamespace(returncode=1, stdout='', stderr='boom')

            with patch('windows_app.cuda_setup.app_data_root', return_value=root), \
                 patch('windows_app.cuda_setup.managed_bin_dir', return_value=bin_dir), \
                 patch('windows_app.cuda_setup.pip_cache_dir', return_value=cache), \
                 patch('windows_app.cuda_setup.shutil.which', return_value=None), \
                 patch('windows_app.cuda_setup.time.sleep'), \
                 patch('windows_app.cuda_setup.write_env_progress', side_effect=capture):
                with self.assertRaises(ClientError):
                    cuda_setup.install_ffmpeg(mirror='cn', runner=fake_fail)

            self.assertEqual(snapshots[-1]['task'], 'ffmpeg')
            self.assertEqual(snapshots[-1]['stage'], 'error')
            self.assertFalse(snapshots[-1]['active'])
            self.assertTrue(snapshots[-1]['error'])

    def test_prepare_model_reports_tqdm_bytes_and_percent(self):
        from windows_app import cuda_setup, worker

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model_dir = root / 'model'
            model_dir.mkdir()
            (model_dir / 'config.json').write_text('{}', encoding='utf-8')
            (model_dir / 'preprocessor_config.json').write_text('{}', encoding='utf-8')
            (model_dir / 'tokenizer_config.json').write_text('{}', encoding='utf-8')
            (model_dir / 'model.safetensors').write_bytes(b'x')

            def fake_snapshot(_repo, *, revision=None, allow_patterns=None, tqdm_class=None):
                self.assertIsNotNone(tqdm_class)
                with tqdm_class(total=2, desc='Fetching 2 files') as outer:
                    with tqdm_class(total=1000, unit='B', desc='model.safetensors') as bar:
                        bar.update(400)
                    outer.update(1)
                    with tqdm_class(total=1000, unit='B', desc='config.json') as bar2:
                        bar2.update(1000)
                    outer.update(1)
                return str(model_dir)

            fake_hf = types.SimpleNamespace(snapshot_download=fake_snapshot)
            snapshots: list[dict] = []
            orig_write = cuda_setup.write_env_progress

            def capture(*args, **kwargs):
                snap = orig_write(*args, **kwargs)
                snapshots.append(snap)
                return snap

            with patch('windows_app.cuda_setup.app_data_root', return_value=root), \
                 patch('windows_app.cuda_setup.write_env_progress', side_effect=capture), \
                 patch.dict('sys.modules', {'huggingface_hub': fake_hf}), \
                 patch('windows_app.cuda.resolve_model', return_value=model_dir):
                res = worker.prepare_model({'values': {}})

            self.assertEqual(res['model_path'], str(model_dir))
            dl = [s for s in snapshots if s['task'] == 'model' and s['stage'] == 'downloading']
            self.assertTrue(dl)
            self.assertEqual(dl[-1]['downloaded_bytes'], 1400)
            self.assertEqual(dl[-1]['total_bytes'], 2000)
            self.assertGreater(dl[-1]['percent'], 60.0)
            self.assertEqual(snapshots[-1]['stage'], 'done')
            self.assertEqual(snapshots[-1]['percent'], 100.0)

    def test_settings_get_and_env_doctor_report_all_local_cli_agents(self):
        class SettingsController(FakeController):
            def settings(self):
                return {'repository': 'Lucasuiii/iCourseNotes'}

        with tempfile.TemporaryDirectory() as tmp:
            fake_cuda = {'state': 'not_installed', 'deps_installed': False, 'cuda_build': False, 'gpu_available': False, 'site_dir': tmp, 'message': 'none'}
            server = rpc.RpcServer(SettingsController, Path(tmp), max_workers=1)
            try:
                with patch('windows_app.cuda_setup.cuda_status', return_value=fake_cuda), \
                     patch('src.ai.agy_provider.find_agy_executable', return_value=Path('/usr/bin/agy')), \
                     patch('src.ai.cli_provider.executable', side_effect=lambda k: Path(f'/usr/bin/{k}') if k == 'claude' else (_ for _ in ()).throw(RuntimeError('missing'))):
                    snap = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'settings.get'})['result']
                agents = snap['local_cli_agents']
                self.assertTrue(agents['antigravity']['available'])
                self.assertTrue(agents['claude']['available'])
                self.assertFalse(agents['codex']['available'])
                self.assertEqual(agents['claude']['label'], 'Claude Code')
                self.assertEqual(agents['codex']['label'], 'Codex')
            finally:
                server.close()

    def test_cuda_setuptools_and_no_build_isolation_contract(self):
        from windows_app import cuda_setup

        repo_root = Path(__file__).resolve().parents[1]
        in_text = (repo_root / 'requirements' / 'tauri-runtime.in').read_text(encoding='utf-8')
        self.assertIn('setuptools', in_text)
        cmd = cuda_setup.build_cuda_pip_command(Path('/tmp/site'), Path('/tmp/cache'), Path('/tmp/c.txt'))
        self.assertIn('--no-build-isolation', cmd)

    def test_env_progress_tracks_concurrent_tasks_independently(self):
        from windows_app import cuda_setup

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch('windows_app.cuda_setup.app_data_root', return_value=root):
                cuda_setup.write_env_progress(
                    'cuda', active=True, stage='downloading', stage_label='CUDA 下载中', percent=30.0
                )
                cuda_setup.write_env_progress(
                    'model', active=True, stage='downloading', stage_label='模型下载中', percent=65.0
                )
                snap = cuda_setup.read_env_progress()
                self.assertIn('cuda', snap['tasks'])
                self.assertIn('model', snap['tasks'])
                self.assertEqual(snap['tasks']['cuda']['percent'], 30.0)
                self.assertEqual(snap['tasks']['model']['percent'], 65.0)

    def test_cli_provider_finds_windows_npm_native_codex_exe(self):
        from src.ai import cli_provider

        with tempfile.TemporaryDirectory() as tmp:
            appdata = Path(tmp)
            codex_exe = (
                appdata
                / 'npm'
                / 'node_modules'
                / '@openai'
                / 'codex'
                / 'node_modules'
                / '@openai'
                / 'codex-win32-x64'
                / 'vendor'
                / 'x86_64-pc-windows-msvc'
                / 'bin'
                / 'codex.exe'
            )
            codex_exe.parent.mkdir(parents=True, exist_ok=True)
            codex_exe.write_bytes(b'MZ')
            host_path_cls = type(Path())
            with patch('src.ai.cli_provider.os.name', 'nt'), \
                 patch('src.ai.cli_provider.Path', host_path_cls), \
                 patch('src.ai.cli_provider.shutil.which', return_value=None), \
                 patch.dict('os.environ', {'APPDATA': str(appdata), 'HOME': str(appdata), 'USERPROFILE': str(appdata)}):
                found = cli_provider.executable('codex')
            self.assertEqual(found, codex_exe)
            self.assertTrue(str(found).endswith('.exe'))

    def test_personal_workspace_skips_git_gh_and_remote_baseline(self):
        from windows_app import settings as win_settings, worker

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            with patch('windows_app.settings.shutil.which', return_value=None), \
                 patch('windows_app.settings.importlib.util.find_spec', return_value=None):
                diag = win_settings.diagnostic({}, check_gpu=False, workspace_mode='personal')
            self.assertEqual(diag['workspace_mode'], 'personal')
            self.assertEqual(diag['reader_missing'], [])
            self.assertNotIn('git', diag['campus_missing'])
            self.assertNotIn('gh', diag['campus_missing'])
            self.assertNotIn('database_key', diag['campus_missing'])
            self.assertNotIn('git', diag['recognition_missing'])
            self.assertNotIn('gh', diag['recognition_missing'])

            fake_client = types.SimpleNamespace(
                get_course_detail=lambda cid: {
                    'title': '测试课',
                    'lectures': [{'sub_id': '9001', 'sub_title': '第 1 讲', 'date': '2026-12-20', 'has_playback': True}],
                },
                get_video_url=lambda _cid, _sid: 'https://example.invalid/v.m3u8',
                close_media_session=lambda: None,
            )
            fake_vpn = types.SimpleNamespace(session=types.SimpleNamespace(close=lambda: None))
            with patch('src.runtime.config.STUDENT_ID', '2026'), \
                 patch('src.runtime.config.PASSWORD', 'pw'), \
                 patch('src.runtime.config.COURSE_IDS', [101]), \
                 patch('src.api.auth_recovery.initial_authenticated_session', return_value=fake_vpn), \
                 patch('src.api.media_client.create_media_client', return_value=fake_client), \
                 patch('src.runtime.campus_access.choose_access_mode', return_value='direct'), \
                 patch('scripts.local_history.runtime.check_actions', side_effect=AssertionError('must not call check_actions')), \
                 patch('scripts.local_history.scan_baseline.load_scan_catalog', side_effect=AssertionError('must not call load_scan_catalog')):
                rows = worker.scan(
                    ws,
                    {'local_key': '0' * 64, 'workspace_mode': 'personal', 'values': {'STUID': '2026', 'UISPSW': 'pw', 'COURSE_IDS': '101'}},
                    course_ids=['101'],
                )
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['sub_id'], '9001')

    def test_implicit_personal_workspace_mode_and_scan_fallback(self):
        from windows_app import worker

        self.assertTrue(worker._is_personal_workspace({'values': {'STUID': '2030', 'UISPSW': 'pw'}}))
        self.assertFalse(worker._is_personal_workspace({'values': {'DB_ENCRYPTION_KEY': 'x' * 32}}))
        self.assertTrue(worker._is_personal_workspace({'workspace_mode': 'personal', 'values': {'DB_ENCRYPTION_KEY': 'x' * 32}}))
        self.assertFalse(worker._is_personal_workspace({'workspace_mode': 'project', 'values': {}}))

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            fake_client = types.SimpleNamespace(
                get_course_detail=lambda cid: {
                    'title': '自动课表课程',
                    'lectures': [{'sub_id': '9002', 'sub_title': '第 2 讲', 'date': '2026-12-20', 'has_playback': True}],
                },
                get_video_url=lambda _cid, _sid: 'https://example.invalid/v2.m3u8',
                close_media_session=lambda: None,
            )
            fake_vpn = types.SimpleNamespace(session=types.SimpleNamespace(close=lambda: None))
            with patch('src.runtime.config.STUDENT_ID', '2030'), \
                 patch('src.runtime.config.PASSWORD', 'pw'), \
                 patch('src.runtime.config.COURSE_IDS', [202]), \
                 patch('windows_app.worker.current_courses', return_value=[{'id': '202', 'title': '自动课表课程'}]) as mock_courses, \
                 patch('src.api.auth_recovery.initial_authenticated_session', return_value=fake_vpn), \
                 patch('src.api.media_client.create_media_client', return_value=fake_client), \
                 patch('src.runtime.campus_access.choose_access_mode', return_value='direct'), \
                 patch('scripts.local_history.runtime.check_actions', side_effect=AssertionError('must not call check_actions')), \
                 patch('scripts.local_history.scan_baseline.load_scan_catalog', side_effect=AssertionError('must not call load_scan_catalog')):
                rows = worker.scan(
                    ws,
                    {'local_key': '0' * 64, 'values': {'STUID': '2030', 'UISPSW': 'pw'}},
                )
            mock_courses.assert_called_once()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['sub_id'], '9002')

    def test_personal_campus_job_freezes_personal_repository_and_repairs_legacy_manifest(self):
        import os
        from scripts.local_history.storage import Store
        from src.engine.manifest import CHECKPOINT_COMPAT_VERSION, frozen_job
        from windows_app import worker

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            key = '1' * 64
            job = {'id': '1001', 'kind': 'campus', 'course_id': '38146', 'sub_id': '730144', 'date': '2026-12-15'}
            settings = {'local_key': key, 'workspace_mode': 'personal', 'values': {'GITHUB_REPOSITORY': 'owner/repo'}}
            model_dir = root / 'model'
            model_dir.mkdir()
            identity = {'kind': 'torch_cuda', 'name': 'RTX 4050'}
            seen_manifests = []

            def fake_process(st, manifest, target, _deadline, **_kwargs):
                seen_manifests.append(dict(manifest))
                tag = f"{target['course_id']}-{target['sub_id']}"
                cand = st.root / tag / 'candidate.db'
                cand.parent.mkdir(parents=True, exist_ok=True)
                cand.write_bytes(b'sqlite')
                return 'complete'

            def fake_note_payload(_cand, cid, sid):
                return {'course_id': cid, 'sub_id': sid, 'title': '第1讲', 'summary': 'ok'}

            store = Store(root / 'jobs' / job['id'], key)
            with patch('scripts.local_history.runtime.process', side_effect=fake_process), \
                 patch('scripts.local_history.runtime.check_actions', side_effect=AssertionError('must not call check_actions')), \
                 patch('windows_app.library.note_payload', side_effect=fake_note_payload), \
                 patch('windows_app.worker.configure_ai'), \
                 patch('windows_app.worker._summary_provider_snapshot', return_value={'agy_enabled': False, 'agy_model': None, 'routes': None, 'providers': None}), \
                 patch.dict('os.environ', {'GITHUB_REPOSITORY': 'owner/repo'}):
                # Case 1: Fresh personal job freezes repository='personal'
                res1 = worker._campus(store, settings, job, model_dir, identity, lambda: False)
                self.assertEqual(res1, {'status': 'complete'})
                self.assertEqual(seen_manifests[-1]['repository'], 'personal')
                note1 = store.read('note.enc')
                self.assertIs(note1['publishable'], False)

                # Case 2: Unstarted legacy personal manifest with stale repository is repaired
                store2 = Store(root / 'jobs' / '1002', key)
                job2 = dict(job, id='1002')
                target2 = worker._target(job2)
                rules = {name: os.environ.get(name, '') for name in (
                    'COURSE_IDS', 'COURSE_SESSION_RULES', 'COURSE_SESSION_EXCLUSIONS', 'COURSE_SESSION_OVERRIDE_DATES',
                )}
                stale = dict(
                    frozen_job(
                        run_id=job2['id'], model_path=str(model_dir), backend=identity,
                        targets=[target2], repository='owner/repo', cloud_review=False, session_rules=rules,
                    ),
                    baseline_revision='personal',
                    source_sha256='0' * 64,
                    initial_source_sha256='0' * 64,
                    checkpoint_compat_version=CHECKPOINT_COMPAT_VERSION,
                )
                store2.save('manifest.enc', stale)
                res2 = worker._campus(store2, settings, job2, model_dir, identity, lambda: False)
                self.assertEqual(res2, {'status': 'complete'})
                self.assertEqual(seen_manifests[-1]['repository'], 'personal')
                self.assertEqual(store2.read('manifest.enc')['repository'], 'personal')
                self.assertIs(store2.read('note.enc')['publishable'], False)

    def test_torch_cuda_adaptive_batch_selection_and_oom_halving(self):
        from windows_app import torch_backend

        gib = 1024 ** 3
        self.assertEqual(torch_backend.select_cuda_batch_size(24 * gib), 8)
        self.assertEqual(torch_backend.select_cuda_batch_size(12 * gib), 4)
        self.assertEqual(torch_backend.select_cuda_batch_size(6 * gib), 2)
        self.assertEqual(torch_backend.select_cuda_batch_size(4 * gib), 1)
        self.assertEqual(torch_backend.select_cuda_batch_size(24 * gib, low_memory=True), 1)

    def test_resolve_model_requires_preprocessor_and_tokenizer_configs(self):
        from windows_app.cuda import resolve_model

        with tempfile.TemporaryDirectory() as tmp:
            model_dir = Path(tmp) / 'qwen'
            model_dir.mkdir()
            (model_dir / 'config.json').write_text('{}', encoding='utf-8')
            (model_dir / 'tokenizer_config.json').write_text('{}', encoding='utf-8')
            (model_dir / 'model.safetensors').write_bytes(b'x')
            with self.assertRaises(FileNotFoundError) as ctx:
                resolve_model(str(model_dir))
            self.assertIn('preprocessor_config.json', str(ctx.exception))

            (model_dir / 'preprocessor_config.json').write_text('{}', encoding='utf-8')
            self.assertEqual(resolve_model(str(model_dir)), model_dir.resolve())

    def test_pre_asr_manifest_resets_when_frozen_weights_change_but_stays_strict_after_asr(self):
        import os
        from scripts.local_history.storage import Store
        from src.engine.manifest import CHECKPOINT_COMPAT_VERSION, frozen_job
        from windows_app import settings as win_settings, worker

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            key = '2' * 64
            job = {'id': '2001', 'kind': 'campus', 'course_id': '38146', 'sub_id': '730144', 'date': '2026-12-15'}
            settings = {'local_key': key, 'workspace_mode': 'personal', 'values': {}}
            model_dir = root / 'model'
            model_dir.mkdir()
            old_identity = {'kind': 'torch_cuda', 'name': 'RTX 4050', 'weights_hash': 'oldhash'}
            new_identity = {'kind': 'torch_cuda', 'name': 'RTX 4050', 'weights_hash': 'newhash'}
            rules = {name: os.environ.get(name, '') for name in (
                'COURSE_IDS', 'COURSE_SESSION_RULES', 'COURSE_SESSION_EXCLUSIONS', 'COURSE_SESSION_OVERRIDE_DATES',
            )}
            tag = f"{job['course_id']}-{job['sub_id']}"
            seen = []

            def fake_process(st, manifest, target, _deadline, **_kwargs):
                seen.append(dict(manifest))
                cand = st.root / tag / 'candidate.db'
                cand.parent.mkdir(parents=True, exist_ok=True)
                cand.write_bytes(b'sqlite')
                return 'complete'

            def fake_note_payload(_cand, cid, sid):
                return {'course_id': cid, 'sub_id': sid, 'title': '第1讲', 'summary': 'ok'}

            # Case 1: 0 ASR rows -> stale manifest with old weights_hash is cleanly reset.
            store = Store(root / 'jobs' / job['id'], key)
            stale = dict(
                frozen_job(
                    run_id=job['id'], model_path=str(model_dir), backend=old_identity,
                    targets=[worker._target(job)], repository='personal', cloud_review=False, session_rules=rules,
                ),
                baseline_revision='personal',
                source_sha256='0' * 64,
                initial_source_sha256='0' * 64,
                checkpoint_compat_version=CHECKPOINT_COMPAT_VERSION,
            )
            store.save('manifest.enc', stale)
            store.save(tag + '.enc', {'rows': [], 'review': {}})
            (store.root / tag).mkdir(parents=True, exist_ok=True)
            (store.root / tag / 'candidate.db').write_bytes(b'stale')

            with patch('scripts.local_history.runtime.process', side_effect=fake_process), \
                 patch('windows_app.library.note_payload', side_effect=fake_note_payload), \
                 patch('windows_app.worker.configure_ai'), \
                 patch('windows_app.worker._summary_provider_snapshot', return_value={'agy_enabled': False, 'agy_model': None, 'routes': None, 'providers': None}):
                res = worker._campus(store, settings, job, model_dir, new_identity, lambda: False)
            self.assertEqual(res, {'status': 'complete'})
            self.assertEqual(seen[-1]['backend']['weights_hash'], 'newhash')

            # Case 2: non-empty ASR rows -> mismatch still raises ClientError strictly.
            store2 = Store(root / 'jobs' / '2002', key)
            job2 = dict(job, id='2002')
            stale2 = dict(
                frozen_job(
                    run_id=job2['id'], model_path=str(model_dir), backend=old_identity,
                    targets=[worker._target(job2)], repository='personal', cloud_review=False, session_rules=rules,
                ),
                baseline_revision='personal',
                source_sha256='0' * 64,
                initial_source_sha256='0' * 64,
                checkpoint_compat_version=CHECKPOINT_COMPAT_VERSION,
            )
            store2.save('manifest.enc', stale2)
            store2.save(tag + '.enc', {'rows': [{'index': 0, 'text': 'hello'}], 'review': {}})
            with patch('windows_app.worker.configure_ai'), \
                 patch('windows_app.worker._summary_provider_snapshot', return_value={'agy_enabled': False, 'agy_model': None, 'routes': None, 'providers': None}):
                with self.assertRaises(win_settings.ClientError) as ctx:
                    worker._campus(store2, settings, job2, model_dir, new_identity, lambda: False)
            self.assertIn('模型、课程或设置与原任务不一致', str(ctx.exception))

    def test_windows_mcp_server_read_only_tools_and_concurrent_controller_lock(self):
        import base64
        from scripts.local_history import annotations as ann_mod
        from scripts.local_history.storage import Store
        from windows_app.controller import Controller
        from windows_app.mcp_server import MCPServer, NotesRepository
        from windows_app.settings import Settings

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            key = Settings(ws).load()['local_key']
            # Seed one encrypted remote note with a figure and one encrypted local note
            cache_store = Store(ws / 'notes-cache', key)
            fig_bytes = base64.b64encode(b'\x89PNG\r\n\x1a\nfake').decode('ascii')
            remote_payload = {
                'id': 'data:555',
                'sub_id': '555',
                'course_id': '101',
                'course_title': '数值分析',
                'date': '2026-12-10',
                'title': '牛顿迭代法',
                'term_label': '2026-2027 秋季学期',
                'source': 'data',
                'summary': '## 收敛阶\n\n牛顿法具有局部二阶收敛性。',
                'transcript': '老师讲解了二阶收敛证明。',
                'figures': {
                    'figures': [{
                        'id': 'abcdef1234567890',
                        'caption': '收敛曲线示意',
                        'seconds': 125,
                        'mime': 'image/png',
                        'data': fig_bytes,
                    }],
                },
            }
            cache_store.save('lecture-555.enc', remote_payload)
            cache_store.save('index.enc', {
                'lectures': [{
                    'id': 'data:555',
                    'sub_id': '555',
                    'course_id': '101',
                    'course_title': '数值分析',
                    'date': '2026-12-10',
                    'title': '牛顿迭代法',
                    'term_label': '2026-2027 秋季学期',
                    'source': 'data',
                }],
            })

            q_store = Store(ws / 'queue', key)
            q_store.save('queue.enc', {
                'paused': False,
                'jobs': [{'id': '9001', 'kind': 'campus', 'course_id': '202', 'sub_id': '888', 'title': '特征值', 'course_title': '矩阵论', 'date': '2026-12-12', 'status': 'complete'}],
            })
            Store(ws / 'jobs' / '9001', key).save('note.enc', {
                'id': 'local:9001',
                'sub_id': '888',
                'course_id': '202',
                'course_title': '矩阵论',
                'date': '2026-12-12',
                'title': '特征值',
                'term_label': '个人笔记',
                'source': 'local',
                'summary': '## 谱定理\n\n实对称矩阵可正交对角化。',
                'transcript': '',
            })

            ann_store = Store(ws / 'annotations', key)
            ann_mod.upsert_item(ann_store, {
                'note_id': 'data:555',
                'sub_id': '555',
                'course_id': '101',
                'course_title': '数值分析',
                'date': '2026-12-10',
                'lecture_title': '牛顿迭代法',
                'kind': 'highlight',
                'tag': '待复习',
                'quote': '局部二阶收敛性',
                'note': '考试常考',
            })

            # Hold the live Controller open (locking queue/run.lock) while MCP queries all tools!
            ctrl = Controller(ws)
            try:
                srv = MCPServer(NotesRepository(ws))
                init = srv.handle_message({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-03-26'}})
                self.assertEqual(init['result']['serverInfo']['name'], 'icoursenotes-local')
                tools = srv.handle_message({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'})['result']['tools']
                self.assertEqual([t['name'] for t in tools], ['list_notes', 'search_notes', 'read_note', 'list_annotations', 'get_note_figure'])

                listed = json.loads(srv.handle_message({
                    'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
                    'params': {'name': 'list_notes', 'arguments': {}},
                })['result']['content'][0]['text'])
                self.assertEqual(listed['total'], 2)

                searched = json.loads(srv.handle_message({
                    'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call',
                    'params': {'name': 'search_notes', 'arguments': {'query': '二阶收敛'}},
                })['result']['content'][0]['text'])
                self.assertEqual(searched['count'], 1)
                self.assertEqual(searched['results'][0]['note_id'], 'data:555')

                read_res = srv.handle_message({
                    'jsonrpc': '2.0', 'id': 5, 'method': 'tools/call',
                    'params': {'name': 'read_note', 'arguments': {'note_id': 'data:555'}},
                })['result']['content'][0]['text']
                self.assertIn('收敛曲线示意', read_res)
                self.assertNotIn(fig_bytes, read_res)
                self.assertIn('考试常考', read_res)

                anns = json.loads(srv.handle_message({
                    'jsonrpc': '2.0', 'id': 6, 'method': 'tools/call',
                    'params': {'name': 'list_annotations', 'arguments': {'unresolved_only': True}},
                })['result']['content'][0]['text'])
                self.assertEqual(anns['total'], 1)
                self.assertEqual(anns['unresolved_count'], 1)

                fig_res = srv.handle_message({
                    'jsonrpc': '2.0', 'id': 7, 'method': 'tools/call',
                    'params': {'name': 'get_note_figure', 'arguments': {'note_id': 'data:555', 'figure_id': 'abcdef'}},
                })['result']
                self.assertFalse(fig_res['isError'])
                self.assertEqual(fig_res['content'][1]['type'], 'image')
                self.assertEqual(fig_res['content'][1]['mimeType'], 'image/png')
                self.assertEqual(fig_res['content'][1]['data'], fig_bytes)
            finally:
                ctrl.close()

    def test_windows_mcp_config_install_uninstall_and_rpc_handlers(self):
        import os
        import tomllib
        from windows_app import mcp_config, rpc

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            ws = base / 'workspace'
            ws.mkdir()
            home = base / 'home'
            appdata = base / 'appdata'
            (home / '.gemini' / 'config').mkdir(parents=True)
            (home / '.codex').mkdir(parents=True)
            appdata.mkdir(parents=True)

            # Seed existing user settings in JSON and TOML
            ag_cfg = home / '.gemini' / 'config' / 'mcp_config.json'
            ag_cfg.write_text(json.dumps({'mcpServers': {'other': {'command': 'foo'}}}), encoding='utf-8')
            codex_cfg = home / '.codex' / 'config.toml'
            codex_cfg.write_text('model = "gpt-5"\n\n[mcp_servers.other]\ncommand = "bar"\n', encoding='utf-8')

            with patch.dict(os.environ, {'ICOURSE_MCP_HOME': str(home), 'ICOURSE_MCP_APPDATA': str(appdata)}):
                status0 = mcp_config.mcp_status_payload(ws)
                self.assertEqual(status0['detected_count'], 2)
                self.assertEqual(status0['connected_count'], 0)

                srv = rpc.RpcServer(lambda _w: None, ws, max_workers=1)
                try:
                    installed = srv.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'mcp.install'})['result']
                    self.assertTrue(installed['up_to_date'])
                    self.assertEqual(installed['connected_count'], 2)

                    ag_data = json.loads(ag_cfg.read_text(encoding='utf-8'))
                    self.assertIn('other', ag_data['mcpServers'])
                    self.assertEqual(ag_data['mcpServers']['icoursenotes']['args'][1], 'windows_app.mcp_server')

                    codex_data = tomllib.loads(codex_cfg.read_text(encoding='utf-8'))
                    self.assertEqual(codex_data['model'], 'gpt-5')
                    self.assertIn('other', codex_data['mcp_servers'])
                    self.assertEqual(codex_data['mcp_servers']['icoursenotes']['args'][1], 'windows_app.mcp_server')

                    # Idempotent re-install
                    installed2 = srv.dispatch({'jsonrpc': '2.0', 'id': 2, 'method': 'mcp.install'})['result']
                    self.assertTrue(installed2['up_to_date'])

                    # Uninstall preserves unrelated entries
                    uninstalled = srv.dispatch({'jsonrpc': '2.0', 'id': 3, 'method': 'mcp.uninstall', 'params': {'agent': 'codex'}})['result']
                    self.assertEqual(uninstalled['connected_count'], 1)
                    codex_after = tomllib.loads(codex_cfg.read_text(encoding='utf-8'))
                    self.assertIn('other', codex_after['mcp_servers'])
                    self.assertNotIn('icoursenotes', codex_after['mcp_servers'])

                    # Malformed JSON/TOML refused without overwriting
                    ag_cfg.write_text('{bad json', encoding='utf-8')
                    err = srv.dispatch({'jsonrpc': '2.0', 'id': 4, 'method': 'mcp.install', 'params': {'agent': 'antigravity'}})
                    self.assertIn('error', err)
                    self.assertEqual(ag_cfg.read_text(encoding='utf-8'), '{bad json')
                finally:
                    srv.close()

            # Verify Windows npm-installed codex.exe detection uses host Path class
            host_path_cls = type(Path())
            codex_exe = (
                appdata / 'npm' / 'node_modules' / '@openai' / 'codex' / 'node_modules' / '@openai'
                / 'codex-win32-x64' / 'vendor' / 'x86_64-pc-windows-msvc' / 'bin' / 'codex.exe'
            )
            codex_exe.parent.mkdir(parents=True, exist_ok=True)
            codex_exe.write_bytes(b'MZ')
            with patch('src.ai.cli_provider.os.name', 'nt'), \
                 patch('src.ai.cli_provider.Path', host_path_cls), \
                 patch('windows_app.mcp_config.os.name', 'nt'), \
                 patch('windows_app.mcp_config.Path', host_path_cls), \
                 patch('src.ai.cli_provider.shutil.which', return_value=None), \
                 patch.dict(os.environ, {'APPDATA': str(appdata), 'HOME': str(home), 'USERPROFILE': str(home), 'ICOURSE_MCP_HOME': ''}):
                catalog = {a['id']: a for a in mcp_config.mcp_agents_catalog()}
                self.assertTrue(catalog['codex']['detected'])

    def test_release_model_runs_gc_and_frees_gpu_before_exclusive_lock_exit(self):
        import gc
        import inspect
        from windows_app.torch_backend import TorchCudaTranscriber
        from scripts.local_history import runtime as rt

        events = []

        class FakeTorch:
            class cuda:
                @staticmethod
                def empty_cache():
                    events.append('empty_cache')

                @staticmethod
                def ipc_collect():
                    events.append('ipc_collect')

        backend = TorchCudaTranscriber.__new__(TorchCudaTranscriber)
        backend._model = object()
        backend._torch = FakeTorch
        with patch.object(gc, 'collect', side_effect=lambda: events.append('gc')):
            backend.release_model()
        self.assertIsNone(backend._model)
        self.assertIsNone(backend._torch)
        self.assertEqual(events, ['gc', 'empty_cache', 'ipc_collect'])

        # Verify runtime.process calls transcriber.release_model() inside exclusive_gpu's finally block.
        src = inspect.getsource(rt.process)
        lock_idx = src.index('with exclusive_gpu(')
        transcribe_idx = src.index('transcribe_pending(', lock_idx)
        release_idx = src.index('transcriber.release_model()', transcribe_idx)
        summary_idx = src.index('stage(stage_names.SUMMARY)', release_idx)
        self.assertLess(lock_idx, transcribe_idx)
        self.assertLess(transcribe_idx, release_idx)
        self.assertLess(release_idx, summary_idx)

    def test_worker_error_message_surfaces_ai_output_limit_guidance(self):
        from windows_app import worker

        msg = worker._error_message(RuntimeError('All LLM models failed:\ndeepseek/deepseek-flash: AI output limit reached'))
        self.assertIn('max_tokens', msg)
        self.assertIn('65536', msg)
        self.assertNotIn('deepseek-flash', msg)
        self.assertEqual(
            worker._error_message(RuntimeError('Incomplete AI response')),
            'AI 返回内容不完整，请重试或检查模型服务状态。',
        )


if __name__ == '__main__':
    unittest.main()

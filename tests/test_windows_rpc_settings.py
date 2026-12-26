import json
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch

from windows_app import rpc
from windows_app.settings import ClientError

if __package__:
    from .windows_rpc_support import FakeController
else:
    from windows_rpc_support import FakeController


class SettingsAndAccountsRpcTests(unittest.TestCase):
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

    def test_legacy_accounts_discovery_and_migration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'ws'
            uid_reg = '0123456789abcdef0123456789abcdef'
            uid_disk = 'fedcba9876543210fedcba9876543210'
            (root / 'Accounts' / uid_disk).mkdir(parents=True)
            (root / 'accounts.json').write_text(json.dumps({uid_reg: '已编辑名称'}), encoding='utf-8')

            server = rpc.RpcServer(FakeController, root, max_workers=1)
            try:
                with patch('windows_app.rpc_state.default_workspace', return_value=root), \
                     patch('windows_app.rpc_state._discover_legacy_accounts', return_value={uid_reg: '旧名称', uid_disk: f'账号 · {uid_disk[:6]}'}):
                    res = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'accounts.list'})['result']
                by_id = {a['id']: a for a in res['accounts']}
                self.assertTrue(res['legacy_migrated'])
                self.assertEqual(by_id[uid_reg]['name'], '已编辑名称')
                self.assertIn(uid_disk, by_id)
                persisted = json.loads((root / 'accounts.json').read_text(encoding='utf-8'))
                self.assertIn(uid_disk, persisted)
            finally:
                server.close()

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


class SummaryPromptsRpcTests(unittest.TestCase):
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


if __name__ == '__main__':
    unittest.main()

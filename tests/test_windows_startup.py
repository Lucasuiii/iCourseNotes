import json
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch

from windows_app import controller as controller_mod
from windows_app import rpc


def _fake_cuda_status(*, state='ready', gpu_available=True, deps_installed=True, gpu_name='RTX 4090'):
    return {
        'state': state,
        'deps_installed': deps_installed,
        'cuda_build': gpu_available,
        'gpu_available': gpu_available,
        'torch_version': '2.11.0+cu128' if deps_installed else None,
        'cuda_version': '12.8' if gpu_available else None,
        'qwen_asr_version': '0.0.6' if deps_installed else None,
        'gpu_name': gpu_name if gpu_available else None,
        'gpu_error': None,
        'site_dir': '/tmp/cuda-site',
        'pinned_torch': '2.11.0+cu128',
        'pinned_qwen_asr': '0.0.6',
        'message': 'ok' if gpu_available else 'no gpu',
    }


class WindowsStartupOptimizationTests(unittest.TestCase):
    def test_probe_timeout_does_not_report_missing_cuda(self):
        import subprocess
        from windows_app import cuda_setup

        def timeout(cmd, **kwargs):
            self.assertGreater(kwargs['timeout'], 25)
            raise subprocess.TimeoutExpired(cmd, kwargs['timeout'])

        probe = cuda_setup.cuda_status(runner=timeout)
        self.assertEqual(probe['state'], 'probe_failed')
        self.assertIn('超时', probe['gpu_error'])
        merged = rpc._merge_cuda_status({'missing': ['git']}, probe)
        self.assertEqual(merged['missing'], ['git'])
        self.assertEqual(merged['recognition_missing'], [])

    def test_controller_settings_uses_diagnostic_without_doctor_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl = controller_mod.Controller(Path(tmp))
            try:
                diag_calls = []

                def fake_diag(values, *, check_gpu=True, ai=None, workspace_mode=None):
                    diag_calls.append({
                        'values': values,
                        'check_gpu': check_gpu,
                        'ai': ai,
                        'workspace_mode': workspace_mode,
                    })
                    return {
                        'configured': sorted(k for k, v in values.items() if v),
                        'reader_missing': [],
                        'campus_missing': [],
                        'recognition_missing': [],
                        'gpu': None,
                        'missing': [],
                        'model_path': '',
                        'vad_path': '',
                        'course_ids': '',
                        'workspace_mode': workspace_mode,
                        'doubao_enabled': False,
                        'agy_enabled': False,
                        'agy_available': False,
                        'agy_model': 'auto',
                        'repository': 'Lucasuiii/iCourseNotes',
                        'suggested_project': None,
                    }

                with patch.object(controller_mod, 'diagnostic', fake_diag), \
                     patch.object(ctrl, '_request', side_effect=AssertionError('doctor worker should not run')):
                    result = ctrl.settings()

                self.assertEqual(len(diag_calls), 1)
                self.assertFalse(diag_calls[0]['check_gpu'])
                self.assertEqual(result['workspace_mode'], 'personal')
                self.assertEqual(result['local_course_mode'], 'follow')
                self.assertIn('ai', result)
                self.assertEqual(result['cloud_courses'], '')
            finally:
                ctrl.close()

    def test_settings_save_and_import_do_not_spawn_gpu_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            project_dir = Path(tmp) / 'legacy_project'
            project_dir.mkdir()
            (project_dir / '.env.local').write_text('STUID=20260001\nUISPSW=secret-pw\n', encoding='utf-8')

            ctrl = controller_mod.Controller(Path(tmp) / 'ws')
            try:
                cuda_calls = 0

                def counting_cuda(*, check_gpu=True):
                    nonlocal cuda_calls
                    cuda_calls += 1
                    return _fake_cuda_status()

                server = rpc.RpcServer(lambda _ws: ctrl, ctrl.workspace, max_workers=1)
                try:
                    with patch('windows_app.rpc.cuda_setup.cuda_status', counting_cuda), \
                         patch.object(ctrl, '_request', side_effect=AssertionError('worker must not run')):
                        saved = server.dispatch({
                            'jsonrpc': '2.0',
                            'id': 1,
                            'method': 'settings.save',
                            'params': {'payload': {'STUID': '20260002'}},
                        })['result']
                        imported = server.dispatch({
                            'jsonrpc': '2.0',
                            'id': 2,
                            'method': 'settings.import_project',
                            'params': {'path': str(project_dir)},
                        })['result']
                finally:
                    server.close()

                self.assertEqual(cuda_calls, 0)
                self.assertIn('STUID', saved['configured'])
                self.assertEqual(imported['cuda_env']['state'], 'pending')
                self.assertFalse(imported['cuda_env']['gpu_available'])
                self.assertNotIn('cuda', imported['missing'])
                self.assertNotIn('qwen_asr', imported['missing'])
            finally:
                ctrl.close()

    def test_settings_get_single_probe_fast_pending_and_env_doctor_live(self):
        with tempfile.TemporaryDirectory() as tmp:
            secret_key = 'sk-startup-secret-key'
            ai_cfg = {
                'primary': 's1',
                'services': [{'id': 's1', 'name': 'OpenAI', 'kind': 'openai', 'model': 'gpt-4.1', 'key': secret_key}],
                'tasks': {},
            }

            class StubController:
                def __init__(self, ws):
                    self.workspace = ws
                    self.work = types.SimpleNamespace(load=lambda: {'values': {}, 'ai': ai_cfg})

                def close(self):
                    pass

                def settings(self):
                    return {
                        'missing': ['ffmpeg', 'qwen_asr'],
                        'recognition_missing': ['ffmpeg', 'qwen_asr'],
                        'gpu': None,
                        'repository': 'Lucasuiii/iCourseNotes',
                        'ai': ai_cfg,
                    }

            cuda_calls = []

            def counting_cuda(*, check_gpu=True):
                cuda_calls.append(check_gpu)
                if len(cuda_calls) == 1:
                    return _fake_cuda_status(state='ready', gpu_available=True, deps_installed=True, gpu_name='RTX 4090')
                return _fake_cuda_status(state='cuda_build_no_gpu', gpu_available=False, deps_installed=True)

            diag_calls = []

            def fake_diag(_values, *, check_gpu=True, ai=None, workspace_mode=None):
                diag_calls.append(check_gpu)
                return {
                    'missing': ['ffmpeg', 'qwen_asr'],
                    'recognition_missing': ['ffmpeg', 'qwen_asr'],
                    'gpu': None,
                    'repository': 'Lucasuiii/iCourseNotes',
                }

            server = rpc.RpcServer(StubController, Path(tmp), max_workers=1)
            try:
                with patch('windows_app.rpc.cuda_setup.cuda_status', counting_cuda), \
                     patch('windows_app.settings.diagnostic', fake_diag):
                    # 1. Default settings.get performs exactly one full cuda_status probe.
                    full = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'settings.get'})['result']
                    self.assertEqual(cuda_calls, [True])
                    self.assertEqual(full['cuda_env']['state'], 'ready')
                    self.assertEqual(full['gpu'], 'RTX 4090')
                    self.assertNotIn('cuda', full['missing'])
                    self.assertNotIn('qwen_asr', full['missing'])
                    self.assertIn('ffmpeg', full['missing'])
                    self.assertNotIn(secret_key, json.dumps(full))

                    # 2. fast:true does not call cuda_status and returns explicit pending state.
                    fast = server.dispatch({
                        'jsonrpc': '2.0',
                        'id': 2,
                        'method': 'settings.get',
                        'params': {'fast': True},
                    })['result']
                    self.assertEqual(cuda_calls, [True])
                    self.assertEqual(fast['cuda_env']['state'], 'pending')
                    self.assertFalse(fast['cuda_env']['gpu_available'])
                    self.assertFalse(fast['cuda_env']['deps_installed'])
                    self.assertIsNone(fast['gpu'])
                    self.assertNotIn('cuda', fast['missing'])
                    self.assertNotIn('qwen_asr', fast['missing'])
                    self.assertNotIn('cuda', fast['recognition_missing'])
                    self.assertNotIn('qwen_asr', fast['recognition_missing'])
                    self.assertIn('ffmpeg', fast['missing'])
                    self.assertNotIn(secret_key, json.dumps(fast))

                    # 3. env.doctor always probes live and merges with the same logic.
                    doc = server.dispatch({'jsonrpc': '2.0', 'id': 3, 'method': 'env.doctor'})['result']
                    self.assertEqual(cuda_calls, [True, True])
                    self.assertEqual(diag_calls, [False])
                    self.assertEqual(doc['cuda_env']['state'], 'cuda_build_no_gpu')
                    self.assertIsNone(doc['gpu'])
                    self.assertIn('cuda', doc['missing'])
                    self.assertIn('cuda', doc['recognition_missing'])
                    self.assertNotIn('qwen_asr', doc['missing'])
                    self.assertNotIn(secret_key, json.dumps(doc))
            finally:
                server.close()

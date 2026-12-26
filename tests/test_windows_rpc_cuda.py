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


class CudaSetupAndModelTests(unittest.TestCase):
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

    def test_cuda_setup_pid_alive_exact_csv_match(self):
        from windows_app import cuda_setup

        csv_out = '"python.exe","1234","Console","1","12,340 K"\n'
        with patch.object(cuda_setup.os, 'name', 'nt'), \
             patch('windows_app.cuda_setup.subprocess.run', return_value=types.SimpleNamespace(returncode=0, stdout=csv_out)):
            self.assertFalse(cuda_setup._pid_alive(12))
            self.assertFalse(cuda_setup._pid_alive(340))
            self.assertTrue(cuda_setup._pid_alive(1234))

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

    def test_cuda_setuptools_and_no_build_isolation_contract(self):
        from windows_app import cuda_setup

        repo_root = Path(__file__).resolve().parents[1]
        in_text = (repo_root / 'requirements' / 'tauri-runtime.in').read_text(encoding='utf-8')
        self.assertIn('setuptools', in_text)
        cmd = cuda_setup.build_cuda_pip_command(Path('/tmp/site'), Path('/tmp/cache'), Path('/tmp/c.txt'))
        self.assertIn('--no-build-isolation', cmd)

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


class EnvProgressTests(unittest.TestCase):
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


if __name__ == '__main__':
    unittest.main()

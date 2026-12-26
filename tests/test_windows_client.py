"""Windows client state and CUDA dispatch exercised without a physical GPU."""
from contextlib import nullcontext
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch
import wave

from windows_app.controller import Controller
from windows_app.cuda import CudaUnavailable, cuda_identity
from windows_app.settings import ClientError, Settings
from windows_app.torch_backend import TorchCudaTranscriber, _weight_reader


class WindowsClientTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='课堂 工作区')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_local_review_is_version_bound_and_never_publishes(self):
        device = Controller(self.root)
        self.addCleanup(device.close)
        for sid in ('1', '2'):
            job = dict(id=sid, course_id='10', sub_id=sid, kind='campus', status='awaiting_content_review')
            device._state['jobs'].append(job)
            store = device._job_store(sid)
            store.save('note.enc', dict(id='local:'+sid, title='题目', course_title='数学', date='2026-12-01',
                                        term_label='本机', source='local', publishable=True, summary='原文'))
            store.save_bytes('candidate.db.enc', b'candidate')
            store.save('manifest.enc', {})
            store.save('10-' + sid + '.enc', {})
        versions = {row['id']: row['review_version'] for row in device.list_notes()}
        with patch.object(device, '_request') as request:
            device.reprocess('local:2', 'review', versions['local:2'])
            self.assertEqual(request.call_args.args, ('reprocess',))
            self.assertEqual(request.call_args.kwargs['job']['reprocess_stage'], 'review')
            store.save('note.enc', dict(store.read('note.enc'), figures=['changed']))
            with self.assertRaises(ClientError):
                device.reprocess('local:2', 'summary', versions['local:2'])
            self.assertEqual(device.approve_many(versions), ['local:2'])
            self.assertEqual(device.read_note('local:1')['status'], 'awaiting_publication')
            self.assertFalse(device.read_note('local:2')['approved'])
            with self.assertRaises(ClientError):
                device.reprocess('local:1', 'figures', versions['local:1'])
            request.assert_called_once()

    def test_current_term_uses_authenticated_session_and_no_remote_key(self):
        from windows_app.worker import current_courses
        session = object()
        def check(values, *, on_verified):
            on_verified(session)
            return 'direct'
        with patch('src.runtime.desktop_checks.check_campus', side_effect=check), \
                patch('src.api.personal_courses.my_courses', return_value=[{'id':'8'}]) as read:
            self.assertEqual(current_courses({'values':{'STUID':'123', 'UISPSW':'fake'}}), [{'id':'8'}])
            read.assert_called_once_with(session)

    def test_course_override_is_temporary_and_never_expands_empty_selection(self):
        from windows_app.worker import scan_courses
        meta = {'subscribed_course_ids': '1,2'}
        self.assertEqual(scan_courses(['3','3'], meta, [4]), ['3'])
        self.assertEqual(scan_courses(None, meta, [4]), ['1','2'])
        self.assertEqual(scan_courses(None, {}, [4]), ['4'])
        with self.assertRaises(ClientError):
            scan_courses([], meta, [4])
        with self.assertRaises(ValueError):
            scan_courses(['bad'], meta, [4])

    def test_worker_crash_preserves_native_exit_code_without_output(self):
        controller = Controller(self.root)
        self.addCleanup(controller.close)
        for code in (0xC0000005, -1073741819):
            with patch('windows_app.controller.subprocess.run', return_value=subprocess.CompletedProcess(
                    [], code, stdout=b'')), self.assertRaisesRegex(ClientError, '0xC0000005'):
                controller._request('doctor')

    def test_windows_weight_reader_restores_transformers_on_failure(self):
        def original(path, **options):
            return options
        utils = SimpleNamespace(safe_open=original)
        with patch.object(sys, 'platform', 'win32'), patch.dict(sys.modules, {
                'transformers': SimpleNamespace(modeling_utils=utils)}):
            with self.assertRaisesRegex(RuntimeError, 'failed'), _weight_reader():
                self.assertEqual(utils.safe_open('shard', framework='pt'), {'framework':'pt', 'backend':'pread'})
                raise RuntimeError('failed')
            self.assertIs(utils.safe_open, original)

    def test_cuda_uses_explicit_device_and_gpu_parameters(self):
        torch = ModuleType('torch')
        torch.__version__ = 'test'
        torch.version = SimpleNamespace(cuda='12.8')
        torch.bfloat16 = object()
        torch.float16 = object()
        tensor = type('Tensor', (), {'__add__': lambda self, n: SimpleNamespace(item=lambda: n+1)})()
        torch.ones = lambda size, device: tensor if size == 1 and device == 'cuda:0' else None
        torch.cuda = SimpleNamespace(is_available=lambda: True, device=lambda _: nullcontext(),
            get_device_name=lambda _: 'Fixture GPU', is_bf16_supported=lambda **_: True,
            empty_cache=lambda: None)
        qwen = ModuleType('qwen_asr')
        calls = []

        def load(path, **kwargs):
            calls.append((path, kwargs))
            return SimpleNamespace(model=SimpleNamespace(parameters=lambda: [SimpleNamespace(is_cuda=True)]))

        qwen.Qwen3ASRModel = SimpleNamespace(from_pretrained=load)
        (self.root/'config.json').write_text('{}')
        (self.root/'preprocessor_config.json').write_text('{}')
        (self.root/'tokenizer_config.json').write_text('{}')
        (self.root/'model.safetensors').touch()
        with patch.dict(sys.modules, {'torch': torch, 'qwen_asr': qwen,
                                      'transformers': SimpleNamespace(modeling_utils=SimpleNamespace(safe_open=open))}):
            backend = TorchCudaTranscriber(self.root)
            backend._init()
            backend._init()
            backend.release_model()
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][1]['device_map'], 'cuda:0')
            self.assertIs(calls[0][1]['dtype'], torch.bfloat16)
            self.assertEqual(calls[0][1]['attn_implementation'], 'sdpa')
            self.assertEqual(calls[0][1]['max_inference_batch_size'], 2)
            torch.cuda.is_available = lambda: False
            with self.assertRaises(CudaUnavailable):
                cuda_identity()

    def test_cuda_b2_batches_pairs_and_falls_back_cleanly_on_oom(self):
        import numpy as np

        (self.root / 'config.json').write_text('{}')
        (self.root / 'preprocessor_config.json').write_text('{}')
        (self.root / 'tokenizer_config.json').write_text('{}')
        (self.root / 'model.safetensors').touch()
        backend = TorchCudaTranscriber(self.root)
        torch_mod = ModuleType('torch')
        torch_mod.inference_mode = nullcontext
        emptied = []
        torch_mod.cuda = SimpleNamespace(empty_cache=lambda: emptied.append(True))
        backend._torch = torch_mod
        transcribe_calls = []

        class FakeModel:
            def __init__(self):
                self.max_new_tokens = 2048
                self.model = SimpleNamespace(generate=lambda **kw: None)
                self.processor = SimpleNamespace(tokenizer=SimpleNamespace(encode=lambda text, add_special_tokens=False: list(range(max(1, len(text))))))

            def transcribe(self, *, audio, context, language):
                if isinstance(audio, list):
                    transcribe_calls.append(('batch', len(audio)))
                    if len(transcribe_calls) == 2:
                        raise RuntimeError('CUDA out of memory.')
                    return [SimpleNamespace(text=f'段{idx}') for idx in range(len(audio))]
                transcribe_calls.append(('single', 1))
                return [SimpleNamespace(text='单路')]

        backend._model = FakeModel()
        transformers_mod = ModuleType('transformers')
        transformers_mod.StoppingCriteriaList = list
        # 100s audio splits into >=4 sub-clips -> first pair succeeds via B2, second pair OOMs -> falls back to B1.
        samples = np.zeros(100 * 16000, dtype=np.float32)
        with patch.dict(sys.modules, {'torch': torch_mod, 'transformers': transformers_mod}):
            out = backend._decode(samples, context='', phase='normal', deadline=time.monotonic() + 120)
        self.assertEqual(out['quality_state'], 'recognized')
        self.assertEqual(transcribe_calls[0], ('batch', 2))
        self.assertEqual(transcribe_calls[1], ('batch', 2))
        self.assertTrue(any(kind == 'single' for kind, _ in transcribe_calls[2:]))
        self.assertEqual(backend._active_cuda_batch, 1)
        self.assertTrue(emptied)
        self.assertIn('段0段1', out['text'])
        self.assertIn('单路', out['text'])

    def test_window_settings_keep_local_key_and_do_not_replace_remote_key(self):
        settings = Settings(self.root)
        initial = settings.load()['local_key']
        settings.save({'DB_ENCRYPTION_KEY': 'x'*64, 'GITHUB_REPOSITORY': 'example/notes'})
        settings.save({'STUID': '123456', 'UISPSW': 'synthetic password'})
        snapshot = settings.load()
        self.assertEqual(snapshot['local_key'], initial)
        self.assertEqual(snapshot['values']['GITHUB_REPOSITORY'], 'example/notes')
        self.assertEqual(snapshot['values']['UISPSW'], 'synthetic password')
        with self.assertRaises(ClientError):
            settings.save({'DB_ENCRYPTION_KEY': 'y'*64})
        with self.assertRaises(ClientError):
            settings.save({'GITHUB_REPOSITORY': 'example/another'})

    def test_queue_pause_reuses_workspace_and_persists_finished_notes(self):
        device = Controller(self.root)
        self.addCleanup(device.close)
        audio = self.root/'含 空格.wav'
        audio.touch()
        started = threading.Event()
        attempts = []

        def run(command, *, job):
            self.assertEqual(command, 'run')
            job_store = device._job_store(job['id'])
            attempts.append(job['id'])
            if len(attempts) == 1:
                started.set()
                cutoff = time.monotonic()+4
                while not (job_store.root/'pause').exists():
                    if time.monotonic() >= cutoff:
                        raise ClientError('pause fixture timed out')
                    time.sleep(.01)
                job_store.save('checkpoint.enc', {'count': 1})
                return {'status': 'paused'}
            self.assertEqual(job_store.read('checkpoint.enc')['count'], 1)
            job_store.save('note.enc', {'id':'local:'+job['id'], 'title':job['title'],
                           'course_title':job['course_title'], 'date':job['date'], 'term_label':'本机导入',
                           'source':'local', 'publishable':False, 'summary':'识别结果'})
            return {'status': 'complete'}

        def wait():
            then = time.monotonic()+5
            while device.status()['running'] and time.monotonic() < then:
                time.sleep(.01)
            self.assertFalse(device.status()['running'])

        with patch.object(device, '_request', side_effect=run):
            device.enqueue_file(audio)
            self.assertTrue(started.wait(3))
            device.pause()
            wait()
            self.assertEqual(device.status()['jobs'][0]['status'], 'paused')
            device.resume()
            wait()
        self.assertEqual(len(set(attempts)), 1)
        note, = device.list_notes()
        self.assertEqual(device.read_note(note['id'])['summary'], '识别结果')
        self.assertEqual(device.status()['jobs'][0]['status'], 'complete')
        with self.assertRaises(ClientError):
            device.approve(note['id'])

    def test_second_job_starts_after_acquisition_and_pause_covers_both(self):
        from scripts.local_history.progress import StageProgress

        device = Controller(self.root)
        self.addCleanup(device.close)
        audio = self.root/'recording.wav'
        audio.touch()
        acquiring, acquired, second = (threading.Event() for _ in range(3))

        def run(command, *, job):
            job_dir = device._job_store(job['id']).root
            progress = StageProgress(job_dir)
            progress.stage('acquisition')
            if job['title'] == '1':
                acquiring.set()
                if not acquired.wait(4):
                    return {'status': 'failed'}
                progress.stage('asr')
            elif job['title'] == '2':
                second.set()
            else:
                self.fail('A third worker started in a full queue.')
            deadline = time.monotonic()+4
            while not (job_dir/'pause').exists() and time.monotonic() < deadline:
                time.sleep(.01)
            return {'status': 'paused' if (job_dir/'pause').exists() else 'failed'}

        with patch.object(device, '_request', side_effect=run):
            try:
                device.enqueue_file(audio, title='1')
                self.assertTrue(acquiring.wait(3))
                device.enqueue_file(audio, title='2')
                device.enqueue_file(audio, title='3')
                self.assertFalse(second.wait(.5))
                acquired.set()
                self.assertTrue(second.wait(3))
                self.assertEqual(len(device.status()['active_jobs']), 2)
            finally:
                acquired.set()
                queue = device._thread
                device.pause()
                if queue:
                    queue.join(timeout=4)
        self.assertEqual([job['status'] for job in device.status()['jobs']], ['paused', 'paused', 'queued'])

    def test_summary_review_blocked_resume_requires_confirmation_and_is_one_shot(self):
        device = Controller(self.root)
        self.addCleanup(device.close)
        audio = self.root / 'recording.wav'
        audio.touch()
        seen = []

        def run(command, *, job):
            seen.append(job.get('confirm_review_retry'))
            if len(seen) == 1:
                return {'status': 'failed', 'error': '任务未完成（SummaryReviewBlocked）。'}
            return {'status': 'complete'}

        def wait():
            then = time.monotonic() + 5
            while device.status()['running'] and time.monotonic() < then:
                time.sleep(.01)
            self.assertFalse(device.status()['running'])

        with patch.object(device, '_request', side_effect=run):
            device.enqueue_file(audio)
            wait()
            self.assertEqual(device.status()['jobs'][0]['status'], 'failed')
            with self.assertRaises(ClientError):
                device.resume()
            self.assertEqual(len(seen), 1)
            with self.assertRaises(ClientError):
                device.resume(confirmed_review_ids=['stale-id'])
            device.resume(confirmed_review_ids=[device.status()['jobs'][0]['id']])
            wait()
        self.assertEqual(seen, [None, True])
        self.assertNotIn('confirm_review_retry', device.status()['jobs'][0])
        self.assertNotIn('confirm_review_retry', device._store.read('queue.enc')['jobs'][0])
        self.assertEqual(device.status()['jobs'][0]['status'], 'complete')

    def test_worker_emits_only_json_and_reports_environment(self):
        payload = {'root': str(self.root), 'command': 'doctor', 'settings': Settings(self.root).load()}
        result = subprocess.run([sys.executable, '-m', 'windows_app.worker'], input=json.dumps(payload).encode(),
                                capture_output=True, check=True, timeout=60)
        packet = json.loads(result.stdout)
        self.assertTrue(packet['ok'], packet)
        self.assertIn('vad_path', packet['result'])
        self.assertIn('missing', packet['result'])
        self.assertNotIn(payload['settings']['local_key'].encode(), result.stdout)

    @unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg is required for the decoded audio fixture')
    def test_audio_worker_checkpoints_decoded_pcm_then_resumes(self):
        from scripts.local_history.runtime import Paused
        from scripts.local_history.storage import Store
        from src.runtime import config
        from windows_app.worker import _local_file

        audio = self.root/'课程 样例.wav'
        with wave.open(str(audio), 'wb') as wav:
            wav.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
            wav.writeframes(struct.pack('<hh', 1430, -1430)*24000)

        completed = []

        class Fixture:
            def __init__(self, path, *, identity):
                self.last_vad_windows = [(0., 1.), (1., 2.), (2., 3.)]

            def set_terms(self, terms):
                pass

            def prepare_pcm_stream(self, *_args, **_kwargs):
                return self.last_vad_windows

            def recognize_blocks(self, blocks, load, *, checkpoint, timeout, keep_model):
                rows = []
                for block in blocks:
                    self_assert.assertEqual(len(load(block)), block['samples'])
                    completed.append(block['chunk_id'])
                    rows.append(dict(block, text='样例结果'+str(block['chunk_id'])))
                checkpoint(rows)
                return rows

            def release_model(self):
                pass

        self_assert = self
        store = Store(self.root/'task', 'a'*64)
        job = {'id':'1', 'path':str(audio), 'title':'样例录音', 'course_title':'课堂', 'date':'2026-12-02'}
        with patch('windows_app.torch_backend.TorchCudaTranscriber', Fixture), patch.object(config, 'DOUBAO_ASR_API_KEY', ''):
            with self.assertRaises(Paused):
                _local_file(store, {}, job, self.root, {'kind':'fixture'}, lambda: len(completed) == 1)
            self.assertEqual(json.loads((store.root/'resume-state.json').read_text(encoding='utf-8')), {'resuming': False})
            self.assertEqual(completed, [0])
            self.assertEqual(len(store.read('file-state.enc')['rows']), 1)
            snapshot = json.loads((store.root/'stage.json').read_text(encoding='utf-8'))
            self.assertEqual((snapshot['stage'], snapshot['saved_blocks'], snapshot['planned_blocks']), ('asr', 1, 3))
            self.assertNotIn('eta_seconds', snapshot)
            result = _local_file(store, {}, job, self.root, {'kind':'fixture'}, lambda: False)
            self.assertEqual(json.loads((store.root/'resume-state.json').read_text(encoding='utf-8')), {'resuming': True})
        self.assertEqual(completed, [0,1,2])
        self.assertEqual(result['status'], 'complete')
        self.assertTrue(store.read('note.enc')['coverage']['complete'])
        self.assertFalse((store.root/'audio.raw').exists())

    def test_estimate_uses_new_checkpoints_and_is_cleared_by_stage_change(self):
        from scripts.local_history.progress import StageProgress

        reporter = StageProgress(self.root)
        plan = {'blocks': [{'samples': 16000} for _ in range(8)]}
        rows = [{'chunk_id': j} for j in range(8)]
        reporter.begin_asr(plan, rows[:2])
        read = lambda: json.loads((self.root/'stage.json').read_text(encoding='utf-8'))
        self.assertEqual(read()['progress'], .25)
        self.assertNotIn('eta_seconds', read())
        with patch('scripts.local_history.progress.time.monotonic', side_effect=[100, 103, 110]):
            for saved in (3, 4, 5):
                reporter.blocks(plan, rows[:saved])
        self.assertEqual(read()['eta_seconds'], 15)
        reporter.stage('summary')
        self.assertNotIn('progress', read())
        self.assertNotIn('eta_seconds', read())

    def test_progress_relies_on_worker_resume_state_not_manifest_presence(self):
        from windows_app.controller import Controller

        controller = Controller(self.root)
        try:
            job_root = self.root / 'jobs' / '42'
            job_root.mkdir(parents=True, exist_ok=True)
            (job_root / 'manifest.enc').write_bytes(b'new-job-manifest')
            (job_root / 'stage.json').write_text(json.dumps({'stage': 'acquisition'}), encoding='utf-8')
            self.assertFalse(controller._progress('42').get('resuming'))
            (job_root / 'resume-state.json').write_text(json.dumps({'resuming': False}), encoding='utf-8')
            self.assertFalse(controller._progress('42').get('resuming'))
            (job_root / 'resume-state.json').write_text(json.dumps({'resuming': True}), encoding='utf-8')
            self.assertTrue(controller._progress('42').get('resuming'))
        finally:
            controller.close()

    def test_estimate_blends_historical_checkpoint_baseline_after_resume(self):
        from scripts.local_history.progress import StageProgress

        reporter = StageProgress(self.root)
        plan = {'blocks': [{'samples': 160000} for _ in range(10)]}
        prior_rows = [{'chunk_id': j, 'decode_seconds': 30.0} for j in range(4)]
        reporter.begin_asr(plan, prior_rows)
        # Simulate 3 fast silent/break blocks (1s each) right after resume.
        resumed_rows = prior_rows + [{'chunk_id': j, 'decode_seconds': 1.0} for j in range(4, 7)]
        with patch('scripts.local_history.progress.time.monotonic', side_effect=[100.0, 101.0, 102.0]):
            for saved in (5, 6, 7):
                reporter.blocks(plan, resumed_rows[:saved])
        eta = json.loads((self.root / 'stage.json').read_text(encoding='utf-8'))['eta_seconds']
        # Remaining 3 blocks should stay anchored near historical 90s instead of collapsing to ~3s.
        self.assertGreater(eta, 70.0)
        self.assertLess(eta, 100.0)

    def test_reconcile_campus_manifest_migrates_compatible_in_progress_code_updates_safely(self):
        from windows_app.worker import CHECKPOINT_COMPAT_VERSION, reconcile_campus_manifest

        frozen = {
            'run_id': 'job-1',
            'model_path': '/models/qwen',
            'backend': {'kind': 'torch_cuda', 'weights_hash': 'w1', 'vad_sha256': 'v1'},
            'schema': 1,
            'targets': [{'course_id': '1', 'sub_id': '2'}],
        }
        legacy = dict(frozen, baseline_revision='rev1', source_sha256='old-hash')
        migrated, changed = reconcile_campus_manifest(
            legacy, frozen=frozen, source_hash='new-hash', has_finalized_output=False
        )
        self.assertTrue(changed)
        self.assertEqual(migrated['source_sha256'], 'new-hash')
        self.assertEqual(migrated['initial_source_sha256'], 'old-hash')
        self.assertEqual(migrated['checkpoint_compat_version'], CHECKPOINT_COMPAT_VERSION)
        self.assertEqual(len(migrated['source_migrations']), 1)
        self.assertEqual(migrated['source_migrations'][0]['from_source_sha256'], 'old-hash')
        self.assertEqual(migrated['source_migrations'][0]['to_source_sha256'], 'new-hash')

        # Re-checking after migration is a clean no-op.
        same, changed_again = reconcile_campus_manifest(
            migrated, frozen=frozen, source_hash='new-hash', has_finalized_output=False
        )
        self.assertFalse(changed_again)
        self.assertEqual(same['source_sha256'], 'new-hash')

        # Frozen setting changes (e.g., model_path) must still fail closed.
        with self.assertRaises(ClientError):
            reconcile_campus_manifest(
                legacy,
                frozen=dict(frozen, model_path='/models/other'),
                source_hash='new-hash',
                has_finalized_output=False,
            )

        # Higher checkpoint version must refuse unsafe downgrade.
        future = dict(legacy, checkpoint_compat_version=CHECKPOINT_COMPAT_VERSION + 1)
        with self.assertRaises(ClientError):
            reconcile_campus_manifest(
                future, frozen=frozen, source_hash='new-hash', has_finalized_output=False
            )

        # Finalized/reviewed jobs must not silently mutate manifest.enc on code change.
        with self.assertRaises(ClientError):
            reconcile_campus_manifest(
                legacy, frozen=frozen, source_hash='new-hash', has_finalized_output=True
            )

        # In-progress summary provider change migrates with audit trail; finalized change is refused.
        p1 = {'agy_enabled': False, 'agy_model': None, 'cloud_providers': ['deepseek']}
        p2 = {'agy_enabled': True, 'agy_model': 'gemini-4-neon-high', 'cloud_providers': []}
        with_provider = dict(migrated, summary_provider=p1, initial_summary_provider=p1)
        updated, changed_p = reconcile_campus_manifest(
            with_provider, frozen=frozen, source_hash='new-hash',
            has_finalized_output=False, summary_provider=p2,
        )
        self.assertTrue(changed_p)
        self.assertEqual(updated['summary_provider'], p2)
        self.assertEqual(updated['initial_summary_provider'], p1)
        self.assertEqual(len(updated['summary_provider_migrations']), 1)
        with self.assertRaises(ClientError):
            reconcile_campus_manifest(
                with_provider, frozen=frozen, source_hash='new-hash',
                has_finalized_output=True, summary_provider=p2,
            )

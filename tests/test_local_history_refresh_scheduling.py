import json
import os
from pathlib import Path
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from scripts import local_history_refresh as entry
from scripts.local_history.storage import file_hash
from scripts.local_history import runtime
from test_history_refresh import final_candidate
from recognition_fixtures import fixture
from local_history_fixtures import LocalHistoryTestBase


class LocalHistorySchedulingTests(LocalHistoryTestBase):
    def test_retry_pause_and_skip_failed_are_explicit(self):
        args = SimpleNamespace(hours=1,retry_failed=False)
        failed = {'status':'finished','lectures':{'10-1':{'status':'failed'}}}
        self.store.save('progress.enc',failed)
        with patch('scripts.local_history_refresh.verify_resume'), patch('scripts.local_history_refresh.doctor',return_value=0), \
             patch('scripts.local_history.runtime.process',side_effect=runtime.Paused('test')) as process:
            entry.run(self.store,self.manifest,args)
            self.assertEqual(process.call_args.args[2]['sub_id'],'2')
            self.assertEqual(self.store.read('progress.enc')['status'],'paused')
            args.retry_failed=True; process.reset_mock()
            entry.run(self.store,self.manifest,args)
            self.assertEqual(process.call_args.args[2]['sub_id'],'1')

    def test_confirmed_retry_only_applies_to_failed_blocked_lectures(self):
        args = SimpleNamespace(hours=1, retry_failed=True, confirm_review_retry=True)
        self.store.save('progress.enc', {'status': 'finished', 'lectures': {
            '10-1': {'status': 'failed', 'error_type': 'SummaryReviewBlocked'},
            '10-2': {'status': 'paused'},
        }})
        with patch.object(entry, 'verify_resume'), patch.object(entry, 'doctor', return_value=0), \
             patch.object(runtime, 'process', return_value='no_content') as process:
            entry.run(self.store, self.manifest, args)
        self.assertEqual([call.kwargs['confirm_review_retry'] for call in process.call_args_list], [True, False])

    def test_confirm_review_retry_requires_retry_failed_and_clears_blocked_review_once(self):
        with self.assertRaises(ValueError):
            with patch.object(entry, 'REPO', self.root), \
                 patch.dict(os.environ, DB_ENCRYPTION_KEY='k'*64, GITHUB_REPOSITORY=self.manifest['repository']):
                entry.main(['--run-dir', str(self.store.root), 'run', '--confirm-review-retry'])

        target = self.targets[0]
        self.manifest['targets'] = [target]
        self.store.save('manifest.enc', self.manifest)
        tag = target['course_id'] + '-' + target['sub_id']
        path = self.store.root / tag / 'candidate.db'
        path.parent.mkdir(mode=0o700, exist_ok=True)
        files = final_candidate(path, target)
        spec = json.loads(files['specification.json'])
        audio = self.store.root / tag / 'audio.raw'
        audio.write_bytes(b'\x00' * 32)
        spec['requested_audio_acquisition'] = self.manifest['audio_acquisition']
        spec['audio_seconds'] = 600
        spec['audio_diagnostics'] = {'decode_return_code': 0, 'stderr_complete': True,
                                     'pcm_sample_aligned': True, 'decode_error_counts': {}}
        plan, results = fixture()
        rows = [r for v in results for r in v['chunks']]
        spec['plan'] = dict(plan, local_backend=self.manifest['backend'], audio_sha256=file_hash(audio))
        with sqlite3.connect(path) as conn:
            conn.execute('UPDATE lectures SET summary=NULL, summary_model=NULL, processed_at=NULL WHERE sub_id=?', ('1',))
            conn.execute('DELETE FROM meta WHERE key IN (?, ?)', ('summary_review:1', 'summary_figures:1'))
            conn.commit()
        from src.runtime import config
        api = MagicMock()
        api.with_options.return_value.chat.completions.create.side_effect = TimeoutError()
        summarizer = MagicMock()
        summarizer.summarize.return_value = ('完整的新笔记', 'deepseek/test')
        summarizer.summary_review_client.return_value = (api, 'deepseek-flash')
        summarizer.summary_figure_client.return_value = None
        self.store.save(tag + '.enc', {
            'spec': spec, 'review': json.loads(files['review.json']),
            'rows': rows, 'final_rows': rows, 'ppt_complete': True,
            'stage': 'summary',
        })
        self.store.save('progress.enc', {'status': 'finished', 'lectures': {tag: {'status': 'paused'}}})

        fake_client = MagicMock()
        fake_client.get_course_detail.return_value = {'title': '概率论', 'teacher': '教师', 'lectures': [
            {'sub_id': '1', 'sub_title': '2026-10-04 第3节', 'date': '2026-10-04'}]}
        with patch('src.api.auth_recovery.initial_authenticated_session'), \
             patch('scripts.local_history.runtime.choose_access_mode', return_value='direct'), \
             patch('src.api.media_client.create_media_client', return_value=fake_client), \
             patch('scripts.local_history.runtime.check_actions', return_value=[]), \
             patch('src.ai.summarizer.Summarizer', return_value=summarizer), \
             patch('scripts.local_history.backends.MLXTranscriber', return_value=MagicMock()), \
             patch.object(config, 'COURSE_SESSION_RULES', {}), patch.object(config, 'COURSE_SESSION_EXCLUSIONS', {}), \
             patch.object(entry, 'verify_resume'), patch.object(entry, 'doctor', return_value=0), \
             patch.dict(os.environ, DB_ENCRYPTION_KEY='k'*64, GITHUB_REPOSITORY=self.manifest['repository'], SUMMARY_FIGURES='false'):
            args = SimpleNamespace(hours=1, retry_failed=True, allow_active_actions=True,
                                   confirm_review_retry=False, model=Path('/unused'))
            self.assertEqual(entry.run(self.store, self.manifest, args), 2)
            self.assertEqual(self.store.read('progress.enc')['lectures'][tag]['error_type'], 'SummaryReviewBlocked')
            self.assertEqual(entry.run(self.store, self.manifest, args), 2)
            self.assertEqual(api.with_options.return_value.chat.completions.create.call_count, 1)

            api.with_options.return_value.chat.completions.create.side_effect = None
            api.with_options.return_value.chat.completions.create.return_value = SimpleNamespace(
                choices=[SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content='{"verdict":"pass","issues":[]}'))]
            )
            args.confirm_review_retry = True
            self.assertEqual(entry.run(self.store, self.manifest, args), 0)
        summarizer.summarize.assert_called_once()
        self.assertEqual(api.with_options.return_value.chat.completions.create.call_count, 2)
        self.assertEqual(self.store.read('progress.enc')['lectures'][tag]['status'], 'complete')

    def test_active_campus_workflow_blocks_acquisition(self):
        payload = {'workflow_runs': [{'id': 123, 'path': '.github/workflows/qwen_production_stage.yml'}]}
        with patch('scripts.production_db.command', return_value=json.dumps([payload]).encode()):
            with self.assertRaises(RuntimeError): runtime.check_actions('owner/repo')

    def test_preflight_block_is_visible_and_can_resume_without_retry_failed(self):
        args=SimpleNamespace(hours=1,retry_failed=False)
        with patch('scripts.local_history_refresh.verify_resume'), patch('scripts.local_history_refresh.doctor',return_value=0), \
             patch('scripts.local_history.runtime.process',side_effect=[runtime.PreflightBlocked(['123']),runtime.Paused('test')]) as process:
            self.assertEqual(entry.run(self.store,self.manifest,args),2)
            progress=self.store.read('progress.enc')
            self.assertEqual(progress['status'],'blocked')
            self.assertEqual(progress['lectures']['10-1']['actions'],['123'])
            entry.run(self.store,self.manifest,args)
            self.assertEqual(process.call_count,2)
            self.assertEqual(process.call_args.args[2]['sub_id'],'1')
            self.assertEqual(self.store.read('progress.enc')['status'],'paused')

    def test_explicit_concurrent_login_keeps_actions_and_passes_authorization(self):
        payload = {'workflow_runs': [{'id': 123, 'path': '.github/workflows/history_refresh.yml'}]}
        with patch('scripts.production_db.command', return_value=json.dumps([payload]).encode()) as command:
            self.assertEqual(runtime.check_actions('owner/repo', allow_active=True), ['123'])
            self.assertEqual(command.call_count, 5)
            self.assertTrue(all(call.args[0][:2] == ['gh','api'] for call in command.call_args_list))
        args = SimpleNamespace(hours=1, retry_failed=False, allow_active_actions=True)
        with patch('scripts.local_history_refresh.verify_resume'), patch('scripts.local_history_refresh.doctor',return_value=0), \
             patch('scripts.local_history.runtime.process',side_effect=runtime.Paused('test')) as process:
            entry.run(self.store,self.manifest,args)
            self.assertTrue(process.call_args.kwargs['allow_active_actions'])

if __name__ == '__main__': unittest.main()

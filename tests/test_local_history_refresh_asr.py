import os
from pathlib import Path
import shutil
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from scripts import local_history_refresh as entry
from scripts.local_history.storage import atomic
from scripts.local_history import runtime
from src.ai.qwen_transcriber import QwenTranscriber, QwenTokenBudgetError
from scripts.local_history.backends import MLXTranscriber
from recognition_fixtures import fixture, write_silent_pcm
from local_history_fixtures import LocalHistoryTestBase


class LocalHistoryASRTests(LocalHistoryTestBase):
    def test_block_resume_never_repeats_complete_inference(self):
        plan, results = fixture()
        rows = sorted([r for v in results for r in v['chunks']], key=lambda r:r['chunk_id'])
        audio = self.root/'audio.raw'; write_silent_pcm(audio, seconds=600)
        model = MagicMock()
        model.recognize_blocks.return_value = [rows[1]]
        save = MagicMock()
        result = runtime.transcribe_pending(model, plan, audio, rows[:1], save, time.monotonic()+10)
        self.assertEqual(result, rows)
        self.assertEqual(model.recognize_blocks.call_args.args[0][0]['chunk_id'], 1)
        model.recognize_blocks.assert_called_once(); save.assert_called_once()
        model.release_model.assert_called_once()

    def test_incomplete_block_is_saved_but_cannot_finalize(self):
        plan, _ = fixture()
        audio = self.root/'audio.raw'; write_silent_pcm(audio, seconds=600)
        model = MagicMock()
        model.recognize_blocks.return_value = [dict(plan['blocks'][0], text='', quality_state='missing_audio',
            missing_intervals=[{'start':0,'end':120,'error_code':'retry_timeout'}])]
        save = MagicMock()
        with self.assertRaises(RuntimeError):
            runtime.transcribe_pending(model, plan, audio, [], save, time.monotonic()+10)
        save.assert_called_once(); model.release_model.assert_called_once()

    def test_time_budget_stops_before_inference(self):
        plan, _ = fixture(); model = MagicMock()
        audio = self.root/'audio.raw'; atomic(audio, b'')
        with self.assertRaises(runtime.Paused):
            runtime.transcribe_pending(model, plan, audio, [], MagicMock(), time.monotonic()-1)
        model.recognize_blocks.assert_not_called()

    def test_mlx_truncation_echo_retry_and_deadline_without_gpu(self):
        core = SimpleNamespace(bfloat16='bf16')
        package = SimpleNamespace(core=core)
        infer = MagicMock(return_value=SimpleNamespace(text='准确的课堂原文',truncated=True))
        model = MLXTranscriber('/unused'); model._model = object(); model.set_terms(['条件期望'])
        with patch.dict(sys.modules, {'mlx':package,'mlx.core':core,'mlx_qwen3_asr':SimpleNamespace(transcribe=infer)}):
            with self.assertRaises(QwenTokenBudgetError): model._recognize([0],deadline=time.monotonic()+10)
            infer.reset_mock(); row = model._recognize([0],deadline=time.monotonic()-1)
            self.assertEqual(row['quality_state'],'retry_timeout'); infer.assert_not_called()
            infer.return_value = SimpleNamespace(text='条件期望',truncated=False)
            with patch('src.ai.recognition_policy.context_echo', return_value=True), \
                 patch('src.ai.recognition_policy.low_information', return_value=False):
                row = model._recognize([0],deadline=time.monotonic()+10)
            self.assertEqual(row['quality_state'],'unresolved_context_echo')
            self.assertEqual(infer.call_count,2)
            self.assertEqual(infer.call_args.kwargs['context'],'')

    def test_silent_new_recording_is_terminal_and_skips_review_and_resume(self):
        target = dict(self.targets[0], before_hash=None, preview_only=True)
        manifest = dict(self.manifest, targets=[target], review_scope='theory')
        tag = target['course_id']+'-'+target['sub_id']
        plan, results = fixture()
        plan['audio_seconds'] = 1800
        rows = [dict(row, text='') for result in results for row in result['chunks']]
        lecture = {'sub_id': target['sub_id'], 'date': target['date']}
        spec = {'course_id': target['course_id'], 'course_title': '课程', 'lecture': lecture, 'plan': plan,
                'mode': 'sharded', 'media_seconds': 1800, 'requested_audio_acquisition': manifest['audio_acquisition']}
        self.store.save(tag+'.enc', {'rows': rows, 'final_rows': rows, 'review': {}, 'access_mode': 'direct',
                                     'ppt_complete': True, 'spec': spec})
        client = MagicMock()
        client.get_course_detail.return_value = {'title': '课程', 'lectures': [lecture]}
        from src.runtime import config
        with patch.object(entry, 'verify_resume'), patch.object(entry, 'doctor', return_value=0), \
             patch.object(runtime, 'check_actions', return_value=[]), patch.object(runtime, 'file_hash', return_value='a'*64), \
             patch('src.api.auth_recovery.initial_authenticated_session'), \
             patch('src.api.media_client.create_media_client', return_value=client), \
             patch('src.runtime.scheduler.Scheduler'), patch('scripts.local_history.backends.MLXTranscriber'), \
             patch('src.ai.summarizer.Summarizer') as summarizer, \
             patch.object(config, 'COURSE_SESSION_RULES', {}), patch.object(config, 'COURSE_SESSION_EXCLUSIONS', {}):
            args = SimpleNamespace(hours=1, retry_failed=False)
            self.assertEqual(entry.run(self.store, manifest, args), 0)
            self.assertEqual(self.store.read('progress.enc')['lectures'][tag], {'status': 'no_content'})
            self.assertEqual(entry.run(self.store, manifest, args), 0)
            client.get_course_detail.assert_called_once()
            summarizer.return_value.summarize.assert_not_called()
            entry.review(self.store, manifest)
        self.assertIn('未发现可整理的课堂内容', (self.store.root/'review.md').read_text())

    def test_transcript_only_cli_and_runtime_skip_summary_and_replay(self):
        target = dict(self.targets[0], before_hash=None, preview_only=True)
        manifest = dict(self.manifest, targets=[target], review_scope='theory', transcript_only=True)
        tag = target['course_id']+'-'+target['sub_id']
        plan, results = fixture()
        plan['audio_seconds'] = 1800
        rows = [row for result in results for row in result['chunks']]
        lecture = {'sub_id': target['sub_id'], 'date': target['date']}
        spec = {'course_id': target['course_id'], 'course_title': '课程', 'lecture': lecture, 'plan': plan,
                'mode': 'sharded', 'media_seconds': 1800, 'requested_audio_acquisition': manifest['audio_acquisition']}
        self.store.save(tag+'.enc', {'rows': rows, 'final_rows': rows, 'review': {},
                                     'access_mode': 'direct', 'spec': spec})
        client = MagicMock()
        client.get_course_detail.return_value = {'title': '课程', 'lectures': [lecture]}
        from src.runtime import config
        with (
            patch.object(entry, 'REPO', self.root),
            patch.dict(os.environ, DB_ENCRYPTION_KEY='k'*64, GITHUB_REPOSITORY=manifest['repository']),
            patch.object(entry, 'verify_resume'),
            patch.object(entry, 'doctor', return_value=0) as doctor,
            patch.object(runtime, 'check_actions', return_value=[]),
            patch.object(runtime, 'file_hash', return_value='a'*64),
            patch('src.api.auth_recovery.initial_authenticated_session'),
            patch('src.api.media_client.create_media_client', return_value=client),
            patch('src.runtime.scheduler.Scheduler'),
            patch('scripts.local_history.backends.MLXTranscriber'),
            patch('src.ai.summarizer.Summarizer') as summarizer,
            patch('src.pipeline.ppt_pipeline.PPTPipeline') as ppt,
            patch.object(config, 'COURSE_SESSION_RULES', {}),
            patch.object(config, 'COURSE_SESSION_EXCLUSIONS', {}),
        ):
            self.store.save('manifest.enc', manifest)
            args = ['--run-dir', str(self.store.root), '--transcript-only']
            self.assertEqual(entry.main(args + ['run']), 0)
            self.assertEqual(entry.main(args + ['run']), 0)
            self.assertTrue(doctor.call_args.args[0].transcript_only)
            client.get_course_detail.assert_called_once()
            summarizer.assert_not_called()
            ppt.assert_not_called()
            with self.assertRaisesRegex(ValueError, '没有可审核或发布'):
                entry.main(args + ['review'])
        self.assertEqual(self.store.read('progress.enc')['lectures'][tag], {'status': 'transcript_ready'})
        state = self.store.read(tag+'.enc')
        self.assertEqual(state['stage'], 'transcript_ready')
        self.assertTrue(any(segment['text'].strip() for segment in state['transcript_segments']))
        self.assertFalse((self.store.root/tag/'candidate.db').exists())

    @unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg required')
    def test_local_entry_consumes_real_aac_http_decode_and_preserves_audit(self):
        from test_aac_production import AACProductionTests
        from test_aac_ranges import Origin
        from src.runtime import config
        source = AACProductionTests().source(self.root, seconds=3, edited=True)
        self.manifest['audio_acquisition'] = 'aac_auto'
        self.store.save('manifest.enc', self.manifest)
        class FakeASR(QwenTranscriber):
            def __init__(self, *args): super().__init__()
            def _init(self): self._model = object()
            def release_model(self): self._model = None
            def _recognize(self, samples, **kwargs):
                return {'text':'定义随机变量的分布与期望，计算方差并使用条件概率公式。'*10,'quality_state':'recognized'}
            def prepare_pcm_stream(self, *args, audio_path=None, **kwargs):
                duration=Path(audio_path).stat().st_size/64000
                self.last_vad_windows=[[0,duration]]
                return [(0,duration)]
        summarizer=MagicMock(); summarizer.summarize.return_value=('真实AAC接口的模拟笔记','test')
        with Origin(source.read_bytes()) as origin:
            client=origin.client
            client.get_video_url=lambda *args:origin.url
            client.get_course_detail=lambda *args:{'title':'概率论','teacher':'教师','lectures':[
                {'sub_id':'1','sub_title':'2026-10-04 第3节','date':'2026-10-04'}]}
            client.close_media_session=lambda:None
            with patch('src.api.auth_recovery.initial_authenticated_session'), \
                 patch('scripts.local_history.runtime.choose_access_mode',return_value='webvpn'), \
                 patch('src.api.icourse.ICourseClient',return_value=client), \
                 patch('scripts.local_history.backends.MLXTranscriber',FakeASR), \
                 patch('src.pipeline.ppt_pipeline.PPTPipeline.submit') as ppt, \
                 patch('src.ai.summarizer.Summarizer',return_value=summarizer), \
                 patch('scripts.local_history.runtime.check_actions', return_value=[]), \
                 patch.object(config,'AUDIO_DIR',str(self.root/'scratch')), \
                 patch.object(config,'DOUBAO_ASR_API_KEY',''), patch.object(config,'COURSE_SESSION_RULES',{}), \
                 patch.object(config,'COURSE_SESSION_EXCLUSIONS',{}), patch.dict(os.environ,AUTO_COURSE_TERMS='false'):
                ppt.return_value.drain.return_value=SimpleNamespace(failed=0)
                runtime.process(self.store,self.manifest,self.targets[0],time.monotonic()+60)
        state=self.store.read('10-1.enc')
        self.assertEqual(state['spec']['campus_access'], 'webvpn')
        audit=state['spec']['audio_diagnostics']['source_transport']
        self.assertEqual(audit['mode'],'aac_ranges')
        self.assertEqual(audit['aac_verified_samples'],audit['aac_expected_samples'])
        self.assertTrue(audit['aac_full_packet_coverage'])
        self.assertTrue(audit['aac_timeline_complete'])
        self.assertEqual(state['stage'],'complete')
        _,candidate=runtime.candidate_files(self.store,self.targets[0])
        self.assertEqual(candidate['lecture']['summary'],'真实AAC接口的模拟笔记')
        self.assertIsNone(candidate['lecture']['emailed_at'])

if __name__ == '__main__': unittest.main()

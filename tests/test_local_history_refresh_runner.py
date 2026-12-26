import os
import sqlite3
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import DEFAULT, MagicMock, patch

from scripts import local_history_refresh as entry
from scripts.local_history.storage import Store
from scripts.local_history import runtime, publication
from src.ai.qwen_transcriber import QwenTranscriber
from recognition_fixtures import write_silent_pcm
from local_history_fixtures import LocalHistoryTestBase


class LocalHistoryRunnerTests(LocalHistoryTestBase):
    def test_end_to_end_local_candidate_uses_normal_runner_without_services(self):
        self._normal_runner()

    def test_personal_result_survives_removal_of_task_files(self):
        from scripts.local_history.note_cache import read_remote
        self.manifest.update(repository='personal', baseline_revision='personal')
        self.targets[0].update(preview_only=True, before_hash=None)
        self.manifest['targets'] = [self.targets[0]]
        with patch.dict(os.environ, ICOURSE_PROJECT_ROOT=str(self.root), DB_ENCRYPTION_KEY='k'*48):
            self._normal_runner()
            self.store.save('progress.enc', {'lectures': {'10-1': {'status':'complete'}}})
            entry.review(self.store, self.manifest)
            entry.review(self.store, self.manifest)
            library = Store(self.root/'work/local-app/personal-notes', 'k'*48)
            self.assertEqual(len(library.read('index.enc')['lectures']), 1)
            self.assertNotIn('完整的新笔记'.encode(), (library.root/'lecture-1.enc').read_bytes())
            self.store.root.rename(self.root/'offline')
            self.assertEqual(read_remote(library, '1')['summary'], '完整的新笔记')

    def test_full_run_reuses_verified_transcript_and_still_runs_review(self):
        self._normal_runner(automatic_terms=True, reuse_transcript=True)

    def test_full_review_calls_alignment_video_vision_and_cloud_rescue(self):
        self._normal_runner(full_review=True)

    def test_local_missing_asr_uses_server_fallback_and_keeps_original_rows(self):
        self._normal_runner(full_review=True,missing_asr=True)

    def test_short_gap_survives_failed_rescue_with_notice_review_and_apply(self):
        self._normal_runner(full_review=True,missing_asr=True,failed_fallback=True,resume=True)
        tag='10-1';state=self.store.read(tag+'.enc')
        self.assertFalse(state['recognition_coverage']['complete'])
        self.assertEqual(state['recognition_coverage']['missing_seconds'],1)
        progress=self.store.read('progress.enc');progress['lectures'][tag]={'status':'complete'}
        self.store.save('progress.enc',progress)
        entry.review(self.store,self.manifest,completed_only=True)
        self.assertIn('属于不完整转录', (self.store.root/'review.md').read_text())
        self.assertTrue(publication.prepare_database(self.store,self.manifest,self.store.read('approval.enc'),self.remote))
        state['recognition_coverage']['missing_seconds']=0;self.store.save(tag+'.enc',state)
        with self.assertRaises(ValueError):runtime.candidate_files(self.store,self.targets[0])

    def test_fifteen_second_gap_stops_before_summary(self):
        with self.assertRaisesRegex(ValueError,'incomplete'):
            self._normal_runner(full_review=True,missing_asr=True,failed_fallback=True,gap_seconds=15)
        checkpoint = self.store.read('10-1.enc')
        self.assertTrue(checkpoint['rows'])
        self.assertNotIn('final_rows', checkpoint)
        self.assertEqual(checkpoint['review']['attempts'][0]['status'], 'failed')

    def test_automatic_glossary_is_frozen_and_saved_in_candidate(self):
        self._normal_runner(full_review=True,automatic_terms=True)
        state=self.store.read('10-1.enc')
        self.assertEqual(state['spec']['glossary_snapshot']['lecture_date'],self.targets[0]['date'])
        self.assertEqual(state['spec']['glossary_snapshot']['history_revision'],self.manifest['baseline_revision'])
        state['spec']['glossary_snapshot']['terms_sha256']='invalid';self.store.save('10-1.enc',state)
        with self.assertRaisesRegex(ValueError,'glossary'):runtime.candidate_files(self.store,self.targets[0])

    def _normal_runner(self, full_review=False,missing_asr=False,failed_fallback=False,gap_seconds=1,automatic_terms=False,resume=False,
                       reuse_transcript=False):
        target = self.targets[0]
        audio = self.root/'source.raw'; write_silent_pcm(audio, seconds=600)
        class FakeASR(QwenTranscriber):
            def __init__(self, *args): super().__init__()
            def _init(self): self._model = object()
            def release_model(self): self._model = None
            def _recognize(self, samples, **kwargs):
                text='定义随机变量的分布与期望，计算方差并使用条件概率公式。'*70
                return {'text': text+('这次作业请看第十一页第一题。' if full_review else ''), 'quality_state': 'recognized'}
            def _recognize_resilient(self,samples,block,deadline):
                if missing_asr and block['chunk_id']==0:
                    parts=[{'start':block['start'],'end':block['start']+1,'text':'前文'},
                           {'start':block['start']+1+gap_seconds,'end':block['end'],'text':'后文'}]
                    return {'text':'前文\n后文','quality_state':'missing_audio','recognized_segments':parts,
                            'missing_intervals':[{'start':block['start']+1,'end':block['start']+1+gap_seconds,'error_code':'retry_timeout'}]}
                return super()._recognize_resilient(samples,block,deadline)
        class FakeVAD:
            def __init__(self,*args,**kwargs):self.queue=[]
            def accept_waveform(self,samples):pass
            def empty(self):return not self.queue
            @property
            def front(self):return self.queue[0]
            def pop(self):self.queue.pop(0)
            def flush(self):self.queue.append(SimpleNamespace(start=0,samples=range(239*16000)))
        client = MagicMock()
        client.get_course_detail.return_value = {'title':'概率论','teacher':'教师','lectures':[
            {'sub_id':'1','sub_title':'2026-10-04 第3节','date':'2026-10-04'}]}
        scheduler = MagicMock()
        scheduler.audio_downloader.get.return_value = SimpleNamespace(path=str(audio), process=SimpleNamespace(poll=lambda:0))
        diagnostics = {'audio_seconds':600,'media_seconds':600,'decode_return_code':0,
                       'stderr_complete':True,'decode_error_counts':{},'pcm_sample_aligned':True}
        summarizer = MagicMock(); summarizer.summarize.return_value = ('完整的新笔记','local-test')
        summarizer.summarize_with_keywords.return_value=('完整的新笔记','local-test',[])
        self.manifest['automatic_terms']=automatic_terms;self.store.save('manifest.enc',self.manifest)
        if full_review:
            self.manifest.update(cloud_review=True,review_runtime={'alignment_model_path':'/cached-aligner'})
            self.store.save('manifest.enc',self.manifest)
        client.get_ppt_list.return_value=[]
        client.get_video_url.return_value='https://test.invalid/video'
        client.get_stream_params.return_value=('https://test.invalid/video','')
        def aligned(report,selected,*args,**kwargs):
            c=selected[0];start=round(c['block_start']*1000)
            return ([{'chunk_id':c['id'],'text':c['quote'],'start_ms':start,'end_ms':start+10000,
                      'quote_start_ms':start+1000,'quote_end_ms':start+5000}],[],[],{})
        def rescue(path,key,intervals,**kwargs):
            interval=intervals[0]
            return ([(interval,[{'start_ms':interval['start_ms'],'end_ms':interval['end_ms'],
                                 'text':'作业第11页第1题'}])],kwargs['max_seconds'],False)
        def vision(frames):
            self.assertTrue(frames)
            return [{'status':'ok','text':'第11页第1题','views':[],
                     'references':[{'text':'11页','source':'deepseek_vision','legible':True},
                                   {'text':'第1题','page':11,'source':'deepseek_vision','legible':True}]} for f in frames]
        summarizer.homework_image_reader.return_value=vision
        from src.runtime import config
        with patch('src.api.auth_recovery.initial_authenticated_session'), patch('src.api.icourse.ICourseClient', return_value=client), \
             patch('scripts.local_history.runtime.choose_access_mode',return_value='webvpn'), \
             patch('src.runtime.scheduler.Scheduler', return_value=scheduler), patch('scripts.local_history.backends.MLXTranscriber', FakeASR), \
             patch('src.runtime.audio_preparation.collect_decode_diagnostics', return_value=diagnostics), \
             patch.dict(sys.modules, {'sherpa_onnx': SimpleNamespace(
                 VadModelConfig=lambda: SimpleNamespace(silero_vad=SimpleNamespace()),
                 VoiceActivityDetector=FakeVAD)}), \
             patch('src.pipeline.ppt_pipeline.PPTPipeline.submit') as ppt, \
             patch('src.ai.summarizer.Summarizer', return_value=summarizer), patch.object(config,'DOUBAO_ASR_API_KEY','test' if full_review else ''), \
             patch('src.ai.qwen_audio_alignment.align_suspects',side_effect=aligned) as align, \
             patch('src.ai.doubao_asr.rescue_intervals_pcm',side_effect=rescue) as cloud, \
             patch('src.ai.qwen_missing_fallback.rescue_intervals_pcm',side_effect=(
                 (lambda *a,**k:([],k['max_seconds'],True)) if failed_fallback else rescue)) as fallback, \
             patch('src.ai.qwen_quality.review_quality',return_value=[]), \
             patch('src.pipeline.homework_visual.video_frame',return_value={'image':b'vision-test','error_code':None}) as frame, \
             patch.object(config,'COURSE_SESSION_RULES',{}), patch.object(config,'COURSE_SESSION_EXCLUSIONS',{}), \
             patch.object(config,'USE_OFFICIAL_TRANSCRIPT',False), \
             patch('scripts.local_history.runtime.check_actions', return_value=[]) as actions, \
             patch.dict(os.environ, AUTO_COURSE_TERMS='true' if automatic_terms else 'false'):
            ppt.return_value.drain.return_value = SimpleNamespace(failed=0)
            if reuse_transcript:
                prior = Store(self.root/'prior-transcript', 'k'*64)
                prior_manifest = dict(self.manifest, transcript_only=True, run_id='98', baseline_revision='b'*40)
                prior.save_bytes('baseline.db.enc', self.remote.read_bytes())
                self.assertEqual(runtime.process(prior, prior_manifest, target, time.monotonic()+60),
                                 'transcript_ready')
                checkpoint = prior.read('10-1.enc')
                self.store.save(runtime.ASR_REUSE_CHECKPOINT, {'checkpoint': checkpoint, 'manifest': prior_manifest})
                self.assertIsNone(runtime.reusable_transcript(checkpoint, prior_manifest, self.manifest,
                                                              target, '0'*64))
                with patch.multiple(runtime, plan_pcm=DEFAULT, transcribe_pending=DEFAULT) as skipped:
                    runtime.process(self.store, self.manifest, target, time.monotonic()+60)
                    skipped['plan_pcm'].assert_not_called()
                    skipped['transcribe_pending'].assert_not_called()
                state = self.store.read('10-1.enc')
                self.assertEqual(state['final_rows'], checkpoint['final_rows'])
                self.assertEqual(state['spec']['glossary_snapshot']['history_revision'], 'b'*40)
                ppt.assert_called_once()
            else:
                runtime.process(self.store, self.manifest, target, time.monotonic()+60)
            if resume:
                runtime.process(self.store, self.manifest, target, time.monotonic()+60)
        if self.manifest['repository'] == 'personal':
            actions.assert_not_called()
        path, fresh = runtime.candidate_files(self.store, target)
        client.get_transcript_segments.assert_not_called()
        if full_review:
            if not failed_fallback:
                self.assertIn('第11页',fresh['lecture']['summary'])
                self.assertIn('1',fresh['lecture']['summary'])
                self.assertGreater(frame.call_count,0);self.assertGreater(cloud.call_count,0)
                self.assertEqual(align.call_args.kwargs['model_path'],'/cached-aligner')
                summarizer.homework_image_reader.assert_called_once()
            self.assertNotIn('local_policy',self.store.read('10-1.enc')['review'])
            if missing_asr:
                fallback.assert_called_once()
                state=self.store.read('10-1.enc')
                self.assertTrue(state['rows'][0]['missing_intervals'])
                self.assertEqual(bool(state['final_rows'][0]['missing_intervals']),failed_fallback)
                self.assertEqual(state['final_rows'][0]['quality_state'],'missing_audio' if failed_fallback else 'doubao_fallback')
                self.assertEqual(state['review']['attempts'][0]['interval']['kind'],'missing_asr')
        else:self.assertEqual(fresh['lecture']['summary'],'完整的新笔记')
        self.assertIsNone(fresh['lecture']['emailed_at'])
        self.assertTrue(self.store.read('10-1.enc')['review']['complete'])
        if failed_fallback:self.assertIn('1 秒语音未识别',fresh['lecture']['summary'])
        if automatic_terms:
            summarizer.summarize_with_keywords.assert_called_once()
            self.assertTrue(any(m['key'].startswith('auto_glossary:10:1') for m in fresh['meta']))
        with sqlite3.connect(self.remote) as conn:
            self.assertEqual(conn.execute('SELECT summary FROM lectures WHERE sub_id="1"').fetchone()[0], '旧摘要1')

if __name__ == '__main__': unittest.main()

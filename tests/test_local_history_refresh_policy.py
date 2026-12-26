import json
import os
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts import local_history_refresh as entry
from scripts.local_history.storage import atomic, file_hash
from scripts.local_history import runtime
from local_history_fixtures import LocalHistoryTestBase


class LocalHistoryPolicyTests(LocalHistoryTestBase):
    def test_short_or_bad_audio_cannot_enter_review(self):
        self.candidate(self.targets[0])
        state = self.store.read('10-1.enc'); state['spec']['audio_diagnostics']['decode_error_counts'] = {'decode_error': 1}
        self.store.save('10-1.enc', state)
        with self.assertRaises(ValueError): runtime.candidate_files(self.store, self.targets[0])

    def test_acquisition_mode_is_frozen_and_checked_at_candidate_boundary(self):
        self.candidate(self.targets[0])
        state = self.store.read('10-1.enc'); state['spec']['requested_audio_acquisition'] = 'aac_auto'
        self.store.save('10-1.enc',state)
        with self.assertRaisesRegex(ValueError,'acquisition mode'):
            runtime.candidate_files(self.store,self.targets[0])
        self.manifest['audio_acquisition']='aac_auto'; self.store.save('manifest.enc',self.manifest)
        with self.assertRaisesRegex(ValueError,'lacks verified AAC'):
            runtime.candidate_files(self.store,self.targets[0])

    def test_resume_rejects_changed_acquisition_mode(self):
        model = self.root/'model'; model.mkdir()
        vad = self.root/'vad.onnx'; atomic(vad,b'vad')
        manifest = dict(self.manifest,model_path=str(model.resolve()),vad_sha256=file_hash(vad),cloud_review=False,
                        session_rules={},audio_acquisition='aac_auto')
        args=SimpleNamespace(model=model,vad_model=vad,cloud_review=False,audio_mode='mp4')
        with patch.dict(os.environ,GITHUB_REPOSITORY=manifest['repository']), \
             patch('scripts.local_history_refresh.source_identity',return_value=manifest['source']), \
             patch('scripts.local_history_refresh.backend_identity',return_value=manifest['backend']):
            with self.assertRaisesRegex(ValueError,'audio acquisition'):
                entry.verify_resume(manifest,args)
            args.audio_mode='aac_auto'; entry.verify_resume(manifest,args)

    def test_cli_full_review_checks_alignment_only_when_doubao_is_enabled(self):
        with patch.object(entry,'REPO',self.root), patch.dict(os.environ,GITHUB_REPOSITORY='owner/repository'), \
             patch.object(entry,'doctor',return_value=0) as doctor:
            entry.main(['doctor'])
            self.assertTrue(doctor.call_args.args[0].cloud_review)
            self.assertEqual(doctor.call_args.args[0].review_scope, 'theory')
        vad = self.root/'vad'
        vad.touch()
        args = SimpleNamespace(model=self.root, vad_model=vad, run_dir=self.root/'run',
                               cloud_review=True, audio_mode='aac_auto', aligner=self.root/'missing')
        from src.runtime import config
        with patch.object(entry.sys, 'platform', 'darwin'), patch('builtins.print') as output, \
             patch.object(entry.importlib.util, 'find_spec', return_value=object()), \
             patch.object(entry.shutil, 'which', return_value='/tool'), \
             patch.dict(os.environ, DB_ENCRYPTION_KEY='k'*32), \
             patch.object(config, 'STUDENT_ID', 'test'), patch.object(config, 'PASSWORD', 'test'), \
             patch.object(config, 'COURSE_IDS', ['10']), \
             patch.object(config, 'resolve_model_providers', return_value=[{'name': 'deepseek'}]):
            with patch.object(config, 'DOUBAO_ASR_API_KEY', ''):
                self.assertEqual(entry.doctor(args), 0)
                self.assertFalse(json.loads(output.call_args.args[0])['cloud_review'])
                self.assertIsNone(entry.review_identity(args))
            with patch.object(config, 'DOUBAO_ASR_API_KEY', 'test'):
                self.assertEqual(entry.doctor(args), 2)
                self.assertFalse(json.loads(output.call_args.args[0])['alignment_model_exists'])

    def test_aligner_weights_and_review_dependencies_are_frozen(self):
        aligner=self.root/'aligner';aligner.mkdir();atomic(aligner/'model.safetensors',b'first')
        args=SimpleNamespace(cloud_review=True,aligner=aligner)
        with patch('scripts.local_history_refresh.importlib.metadata.version', return_value='test'), \
             patch('src.runtime.config.DOUBAO_ASR_API_KEY', 'test'):
            first=entry.review_identity(args)
            atomic(aligner/'model.safetensors',b'second')
            self.assertNotEqual(first,entry.review_identity(args))
            self.assertEqual(first['alignment_model_path'],str(aligner.resolve()))

    def test_full_review_candidate_cannot_use_the_old_local_bypass(self):
        self.candidate(self.targets[0])
        self.manifest.update(cloud_review=True,review_runtime={'alignment_model_path':'/cached'})
        self.store.save('manifest.enc',self.manifest)
        state=self.store.read('10-1.enc')
        state['spec']['review_runtime']=self.manifest['review_runtime']
        state['review']['local_policy']='local_asr_without_cloud_rescue'
        self.store.save('10-1.enc',state)
        with self.assertRaisesRegex(ValueError,'full review pipeline'):
            runtime.candidate_files(self.store,self.targets[0])

    def test_candidate_from_an_older_gap_policy_still_validates(self):
        # A policy change between recognition and review must not stop finished work.
        from src.pipeline.recognition_coverage import recognition_coverage, SHORT_GAP_POLICY
        path = self.candidate(self.targets[0])
        state = self.store.read('10-1.enc')
        old = recognition_coverage(state['rows'], policy=SHORT_GAP_POLICY)
        state['recognition_coverage'] = old; self.store.save('10-1.enc', state)
        with sqlite3.connect(path) as conn:
            raw = json.loads(conn.execute('SELECT value FROM meta WHERE key=?', ('qwen_pipeline:1',)).fetchone()[0])
            raw['recognition_coverage'] = old
            conn.execute('UPDATE meta SET value=? WHERE key=?', (json.dumps(raw), 'qwen_pipeline:1'))
        runtime.candidate_files(self.store, self.targets[0])
        for forged in (dict(old, missing_seconds=1.0), dict(old, policy='unknown_policy')):
            state['recognition_coverage'] = forged; self.store.save('10-1.enc', state)
            with self.subTest(forged=forged['policy']), self.assertRaises(ValueError):
                runtime.candidate_files(self.store, self.targets[0])

    def test_theory_scope_is_frozen_and_optional_figure_failure_does_not_block(self):
        self.candidate(self.targets[0])
        self.manifest.update(cloud_review=True, review_scope='theory', review_runtime=None)
        self.store.save('manifest.enc', self.manifest)
        state = self.store.read('10-1.enc')
        state['spec'].update(review_scope='theory', review_runtime=None)
        state['review'].update(review_scope='theory', homework={'vision_calls': [
            {'status': 'failed', 'candidate_id': 'cue'}]})
        self.store.save('10-1.enc', state)
        runtime.candidate_files(self.store, self.targets[0])
        self.manifest['review_scope'] = 'full'; self.store.save('manifest.enc', self.manifest)
        with self.assertRaisesRegex(ValueError, 'review scope'):
            runtime.candidate_files(self.store, self.targets[0])

    def test_theory_preparation_does_not_require_aligner_weights(self):
        args = SimpleNamespace(cloud_review=True, review_scope='theory', aligner=self.root/'missing')
        self.assertIsNone(entry.review_identity(args))

if __name__ == '__main__': unittest.main()

"""Shared recognition-engine contracts: stages, progress, backends and reuse."""
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from src.data.database import Database
from src.engine import artifacts, backends, queue, stages
from src.engine.progress import StageProgress, read_snapshot
from src.pipeline import summary_review
from recognition_fixtures import _load_runner_class, fixture


class StageTests(unittest.TestCase):
    def test_pause_overlap_and_artifact_flow_share_one_definition(self):
        self.assertTrue(stages.safe_to_pause('asr'))
        self.assertTrue(stages.safe_to_pause('starting'))  # alias -> acquisition
        self.assertFalse(stages.safe_to_pause('summary'))
        self.assertTrue(stages.can_overlap_next('vad'))
        self.assertTrue(stages.can_overlap_next('complete'))
        self.assertFalse(stages.can_overlap_next('acquisition'))
        self.assertEqual(set(stages.downstream('transcript')),
                         {'summary', 'figures', 'review', 'publication'})
        self.assertEqual(stages.downstream('review'), ('publication',))
        self.assertEqual(stages.downstream('publication'), ())

    def test_queue_capacity_and_overlap_rules_are_shared(self):
        self.assertEqual(queue.capacity([{}, {}]), 2)
        self.assertEqual(queue.capacity([{'agy_model': 'gemini-4-hydrogen-high'}]), 1)
        self.assertTrue(queue.can_launch([], 2))
        self.assertTrue(queue.can_launch(['asr'], 2))
        self.assertFalse(queue.can_launch(['acquisition'], 2))
        self.assertFalse(queue.can_launch(['asr', 'asr'], 2))
        self.assertEqual(queue.resume_arguments('failed', 'summary', retry_failed=True),
                         ['--resume', '--retry-failed'])
        self.assertIsNone(queue.resume_arguments('completed', 'complete'))


class ProgressTests(unittest.TestCase):
    def test_shared_snapshot_reads_stage_resume_and_acquisition(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            StageProgress(root).stage('acquisition')
            now = time.time()
            (root/'acquisition-progress.json').write_text(json.dumps(
                {'step': 'aac_decode', 'started': now, 'updated': now, 'decoded_bytes': 4096}))
            (root/'resume-state.json').write_text(json.dumps({'resuming': True}))
            snapshot = read_snapshot(root)
            self.assertEqual(snapshot['stage'], 'acquisition')
            self.assertEqual(snapshot['acquisition_step'], 'aac_decode')
            self.assertEqual(snapshot['decoded_bytes'], 4096)
            self.assertTrue(snapshot['resuming'])
            # A stale acquisition snapshot never replaces the current stage.
            (root/'acquisition-progress.json').write_text(json.dumps(
                {'step': 'aac_decode', 'started': 1, 'updated': 1, 'decoded_bytes': 1}))
            self.assertNotIn('decoded_bytes', read_snapshot(root))


class BackendRegistryTests(unittest.TestCase):
    def test_platform_factories_register_through_one_registry(self):
        from scripts.local_history import providers
        self.assertTrue(backends.supports_batch('mlx', 8))
        self.assertTrue(backends.supports_batch('torch_cuda', 1))
        self.assertFalse(providers.supports_batch('torch_cuda', 2))
        self.assertIn('qwen_cpu', backends.kinds())
        from src.ai.qwen_transcriber import QwenTranscriber
        self.assertIsInstance(backends.create_transcriber('qwen_cpu', None), QwenTranscriber)

    def test_new_backend_needs_only_a_registration(self):
        made = []
        spec = backends.BackendSpec('fixture_model', (1, 3),
                                    lambda model, *, batch_size=1, identity=None: made.append((model, batch_size, identity)))
        backends.register(spec, replace=True)
        self.addCleanup(lambda: backends._REGISTRY.pop('fixture_model', None))
        self.assertTrue(backends.supports_batch('fixture_model', 3))
        created = backends.create_transcriber('fixture_model', '/model', batch_size=3, identity={'v': 1})
        self.assertEqual(made, [('/model', 3, {'v': 1})])
        self.assertIs(created, None)


class DependencyTests(unittest.TestCase):
    def test_artifact_identities_invalidate_only_dependents(self):
        transcript = artifacts.transcript_identity(plan_hash='p', transcript='正文')
        summary_a = artifacts.summary_identity(transcript, {'model': 'a'})
        summary_b = artifacts.summary_identity(transcript, {'model': 'b'})
        self.assertNotEqual(summary_a, summary_b)
        review_a = artifacts.review_identity(summary_a, {'model': 'review'})
        review_b = artifacts.review_identity(summary_a, {'model': 'review-2'})
        self.assertNotEqual(review_a, review_b)
        changed, affected = artifacts.changed_artifacts(
            {'transcript': transcript, 'summary': summary_a, 'review': review_a},
            {'transcript': transcript, 'summary': summary_a, 'review': review_b})
        self.assertEqual((changed, affected), ({'review'}, {'review', 'publication'}))


class FakeReviewApi:
    def __init__(self):
        self.calls = 0

    def with_options(self, *, max_retries):
        assert max_retries == 0
        return self

    @property
    def chat(self):
        return SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **_kwargs):
        self.calls += 1
        return SimpleNamespace(choices=[SimpleNamespace(
            finish_reason='stop', message=SimpleNamespace(content='{"verdict":"pass","issues":[]}'))])


class ModelConfiguration:
    def __init__(self, summary='summary-a', review='review-a'):
        self.summary = summary
        self.review = review

    def __call__(self, task):
        return {'model': getattr(self, task)}


class FakeSummarizer:
    def __init__(self):
        self.config = ModelConfiguration()
        self.api = FakeReviewApi()
        self.summary_calls = 0

    def configuration(self, task):
        return self.config(task)

    def summarize(self, title, content, **_kwargs):
        self.summary_calls += 1
        return f'摘要-{self.config.summary}', 'provider/model'

    def summary_review_client(self):
        return self.api, self.config.review


class SummaryReuseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.db = Database(str(Path(self.tmp.name)/'candidate.db'))
        self.addCleanup(self.db.conn.close)
        self.db.upsert_course('1', '概率论', '')
        self.db.insert_lecture('2', '1', '课次', '2026-10-09')
        self.summarizer = FakeSummarizer()
        Runner = _load_runner_class()
        self.runner = Runner(None, self.db, MagicMock(), MagicMock(), self.summarizer, MagicMock())
        self.runner._homework_course_id = '1'
        self.runner._asr_expected_duration = 600
        self.material = 'I_A在A上为1，在补集上为0。'
        self.segments = [{'start_ms': 0, 'end_ms': 60_000, 'text': self.material}]

    def run_summary(self):
        with patch.dict('os.environ', {'SUMMARY_FIGURES': 'false'}):
            return self.runner._summarize('2', '概率论', self.material, self.segments)

    def test_changed_summary_model_regenerates_summary_and_review_but_not_transcript(self):
        self.db.update_transcript('2', self.material)
        self.run_summary()
        self.assertEqual(self.summarizer.summary_calls, 1)
        self.assertEqual(self.summarizer.api.calls, 1)
        self.db.update_summary('2', '摘要-summary-a', 'provider/model')
        self.db.mark_processed('2')
        state = summary_review.read_state(self.db, '2')
        self.assertIn('summary_identity', state)
        self.assertIn('review_identity', state)

        self.summarizer.config.summary = 'summary-b'
        self.run_summary()
        self.assertEqual(self.summarizer.summary_calls, 2)
        self.assertEqual(self.summarizer.api.calls, 2)
        self.assertEqual(self.db.get_lecture('2')['summary'], '摘要-summary-b')
        self.assertEqual(self.db.get_lecture('2')['transcript'], self.material)

    def test_changed_review_model_keeps_the_generated_summary(self):
        self.db.update_transcript('2', self.material)
        self.run_summary()
        self.assertEqual(self.summarizer.summary_calls, 1)
        self.assertEqual(self.summarizer.api.calls, 1)
        self.db.update_summary('2', '摘要-summary-a', 'provider/model')
        self.summarizer.config.review = 'review-b'
        self.run_summary()
        self.assertEqual(self.summarizer.summary_calls, 1)
        self.assertEqual(self.summarizer.api.calls, 2)
        self.assertEqual(self.db.get_lecture('2')['summary'], '摘要-summary-a')

    def test_failed_review_is_not_replayed_by_a_model_change(self):
        self.run_summary()
        state = summary_review.read_state(self.db, '2')
        state.update(status='failed', error_type='ValueError')
        summary_review.save_state(self.db, state)
        self.summarizer.config.review = 'review-b'
        with self.assertRaises(summary_review.SummaryReviewBlocked):
            self.run_summary()
        # The summary draft is reused and the failed review stays failed.
        self.assertEqual(self.summarizer.summary_calls, 1)
        self.assertEqual(self.summarizer.api.calls, 1)


class ReprocessServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        from scripts.local_history.storage import Store
        from src.pipeline.prepared_lecture import finalization_material, results_from_rows
        self.store = Store(self.root/'job', 'k'*64)
        plan, results = fixture()
        rows = sorted([r for v in results for r in v['chunks']], key=lambda r: r['chunk_id'])
        self.spec = {'mode': 'sharded', 'course_id': '10', 'course_title': '概率论',
                     'lecture': {'sub_id': '1', 'date': '2026-10-04', 'sub_title': '课次'},
                     'plan': plan, 'audio_seconds': 600, 'review_scope': 'theory'}
        self.material = finalization_material(self.spec, results_from_rows(plan, rows))
        self.target = {'slot': 0, 'course_id': '10', 'sub_id': '1', 'date': '2026-10-04',
                       'before_hash': None, 'preview_only': True}
        self.manifest = {'targets': [self.target]}
        self.summarizer = FakeSummarizer()
        self.db_path = self.store.root/'10-1'/'candidate.db'
        self.db_path.parent.mkdir(parents=True, mode=0o700)
        self.db = Database(str(self.db_path))
        self.db.upsert_course('10', '概率论', '')
        self.db.insert_lecture('1', '10', '课次', '2026-10-04')
        self.db.update_transcript('1', self.material['transcript'])
        Runner = _load_runner_class()
        self.first_runner = Runner(None, self.db, MagicMock(), MagicMock(), self.summarizer, MagicMock())
        self.first_runner._homework_course_id = '10'
        self.first_runner._prepared_asr = self.material
        self.first_runner._asr_expected_duration = 600
        with patch.dict('os.environ', {'SUMMARY_FIGURES': 'false'}):
            self.first_runner._summarize('1', '概率论', self.material['transcript'], self.material['segments'])
        self.db.update_summary('1', '摘要-summary-a', 'provider/model')
        self.db.conn.close()
        self.store.save('10-1.enc', {
            'spec': self.spec, 'rows': rows, 'final_rows': rows,
            'review': {'review_scope': 'theory', 'complete': True, 'attempts': [], 'seconds': 0},
        })

    def run_reprocess(self, stage):
        from scripts.local_history.reprocess import reprocess
        with patch.dict('os.environ', {'SUMMARY_FIGURES': 'false'}):
            return reprocess(self.store, self.manifest, self.target, stage,
                             summarizer_factory=lambda: self.summarizer)

    def candidate(self):
        db = Database(str(self.db_path))
        self.addCleanup(db.conn.close)
        return db.get_lecture('1')

    def test_summary_reprocess_reuses_transcript_and_regenerates_review(self):
        self.summarizer.config.summary = 'summary-b'
        record = self.run_reprocess('summary')
        self.assertEqual(record['stage'], 'summary')
        row = self.candidate()
        self.assertEqual(row['summary'], '摘要-summary-b')
        self.assertEqual(row['transcript'], self.material['transcript'])
        self.assertEqual(self.summarizer.summary_calls, 2)
        self.assertEqual(self.summarizer.api.calls, 2)
        check = Database(str(self.db_path))
        state = summary_review.read_state(check, '1')
        check.conn.close()
        self.assertTrue(state['summary_identity'])
        checkpoint = self.store.read('10-1.enc')
        self.assertEqual(checkpoint['stage'], 'complete')
        self.assertIn('reprocessed', checkpoint)

    def test_review_reprocess_keeps_summary_and_only_reruns_review(self):
        self.summarizer.config.review = 'review-b'
        self.run_reprocess('review')
        row = self.candidate()
        self.assertEqual(row['summary'], '摘要-summary-a')
        self.assertEqual(self.summarizer.summary_calls, 1)
        self.assertEqual(self.summarizer.api.calls, 2)

    def test_reprocess_persists_a_newly_completed_review_ledger(self):
        checkpoint = self.store.read('10-1.enc')
        checkpoint['review'] = {}
        self.store.save('10-1.enc', checkpoint)
        self.summarizer.config.summary = 'summary-b'
        self.run_reprocess('summary')
        self.assertEqual(self.candidate()['summary'], '摘要-summary-b')
        saved = self.store.read('10-1.enc')
        self.assertTrue(saved['review'].get('complete'))

    def test_reprocess_failure_leaves_candidate_unchanged(self):
        self.summarizer.config.summary = 'summary-b'
        original = self.db_path.read_bytes()
        broken = FakeSummarizer()
        broken.summarize = MagicMock(side_effect=RuntimeError('model unavailable'))
        from scripts.local_history.reprocess import reprocess
        with patch.dict('os.environ', {'SUMMARY_FIGURES': 'false'}), \
             self.assertRaises(RuntimeError):
            reprocess(self.store, self.manifest, self.target, 'summary',
                      summarizer_factory=lambda: broken)
        self.assertEqual(self.db_path.read_bytes(), original)
        self.assertEqual(self.candidate()['summary'], '摘要-summary-a')


if __name__ == '__main__':
    unittest.main()

"""Shared recognition-engine contracts: stages, progress, backends and reuse."""
import base64
from contextlib import closing
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image, ImageDraw
from src.data.database import Database
from src.engine import artifacts, backends, queue, stages
from src.engine.progress import StageProgress, read_acquisition_for_stage, read_snapshot
from src.pipeline import summary_figures, summary_review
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
    def __init__(self, summary='summary-a', review='review-a', figures='vision-a'):
        self.summary = summary
        self.review = review
        self.figures = figures

    def __call__(self, task):
        return {'model': getattr(self, task)}


class FakeSummarizer:
    def __init__(self):
        self.config = ModelConfiguration()
        self.api = FakeReviewApi()
        self.figure_api = MagicMock()
        self.summary_calls = 0
        self.figure_calls = 0
        self._configure_figure_api()

    def _configure_figure_api(self):
        def create(**_kwargs):
            self.figure_calls += 1
            return SimpleNamespace(choices=[SimpleNamespace(
                finish_reason='stop',
                message=SimpleNamespace(content=json.dumps({'figures': getattr(self, '_figure_rows', [])})),
            )])

        self.figure_api.with_options.return_value = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create)),
        )

    def configuration(self, task):
        return self.config(task)

    def summarize(self, title, content, **_kwargs):
        self.summary_calls += 1
        return f'摘要-{self.config.summary}', 'provider/model'

    def summary_figure_client(self):
        return self.figure_api, self.config.figures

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

    def run_reprocess(self, stage, **options):
        from scripts.local_history.reprocess import reprocess
        with patch.dict('os.environ', {'SUMMARY_FIGURES': 'false'}):
            return reprocess(self.store, self.manifest, self.target, stage,
                             summarizer_factory=lambda: self.summarizer, **options)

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

    def test_explicit_stage_preserves_upstream_models_after_settings_change(self):
        db = Database(str(self.db_path))
        with closing(db.conn):
            original = summary_review.read_state(db, '1')['artifact_identities']
        self.summarizer.config.summary = 'summary-b'
        self.summarizer.config.figures = 'vision-b'
        self.summarizer.config.review = 'review-b'
        for stage in ('review', 'figures'):
            record = self.run_reprocess(stage)
            self.assertEqual(self.summarizer.summary_calls, 1)
            self.assertEqual(record['artifact_identities']['summary'], original['summary'])
            if stage == 'review':
                self.assertEqual(record['artifact_identities']['figures'], original['figures'])
        self.assertEqual(self.candidate()['summary'], '摘要-summary-a')

    def test_interrupt_during_review_blocks_retry_even_with_new_review_model(self):
        self.summarizer.config.summary = 'summary-b'
        with patch.object(self.summarizer.api, 'create', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.run_reprocess('summary')
        self.summarizer.config.review = 'review-b'
        with self.assertRaises(summary_review.SummaryReviewBlocked):
            self.run_reprocess('summary')
        self.assertEqual(self.summarizer.summary_calls, 2)
        self.assertEqual(self.candidate()['summary'], '摘要-summary-a')

        token = self.store.read('10-1.enc')['reprocess_reservations']['pending']['id']
        with self.assertRaises(ValueError):
            self.run_reprocess('review', confirm_retry=token)
        self.run_reprocess('summary', confirm_retry=token)
        with self.assertRaises(ValueError):
            self.run_reprocess('summary', confirm_retry=token)
        self.assertEqual(self.summarizer.summary_calls, 3)

    def test_write_failure_restores_encrypted_candidate_note_and_approval(self):
        self.store.save_bytes('candidate.db.enc', self.db_path.read_bytes())
        self.db_path.unlink()
        self.store.save('note.enc', {'id': 'local:1', 'summary': 'old'})
        self.store.save('approval.enc', {'approval': 'old'})
        before = {name: self.store.read_bytes(name)
                  for name in ('candidate.db.enc', 'note.enc', 'approval.enc')}
        self.summarizer.config.summary = 'summary-b'
        save = self.store.save
        def fail(name, value):
            if name == 'note.enc':
                raise OSError('disk full')
            save(name, value)
        with patch.object(self.store, 'save', side_effect=fail), self.assertRaises(OSError):
            self.run_reprocess('summary')
        for name, data in before.items():
            self.assertEqual(self.store.read_bytes(name), data)
        self.assertFalse(self.db_path.exists())
        with self.assertRaises(summary_review.SummaryReviewBlocked):
            self.run_reprocess('summary')

    def test_process_exit_during_review_removes_private_copy_on_next_lock(self):
        self.store.save_bytes('candidate.db.enc', self.db_path.read_bytes())
        self.db_path.unlink()
        code = """
import json, os, sys
from pathlib import Path
from scripts.local_history.storage import Store
from scripts.local_history.reprocess import reprocess
sys.path.insert(0, 'tests')
from test_engine_shared import FakeSummarizer
os.environ['SUMMARY_FIGURES'] = 'false'
model = FakeSummarizer()
model.api.create = lambda **kw: os._exit(27)
store = Store(Path(sys.argv[1]), 'k' * 64)
reprocess(store, {}, json.loads(sys.argv[2]), 'review', summarizer_factory=lambda: model)
"""
        result = subprocess.run([sys.executable, '-c', code, str(self.store.root), json.dumps(self.target)],
                                cwd=Path(__file__).resolve().parents[1], timeout=30)
        self.assertEqual(result.returncode, 27)
        with self.assertRaises(summary_review.SummaryReviewBlocked):
            self.run_reprocess('review')
        self.assertFalse(any(p.suffix in ('.db', '.db-wal', '.db-shm', '.db-journal')
                             for p in self.store.root.rglob('*')))
        self.assertTrue(self.store.exists('candidate.db.enc'))

    def test_process_exit_during_commit_recovers_before_next_writer(self):
        self.store.save('note.enc', {'summary': 'old'})
        self.store.save('approval.enc', {'approval': 'old'})
        code = """
import os, sys
from pathlib import Path
from scripts.local_history.storage import Store
store = Store(Path(sys.argv[1]), 'k' * 64)
with store.lock(), store.replacing_existing(['note.enc', 'approval.enc']):
    store.save('note.enc', {'summary': 'new'})
    (store.root / 'approval.enc').unlink()
    os._exit(17)
"""
        result = subprocess.run([sys.executable, '-c', code, str(self.store.root)],
                                cwd=Path(__file__).resolve().parents[1], timeout=15)
        self.assertEqual(result.returncode, 17)
        with self.store.lock():
            self.assertEqual(self.store.read('note.enc'), {'summary': 'old'})
            self.assertEqual(self.store.read('approval.enc'), {'approval': 'old'})
        self.assertFalse(self.store.exists('.replace-undo/note.enc'))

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

    def test_reprocess_encrypted_only_candidate_leaves_no_plaintext_db(self):
        from scripts.local_history.note_cache import note_payload
        from scripts.local_history.reprocess import reprocess
        from scripts.local_history.storage import Store
        from windows_app.publication import _reviewed_candidate

        enc_store = Store(self.root/'win-job', 'k'*64)
        # Seed Windows-style encrypted-only job (no candidate.db on disk).
        db = Database(str(self.db_path))
        with closing(db.conn):
            db.write_meta('qwen_pipeline:1', json.dumps({
                'complete': True,
                'recognition_coverage': self.material['recognition_coverage'],
                'transcript_sha256': hashlib.sha256(self.material['transcript'].encode()).hexdigest(),
            }))
        meta_bytes = self.db_path.read_bytes()
        note = note_payload(self.db_path, '10', '1')
        enc_store.save_bytes('candidate.db.enc', meta_bytes)
        enc_store.save('note.enc', dict(note, id='local:win1', publishable=True))
        checkpoint = self.store.read('10-1.enc')
        checkpoint['recognition_coverage'] = self.material['recognition_coverage']
        enc_store.save('10-1.enc', checkpoint)

        self.summarizer.config.summary = 'summary-win'
        with patch.dict('os.environ', {'SUMMARY_FIGURES': 'false'}):
            record = reprocess(enc_store, self.manifest, self.target, 'summary',
                               summarizer_factory=lambda: self.summarizer)
        self.assertEqual(record['stage'], 'summary')
        self.assertFalse((enc_store.root/'10-1'/'candidate.db').exists())
        self.assertFalse(any(p.suffix in ('.db', '.db-wal', '.db-shm')
                             for p in enc_store.root.rglob('*') if p.is_file()))
        self.assertFalse(any(p.name.startswith('reprocess-') for p in enc_store.root.iterdir()))

        updated_note = enc_store.read('note.enc')
        self.assertEqual(updated_note['id'], 'local:win1')
        self.assertEqual(updated_note['summary'], '摘要-summary-win')
        self.assertIn('publication_identity', updated_note)

        verify_path = self.root/'verify.db'
        verify_path.write_bytes(enc_store.read_bytes('candidate.db.enc'))
        fresh = _reviewed_candidate(
            verify_path, enc_store, self.target, updated_note,
            expected_publication=updated_note['publication_identity'],
        )
        self.assertEqual(fresh['lecture']['summary'], '摘要-summary-win')

    def test_reprocess_refuses_published_lecture(self):
        from scripts.local_history.reprocess import reprocess
        self.store.save('progress.enc', {'status': 'published', 'lectures': {'10-1': {'status': 'published'}}})
        with patch.dict('os.environ', {'SUMMARY_FIGURES': 'false'}), \
             self.assertRaisesRegex(ValueError, 'Published'):
            reprocess(self.store, self.manifest, self.target, 'summary',
                      summarizer_factory=lambda: self.summarizer)

    def test_failed_reprocess_preserves_candidate_and_blocks_duplicate_paid_review_replay(self):
        from scripts.local_history.reprocess import reprocess
        original = self.db_path.read_bytes()
        self.summarizer.config.summary = 'summary-b'
        self.summarizer.api.create = MagicMock(side_effect=TimeoutError('review timeout'))
        with patch.dict('os.environ', {'SUMMARY_FIGURES': 'false'}), \
             self.assertRaises(summary_review.SummaryReviewBlocked):
            reprocess(self.store, self.manifest, self.target, 'summary',
                      summarizer_factory=lambda: self.summarizer)
        self.assertEqual(self.db_path.read_bytes(), original)
        self.assertEqual(self.summarizer.summary_calls, 2)
        self.assertEqual(self.summarizer.api.create.call_count, 1)

        # Retrying with the same summary model (or switching review model) must
        # fail closed without repeating either paid call.
        with patch.dict('os.environ', {'SUMMARY_FIGURES': 'false'}), \
             self.assertRaises(summary_review.SummaryReviewBlocked):
            reprocess(self.store, self.manifest, self.target, 'summary',
                      summarizer_factory=lambda: self.summarizer)
        self.summarizer.config.review = 'review-b'
        with patch.dict('os.environ', {'SUMMARY_FIGURES': 'false'}), \
             self.assertRaises(summary_review.SummaryReviewBlocked):
            reprocess(self.store, self.manifest, self.target, 'review',
                      summarizer_factory=lambda: self.summarizer)
        self.assertEqual(self.summarizer.summary_calls, 2)
        self.assertEqual(self.summarizer.api.create.call_count, 1)

        # Switching to a brand-new summary model clears the old guard cleanly.
        recovered = FakeSummarizer()
        recovered.config.summary = 'summary-c'
        with patch.dict('os.environ', {'SUMMARY_FIGURES': 'false'}):
            reprocess(self.store, self.manifest, self.target, 'summary',
                      summarizer_factory=lambda: recovered)
        self.assertEqual(self.candidate()['summary'], '摘要-summary-c')
        self.assertEqual(recovered.summary_calls, 1)
        self.assertEqual(recovered.api.calls, 1)


def _sample_jpeg_candidate():
    image = Image.new('RGB', (400, 300), 'white')
    ImageDraw.Draw(image).rectangle((40, 40, 260, 220), fill='black')
    buf = io.BytesIO()
    image.save(buf, 'JPEG')
    raw = buf.getvalue()
    return {
        'id': hashlib.sha256(raw).hexdigest(),
        'data': base64.b64encode(raw).decode(),
        'mime': 'image/jpeg',
        'seconds': 120.0,
        'source': 'video_frame',
        'nearby_transcript': '示意',
    }


class ArtifactDependencyAndCrossPlatformTests(unittest.TestCase):
    def test_figures_and_publication_identities_follow_dependency_dag(self):
        t1 = artifacts.transcript_identity(plan_hash='p', transcript='正文')
        s1 = artifacts.summary_identity(t1, {'model': 's1'})
        f1 = artifacts.figures_identity(s1, {'model': 'v1'})
        f2 = artifacts.figures_identity(s1, {'model': 'v2'})
        r1 = artifacts.review_identity(s1, {'model': 'r1'}, figures=f1)
        r2 = artifacts.review_identity(s1, {'model': 'r1'}, figures=f2)
        p1 = artifacts.publication_identity(r1, {'scope': 'theory'})
        p2 = artifacts.publication_identity(r2, {'scope': 'theory'})
        self.assertNotEqual(r1, r2)
        self.assertNotEqual(p1, p2)

        prev = {'transcript': t1, 'summary': s1, 'figures': f1, 'review': r1, 'publication': p1}
        curr = {'transcript': t1, 'summary': s1, 'figures': f2, 'review': r2, 'publication': p2}
        changed, affected = artifacts.changed_artifacts(prev, curr)
        self.assertEqual(changed, {'figures', 'review', 'publication'})
        self.assertEqual(affected, {'figures', 'review', 'publication'})

    def test_changed_vision_model_rebuilds_figures_and_review_without_repeating_summary(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        db = Database(str(Path(tmp.name)/'candidate.db'))
        self.addCleanup(db.conn.close)
        db.upsert_course('10', '概率论', '')
        db.insert_lecture('1', '10', '课次', '2026-10-09')
        candidate_img = _sample_jpeg_candidate()
        summarizer = FakeSummarizer()
        summarizer._figure_rows = [{
            'image_id': candidate_img['id'], 'section_id': 0,
            'caption': '集合示意', 'visible_evidence': '矩形框',
            'kind': 'diagram', 'legible': True,
        }]
        Runner = _load_runner_class()
        runner = Runner(None, db, None, None, summarizer, MagicMock())
        plan, results = fixture()
        rows = sorted([r for v in results for r in v['chunks']], key=lambda r: r['chunk_id'])
        from src.pipeline.prepared_lecture import finalization_material, results_from_rows
        spec = {'mode': 'sharded', 'course_id': '10', 'course_title': '概率论',
                'lecture': {'sub_id': '1', 'date': '2026-10-09', 'sub_title': '课次'},
                'plan': plan, 'audio_seconds': 600, 'review_scope': 'theory'}
        material = finalization_material(spec, results_from_rows(plan, rows))

        with patch.dict('os.environ', {'SUMMARY_FIGURES': 'true'}), \
             patch('src.pipeline.summary_figures.collect', return_value=([candidate_img], [])), \
             patch('src.api.media_client.media_client_context'):
            res1 = runner.run_result('10', '概率论', spec['lecture'], prepared_asr=material, prepared_ppt=True)
        self.assertIsNone(res1.error)
        self.assertEqual((summarizer.summary_calls, summarizer.figure_calls, summarizer.api.calls), (1, 1, 1))
        pub1 = summary_review.read_state(db, '1')['artifact_identities']['publication']

        # Changing only the vision/figures model invalidates figures + review + publication,
        # while keeping transcript and the summary draft intact.
        summarizer.config.figures = 'vision-b'
        with patch.dict('os.environ', {'SUMMARY_FIGURES': 'true'}), \
             patch('src.pipeline.summary_figures.collect', return_value=([candidate_img], [])) as collect, \
             patch('src.api.media_client.media_client_context'):
            res2 = runner.run_result('10', '概率论', spec['lecture'], prepared_asr=material, prepared_ppt=True)
        self.assertIsNone(res2.error)
        self.assertEqual((summarizer.summary_calls, summarizer.figure_calls, summarizer.api.calls), (1, 2, 2))
        self.assertTrue(collect.call_args.kwargs['retained'])
        pub2 = summary_review.read_state(db, '1')['artifact_identities']['publication']
        self.assertNotEqual(pub1, pub2)

    def test_failed_or_reserved_figures_never_replay_on_model_change(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        db = Database(str(Path(tmp.name)/'candidate.db'))
        self.addCleanup(db.conn.close)
        db.upsert_course('1', '概率论', '')
        db.insert_lecture('2', '1', '课次', '2026-10-09')
        text = '## 正文\n\n内容。'
        sha = hashlib.sha256(text.encode()).hexdigest()
        for status in ('reserved', 'failed'):
            db.write_meta('summary_figures:2', json.dumps({
                'schema': 1, 'course_id': '1', 'sub_id': '2', 'summary_sha256': sha,
                'figures_identity': 'old-fig-id', 'status': status, 'figures': [],
            }))
            summarizer = FakeSummarizer()
            with patch.object(summary_figures, 'collect') as collect:
                out, state = summary_figures.add_figures(
                    db, None, summarizer, '1', '2', text, [], [], 3600, identity='new-fig-id', force=True)
            self.assertEqual(out, text)
            self.assertEqual(state['status'], status)
            collect.assert_not_called()
            self.assertEqual(summarizer.figure_calls, 0)

    def test_progress_resuming_and_acquisition_contract_shared_across_mac_and_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            progress = StageProgress(root)
            progress.mark_resuming(True)
            progress.stage('acquisition')
            progress.acquisition('aac_decode', 8192)
            snap = read_snapshot(root)
            self.assertTrue(snap['resuming'])
            self.assertEqual(snap['acquisition_step'], 'aac_decode')
            self.assertEqual(snap['decoded_bytes'], 8192)
            self.assertEqual(read_acquisition_for_stage(root, 'acquisition')['step'], 'aac_decode')

    def test_windows_campus_no_content_cleans_plaintext_db_and_audio(self):
        from scripts.local_history.storage import Store
        from windows_app.worker import _campus
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root/'job', 'k'*64)
            job = {'id': '1', 'course_id': '10', 'sub_id': '2', 'date': '2026-10-09'}
            (store.root/'10-2').mkdir(parents=True, mode=0o700)
            (store.root/'10-2'/'audio.raw').write_bytes(b'pcm')
            Database(str(store.root/'10-2'/'candidate.db')).conn.close()
            (store.root/'manifest.enc').write_bytes(b'placeholder')
            with patch.dict('os.environ', {'GITHUB_REPOSITORY': 'owner/repo', 'DB_ENCRYPTION_KEY': 'k'*64}), \
                 patch('windows_app.worker.reconcile_campus_manifest', return_value=({'targets': [job]}, False)), \
                 patch('windows_app.worker._start_claim'), \
                 patch('scripts.local_history.runtime.process', return_value=stages.NO_CONTENT), \
                 patch('scripts.local_history.providers.create_transcriber'):
                store.save('manifest.enc', {'targets': [job]})
                result = _campus(store, {'values': {'DB_ENCRYPTION_KEY': 'k'*64}}, job, root/'m', {'kind': 'torch_cuda'}, lambda: False)
            self.assertEqual(result, {'status': 'no_content'})
            self.assertFalse((store.root/'10-2'/'audio.raw').exists())
            self.assertFalse((store.root/'10-2'/'candidate.db').exists())

    def test_verify_candidate_identities_catches_metadata_tampering(self):
        meta = {
            'qwen_pipeline:1': json.dumps({'artifact_identities': {'figures': 'f1', 'publication': 'p1'}}),
            'summary_review:1': json.dumps({'artifact_identities': {'figures': 'f1', 'publication': 'p1'}}),
            'summary_figures:1': json.dumps({'figures_identity': 'f1'}),
        }
        self.assertEqual(artifacts.verify_candidate_identities(meta, '1', expected_publication='p1'), 'p1')
        with self.assertRaises(ValueError):
            artifacts.verify_candidate_identities(meta, '1', expected_publication='p2')
        bad_fig = dict(meta, **{'summary_figures:1': json.dumps({'figures_identity': 'f2'})})
        with self.assertRaises(ValueError):
            artifacts.verify_candidate_identities(bad_fig, '1')

    def test_reprocess_figures_stage_reuses_draft_and_updates_publication_identity(self):
        from scripts.local_history.reprocess import reprocess
        from scripts.local_history.storage import Store
        from src.pipeline.prepared_lecture import finalization_material, results_from_rows

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root/'job', 'k'*64)
            plan, results = fixture()
            rows = sorted([r for v in results for r in v['chunks']], key=lambda r: r['chunk_id'])
            spec = {'mode': 'sharded', 'course_id': '10', 'course_title': '概率论',
                    'lecture': {'sub_id': '1', 'date': '2026-10-04', 'sub_title': '课次'},
                    'plan': plan, 'audio_seconds': 600, 'review_scope': 'theory'}
            material = finalization_material(spec, results_from_rows(plan, rows))
            target = {'slot': 0, 'course_id': '10', 'sub_id': '1', 'date': '2026-10-04',
                      'before_hash': None, 'preview_only': True}
            manifest = {'targets': [target]}
            candidate_img = _sample_jpeg_candidate()
            summarizer = FakeSummarizer()
            summarizer._figure_rows = [{
                'image_id': candidate_img['id'], 'section_id': 0,
                'caption': '集合示意', 'visible_evidence': '矩形框',
                'kind': 'diagram', 'legible': True,
            }]
            db_path = store.root/'10-1'/'candidate.db'
            db_path.parent.mkdir(parents=True, mode=0o700)
            db = Database(str(db_path))
            db.upsert_course('10', '概率论', '')
            db.insert_lecture('1', '10', '课次', '2026-10-04')
            db.update_transcript('1', material['transcript'])
            Runner = _load_runner_class()
            runner = Runner(None, db, None, None, summarizer, MagicMock())
            with patch.dict('os.environ', {'SUMMARY_FIGURES': 'true'}), \
                 patch('src.pipeline.summary_figures.collect', return_value=([candidate_img], [])), \
                 patch('src.api.media_client.media_client_context'):
                runner.run_result('10', '概率论', spec['lecture'], prepared_asr=material, prepared_ppt=True)
            pub1 = summary_review.read_state(db, '1')['artifact_identities']['publication']
            db.conn.close()
            store.save('10-1.enc', {
                'spec': spec, 'rows': rows, 'final_rows': rows,
                'review': {'review_scope': 'theory', 'complete': True, 'attempts': [], 'seconds': 0},
            })

            summarizer.config.figures = 'vision-b'
            with patch.dict('os.environ', {'SUMMARY_FIGURES': 'true'}), \
                 patch('src.pipeline.summary_figures.collect', return_value=([candidate_img], [])), \
                 patch('src.api.media_client.media_client_context'):
                record = reprocess(store, manifest, target, 'figures',
                                   summarizer_factory=lambda: summarizer)
            self.assertEqual(record['stage'], 'figures')
            self.assertEqual((summarizer.summary_calls, summarizer.figure_calls, summarizer.api.calls), (1, 2, 2))
            self.assertNotEqual(record['artifact_identities']['publication'], pub1)
            check = Database(str(db_path))
            with closing(check.conn):
                qp = json.loads(check.read_meta('qwen_pipeline:1'))
                self.assertEqual(qp['artifact_identities']['publication'], record['artifact_identities']['publication'])

    def test_windows_summary_provider_snapshot_uses_shared_secret_free_configuration(self):
        from windows_app.worker import _summary_provider_snapshot
        settings = {
            'values': {'AGY_ENABLED': 'false'},
            'ai': {
                'primary': 'openai',
                'services': [{
                    'id': 'openai', 'name': 'openai', 'kind': 'openai',
                    'key': 'top-secret-key', 'base': 'https://example.org/v1',
                    'model': 'gpt-x', 'maxTokens': 4096,
                }],
            },
        }
        with patch.dict('os.environ', {'AGY_ENABLED': 'false'}):
            snapshot = _summary_provider_snapshot(settings, None)
        self.assertFalse(snapshot['agy_enabled'])
        self.assertEqual(snapshot['routes']['summary']['model'], 'gpt-x')
        self.assertNotIn('top-secret-key', json.dumps(snapshot))


if __name__ == '__main__':
    unittest.main()

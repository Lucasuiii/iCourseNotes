"""Behavioral regression tests for LectureRunner stage boundaries."""
from contextlib import closing
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from recognition_fixtures import _load_runner_class, database  # noqa: E402
from src.pipeline.lecture_result import LectureStatus  # noqa: E402
from src.pipeline import summary_figures  # noqa: E402

LectureRunner = _load_runner_class()
LECTURE = {'sub_id': '1', 'sub_title': '课次', 'date': '2026-10-04'}


def _make_summarizer():
    summarizer = MagicMock()
    summarizer.configuration.side_effect = lambda task, **_kw: {'identity': f'{task}-v1'}
    summarizer.summarize.return_value = ('# 讲义\n\n主要结论 $E[X] = 0$。', 'deepseek-chat')
    create_review = MagicMock(return_value=SimpleNamespace(
        choices=[SimpleNamespace(
            finish_reason='stop',
            message=SimpleNamespace(content='{"verdict":"pass","issues":[]}'),
        )],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
    ))
    review_client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create_review)),
    )
    review_client.with_options = lambda **_kw: review_client
    summarizer.summary_review_client.return_value = (review_client, 'deepseek-chat')
    return summarizer, create_review


class LectureRunnerStageBoundaryTests(unittest.TestCase):
    def test_phase_a_reuses_settled_summary_when_identities_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = database(Path(tmp) / 'test.db')
            with closing(db.conn):
                summarizer, review_create = _make_summarizer()
                reporter = MagicMock()
                runner = LectureRunner(MagicMock(), db, None, None, summarizer, reporter)
                transcript = '完整清晰的课堂转写文本，讨论随机变量的收敛性。' * 10
                db.update_transcript('1', transcript)
                with patch.dict('os.environ', {'SUMMARY_FIGURES': 'false'}):
                    res1 = runner.run_result('10', '概率论', LECTURE, prepared_ppt=True)
                    self.assertEqual(res1.status, LectureStatus.SUMMARY)
                    self.assertEqual(summarizer.summarize.call_count, 1)
                    self.assertEqual(review_create.call_count, 1)

                    res2 = runner.run_result('10', '概率论', LECTURE, prepared_ppt=True)
                    self.assertEqual(res2.status, LectureStatus.SUMMARY)
                    self.assertEqual(res2.summary, res1.summary)
                    self.assertEqual(summarizer.summarize.call_count, 1)
                    self.assertEqual(review_create.call_count, 1)

    def test_phase_a_review_reprocess_reuses_summary_and_figures(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = database(Path(tmp) / 'test.db')
            with closing(db.conn):
                summarizer, review_create = _make_summarizer()
                reporter = MagicMock()
                runner = LectureRunner(MagicMock(), db, None, None, summarizer, reporter)
                db.update_transcript('1', '完整清晰的课堂转写文本。' * 12)
                with patch.dict('os.environ', {'SUMMARY_FIGURES': 'false'}):
                    res1 = runner.run_result('10', '概率论', LECTURE, prepared_ppt=True)
                    self.assertEqual(res1.status, LectureStatus.SUMMARY)

                    res2 = runner.run_result(
                        '10', '概率论', LECTURE,
                        prepared_ppt=True, reprocess_stage='review',
                    )
                    self.assertEqual(res2.status, LectureStatus.SUMMARY)
                    self.assertEqual(summarizer.summarize.call_count, 1)
                    self.assertEqual(review_create.call_count, 2)

    def test_phase_a_figures_reprocess_reuses_summary_draft_without_resummarizing(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = database(Path(tmp) / 'test.db')
            with closing(db.conn):
                summarizer, _review_create = _make_summarizer()
                reporter = MagicMock()
                runner = LectureRunner(MagicMock(), db, None, None, summarizer, reporter)
                db.update_transcript('1', '完整清晰的课堂转写文本。' * 12)
                with patch.dict('os.environ', {'SUMMARY_FIGURES': 'true'}), \
                     patch.object(summary_figures, 'add_figures',
                                  side_effect=lambda *_a, **_kw: ('# 讲义\n\n含图版本', {
                                      'status': 'complete', 'figures': [], 'image_count': 0,
                                      'figures_identity': 'fig-v1',
                                  })) as add_figs:
                    res1 = runner.run_result('10', '概率论', LECTURE, prepared_ppt=True)
                    self.assertEqual(res1.status, LectureStatus.SUMMARY)
                    self.assertEqual(add_figs.call_count, 1)
                    self.assertEqual(summarizer.summarize.call_count, 1)

                    res2 = runner.run_result(
                        '10', '概率论', LECTURE,
                        prepared_ppt=True, reprocess_stage='figures',
                    )
                    self.assertEqual(res2.status, LectureStatus.SUMMARY)
                    self.assertEqual(add_figs.call_count, 2)
                    self.assertEqual(summarizer.summarize.call_count, 1)

    def test_phase_e1_material_gate_skips_no_content_or_marks_retryable(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = database(Path(tmp) / 'test.db')
            with closing(db.conn):
                summarizer, _ = _make_summarizer()
                reporter = MagicMock()
                scheduler = MagicMock()
                transcriber = MagicMock()
                runner = LectureRunner(MagicMock(), db, scheduler, transcriber, summarizer, reporter)
                # Empty transcript with full audio duration -> terminal NO_CONTENT
                def get_full_empty(*_a, **_kw):
                    runner._transcript_source = 'local_asr'
                    runner._asr_actual_duration = 3600.0
                    runner._asr_expected_duration = 3600.0
                    return ('', [])
                runner._get_transcript = get_full_empty
                res = runner.run_result('10', '概率论', LECTURE, prepared_ppt=True)
                self.assertEqual(res.status, LectureStatus.NO_CONTENT)

                # Empty transcript with truncated audio vs expected duration -> RETRYABLE
                def get_broken_empty(*_a, **_kw):
                    runner._transcript_source = 'local_asr'
                    runner._asr_actual_duration = 0.0
                    runner._asr_expected_duration = 3600.0
                    return ('', [])
                runner._get_transcript = get_broken_empty
                res2 = runner.run_result('10', '概率论', LECTURE, prepared_ppt=True)
                self.assertEqual(res2.status, LectureStatus.RETRYABLE)


if __name__ == '__main__':
    unittest.main()

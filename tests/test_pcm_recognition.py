"""Portable PCM recognition contract exercised on the Windows CI runner."""
import json
from pathlib import Path
import struct
import tempfile
import unittest

from src.ai.qwen_model import RATE
from src.pipeline.lecture_result import LectureResult, LectureStatus
from src.pipeline.pcm_recognition import pcm_sha256, plan_pcm, recognize_pcm_blocks
from src.pipeline.prepared_lecture import (
    RecognitionCoverageError, RecognitionNeedsReview, finalize_recognition, results_from_rows,
)


class FakeRecognizer:
    def __init__(self):
        self.last_vad_windows = []
        self.requested = []
        self.interrupted = False
        self.releases = 0

    def set_terms(self, terms):
        self.terms = terms

    def prepare_pcm_stream(self, read, eof, stderr, return_code, *, audio_path, timeout):
        if read(4) != struct.pack('<f', 0.25):
            raise ValueError('Invalid PCM fixture')
        self.last_vad_windows = [(0.0, 1.0), (1.0, 2.0)]
        return self.last_vad_windows

    def recognize_blocks(self, blocks, load, *, checkpoint, timeout, keep_model):
        rows = []
        for block in blocks:
            index = block['chunk_id']
            self.requested.append(index)
            samples = load(block)
            if len(samples) != block['samples'] or samples[0] != (-0.5 if index else 0.25):
                raise ValueError('Unexpected sample range')
            rows.append(dict(block, text='识别内容'+str(index)))
            checkpoint(rows)
            if self.interrupted:
                raise TimeoutError('Fixture interrupted')
        return rows

    def release_model(self):
        self.releases += 1


class PortableRecognitionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)/'含 空格的目录'
        root.mkdir()
        self.audio = root/'音频.raw'
        self.audio.write_bytes(struct.pack('<f', 0.25)*RATE + struct.pack('<f', -0.5)*RATE)
        self.saved = root/'断点.json'

    def plan(self, backend):
        return plan_pcm(backend, self.audio, selection={'course_id': '1', 'sub_id': '2'},
                        audio_seconds=2.0, terms=['术语'], run_id='10', reference={'kind': 'fixture'},
                        timeout_remaining=lambda: 10)

    def test_unicode_pcm_path_checkpoint_and_backend_replacement(self):
        backend = FakeRecognizer()
        plan = self.plan(backend)
        self.assertEqual(plan['audio_sha256'], pcm_sha256(self.audio))

        def save(rows):
            self.saved.write_text(json.dumps(rows, ensure_ascii=False), encoding='utf-8')

        backend.interrupted = True
        with self.assertRaisesRegex(TimeoutError, 'Fixture interrupted'):
            recognize_pcm_blocks(backend, plan, self.audio, [], save, timeout_remaining=lambda: 10)
        self.assertEqual(backend.requested, [0])
        self.assertEqual(backend.releases, 1)
        saved = json.loads(self.saved.read_text(encoding='utf-8'))

        resumed = FakeRecognizer()
        rows = recognize_pcm_blocks(resumed, plan, self.audio, saved, save,
                                     timeout_remaining=lambda: 10, batch_size=2)
        self.assertEqual(resumed.requested, [1])
        self.assertEqual(resumed.terms, ['术语'])
        self.assertEqual(rows[0], saved[0])
        self.assertEqual(resumed.releases, 1)
        material = finalize_recognition({'plan': plan}, results_from_rows(plan, rows), audio=str(self.audio),
                                        review={}, checkpoint=lambda: None, api_key='')
        self.assertTrue(material['recognition_coverage']['complete'])
        self.assertEqual([row['chunk_id'] for row in material['full_chunks']], [0, 1])
        self.assertEqual(LectureResult(LectureStatus.SUMMARY, '笔记').status.value, 'summary')

    def test_unknown_provider_checkpoint_stops_before_touching_audio(self):
        plan = self.plan(FakeRecognizer())
        rows = [dict(block, text='识别内容') for block in plan['blocks']]
        def load_audio():
            self.fail('An unknown provider reservation must stop before loading audio')

        review = {'seconds': 0.5, 'attempts': [
            {'status': 'reserved', 'seconds': 0.5, 'interval': {'start_ms': 0, 'end_ms': 500, 'kind': 'missing_asr'}}]}
        reports = []
        with self.assertRaises(RecognitionNeedsReview):
            finalize_recognition({'plan': plan}, results_from_rows(plan, rows), audio=load_audio, review=review,
                                 checkpoint=lambda: None, api_key='', report_coverage=reports.append)
        self.assertTrue(reports[0]['complete'])

    def test_large_gap_without_provider_stops_before_touching_audio(self):
        backend = FakeRecognizer()
        backend.prepare_pcm_stream = lambda *_args, **_kwargs: [(0.0, 30.0)]
        plan = plan_pcm(backend, self.audio, selection={'course_id': '1', 'sub_id': '2'},
                        audio_seconds=30.0, terms=[], run_id='10', reference={'kind': 'fixture'},
                        timeout_remaining=lambda: 10)
        row = dict(plan['blocks'][0], text='已识别', quality_state='missing_audio',
                   missing_intervals=[dict(start=0, end=15, error_code='retry_timeout')],
                   recognized_segments=[dict(start=15, end=30, text='已识别')])

        def load_audio():
            self.fail('An unacceptable gap without rescue must stop before loading audio')

        with self.assertRaises(RecognitionCoverageError) as error:
            finalize_recognition({'plan': plan}, results_from_rows(plan, [row]), audio=load_audio, review={},
                                 checkpoint=lambda: None, api_key='')
        self.assertEqual(error.exception.coverage['missing_seconds'], 15)

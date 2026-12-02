"""Cross-entry recognition regressions using synthetic PCM and a real SQLite DB."""
from contextlib import ExitStack, closing
import json
import os
from pathlib import Path
import struct
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import main
from scripts.local_history import runtime
from scripts.local_history.storage import Store
from src.data.database import Database
from src.pipeline.prepared_lecture import RecognitionNeedsReview
from src.pipeline.serial_recognition import SerialRecognition
from src.runtime import config
from src.runtime.audio_preparation import AudioPreparationError, PCM_BYTES_PER_SECOND, side_path


COURSE = '10'
SUB = '123'
DAY = '2026-10-04'
LECTURE = dict(sub_id=SUB, date=DAY, sub_title='示例第1讲')
SPEECH = '这是课堂上已经识别到的合成材料。' * 35


class SerialRecognitionTests(unittest.TestCase):
    def fixture(self, root, scenario):
        path = root/'decoded.raw'
        seconds = 1800 if scenario in ('silent', 'truncated') else 120
        with path.open('wb') as pcm:
            pcm.truncate(seconds*PCM_BYTES_PER_SECOND)
        if scenario == 'inverted':
            with open(side_path(path), 'wb') as pcm:
                pcm.write(struct.pack('<f', 0.25) * 16000)
                pcm.truncate(seconds*PCM_BYTES_PER_SECOND)
        stamp = {'silent': '00:30:00', 'truncated': '01:00:00'}.get(scenario, '00:02:00')
        handle = SimpleNamespace(path=path, process=SimpleNamespace(returncode=0, poll=lambda: 0),
                                 stderr_chunks=[f'Duration: {stamp}.000'.encode()])
        transcriber = MagicMock()

        def vad(read, *_args, **_kwargs):
            if scenario == 'inverted':
                self.assertEqual(read(4), struct.pack('<f', 0.25))
            chunks = [] if scenario == 'silent' else [(0, 60), (60, 120)]
            transcriber.last_vad_windows = chunks
            return chunks

        def recognize(blocks, read, *, checkpoint=None, **_kwargs):
            rows = []
            for block in blocks:
                row = dict(block, text=SPEECH, quality_state='recognized')
                if scenario == 'gap' and block['chunk_id'] == 0:
                    row.update(text=SPEECH+'\n'+SPEECH, quality_state='missing_audio',
                               recognized_segments=[dict(start=0, end=20, text=SPEECH),
                                                    dict(start=27.5, end=60, text=SPEECH)],
                               missing_intervals=[dict(start=20, end=27.5, error_code='retry_timeout')])
                rows.append(row)
                if checkpoint:
                    checkpoint(rows)
            return rows

        transcriber.prepare_pcm_stream.side_effect = vad
        transcriber.recognize_blocks.side_effect = recognize
        scheduler = MagicMock()
        scheduler.audio_downloader.get.return_value = handle
        client = MagicMock()
        client.get_course_detail.return_value = dict(title='合成课程', lectures=[LECTURE])
        summarizer = MagicMock()
        summarizer.summarize.return_value = ('合成摘要', 'test')
        return client, scheduler, transcriber, summarizer, handle

    def configured(self, stack):
        for key, value in (('DOUBAO_ASR_API_KEY', ''), ('USE_OFFICIAL_TRANSCRIPT', False),
                           ('COURSE_SESSION_RULES', {}), ('COURSE_SESSION_EXCLUSIONS', {}),
                           ('COURSE_SESSION_OVERRIDE_DATES', {})):
            stack.enter_context(patch.object(config, key, value))
        stack.enter_context(patch.dict(os.environ, AUTO_COURSE_TERMS='false', SUMMARY_FIGURES='false'))
        ppt = stack.enter_context(patch('src.pipeline.ppt_pipeline.PPTPipeline.submit'))
        ppt.return_value.drain.return_value = SimpleNamespace(failed=0)
        stack.enter_context(patch('src.pipeline.ppt_pipeline.PPTPipeline.figure_frames', return_value=[]))

    def from_web(self, root, scenario):
        client, scheduler, transcriber, summarizer, _ = self.fixture(root, scenario)
        with ExitStack() as stack:
            self.configured(stack)
            database = Database(str(root/'web.db'))
            stack.callback(database.conn.close)
            database.upsert_course(COURSE, '合成课程', '')
            database.insert_lecture(SUB, COURSE, LECTURE['sub_title'], DAY)
            emails = []
            main._drive_lectures(client, database, scheduler, transcriber, summarizer, MagicMock(),
                                 [(COURSE, '合成课程', LECTURE)], emails)
            transcriber.transcribe_tail.assert_not_called()
            row = database.get_lecture(SUB)
            self.assertEqual(len(emails), int(bool(row['summary'])))
            if emails:
                self.assertEqual(emails[0]['sub_id'], SUB)
                self.assertEqual(emails[0]['summary'], row['summary'])
            if scenario == 'truncated':
                transcriber.prepare_pcm_stream.assert_not_called()
                self.assertEqual(row['error_count'], 1)
                self.assertEqual(row['error_stage'], 'transcribe')
            return row, json.loads(database.read_meta('qwen_pipeline:'+SUB) or '{}')

    def from_mac(self, root, scenario):
        client, scheduler, transcriber, summarizer, _ = self.fixture(root, scenario)
        store = Store(root/'private', 'fixture-key-'+'0'*32)
        tag = COURSE+'-'+SUB
        target = dict(course_id=COURSE, sub_id=SUB, date=DAY, slot=0, before_hash=None, preview_only=True)
        manifest = dict(repository='owner/repo', run_id='99', review_scope='theory',
                        audio_acquisition='mp4', model_path='unused', cloud_review=True, backend={'kind': 'mlx'})
        store.save('manifest.enc', manifest)
        with ExitStack() as stack:
            self.configured(stack)
            for name, value in (
                ('scripts.local_history.runtime.check_actions', []),
                ('scripts.local_history.runtime.choose_access_mode', 'direct'),
                ('src.api.auth_recovery.initial_authenticated_session', MagicMock()),
                ('src.api.media_client.create_media_client', client),
                ('src.runtime.scheduler.Scheduler', scheduler),
                ('scripts.local_history.backends.MLXTranscriber', transcriber),
                ('src.ai.summarizer.Summarizer', summarizer),
            ):
                stack.enter_context(patch(name, return_value=value))
            if scenario == 'truncated':
                with self.assertRaises(AudioPreparationError):
                    runtime.process(store, manifest, target, time.monotonic()+20)
                transcriber.prepare_pcm_stream.assert_not_called()
            else:
                result = runtime.process(store, manifest, target, time.monotonic()+20)
                self.assertEqual(result, 'no_content' if scenario == 'silent' else None)
        database = Database(str(store.root/tag/'candidate.db'))
        with closing(database.conn):
            return database.get_lecture(SUB), store.read(tag+'.enc')

    def test_web_and_mac_agree_on_inversion_truncation_silence_and_gaps(self):
        for scenario in ('inverted', 'truncated', 'silent', 'gap'):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                web, mac = root/'web', root/'mac'
                web.mkdir(); mac.mkdir()
                web_row, web_state = self.from_web(web, scenario)
                mac_row, mac_state = self.from_mac(mac, scenario)
                self.assertEqual(bool(web_row['processed_at']), scenario != 'truncated')
                self.assertEqual(bool(web_row['processed_at']), bool(mac_row['processed_at']))
                self.assertEqual(web_row['summary'], mac_row['summary'])
                if scenario != 'truncated':
                    self.assertEqual(web_state['recognition_coverage'], mac_state['recognition_coverage'])
                if scenario == 'gap':
                    self.assertIn('00:00:20.000–00:00:27.500', web_row['summary'])
                    self.assertEqual(web_state['recognition_coverage']['missing_seconds'], 7.5)

    def test_resume_reuses_completed_blocks_and_stops_at_a_pending_provider_call(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            self.configured(stack)
            root = Path(tmp)
            _, _, transcriber, _, handle = self.fixture(root, 'gap')
            database = Database(str(root/'web.db'))
            stack.callback(database.conn.close)
            normal_decode = transcriber.recognize_blocks.side_effect

            def interrupt(blocks, read, **kwargs):
                normal_decode(blocks[:1], read, **kwargs)
                raise TimeoutError('fixture interrupted')
            transcriber.recognize_blocks.side_effect = interrupt
            with self.assertRaises(TimeoutError):
                SerialRecognition(database, transcriber, COURSE, SUB, date=DAY).prepare(handle, [], [])
            saved = json.loads(database.read_meta('qwen_pipeline:'+SUB))
            self.assertEqual(len(saved['serial']['rows']), 1)
            transcriber.recognize_blocks.side_effect = normal_decode
            resumed = SerialRecognition(database, transcriber, COURSE, SUB, date=DAY)
            material = resumed.prepare(handle, [], [])
            self.assertEqual([b['chunk_id'] for b in transcriber.recognize_blocks.call_args.args[0]], [1])
            self.assertEqual(material['recognition_coverage']['missing_seconds'], 7.5)
            self.assertEqual(transcriber.prepare_pcm_stream.call_count, 1)
            self.assertEqual(SerialRecognition(database, transcriber, COURSE, SUB, date=DAY)
                             .cached(None)['transcript'], material['transcript'])

            saved = json.loads(database.read_meta('qwen_pipeline:'+SUB))
            saved['review'] = {'seconds': 7.5, 'attempts': [
                dict(status='reserved', seconds=7.5, interval=dict(start_ms=20000, end_ms=27500, kind='missing_asr'))]}
            database.write_meta('qwen_pipeline:'+SUB, json.dumps(saved))
            with self.assertRaises(RecognitionNeedsReview):
                SerialRecognition(database, transcriber, COURSE, SUB, date=DAY)

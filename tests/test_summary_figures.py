import base64
from contextlib import closing
import hashlib
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, call, patch

from PIL import Image, ImageDraw
from src.data.database import Database
from src.pipeline import summary_figures as figures
from scripts.validate_db import validate_database


def image_row():
    image = Image.new('RGB', (600, 400), 'white')
    draw = ImageDraw.Draw(image); draw.ellipse((100, 80, 400, 350), outline='black', width=4)
    buf = io.BytesIO(); image.save(buf, 'JPEG')
    data = buf.getvalue()
    return {'id': hashlib.sha256(data).hexdigest(), 'data': base64.b64encode(data).decode(),
            'mime': 'image/jpeg', 'seconds': 125, 'source': 'video_frame', 'nearby_transcript': '图中事件A'}


class SummaryFiguresTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/'db.sqlite'
        self.db = Database(str(self.path)); self.addCleanup(self.db.conn.close)
        self.db.upsert_course('1', '概率论', '')
        self.db.insert_lecture('2', '1', '2026-10-09第2-5节', '2026-10-09')
        self.summary = '## 事件\n\n正文公式 $P(A)$。\n\n## 结论\n\n后文。'
        self.image = image_row()
        self.selection = {'figures': [{'image_id': self.image['id'], 'section_id': 0,
                         'caption': '事件集合示意图', 'visible_evidence': '圆形集合边界',
                         'kind': 'diagram', 'legible': True}]}

    def test_window_metadata_is_removed_and_validated(self):
        valid = {'start': 100, 'end': 130, 'target': '等式推导'}
        rows = [valid, dict(valid, start=110), dict(valid, start=True),
                dict(valid, start=990, end=1010)]
        raw = self.summary + '\n<figure_windows>' + json.dumps(rows) + '</figure_windows>'
        self.assertEqual(figures.extract_windows(raw, 1000), (self.summary, [valid]))
        self.assertEqual(figures.extract_windows(self.summary, 1000), (self.summary, []))
        self.assertEqual(figures.extract_windows(self.summary + '<figure_windows>x', 1000),
                         (self.summary, []))

    def test_guided_windows_reuse_frames_and_fill_different_intervals(self):
        def board(value):
            stream = io.BytesIO()
            image = Image.new('RGB', (600, 400), 'white')
            ImageDraw.Draw(image).rectangle((20, 20, 100 + int(value), 250), fill='black')
            image.save(stream, 'PNG')
            return stream.getvalue()

        client = MagicMock()
        signatures = [f'signed-stream-{i}' for i in range(8)]
        client.get_video_url.side_effect = signatures
        client.get_stream_params.side_effect = lambda url: (url, '')
        windows = [{'start': 100, 'end': 160, 'target': '证明'},
                   {'start': 300, 'end': 360, 'target': '例题'}]
        frame = {'seconds': 149, 'image': board(149), 'source': 'cached'}
        with patch('src.pipeline.homework_visual.video_frame',
                   side_effect=lambda _, seconds, **kw: {'image': board(seconds), 'error_code': None}) as read:
            candidates, errors = figures.collect(
                client, '1', '2', [], [], 500, retained=[frame], windows=windows)
        guided = [(row['seconds'], row['requested_visual']) for row in candidates
                  if 'requested_visual' in row]
        self.assertEqual(guided, [(130, '证明'), (149, '证明'), (330, '例题'), (348, '例题')])
        self.assertEqual(errors, [])
        self.assertNotIn(149, [call.args[1] for call in read.call_args_list])
        self.assertLessEqual(read.call_count, 8)
        self.assertEqual(client.get_video_url.call_args_list, [call('1', '2')] * read.call_count)
        self.assertEqual([seek.args[0][0] for seek in read.call_args_list], signatures[:read.call_count])

    def test_actual_pixels_placed_in_whitelisted_section_and_exported(self):
        accepted = figures.validate_selection(self.selection, [self.image], figures.sections(self.summary))
        summary = figures.insert_figures(self.summary, accepted)
        self.assertLess(summary.index('#icourse-figure-'), summary.index('## 结论'))
        self.assertIn('$P(A)$', summary); self.assertIn('00:02:05', summary)
        state = {'schema': 1, 'sub_id': '2', 'course_id': '1', 'status': 'complete', 'figures': accepted}
        self.db.write_meta('summary_figures:2', json.dumps(state))
        self.db.update_summary('2', summary, 'test')
        validate_database(str(self.path))
        exported = figures.export_local(summary, state, self.tmp.name)
        self.assertIn(str(Path(self.tmp.name)/'figures'), exported)
        self.assertEqual((Path(self.tmp.name)/'figures'/(self.image['id']+'.jpg')).read_bytes(), base64.b64decode(self.image['data']))
        state['figures'][0]['data'] = base64.b64encode(b'not the same pixels').decode()
        with self.assertRaises(ValueError): figures.validate_assets(state, '2')

    def test_many_figures_roundtrip_without_count_limit(self):
        images = []
        for index in range(24):
            canvas = Image.new('RGB', (600, 400), 'white')
            ImageDraw.Draw(canvas).rectangle((20 + index * 20, 30, 80 + index * 20, 300), fill='black')
            stream = io.BytesIO(); canvas.save(stream, 'JPEG'); raw = stream.getvalue()
            images.append(dict(self.image, id=hashlib.sha256(raw).hexdigest(),
                               data=base64.b64encode(raw).decode()))
        rows = [dict(self.selection['figures'][0], image_id=image['id']) for image in images]
        accepted = figures.validate_selection({'figures': rows}, images, figures.sections(self.summary))
        self.assertEqual(len(accepted), 24)
        state = {'schema':1, 'sub_id':'2', 'course_id':'1', 'status':'complete', 'figures':accepted}
        summary = figures.insert_figures(self.summary, accepted)
        self.db.write_meta('summary_figures:2', json.dumps(state))
        self.db.update_summary('2', summary, 'test')
        validate_database(str(self.path))
        exported = figures.export_local(summary, state, self.tmp.name)
        self.assertEqual(len(list((Path(self.tmp.name)/'figures').glob('*.jpg'))), 24)
        self.assertEqual(exported.count('!['), 24)
        # A repeated identity is skipped and recorded; assets still reject duplicates.
        rejected = []
        again = figures.validate_selection({'figures': rows+[rows[0]]}, images, figures.sections(self.summary), rejected)
        self.assertEqual(len(again), 24)
        self.assertEqual(rejected, [{'index': 24, 'code': 'duplicate_image'}])
        with self.assertRaises(ValueError):
            figures.validate_assets(dict(state, figures=accepted+[accepted[0]]), '2')

    def test_unknown_identity_unreadable_and_html_captions_rejected(self):
        for key, bad in [('image_id', 'a'*64), ('section_id', 99), ('legible', False),
                         ('caption', '<img src=x>'), ('caption', '猜测\n图注')]:
            selection = json.loads(json.dumps(self.selection)); selection['figures'][0][key] = bad
            with self.assertRaises(ValueError): figures.validate_selection(selection, [self.image], figures.sections(self.summary))
        self.assertEqual(figures.insert_figures(self.summary, []), self.summary)

    def test_one_bad_row_does_not_void_the_others(self):
        second = dict(self.image, id='b'*64)
        good = dict(self.selection['figures'][0], image_id=second['id'], section_id=1)
        for key, bad in [('image_id', 'c'*64), ('section_id', 99), ('legible', False), ('caption', '<img src=x>'),
                         ('caption', '长'*101), ('visible_evidence', ' ')]:
            row = dict(self.selection['figures'][0]); row[key] = bad
            rejected = []
            accepted = figures.validate_selection({'figures': [row, good]}, [self.image, second],
                                                  figures.sections(self.summary), rejected)
            self.assertEqual([a['id'] for a in accepted], [second['id']])
            self.assertEqual(rejected[0]['index'], 0)

    def test_long_evidence_is_cut_and_unknown_kind_kept(self):
        row = dict(self.selection['figures'][0], visible_evidence='证'*344, kind='photo')
        accepted = figures.validate_selection({'figures': [row]}, [self.image], figures.sections(self.summary))
        self.assertEqual(len(accepted[0]['visible_evidence']), figures.MAX_EVIDENCE_CHARS)
        self.assertEqual(accepted[0]['kind'], 'diagram')

    def test_reply_fails_only_when_no_row_survives(self):
        bad = dict(self.selection['figures'][0], legible=False)
        with self.assertRaisesRegex(ValueError, 'unreadable_image'):
            figures.validate_selection({'figures': [bad, dict(bad)]}, [self.image], figures.sections(self.summary))
        self.assertEqual(figures.validate_selection({'figures': []}, [self.image], figures.sections(self.summary)), [])

    def test_mathematical_brackets_keep_whole_selection_and_export(self):
        selection = json.loads(json.dumps(self.selection))
        selection['figures'][0]['caption'] = '多项式空间 K[x]、函数空间 C[a,b] 与 deg r(x)<deg g(x)'
        second = dict(self.image, id='b'*64)
        selection['figures'].append(dict(selection['figures'][0], image_id=second['id'],
                                         section_id=1, caption='后续板书'))
        accepted = figures.validate_selection(selection, [self.image, second], figures.sections(self.summary))
        self.assertEqual(len(accepted), 2)
        summary = figures.insert_figures(self.summary, accepted)
        self.assertEqual(len(figures.FIGURE_REF.findall(summary)), 2)
        self.assertIn('K&#91;x&#93;', summary)
        self.assertIn('C&#91;a,b&#93;', summary)
        self.assertIn('deg r(x)&lt;deg g(x)', summary)
        # Use a real content-addressed image for database and local export checks.
        accepted = accepted[:1]
        summary = figures.insert_figures(self.summary, accepted)
        state = {'schema':1, 'sub_id':'2', 'course_id':'1', 'status':'complete', 'figures':accepted}
        self.db.write_meta('summary_figures:2', json.dumps(state))
        self.db.update_summary('2', summary, 'test')
        validate_database(str(self.path))
        exported = figures.export_local(summary, state, self.tmp.name)
        self.assertIn('K&#91;x&#93;', exported)
        self.assertIn(str(Path(self.tmp.name)/'figures'/(self.image['id']+'.jpg')), exported)

    def test_caption_brackets_cannot_add_markdown_links_or_images(self):
        row = dict(self.image, caption='[说明](javascript:alert(1)) ![额外图](data:image/png;base64,AA)', section_id=0)
        summary = figures.insert_figures(self.summary, [row])
        self.assertEqual(len(figures.FIGURE_REF.findall(summary)), 1)
        self.assertNotIn('[说明]', summary)
        self.assertNotIn('![额外图]', summary)

    def test_reserved_or_failed_request_never_replays(self):
        for status in ['reserved', 'failed', 'collecting']:
            self.db.write_meta('summary_figures:2', json.dumps({'schema': 1, 'sub_id': '2', 'status': status,
                'summary_sha256': hashlib.sha256(self.summary.encode()).hexdigest(), 'figures': [], 'image_count': 1}))
            api = MagicMock(); summarizer = SimpleNamespace(summary_figure_client=lambda: (api, 'deepseek-flash'))
            with patch.object(figures, 'collect') as collect:
                result, state = figures.add_figures(self.db, MagicMock(), summarizer, '1', '2', self.summary, [], [], 3600)
            self.assertEqual(result, self.summary); collect.assert_not_called(); api.with_options.assert_not_called()

    def test_complete_call_reuses_results_without_api_and_storage_keeps_course_scope(self):
        api = MagicMock(); api.with_options.return_value.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=json.dumps(self.selection)))])
        summarizer = SimpleNamespace(summary_figure_client=lambda: (api, 'deepseek-flash'))
        with patch.object(figures, 'collect', return_value=([self.image], [])):
            result, state = figures.add_figures(self.db, MagicMock(), summarizer, '1', '2', self.summary, [], [], 3600)
            result2, _ = figures.add_figures(self.db, MagicMock(), summarizer, '1', '2', self.summary, [], [], 3600)
        self.assertEqual(result, result2); api.with_options.assert_called_once_with(max_retries=0)
        self.db.update_summary('2', result, 'test')
        from src.data.sharder import _build_meta_shard, _build_shard_db, shard_database, reassemble_database
        import sqlite3
        meta = Path(self.tmp.name)/'meta.db'; course = Path(self.tmp.name)/'course.db'
        _build_meta_shard(str(self.path), str(meta)); _build_shard_db(str(self.path), ['1'], str(course))
        with closing(sqlite3.connect(meta)) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM meta WHERE key='summary_figures:2'").fetchone()[0], 0)
        with closing(sqlite3.connect(course)) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM meta WHERE key='summary_figures:2'").fetchone()[0], 1)
        out = Path(self.tmp.name)/'encrypted'; restored = Path(self.tmp.name)/'restored.db'
        index = shard_database(str(self.path), str(out), 'test-encryption-password')
        self.assertFalse(any('事件集合'.encode() in p.read_bytes() for p in out.rglob('*.enc')))
        reassemble_database(index, str(out/'shards'), str(restored), 'test-encryption-password')
        validate_database(str(restored))
        with closing(sqlite3.connect(restored)) as conn:
            self.assertEqual(json.loads(conn.execute("SELECT value FROM meta WHERE key='summary_figures:2'").fetchone()[0])['figures'], state['figures'])

    def test_foreign_course_assets_or_missing_markdown_reference_fail_validation(self):
        state = {'schema': 1, 'sub_id': '2', 'course_id': '999', 'status': 'complete', 'figures': []}
        self.db.write_meta('summary_figures:2', json.dumps(state))
        with self.assertRaises(ValueError): validate_database(str(self.path))
        state['course_id'] = '1'; state['figures'] = figures.validate_selection(self.selection, [self.image], figures.sections(self.summary))
        self.db.write_meta('summary_figures:2', json.dumps(state)); self.db.update_summary('2', self.summary, 'test')
        with self.assertRaises(ValueError): validate_database(str(self.path))

    def test_incremental_board_retained_before_ocr_near_duplicate_drop(self):
        from src.pipeline.ppt_pipeline import PPTPipeline
        scheduler = MagicMock()
        pages = [{'page_num': i, 'created_sec': i*100, 'pptimgurl': 'private-never-exported'} for i in [1, 2]]
        raw = base64.b64decode(self.image['data'])
        scheduler.image_cache.wait.return_value = (pages, {1: raw, 2: raw})
        pipeline = PPTPipeline(self.db, scheduler)
        with patch('src.pipeline.ppt_pipeline.match_garbage', return_value=[]), patch('src.pipeline.ppt_pipeline.dedup_dhash', return_value=[1]):
            images, counts = pipeline._collect_survivors(MagicMock(), '1', '2')
        self.assertEqual(list(images), [1]); self.assertEqual(counts['dedupped'], 1)
        self.assertEqual([f['seconds'] for f in pipeline.figure_frames('2')], [100, 200])
        self.assertEqual(pipeline.figure_frames('2'), [])

    def test_uniform_or_tiny_images_dropped_and_sampling_handles_one(self):
        buf = io.BytesIO(); Image.new('RGB', (600, 400), 'white').save(buf, 'PNG')
        self.assertIsNone(figures._jpeg(buf.getvalue()))
        self.assertEqual(figures.spread([{'seconds': 1}, {'seconds': 2}], 1), [{'seconds': 2}])

    def test_failed_response_persisted_before_validation_without_replay(self):
        api = MagicMock()
        content = json.dumps(self.selection)
        api.with_options.return_value.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(finish_reason='length', message=SimpleNamespace(content=content))],
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=6000))
        summarizer = SimpleNamespace(summary_figure_client=lambda: (api, 'model'))
        with patch.object(figures, 'collect', return_value=([self.image], [])):
            _, state = figures.add_figures(self.db, MagicMock(), summarizer, '1', '2', self.summary, [], [], 3600)
            figures.add_figures(self.db, MagicMock(), summarizer, '1', '2', self.summary, [], [], 3600)
        self.assertEqual(state['error_code'], 'incomplete_response')
        self.assertEqual(state['response_content'], content)
        self.assertEqual(state['response_finish_reason'], 'length')
        self.assertEqual(state['tokens']['completion_tokens'], 6000)
        api.with_options.assert_called_once()

    def test_invalid_reply_records_row_and_caption_error(self):
        bad = json.loads(json.dumps(self.selection)); bad['figures'][0]['caption'] = '<script>'
        api = MagicMock(); api.with_options.return_value.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=json.dumps(bad)))])
        with patch.object(figures, 'collect', return_value=([self.image], [])):
            _, state = figures.add_figures(self.db, MagicMock(), SimpleNamespace(summary_figure_client=lambda: (api, 'm')),
                                          '1', '2', self.summary, [], [], 3600)
        self.assertEqual(state['error_row_index'], 0)
        self.assertEqual(state['error_code'], 'invalid_caption')
        self.assertEqual(state['response_finish_reason'], 'stop')
        self.assertEqual(state['figures'], [])

    def test_partly_invalid_reply_keeps_valid_figures(self):
        reply = json.loads(json.dumps(self.selection))
        reply['figures'].insert(0, dict(reply['figures'][0], image_id='c'*64))
        reply['figures'][1]['visible_evidence'] = '证' * 344
        api = MagicMock(); api.with_options.return_value.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=json.dumps(reply)))])
        with patch.object(figures, 'collect', return_value=([self.image], [])):
            summary, state = figures.add_figures(self.db, MagicMock(), SimpleNamespace(summary_figure_client=lambda: (api, 'm')),
                                                 '1', '2', self.summary, [], [], 3600)
        self.assertEqual(state['status'], 'complete')
        self.assertEqual(len(state['figures']), 1)
        self.assertEqual(state['rejected_rows'], [{'index': 0, 'code': 'invalid_image_identity'}])
        self.assertEqual(len(figures.FIGURE_REF.findall(summary)), 1)

    def test_homework_retains_later_complete_frames_and_never_partial_list(self):
        frames = []
        def add(sec, labels, writing='stable'):
            figures.retain_homework_frame(frames, b'pixels', {'seconds':sec,'source':'video_frame',
                'candidate_id':'cue','reader':'deepseek_vision','vision_status':'complete','writing_state':writing,
                'references':[{'page':7,'text':x,'legible':True} for x in labels]})
        add(0,['7页','第2题'],'in_progress')
        for sec in range(1,20):add(sec,['7页','第2题','第3题'])
        self.assertEqual([f['seconds'] for f in frames], [17,18,19])
        complete=figures.completed_homework_frames(frames)
        self.assertEqual([f['seconds'] for f in complete], [19])
        self.assertEqual(complete[0]['completion_evidence_seconds'], [18,19])
        for sec in range(20,24):add(sec,['第3题'])  # erasure must not conceal earlier required items
        self.assertEqual(figures.completed_homework_frames(frames), [])

    def test_clear_partial_homework_allowed_without_claiming_complete(self):
        image=dict(self.image, candidate_id='cue')
        selection=json.loads(json.dumps(self.selection)); selection['figures'][0].update(kind='homework',caption='作业清单')
        accepted = figures.validate_selection(selection,[image],figures.sections(self.summary))
        self.assertEqual(accepted[0]['kind'], 'homework')
        self.assertIsNot(accepted[0].get('homework_complete'), True)
        selection['figures'][0]['legible'] = False
        with self.assertRaisesRegex(ValueError, 'unreadable_image'):
            figures.validate_selection(selection, [image], figures.sections(self.summary))
        selection['figures'][0]['legible'] = True
        image['homework_complete']=True
        self.assertEqual(len(figures.validate_selection(selection,[image],figures.sections(self.summary))),1)
        self.assertEqual(figures.completed_homework_frames([{'seconds':10,'candidate_id':'cue','writing_state':'stable',
                          'reader':'deepseek_vision','vision_status':'complete','references':[{'page':7,'text':'7页','legible':True}]}]),[])

    def homework_frame(self, seconds=100, **updates):
        return {'image': base64.b64decode(self.image['data']), 'seconds': seconds,
                'candidate_id': 'cue', 'source': 'video_frame', 'writing_state': 'stable',
                'reader': 'deepseek_vision', 'vision_status': 'complete',
                'references': [{'page': 109, 'text': '109页', 'legible': True},
                               {'page': 109, 'text': '第1题', 'legible': True}], **updates}

    def test_number_list_survives_erasure_and_cache_eviction_without_claiming_a_page(self):
        cue = {'id': 58, 'quote': '二百三十页，第一题', 'block_end': 6208}
        cid = figures.candidate_key(cue['id'], cue['quote'])
        frames = []
        for sec in range(6180, 6400, 10):
            row = self.homework_frame(sec, candidate_id=cid, references=[],
                                      text='B31；1(1)；2,3；4,5' if sec == 6180 else '导数')
            figures.retain_homework_frame(frames, row['image'], row)
            figures.cache_homework_frames(self.db, '1', '2', frames)
        self.assertEqual([f['seconds'] for f in frames], [6180, 6380, 6390])
        cache = json.loads(self.db.read_meta('summary_figures:2'))
        restored = figures.restore_homework_frames(cache, '1', '2')
        self.assertEqual(figures.homework_figure_frames(restored)[0]['seconds'], 6180)
        api = MagicMock()
        api.with_options.return_value.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content='{"figures":[]}'))])
        client = MagicMock(); client.get_video_url.return_value = None
        summary, state = figures.add_figures(self.db, client, SimpleNamespace(summary_figure_client=lambda: (api, 'm')),
            '1', '2', '## 作业与课务\n第230页。', [], [], 6409, homework={'candidates': [cue]})
        self.assertIn('请自行核对', summary)
        self.assertNotIn('B31', summary)
        self.assertEqual(state['figures'][0]['seconds'], 6180)
        self.assertFalse(state['figures'][0]['homework_complete'])
        figures.validate_assets(state, '2')

    def test_assignment_retry_and_failed_selector_keep_pixels_without_replaying_api(self):
        client = MagicMock()
        client.get_video_url.side_effect = [None, 'fresh', None]
        api = MagicMock(); api.with_options.return_value.chat.completions.create.side_effect = TimeoutError()
        args = (self.db, client, SimpleNamespace(summary_figure_client=lambda: (api, 'm')),
                '1', '2', '## 课程事项提醒\n作业待核对', [], [], 6393)
        evidence = {'candidates': [{'id': 58, 'quote': '大家把作业做好', 'block_end': 6146}]}
        with patch('src.pipeline.homework_visual.video_frame',
                   return_value={'image': base64.b64decode(self.image['data']), 'error_code': None}):
            result, state = figures.add_figures(*args, homework=evidence)
            self.assertEqual(figures.add_figures(*args, homework=evidence)[0], result)
        self.assertIn('请自行核对', result)
        self.assertEqual(state['figures'][0]['seconds'], 6156)
        self.assertEqual(state['error_type'], 'TimeoutError')
        api.with_options.assert_called_once()

    def test_offline_summary_does_not_start_login_to_recover_homework(self):
        with patch('src.api.auth_recovery.initial_authenticated_session') as login:
            _, state = figures.add_figures(self.db, None, None, '1', '2', '## 作业\n核对', [], [], 6393,
                homework={'candidates': [{'id': 58, 'quote': '大家把作业做好', 'block_end': 6146}]})
        login.assert_not_called()
        self.assertEqual(state['status'], 'unavailable')

    def test_missing_assignment_images_warn_instead_of_success(self):
        client = MagicMock(); client.get_video_url.return_value = None
        text = '## 作业与课务\n题号待核对'
        output, state = figures.add_figures(self.db, client, None, '1', '2', text, [], [], 6393,
            homework={'candidates': [{'id': 58, 'quote': '大家把作业做好', 'block_end': 6146}]})
        self.assertEqual(output, text)
        self.assertEqual(state['status'], 'unavailable')
        self.assertIn('未能附图', state['homework_warning'])
        self.assertEqual(client.get_video_url.call_count, 2)

    def test_conflict_preserves_current_announcement_as_unverified(self):
        summary = '## 作业\n第235页'
        candidate = dict(self.image, candidate_id='current', announcement=True,
                         references=[{'text': '239页', 'page': 239, 'legible': True}])
        selected = figures.prefer_homework_selection([], [candidate], figures.sections(summary), summary)
        self.assertIn('请自行核对', selected[0]['caption'])
        self.assertNotIn('239', selected[0]['caption'])

    def test_single_clear_homework_survives_full_ppt_budget(self):
        frames = [self.homework_frame()]
        frames += [{'image': str(i).encode(), 'seconds': i, 'source': 'platform_screenshot'} for i in range(12)]
        with patch.object(figures, '_jpeg', side_effect=lambda data: data):
            candidates, errors = figures.collect(MagicMock(), '1', '2', [], [], 0, retained=frames)
        self.assertEqual(len(candidates), 12)
        homework = [c for c in candidates if c.get('candidate_id')]
        self.assertEqual(len(homework), 1)
        self.assertFalse(homework[0]['homework_complete'])
        self.assertEqual(errors, [])

    def test_clear_later_stable_homework_preferred_without_full_list_gate(self):
        rows = [self.homework_frame(10), self.homework_frame(20),
                self.homework_frame(30, references=[], writing_state='in_progress')]
        chosen = figures.homework_figure_frames(rows)
        self.assertEqual(chosen[0]['seconds'], 20)
        self.assertFalse(chosen[0]['homework_complete'])

    def test_homework_is_added_without_dropping_selected_teaching_images(self):
        summary = '### 课程事项提醒\n\n#### 作业与课务\n\n第109页第1题。\n\n### 正文\n'
        candidate = dict(self.image, candidate_id='cue', references=self.homework_frame()['references'])
        ordinary = [dict(self.image, id=str(i)*64, kind='diagram') for i in range(8)]
        selected = figures.prefer_homework_selection(ordinary, [candidate], figures.sections(summary), summary)
        self.assertEqual(len(selected), 9)
        self.assertEqual(selected[-1]['kind'], 'homework')
        self.assertEqual(selected[-1]['section_id'], 1)
        self.assertIn('画面可见部分', selected[-1]['caption'])
        self.assertIsNot(selected[-1].get('homework_complete'), True)

    def test_homework_frame_filed_under_a_lecture_section_is_also_shown_in_the_reminder(self):
        # 10001/20001: the end-of-class board (P58 list plus the last topic) was captioned
        # as lecture content under section 9, so the reminder had no image.
        import base64, io
        from PIL import Image
        summary = '### 课程事项提醒\n\n#### 作业与课务\n\n教材第58页第1(2)题。\n\n### 交空间与和空间\n\n正文。\n'
        refs = [{'text': '58页', 'page': 58, 'legible': True}, {'text': '第1(2)题', 'page': 58, 'legible': True}]
        candidate = dict(self.image, candidate_id='cue', references=refs)
        rows = figures.sections(summary)
        lecture = next(r['id'] for r in rows if '交空间' in r['title'])
        misplaced = [dict(candidate, section_id=lecture, caption='板书展示交空间与和空间的定义', kind='homework'),
                     dict(self.image, id='9'*64, section_id=lecture, kind='diagram', caption='正文示意图')]
        chosen = figures.prefer_homework_selection(misplaced, [candidate], rows, summary)
        self.assertEqual(chosen[:2], misplaced)
        copy = chosen[2]
        self.assertEqual((copy['section_id'], copy['placement_copy_of'], copy['seconds']), (1, candidate['id'], candidate['seconds']))
        self.assertNotEqual(copy['id'], candidate['id'])
        self.assertIn('58页', copy['caption']); self.assertIn('第1(2)题', copy['caption'])
        pixels = lambda f: Image.open(io.BytesIO(base64.b64decode(f['data']))).convert('RGB').tobytes()
        self.assertEqual(pixels(copy), pixels(candidate))
        state = {'schema': 1, 'sub_id': '2', 'status': 'complete', 'figures': [chosen[0], copy]}
        figures.validate_assets(state, '2')
        text = figures.insert_figures(summary, chosen)
        self.assertEqual(text.count('#icourse-figure-'), 3)
        placed = [dict(candidate, section_id=1, caption='作业板书', kind='homework')]
        self.assertEqual(figures.prefer_homework_selection(placed, [candidate], rows, summary), placed)
        self.assertIn('作业板书的图放进作业所在章节', figures.PROMPT)

    def test_no_automatic_homework_from_unclear_or_formula_references(self):
        summary = '## 作业\n\n要求。'
        for refs in [[], [{'text': '109页', 'legible': False}],
                     [{'text': 'x=1', 'legible': True}], [{'text': '<script>', 'legible': True}]]:
            candidate = dict(self.image, candidate_id='cue', references=refs)
            self.assertEqual(figures.prefer_homework_selection([], [candidate], figures.sections(summary), summary), [])
        candidate = dict(self.image, candidate_id='cue', references=self.homework_frame()['references'])
        self.assertEqual(figures.prefer_homework_selection([], [candidate], figures.sections(self.summary), self.summary), [])

    def test_older_assignment_page_cannot_replace_current_homework(self):
        summary = '## 作业\n\n第109页第1题。'
        older = dict(self.image, candidate_id='old', seconds=200,
            references=[{'text': '7页', 'page': 7, 'legible': True}])
        self.assertEqual(figures.prefer_homework_selection([], [older], figures.sections(summary), summary), [])
        current = dict(self.image, candidate_id='current', seconds=100,
                       references=self.homework_frame()['references'])
        selected = figures.prefer_homework_selection([], [older, current], figures.sections(summary), summary)
        self.assertEqual(selected[0]['seconds'], 100)

    def test_draft_failure_can_restore_original_homework_pixels_without_repeating_vision(self):
        figures.cache_homework_frames(self.db, '1', '2', [self.homework_frame()])
        saved = json.loads(self.db.read_meta('summary_figures:2'))
        self.assertEqual(saved['status'], 'frames_only')
        self.assertEqual(len(figures.restore_homework_frames(saved, '1', '2')), 1)
        with self.assertRaisesRegex(ValueError, 'scope'):
            figures.restore_homework_frames(saved, '9', '2')
        tampered = json.loads(json.dumps(saved)); tampered['homework_previews'][0]['sha256'] = '0'*64
        with self.assertRaisesRegex(ValueError, 'payload'):
            figures.restore_homework_frames(tampered, '1', '2')
        api = MagicMock(); api.with_options.return_value.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=json.dumps(self.selection)))])
        with patch.object(figures, 'collect', return_value=([self.image], [])) as collect:
            _, state = figures.add_figures(self.db, MagicMock(),
                SimpleNamespace(summary_figure_client=lambda: (api, 'model')), '1', '2', self.summary, [], [], 3600)
        self.assertEqual(len(collect.call_args.kwargs['retained']), 1)
        self.assertEqual(state['status'], 'complete')
        self.assertNotIn('homework_previews', json.loads(self.db.read_meta('summary_figures:2')))
        api.with_options.assert_called_once_with(max_retries=0)

    def test_platform_and_homework_frames_survive_stage_restart_together(self):
        platform = {'image': base64.b64decode(self.image['data']), 'seconds': 125,
                    'source': 'platform_screenshot'}
        figures.cache_figure_frames(self.db, '1', '2', [platform])
        first = json.loads(self.db.read_meta('summary_figures:2'))
        first_hash = first['homework_previews'][0]['sha256']
        figures.cache_homework_frames(self.db, '1', '2', [self.homework_frame()])
        saved = json.loads(self.db.read_meta('summary_figures:2'))
        self.assertEqual(len(saved['homework_previews']), 2)
        ordinary = next(row for row in saved['homework_previews'] if not row.get('candidate_id'))
        self.assertEqual(ordinary['sha256'], first_hash)
        reopened = Database(str(self.path))
        try:
            restored = figures.restore_homework_frames(json.loads(reopened.read_meta('summary_figures:2')), '1', '2')
            self.assertEqual({row['source'] for row in restored}, {'platform_screenshot', 'video_frame'})
        finally:
            reopened.conn.close()
        figures.cache_figure_frames(self.db, '1', '2', [platform])
        self.assertEqual(len(json.loads(self.db.read_meta('summary_figures:2'))['homework_previews']), 2)

    def test_frame_cache_never_overwrites_reserved_selection_or_exceeds_budget(self):
        figures.cache_homework_frames(self.db, '1', '2', [self.homework_frame(i) for i in range(20)])
        self.assertEqual(len(json.loads(self.db.read_meta('summary_figures:2'))['homework_previews']), 12)
        reserved = json.dumps({'schema': 1, 'course_id': '1', 'sub_id': '2', 'status': 'reserved', 'figures': []})
        self.db.write_meta('summary_figures:2', reserved)
        figures.cache_homework_frames(self.db, '1', '2', [self.homework_frame()])
        self.assertEqual(self.db.read_meta('summary_figures:2'), reserved)

    def test_complete_homework_has_room_when_ppt_budget_is_full(self):
        frames = []
        for sec in (90, 100):
            figures.retain_homework_frame(frames, b'complete', {'seconds': sec, 'source': 'video_frame',
                'candidate_id': 'cue', 'reader': 'deepseek_vision', 'vision_status': 'complete',
                'writing_state': 'stable', 'references': [{'page': 7, 'text': '2-6', 'legible': True}]})
        frames += [{'image': str(i).encode(), 'seconds': i, 'source': 'platform_screenshot'} for i in range(12)]
        with patch.object(figures, '_jpeg', side_effect=lambda data: data):
            candidates, errors = figures.collect(MagicMock(), '1', '2', [], [], 0, retained=frames)
        self.assertEqual(len(candidates), 12)
        homework = [c for c in candidates if c.get('homework_complete')]
        self.assertEqual([c['seconds'] for c in homework], [100])
        self.assertEqual(errors, [])

    def test_invalid_json_reply_is_retained_for_diagnosis(self):
        api = MagicMock(); api.with_options.return_value.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content='{broken'))])
        with patch.object(figures, 'collect', return_value=([self.image], [])):
            _, state = figures.add_figures(self.db, MagicMock(), SimpleNamespace(summary_figure_client=lambda: (api, 'm')),
                                          '1', '2', self.summary, [], [], 3600)
        self.assertEqual(state['error_code'], 'invalid_json')
        self.assertEqual(state['response_content'], '{broken')

    def test_clear_blocked_drops_only_incomplete_or_failed_figures(self):
        for status in ('collecting', 'reserved', 'failed'):
            self.db.write_meta('summary_figures:2', json.dumps({'schema': 1, 'course_id': '1', 'sub_id': '2', 'status': status, 'figures': []}))
            self.assertTrue(figures.clear_blocked(self.db, '2'))
            self.assertIsNone(self.db.read_meta('summary_figures:2'))
        for status in ('complete', 'unavailable', 'frames_only'):
            raw = json.dumps({'schema': 1, 'course_id': '1', 'sub_id': '2', 'status': status, 'figures': []})
            self.db.write_meta('summary_figures:2', raw)
            self.assertFalse(figures.clear_blocked(self.db, '2'))
            self.assertEqual(self.db.read_meta('summary_figures:2'), raw)


if __name__ == '__main__': unittest.main()

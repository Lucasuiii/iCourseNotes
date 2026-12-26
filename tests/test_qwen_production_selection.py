import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
import yaml
from scripts.qwen_sharding import fingerprint
from scripts.production_db import snapshot
from scripts import production_qwen as pipeline
from src.data.database import Database
from recognition_fixtures import database
from scripts.production import artifacts as prod_artifacts
from scripts.production import planning as prod_planning
from scripts import production_db as prod_production_db


ROOT = Path(__file__).resolve().parents[1]


class ClassroomSelectionTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('scripts.production_pool.verify_previous_pool'))

    def test_daily_plan_keeps_repeated_failures_and_reports_queue_counts(self):
        from src.runtime.enumeration import EnumerationResult
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
                'RUNNER_TEMP':tmp, 'GITHUB_RUN_ID':'99', 'GITHUB_RUN_ATTEMPT':'1',
                'GITHUB_REPOSITORY':'owner/repo', 'DB_ENCRYPTION_KEY':'k'*32,
                'VALIDATION_COURSE_ID':'', 'VALIDATION_SOURCE_RUN_ID':'',
                'VALIDATION_SELECTION_RUN_ID':'', 'HISTORY_REFRESH_TARGETS':'',
                'QWEN_PRODUCTION_TASK':'true',
                'SHARD_MODE':'legacy', 'COURSE_IDS':'10'}):
            root = pipeline.root()
            db = database(root/'fixture.db')
            for _ in range(5):
                db.update_error('1', 'prepare', 'temporary session failure')
            original = snapshot(db, root/'original.db'); db.conn.close()
            task = ('10', '课程', {'sub_id':'1', 'date':'2026-10-04'})
            enumeration = EnumerationResult(lectures=[task], successful_courses=['10'])
            fake_main = SimpleNamespace(login_with_retry=lambda:None,
                _enumerate_lectures=MagicMock(return_value=enumeration),
                _crawl_semester_catalog=MagicMock())
            client = MagicMock(); client.get_video_url.return_value = 'https://private.example/video'
            with patch.dict('sys.modules', {'main':fake_main}), \
                 patch.object(prod_artifacts, 'artifact', return_value=False), \
                 patch.object(prod_production_db, 'load_remote', side_effect=lambda path:path.write_bytes(original)), \
                 patch('src.api.icourse.ICourseClient', return_value=client), \
                 patch.object(prod_artifacts, 'write_outputs'):
                pipeline.plan()
            saved = pipeline.decode(root/'out'/'queue.enc', 'queue')
            self.assertEqual(json.loads(saved['queue.json']), [['10', '课程', task[2]]])
            audit = json.loads((root/'out'/'plan-audit.json').read_text())
            self.assertEqual(audit['lecture_count'], 1)
            self.assertEqual(audit['repeated_failure_count'], 1)
            self.assertEqual(audit['deferred_count'], 0)
            self.assertEqual(audit['local_claim_count'], 0)
            self.assertNotIn('private.example', json.dumps(audit))
            (root/'restored.db').write_bytes(saved['database.db'])
            restored = Database(str(root/'restored.db'))
            try:
                self.assertEqual(restored.get_lecture('1')['error_count'], 5)
            finally:
                restored.conn.close()

    def test_new_fixed_trial_reuses_exact_failed_selection_and_frozen_terms(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
                'RUNNER_TEMP':tmp,'GITHUB_RUN_ID':'100','GITHUB_REPOSITORY':'owner/repo',
                'GITHUB_RUN_ATTEMPT':'1',
                'COURSE_SLOT':'0','DB_ENCRYPTION_KEY':'k'*32,'QWEN_PRODUCTION_TASK':'true',
                'VALIDATION_COURSE_ID':'10','VALIDATION_LECTURE_RANK':'1',
                'VALIDATION_BEFORE_DATE':'2026-10-05','VALIDATION_SOURCE_RUN_ID':'99',
                'AUTO_COURSE_TERMS':'true','PUBLISH_RESULTS':'false','SEND_EMAIL':'false','COURSE_IDS':'10'}):
            root=pipeline.root();db=database(root/'fixture.db');db_bytes=snapshot(db,root/'snapshot.db');db.conn.close()
            lecture={'sub_id':'1','date':'2026-10-04','sub_title':'第1-2节',
                '_validation':{'date':'2026-10-04','playable_rank':1,'before_date':'2026-10-05'}}
            frozen={'schema':1,'course_id':'10','sub_id':'1','lecture_date':'2026-10-04',
                    'terms':['条件期望'],'terms_sha256':fingerprint(['条件期望'])}
            spec={'mode':'failed','course_id':'10','lecture':lecture,'glossary_snapshot':frozen}
            with pipeline.shards.environment({'GITHUB_RUN_ID':'99'}):
                pipeline.encode({'queue.json':pipeline.shards.encoded([['10','概率论',lecture]]),
                    'database.db':db_bytes,'history.db':b'preserved-encrypted-history'},'queue',root/'old-queue.enc')
                pipeline.encode({'specification.json':pipeline.shards.encoded(spec),'database.db':db_bytes},
                    'prepared',root/'old-prepared.enc')
            def download(name,target,**kwargs):
                if not kwargs.get('run'):return False
                target.mkdir(parents=True,exist_ok=True)
                file='queue.enc' if name=='qwen-production-queue' else 'prepared.enc'
                (target/file).write_bytes((root/('old-'+file)).read_bytes());return True
            info={'status':'completed','conclusion':'failure','path':'.github/workflows/parallel_pilot.yml'}
            with patch.object(prod_artifacts,'artifact',side_effect=download), \
                 patch.object(prod_artifacts.subprocess,'check_output',return_value=json.dumps(info).encode()), \
                 patch.object(prod_artifacts,'write_outputs'), \
                 patch.object(prod_planning,'latest_validation_task') as select:
                pipeline.plan()
            select.assert_not_called()
            saved=pipeline.decode(root/'out'/'queue.enc','queue');task=json.loads(saved['queue.json'])[0]
            self.assertEqual(task[2]['sub_id'],'1');self.assertEqual(task[2]['_frozen_glossary'],frozen)
            self.assertEqual(task[2]['_validation']['source_run_id'],'99')
            self.assertEqual(saved['history.db'],b'preserved-encrypted-history')
            with pipeline.shards.environment({'GITHUB_RUN_ID':'99'}):
                with self.assertRaises(Exception):pipeline.decode(root/'out'/'queue.enc','queue')
            with patch.dict(os.environ,{'GITHUB_RUN_ATTEMPT':'2'}), \
                 patch.object(prod_artifacts,'artifact',return_value=False), \
                 patch.object(prod_planning,'validation_source_queue') as source:
                with self.assertRaisesRegex(ValueError,'Rerun has lost its queue checkpoint'):
                    pipeline.plan()
                source.assert_not_called()

    def test_source_rejects_active_runs_success_or_existing_recognition_input(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'RUNNER_TEMP':tmp,
                'GITHUB_REPOSITORY':'owner/repo','AUTO_COURSE_TERMS':'false'}):
            for status,conclusion in [('in_progress',None),('completed','success')]:
                with patch.object(prod_artifacts.subprocess,'check_output',return_value=json.dumps({
                        'status':status,'conclusion':conclusion,'path':'.github/workflows/parallel_pilot.yml'}).encode()), \
                     patch.object(prod_artifacts,'artifact') as fetch:
                    with self.assertRaises(ValueError):pipeline.validation_source_queue('99')
                    fetch.assert_not_called()
            lecture={'sub_id':'1'};queue={'queue.json':json.dumps([['10','概率论',lecture]]).encode()}
            for extra in ({'plan':{'blocks':[]}}, {'review':{'seconds':1}}, {'mode':'cached'}, {'audio':True}):
                spec=dict(mode='failed',course_id='10',lecture=lecture,**{k:v for k,v in extra.items() if k!='audio' and k!='mode'})
                spec['mode']=extra.get('mode','failed')
                prepared={'specification.json':json.dumps(spec).encode()}
                if extra.get('audio'):prepared['lecture.flac']=b'original'
                with patch.object(prod_artifacts.subprocess,'check_output',return_value=json.dumps({
                        'status':'completed','conclusion':'failure','path':'.github/workflows/parallel_pilot.yml'}).encode()), \
                     patch.object(prod_artifacts,'artifact'),patch.object(prod_artifacts,'decode',side_effect=[queue,prepared]):
                    with self.assertRaises(ValueError):pipeline.validation_source_queue('99')

    def test_cutoff_selects_older_recording_and_rejects_invalid_dates(self):
        db=MagicMock();db.get_lecture.return_value=None
        client=MagicMock();client.get_course_detail.return_value={'title':'高代','lectures':[
            {'sub_id':'7','date':'2026-09-29'}, {'sub_id':'6','date':'2026-09-28'},
            {'sub_id':'5','date':'2026-09-22'}]}
        client.get_video_url.return_value='private-url'
        task,_=pipeline.latest_validation_task(client,db,'10001',before_date='2026-09-28')
        self.assertEqual(task[2]['sub_id'],'5')
        self.assertEqual(task[2]['_validation']['before_date'],'2026-09-28')
        client.get_video_url.assert_called_once_with('10001','5')
        for cutoff in ('2026-02-30','2026-9-28','bad'):
            with patch.dict(os.environ,{'VALIDATION_BEFORE_DATE':cutoff}):
                with self.assertRaises(ValueError):pipeline.validation_before_date()
        with patch.dict(os.environ,{'VALIDATION_BEFORE_DATE':'2026-09-28','VALIDATION_COURSE_ID':''}):
            with self.assertRaises(ValueError):pipeline.validation_course()

    def test_excluded_exercise_session_is_not_probed_or_counted_in_rank(self):
        from src.runtime.session_rules import parse_course_session_exclusions
        db=MagicMock();db.get_lecture.return_value=None
        client=MagicMock();client.get_course_detail.return_value={'title':'高代','lectures':[
            {'sub_id':'7','date':'2026-09-29','sub_title':'第1-2节'},
            {'sub_id':'6','date':'2026-09-28','sub_title':'第9-10节'},
            {'sub_id':'6','date':'2026-09-28','sub_title':'第9-10节'},
            {'sub_id':'5','date':'2026-09-22','sub_title':'第1-2节'},
            {'sub_id':'4','date':'2026-09-21','sub_title':'第9-10节'}]}
        client.get_video_url.return_value='private-url'
        with patch('src.runtime.config.COURSE_SESSION_EXCLUSIONS',parse_course_session_exclusions('10001=周一第6-10节')):
            task,_=pipeline.latest_validation_task(client,db,'10001',today='2026-10-05',rank=2)
        self.assertEqual(task[2]['sub_id'],'5')
        self.assertEqual(task[2]['_validation']['skipped_excluded'],2)
        self.assertEqual([c.args for c in client.get_video_url.call_args_list],[('10001','7'),('10001','5')])

    def test_penultimate_actual_recording_skips_empty_holidays_and_duplicates(self):
        db = MagicMock(); db.get_lecture.return_value = None
        client = MagicMock(); client.get_course_detail.return_value = {'title': '高代', 'lectures': [
            {'sub_id': '9', 'date': '2026-10-06'},
            {'sub_id': '8', 'date': '2026-10-05'},
            {'sub_id': '7', 'date': '2026-09-29'},
            {'sub_id': '7', 'date': '2026-09-29'},
            {'sub_id': '6', 'date': '2026-09-27'},
            {'sub_id': '5', 'date': '2026-09-22'}]}
        client.get_video_url.side_effect = [None, 'latest-private-url', None, 'penultimate-private-url']
        task, _ = pipeline.latest_validation_task(client, db, '10001', today='2026-10-05', rank=2)
        self.assertEqual(task[2]['sub_id'], '5')
        self.assertEqual(task[2]['_validation'], {'date': '2026-09-22', 'skipped_unavailable': 2, 'playable_rank': 2})
        self.assertEqual([c.args for c in client.get_video_url.call_args_list],
                         [('10001', '8'), ('10001', '7'), ('10001', '6'), ('10001', '5')])

    def test_rank_does_not_fall_back_to_latest_if_only_one_recording_exists(self):
        db = MagicMock(); db.get_lecture.return_value = None
        client = MagicMock(); client.get_course_detail.return_value = {'title': '高代',
            'lectures': [{'sub_id': '1', 'date': '2026-09-29'}]}
        client.get_video_url.return_value = 'private-url'
        with self.assertRaises(ValueError):
            pipeline.latest_validation_task(client, db, '10001', today='2026-10-05', rank=2)

    def test_rank_requires_isolated_validation_and_bounded_integer(self):
        for raw in ('0', '11', '2.0', '-1', 'oops'):
            with patch.dict(os.environ, {'VALIDATION_LECTURE_RANK': raw}):
                with self.assertRaises(ValueError): pipeline.validation_rank()
        with patch.dict(os.environ, {'VALIDATION_LECTURE_RANK': '2', 'VALIDATION_COURSE_ID': ''}):
            with self.assertRaises(ValueError): pipeline.validation_course()

    def test_multiple_ranks_are_bounded_unique_and_only_allowed_for_one_isolated_course(self):
        with patch.dict(os.environ, {'VALIDATION_COURSE_ID':'10', 'COURSE_IDS':'10,20',
                'VALIDATION_LECTURE_RANK':'1', 'VALIDATION_LECTURE_RANKS':'1,2',
                'VALIDATION_BEFORE_DATE':'', 'VALIDATION_SOURCE_RUN_ID':'',
                'VALIDATION_SELECTION_RUN_ID':'', 'PUBLISH_RESULTS':'false', 'SEND_EMAIL':'false'}):
            self.assertEqual(pipeline.validation_ranks(), [1,2])
            self.assertEqual(pipeline.validation_course(), '10')
            for raw in ('1,1', '01,1', '0,2', '1,11', '1,,2', '1.0,2', '١,2', '1,2,3,4,5,6'):
                with self.subTest(raw=raw), patch.dict(os.environ, {'VALIDATION_LECTURE_RANKS':raw}):
                    with self.assertRaises(ValueError): pipeline.validation_ranks()
            for change in ({'VALIDATION_COURSE_ID':''}, {'VALIDATION_COURSE_ID':'10,20'},
                           {'VALIDATION_SOURCE_RUN_ID':'99'}, {'VALIDATION_LECTURE_RANK':'2'},
                           {'PUBLISH_RESULTS':'true'}, {'SEND_EMAIL':'true'}):
                with self.subTest(change=change), patch.dict(os.environ,change):
                    with self.assertRaises(ValueError): pipeline.validation_course()

    def test_same_course_two_lectures_share_one_pool_and_keep_frozen_slots_on_rerun(self):
        from test_shared_asr_queue import MemoryStore
        store=MemoryStore(None)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
                'RUNNER_TEMP':tmp,'GITHUB_RUN_ID':'99','GITHUB_RUN_ATTEMPT':'1',
                'GITHUB_SHA':'a'*40,'GITHUB_REPOSITORY':'owner/repo',
                'COURSE_SLOT':'0','DB_ENCRYPTION_KEY':'k'*32,'QWEN_PRODUCTION_TASK':'true',
                'VALIDATION_COURSE_ID':'10','COURSE_IDS':'10','SHARD_MODE':'shared',
                'VALIDATION_LECTURE_RANK':'1','VALIDATION_LECTURE_RANKS':'1,2',
                'VALIDATION_BEFORE_DATE':'','VALIDATION_SOURCE_RUN_ID':'','VALIDATION_SELECTION_RUN_ID':'',
                'AUTO_COURSE_TERMS':'false','PUBLISH_RESULTS':'false','SEND_EMAIL':'false'}), \
             patch('scripts.production_pool.store_for',return_value=store):
            root=pipeline.root();db=database(root/'history-fixture.db',summary='历史摘要')
            db.insert_lecture('2','10','前一堂','2026-09-29')
            db.update_summary('2','前一堂历史摘要','test');db.mark_processed('2')
            original=snapshot(db,root/'original.db');db.conn.close()
            client=MagicMock();client.get_course_detail.return_value={'title':'概率论','lectures':[
                {'sub_id':'1','date':'2026-10-04'},{'sub_id':'2','date':'2026-09-29'}]}
            client.get_video_url.return_value='https://private.example/recording'
            fake_main=SimpleNamespace(login_with_retry=lambda:None,_enumerate_lectures=MagicMock(),
                _crawl_semester_catalog=MagicMock())
            with patch.dict('sys.modules',{'main':fake_main}), patch.object(prod_artifacts,'artifact',return_value=False), \
                 patch.object(prod_production_db,'load_remote',side_effect=lambda path:path.write_bytes(original)), \
                 patch('src.api.icourse.ICourseClient',return_value=client), patch.object(prod_artifacts,'write_outputs'):
                pipeline.plan()
            saved=pipeline.decode(root/'out'/'queue.enc','queue');tasks=json.loads(saved['queue.json'])
            self.assertEqual([(t[0],t[2]['sub_id'],t[2]['_validation']['playable_rank']) for t in tasks],
                [('10','1',1),('10','2',2)])
            self.assertEqual(store.state['task_count'],2)
            self.assertEqual(set(store.state['courses']),{'0','1'})
            (root/'fresh.db').write_bytes(saved['database.db']);db=Database(str(root/'fresh.db'))
            self.assertIsNone(db.get_lecture('1')['summary']);self.assertIsNone(db.get_lecture('2')['summary'])
            db.conn.close()
            (root/'preserved.db').write_bytes(saved['history.db']);db=Database(str(root/'preserved.db'))
            self.assertEqual(db.get_lecture('1')['summary'],'历史摘要')
            self.assertEqual(db.get_lecture('2')['summary'],'前一堂历史摘要');db.conn.close()
            audit=json.loads((root/'out'/'validation-selection.json').read_text())
            self.assertEqual([(r['task_slot'],r['course_id'],r['playable_rank']) for r in audit['courses']],
                [(0,'10',1),(1,'10',2)])
            self.assertNotIn('sub_id',json.dumps(audit));self.assertNotIn('https:',json.dumps(audit))
            with patch.dict(os.environ,{'GITHUB_RUN_ATTEMPT':'2'}), patch.object(prod_artifacts,'artifact',return_value=True), \
                 patch.object(prod_artifacts,'decode',return_value=saved), patch.object(prod_planning,'latest_validation_task') as select, \
                 patch.object(prod_artifacts,'write_outputs'):
                pipeline.plan();select.assert_not_called()
                for changes in ({'VALIDATION_LECTURE_RANKS':'2,1'},{'VALIDATION_LECTURE_RANKS':'1'}):
                    with patch.dict(os.environ,changes):
                        with self.assertRaises(ValueError): pipeline.plan()
                tampered=dict(saved,**{'queue.json':pipeline.shards.encoded(list(reversed(tasks)))})
                with patch.object(prod_artifacts,'decode',return_value=tampered):
                    with self.assertRaises(ValueError): pipeline.plan()
            fake_main._enumerate_lectures.assert_not_called();fake_main._crawl_semester_catalog.assert_not_called()

    def test_rerun_cannot_change_the_selected_recording_rank(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            'RUNNER_TEMP': tmp, 'VALIDATION_COURSE_ID': '10001', 'VALIDATION_LECTURE_RANK': '2',
            'PUBLISH_RESULTS': 'false', 'SEND_EMAIL': 'false', 'COURSE_IDS': '10001'}), \
             patch.object(prod_artifacts, 'artifact', return_value=True), \
             patch.object(prod_artifacts, 'decode', return_value={'queue.json': json.dumps([
                 ['10001', '高代', {'sub_id': '1', '_validation': {'date': '2026-09-29', 'playable_rank': 1}}]
             ]).encode()}):
            with self.assertRaises(ValueError): pipeline.plan()

    def test_latest_real_playback_skips_holidays_future_and_deleted_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = database(Path(tmp)/'history.db', summary='历史摘要')
            db.insert_lecture('9', '10', '删除课次', '2026-10-05')
            with db.conn: db.conn.execute("UPDATE lectures SET deleted_at='removed' WHERE sub_id='9'")
            client = MagicMock()
            client.get_course_detail.return_value = {'title':'概率论', 'teacher':'教师', 'lectures':[
                {'sub_id':'20','date':'2026-10-06'}, {'sub_id':'9','date':'2026-10-05'},
                {'sub_id':'8','date':'2026-10-05','sub_title':'第6节','has_playback':True},
                {'sub_id':'1','date':'2026-10-04','has_playback':False},
                {'sub_id':'4','date':'2026-02-30'}, {'sub_id':'bad','date':'2026-10-05'}]}
            client.get_video_url.side_effect = [None, 'https://private.example/recording']
            task, _ = pipeline.latest_validation_task(client, db, '10', today='2026-10-05')
            self.assertEqual(task[2]['sub_id'], '1')
            self.assertEqual(task[2]['_validation']['skipped_unavailable'], 1)
            self.assertEqual([c.args for c in client.get_video_url.call_args_list], [('10','8'),('10','1')])
            self.assertNotIn('https:', json.dumps(task))
            self.assertEqual(db.get_lecture('1')['summary'], '历史摘要')
            db.conn.close()

    def test_no_recording_is_not_an_authorization_to_process_other_courses(self):
        client = MagicMock(); client.get_course_detail.return_value = {'title':'高代', 'lectures':[
            {'sub_id':'1', 'date':'2026-10-01'}]}
        client.get_video_url.return_value = None
        db = MagicMock(); db.get_lecture.return_value = None
        with self.assertRaises(ValueError):
            pipeline.latest_validation_task(client, db, '10001', today='2026-10-05')
        client.get_course_detail.assert_called_once_with('10001')

    def test_validation_requires_both_side_effect_flags_disabled(self):
        for publish, email in [('true','false'), ('false','true'), ('','false')]:
            with patch.dict(os.environ, {'VALIDATION_COURSE_ID':'10001','COURSE_IDS':'10001,10003',
                                         'PUBLISH_RESULTS':publish,'SEND_EMAIL':email}):
                with self.assertRaises(ValueError): pipeline.validation_course()
        with patch.dict(os.environ, {'VALIDATION_COURSE_ID':'10001','COURSE_IDS':'10001,10003',
                                     'PUBLISH_RESULTS':'false','SEND_EMAIL':'false'}):
            self.assertEqual(pipeline.validation_course(), '10001')

    def test_validation_course_list_is_bounded_subscribed_and_isolated(self):
        with patch.dict(os.environ, {'COURSE_IDS':'10,20,30,40,50,60',
                'VALIDATION_LECTURE_RANK':'1', 'VALIDATION_BEFORE_DATE':'',
                'VALIDATION_SOURCE_RUN_ID':'', 'PUBLISH_RESULTS':'false', 'SEND_EMAIL':'false'}):
            for raw in ('10,10', '10,', '10,bad', '10,99', '10,20,30,40,50,60'):
                with patch.dict(os.environ, {'VALIDATION_COURSE_ID':raw}):
                    with self.assertRaises(ValueError): pipeline.validation_course()
            with patch.dict(os.environ, {'VALIDATION_COURSE_ID':'10, 20'}):
                self.assertEqual(pipeline.validation_course(), '10,20')
                with patch.dict(os.environ, {'VALIDATION_SOURCE_RUN_ID':'99'}):
                    with self.assertRaises(ValueError): pipeline.validation_course()
                for flags in ({'PUBLISH_RESULTS':'true'}, {'SEND_EMAIL':'true'}):
                    with patch.dict(os.environ, flags):
                        with self.assertRaises(ValueError): pipeline.validation_course()

    def test_two_course_trial_preserves_history_and_freezes_both_selections_on_rerun(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
                'RUNNER_TEMP':tmp, 'GITHUB_RUN_ID':'99', 'GITHUB_RUN_ATTEMPT':'1',
                'COURSE_SLOT':'0', 'DB_ENCRYPTION_KEY':'k'*32, 'QWEN_PRODUCTION_TASK':'true',
                'VALIDATION_COURSE_ID':'10,20', 'COURSE_IDS':'10,20,30', 'SHARD_MODE':'2',
                'VALIDATION_LECTURE_RANK':'1', 'VALIDATION_BEFORE_DATE':'', 'VALIDATION_SOURCE_RUN_ID':'',
                'PUBLISH_RESULTS':'false', 'SEND_EMAIL':'false'}):
            root=pipeline.root(); db=database(root/'history-fixture.db', summary='历史摘要')
            db.upsert_course('20','数值算法',''); db.insert_lecture('2','20','第1节','2026-10-04')
            db.update_summary('2','数值历史摘要','test'); db.mark_processed('2')
            original=snapshot(db,root/'original-snapshot.db'); db.conn.close()
            client=MagicMock()
            client.get_course_detail.side_effect=lambda course: {'title':{'10':'概率论','20':'数值算法'}[course],
                'lectures':[{'sub_id':{'10':'1','20':'2'}[course], 'date':'2026-10-04'}]}
            client.get_video_url.return_value='https://private.example/recording'
            fake_main=SimpleNamespace(login_with_retry=lambda:None, _enumerate_lectures=MagicMock(),
                                      _crawl_semester_catalog=MagicMock())
            with patch.dict('sys.modules', {'main':fake_main}), \
                 patch.object(prod_artifacts,'artifact',return_value=False), \
                 patch.object(prod_production_db,'load_remote',side_effect=lambda path:path.write_bytes(original)), \
                 patch('src.api.icourse.ICourseClient',return_value=client), patch.object(prod_artifacts,'write_outputs'):
                pipeline.plan()
            saved=pipeline.decode(root/'out'/'queue.enc','queue'); tasks=json.loads(saved['queue.json'])
            self.assertEqual([t[0] for t in tasks], ['10','20'])
            self.assertEqual([c.args[0] for c in client.get_course_detail.call_args_list], ['10','20'])
            (root/'fresh.db').write_bytes(saved['database.db']); db=Database(str(root/'fresh.db'))
            for sub in ('1','2'): self.assertIsNone(db.get_lecture(sub)['summary'])
            db.conn.close()
            (root/'preserved.db').write_bytes(saved['history.db']); db=Database(str(root/'preserved.db'))
            self.assertEqual(db.get_lecture('1')['summary'],'历史摘要')
            self.assertEqual(db.get_lecture('2')['summary'],'数值历史摘要'); db.conn.close()
            audit=json.loads((root/'out'/'validation-selection.json').read_text())
            self.assertEqual([x['course_id'] for x in audit['courses']], ['10','20'])
            self.assertNotIn('sub_id',json.dumps(audit)); self.assertNotIn('https:',json.dumps(audit))
            with patch.dict(os.environ, {'GITHUB_RUN_ATTEMPT':'2'}), \
                 patch.object(prod_artifacts,'artifact',return_value=True), patch.object(prod_artifacts,'decode',return_value=saved), \
                 patch.object(prod_planning,'latest_validation_task') as select, patch.object(prod_artifacts,'write_outputs'):
                pipeline.plan(); select.assert_not_called()
                tampered=dict(saved, **{'queue.json':pipeline.shards.encoded(list(reversed(tasks)))})
                with patch.object(prod_artifacts,'decode',return_value=tampered):
                    with self.assertRaises(ValueError): pipeline.plan()
            fake_main._enumerate_lectures.assert_not_called()
            fake_main._crawl_semester_catalog.assert_not_called()

    def test_workflow_registration_never_processes_classrooms_on_push(self):
        workflow=yaml.safe_load((ROOT/'.github/workflows/parallel_pilot.yml').read_text())
        self.assertIn("github.event_name != 'push'",workflow['jobs']['plan']['if'])
        self.assertIn("needs.plan.result == 'success'",workflow['jobs']['lecture']['if'])
        self.assertEqual(workflow['jobs']['register']['permissions'],{})
        self.assertEqual(workflow['on']['push']['paths'],['.github/workflows/parallel_pilot.yml'])

    def test_validation_queue_forces_fresh_asr_and_retains_original_history(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            'RUNNER_TEMP':tmp,'GITHUB_RUN_ID':'99','COURSE_SLOT':'0','DB_ENCRYPTION_KEY':'k'*32,
            'QWEN_PRODUCTION_TASK':'true','GITHUB_RUN_ATTEMPT':'1','VALIDATION_COURSE_ID':'10',
            'COURSE_IDS':'10','PUBLISH_RESULTS':'false','SEND_EMAIL':'false'}):
            root=pipeline.root(); db=database(root/'original.db', summary='历史摘要')
            original=snapshot(db,root/'original-snapshot.db'); db.conn.close()
            def load(path): path.write_bytes(original)
            client=MagicMock();client.get_course_detail.return_value={'title':'概率论','teacher':'教师',
                'lectures':[{'sub_id':'1','date':'2026-10-04'}]}
            client.get_video_url.return_value='https://private.example/recording'
            fake_main=SimpleNamespace(login_with_retry=lambda:None, _enumerate_lectures=MagicMock(),
                                      _crawl_semester_catalog=MagicMock())
            with patch.dict('sys.modules', {'main':fake_main}), \
                 patch.object(prod_artifacts,'artifact',return_value=False), patch.object(prod_production_db,'load_remote',side_effect=load), \
                 patch('src.api.icourse.ICourseClient',return_value=client), patch.object(prod_artifacts,'write_outputs') as outputs:
                pipeline.plan()
            saved=pipeline.decode(root/'out'/'queue.enc','queue')
            tasks=json.loads(saved['queue.json']);self.assertEqual(len(tasks),1)
            self.assertEqual(tasks[0][2]['sub_id'],'1')
            (root/'fresh.db').write_bytes(saved['database.db']);db=Database(str(root/'fresh.db'))
            self.assertIsNone(db.get_lecture('1')['summary']);db.conn.close()
            (root/'preserved.db').write_bytes(saved['history.db']);db=Database(str(root/'preserved.db'))
            self.assertEqual(db.get_lecture('1')['summary'],'历史摘要');db.conn.close()
            fake_main._enumerate_lectures.assert_not_called();fake_main._crawl_semester_catalog.assert_not_called()
            outputs.assert_called_once_with(tasks={'include':[{'task_slot':0}]},count=1)
            audit=(root/'out'/'validation-selection.json').read_text()
            self.assertNotIn('sub_id',audit);self.assertNotIn('https:',audit)

if __name__=='__main__':unittest.main()

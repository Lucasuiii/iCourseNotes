import json
from pathlib import Path
import tempfile
import time
import types
import unittest
from unittest.mock import patch

from windows_app import rpc


class QueueRpcTests(unittest.TestCase):
    def test_normalize_job_terminal_paused_and_unknown_statuses(self) -> None:
        from src.engine.stages import TERMINAL_STATUSES
        from windows_app.rpc_contracts import normalize_job

        no_note_statuses = {'cancelled', 'not_needed', 'no_content', 'superseded_by_remote'}
        expected_labels = {
            'cancelled': '已取消', 'not_needed': '无需处理', 'delivered': '已交付',
            'superseded_by_remote': '已保留云端', 'completed_editorial': '已完成',
        }

        for raw_status in sorted(TERMINAL_STATUSES):
            with self.subTest(raw_status=raw_status):
                job = normalize_job({'id': f'job-{raw_status}', 'status': raw_status})
                self.assertEqual(job['status'], 'completed')
                self.assertEqual(job['raw_status'], raw_status)
                if raw_status in expected_labels:
                    self.assertEqual(job['status_label'], expected_labels[raw_status])
                if raw_status in ('cancelled', 'not_needed'):
                    self.assertIsNone(job['progress'])
                if raw_status in no_note_statuses:
                    self.assertIsNone(job['note_id'])

        paused = normalize_job({'id': 'job-paused', 'status': 'paused'})
        self.assertEqual(paused['status'], 'paused')
        self.assertEqual(paused['status_label'], '已暂停')
        self.assertIsNone(paused['note_id'])

        unknown = normalize_job({'id': 'job-unknown', 'status': 'mystery_status'})
        self.assertEqual(unknown['status'], 'queued')
        self.assertEqual(unknown['status_label'], '排队中')
        self.assertIsNone(unknown['note_id'])

    def test_real_controller_scan_enqueue_and_all_job_statuses_contract(self):
        from scripts.local_history.storage import Store
        from windows_app.controller import Controller

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctrl = Controller(root)
            server = rpc.RpcServer(lambda _ws: ctrl, root, max_workers=2)
            try:
                scan_rows = [
                    {
                        'id': '2001',
                        'sub_id': '2001',
                        'course_id': '101',
                        'date': '2026-12-24',
                        'title': '图与网络流',
                        'course_title': '数据结构',
                    },
                    {
                        'id': '2002',
                        'sub_id': '2002',
                        'course_id': '102',
                        'date': '2026-12-23',
                        'title': '虚拟内存',
                        'course_title': '操作系统',
                    },
                ]
                with patch.object(ctrl, '_request', return_value=scan_rows):
                    scan_res = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'queue.scan'})['result']
                self.assertEqual(scan_res['found'][0]['lecture_date'], '2026-12-24')
                self.assertEqual(scan_res['found'][0]['date'], '2026-12-24')
                self.assertIn('2026', scan_res['found'][0]['term'])
                self.assertTrue(scan_res['last_scan'])

                # Verify status.get before any sync reports unknown sync_state.
                before = server.dispatch({'jsonrpc': '2.0', 'id': 2, 'method': 'status.get'})['result']
                self.assertEqual(len(before['ready']), 2)
                self.assertEqual(before['ready'][0]['lecture_date'], '2026-12-24')
                self.assertEqual(before['sync_state'], 'unknown')
                self.assertIsNone(before['sync_local_sha'])
                self.assertIsNone(before['sync_remote_sha'])

                # Seed jobs covering all real backend statuses + real progress snapshots.
                now = time.time()
                ctrl._state['paused'] = True
                ctrl._state['jobs'] = [
                    {'id': '1', 'kind': 'campus', 'course_id': '101', 'sub_id': '1', 'course_title': '数据结构', 'title': '排队课', 'date': '2026-12-20', 'status': 'queued'},
                    {'id': '2', 'kind': 'campus', 'course_id': '101', 'sub_id': '2', 'course_title': '数据结构', 'title': '识别课', 'date': '2026-12-21', 'status': 'running', 'attempt_started_at': now - 310.2},
                    {'id': '3', 'kind': 'campus', 'course_id': '101', 'sub_id': '3', 'course_title': '数据结构', 'title': '暂停课', 'date': '2026-12-22', 'status': 'paused', 'attempt_started_at': now - 120, 'attempt_finished_at': now - 60},
                    {'id': '4', 'kind': 'campus', 'course_id': '101', 'sub_id': '4', 'course_title': '数据结构', 'title': '阻塞课', 'date': '2026-12-22', 'status': 'blocked', 'error': '云端课堂任务正在运行。'},
                    {'id': '5', 'kind': 'campus', 'course_id': '101', 'sub_id': '5', 'course_title': '数据结构', 'title': '失败课', 'date': '2026-12-22', 'status': 'failed', 'error': 'SummaryReviewBlocked: 请确认'},
                    {'id': '6', 'kind': 'campus', 'course_id': '101', 'sub_id': '6', 'course_title': '数据结构', 'title': '待审核课', 'date': '2026-12-23', 'status': 'awaiting_content_review'},
                    {'id': '7', 'kind': 'campus', 'course_id': '101', 'sub_id': '7', 'course_title': '数据结构', 'title': '待推送课', 'date': '2026-12-23', 'status': 'awaiting_publication'},
                    {'id': '8', 'kind': 'file', 'course_title': '本机导入', 'title': '录音.mp3', 'date': '2026-12-24', 'status': 'complete', 'attempt_started_at': now - 90, 'attempt_finished_at': now - 10},
                    {'id': '9', 'kind': 'campus', 'course_id': '101', 'sub_id': '9', 'course_title': '数据结构', 'title': '已发布课', 'date': '2026-12-19', 'status': 'published'},
                    {'id': '10', 'kind': 'campus', 'course_id': '101', 'sub_id': '10', 'course_title': '数据结构', 'title': '保留云端课', 'date': '2026-12-18', 'status': 'superseded'},
                    {'id': '11', 'kind': 'campus', 'course_id': '101', 'sub_id': '11', 'course_title': '数据结构', 'title': '无内容课', 'date': '2026-12-17', 'status': 'no_content'},
                ]
                ctrl._save()

                job2_root = root / 'jobs' / '2'
                job2_root.mkdir(parents=True, exist_ok=True)
                (job2_root / 'stage.json').write_text(json.dumps({
                    'stage': 'asr',
                    'time': now - 30,
                    'stage_started_at': now - 200,
                    'checkpoint_at': now - 8,
                    'saved_blocks': 6,
                    'planned_blocks': 20,
                    'eta_seconds': 125.4,
                    'progress': 0.3,
                }), encoding='utf-8')
                (job2_root / 'resume-state.json').write_text(json.dumps({'resuming': False}), encoding='utf-8')

                # Ensure Controller.status() raw contract stays untouched.
                raw_status = ctrl.status()
                raw_by_id = {j['id']: j for j in raw_status['jobs']}
                self.assertEqual(raw_by_id['1']['status'], 'queued')
                self.assertEqual(raw_by_id['2']['date'], '2026-12-21')
                self.assertEqual(raw_by_id['2']['saved_blocks'], 6)
                self.assertIn('elapsed_seconds', raw_by_id['2'])
                self.assertEqual(raw_by_id['6']['status'], 'awaiting_content_review')

                # Verify RPC normalized contract.
                norm = server.dispatch({'jsonrpc': '2.0', 'id': 3, 'method': 'status.get'})['result']
                by_id = {j['id']: j for j in norm['jobs']}
                self.assertTrue(norm['running'])
                self.assertTrue(norm['paused'])
                self.assertTrue(norm['pausing'])

                self.assertEqual(by_id['1']['status'], 'queued')
                self.assertEqual(by_id['1']['status_label'], '排队中')
                self.assertEqual(by_id['2']['status'], 'running')
                self.assertEqual(by_id['2']['stage_index'], 3)
                self.assertEqual(by_id['2']['stage_total'], 7)
                self.assertEqual(by_id['2']['done_blocks'], 6)
                self.assertEqual(by_id['2']['total_blocks'], 20)
                self.assertIsNotNone(by_id['2']['elapsed_s'])
                self.assertAlmostEqual(by_id['2']['eta_s'], 125.4, places=1)
                self.assertIsNotNone(by_id['2']['checkpoint_age_s'])
                self.assertEqual(by_id['3']['status'], 'paused')
                self.assertEqual(by_id['4']['status'], 'blocked')
                self.assertEqual(by_id['4']['status_label'], '等待云端任务')
                self.assertEqual(by_id['5']['status'], 'failed')
                self.assertTrue(by_id['5']['review_blocked'])
                self.assertEqual(by_id['6']['status'], 'awaiting_review')
                self.assertEqual(by_id['6']['note_id'], 'local:6')
                self.assertEqual(by_id['7']['status'], 'awaiting_publication')
                self.assertEqual(by_id['7']['note_id'], 'local:7')
                self.assertEqual(by_id['8']['status'], 'completed')
                self.assertEqual(by_id['8']['kind'], 'file')
                self.assertEqual(by_id['8']['stage_total'], 4)
                self.assertEqual(by_id['8']['stage_index'], 3)
                self.assertEqual(by_id['9']['status_label'], '已推送')
                self.assertEqual(by_id['10']['status_label'], '已保留云端')
                self.assertEqual(by_id['11']['status_label'], '无有效内容')
                self.assertIsNone(by_id['11']['note_id'])
                for job in norm['jobs']:
                    self.assertTrue(0 <= job['stage_index'] < job['stage_total'])
                    self.assertTrue(isinstance(job['lecture_date'], str))
                    self.assertFalse(job['elapsed_s'] is not None and job['elapsed_s'] != job['elapsed_s'])

                # Verify queue.enqueue normalizes result and prunes cached ready list.
                enq = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 4,
                    'method': 'queue.enqueue',
                    'params': {'lecture_ids': ['2001']},
                })['result']
                self.assertEqual([r['id'] for r in enq['ready']], ['2002'])
                self.assertTrue(any(j['title'] == '图与网络流' and j['status'] == 'queued' for j in enq['jobs']))

                # Verify queue.pause returns normalized QueueStatus.
                paused = server.dispatch({'jsonrpc': '2.0', 'id': 5, 'method': 'queue.pause'})['result']
                self.assertTrue(paused['paused'])
                self.assertIn('sync_state', paused)
                # Touch Store import check for encrypted queue persistence.
                self.assertTrue(Store(root / 'queue', ctrl._key).exists('queue.enc'))
            finally:
                server.close()

    def test_real_controller_persisted_queued_restart_and_settings_save_clears_ready(self):
        from windows_app.controller import Controller

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = Controller(root)
            try:
                first._state = {
                    'paused': False,
                    'jobs': [
                        {
                            'id': '9001',
                            'kind': 'campus',
                            'course_id': '101',
                            'sub_id': '9001',
                            'course_title': '数据结构',
                            'title': '异常退出前排队课',
                            'date': '2026-12-24',
                            'status': 'queued',
                        }
                    ],
                }
                first._save()
            finally:
                first.close()

            # Simulate abnormal exit where paused=False stayed persisted alongside a queued job.
            restarted = Controller(root)
            restarted._state['paused'] = False
            restarted._save()
            server = rpc.RpcServer(lambda _ws: restarted, root, max_workers=2)
            try:
                st = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'status.get'})['result']
                self.assertFalse(st['running'])
                self.assertFalse(st['paused'])
                self.assertEqual(len(st['jobs']), 1)
                self.assertEqual(st['jobs'][0]['status'], 'queued')

                # Resume restarts the persisted queued job cleanly.
                with patch.object(restarted, '_start') as mock_start:
                    resumed = server.dispatch({'jsonrpc': '2.0', 'id': 2, 'method': 'queue.resume'})['result']
                mock_start.assert_called_once()
                self.assertFalse(resumed['paused'])
                self.assertEqual(resumed['jobs'][0]['status'], 'queued')

                # Scan populates ready; settings.save invalidates both Controller._found and RPC _last_ready.
                scan_rows = [
                    {
                        'id': '3001',
                        'sub_id': '3001',
                        'course_id': '101',
                        'date': '2026-12-24',
                        'title': '旧扫描课次',
                        'course_title': '数据结构',
                    }
                ]
                with patch.object(restarted, '_request', return_value=scan_rows):
                    scanned = server.dispatch({'jsonrpc': '2.0', 'id': 3, 'method': 'queue.scan'})['result']
                self.assertEqual(len(scanned['found']), 1)

                fake_doctor = {'configured': [], 'missing': [], 'gpu': None, 'repository': 'Lucasuiii/iCourseNotes'}
                with patch.object(restarted, '_request', return_value=fake_doctor):
                    save_res = server.dispatch({
                        'jsonrpc': '2.0',
                        'id': 4,
                        'method': 'settings.save',
                        'params': {'payload': {'agy_enabled': True}},
                    })
                self.assertIn('result', save_res)

                after = server.dispatch({'jsonrpc': '2.0', 'id': 5, 'method': 'status.get'})['result']
                self.assertEqual(after['ready'], [])

                enq_err = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 6,
                    'method': 'queue.enqueue',
                    'params': {'lecture_ids': ['3001']},
                })
                self.assertIn('error', enq_err)
                self.assertIn('课次列表已变化', enq_err['error']['message'])
            finally:
                server.close()


class PersonalWorkspaceRpcTests(unittest.TestCase):
    def test_personal_workspace_skips_git_gh_and_remote_baseline(self):
        from windows_app import settings as win_settings, worker

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            with patch('windows_app.settings.shutil.which', return_value=None), \
                 patch('windows_app.settings.importlib.util.find_spec', return_value=None):
                diag = win_settings.diagnostic({}, check_gpu=False, workspace_mode='personal')
            self.assertEqual(diag['workspace_mode'], 'personal')
            self.assertEqual(diag['reader_missing'], [])
            self.assertNotIn('git', diag['campus_missing'])
            self.assertNotIn('gh', diag['campus_missing'])
            self.assertNotIn('database_key', diag['campus_missing'])
            self.assertNotIn('git', diag['recognition_missing'])
            self.assertNotIn('gh', diag['recognition_missing'])

            fake_client = types.SimpleNamespace(
                get_course_detail=lambda cid: {
                    'title': '测试课',
                    'lectures': [{'sub_id': '9001', 'sub_title': '第 1 讲', 'date': '2026-12-20', 'has_playback': True}],
                },
                get_video_url=lambda _cid, _sid: 'https://example.invalid/v.m3u8',
                close_media_session=lambda: None,
            )
            fake_vpn = types.SimpleNamespace(session=types.SimpleNamespace(close=lambda: None))
            with patch('src.runtime.config.STUDENT_ID', '2026'), \
                 patch('src.runtime.config.PASSWORD', 'pw'), \
                 patch('src.runtime.config.COURSE_IDS', [101]), \
                 patch('src.api.auth_recovery.initial_authenticated_session', return_value=fake_vpn), \
                 patch('src.api.media_client.create_media_client', return_value=fake_client), \
                 patch('src.runtime.campus_access.choose_access_mode', return_value='direct'), \
                 patch('scripts.local_history.runtime.check_actions', side_effect=AssertionError('must not call check_actions')), \
                 patch('scripts.local_history.scan_baseline.load_scan_catalog', side_effect=AssertionError('must not call load_scan_catalog')):
                rows = worker.scan(
                    ws,
                    {'local_key': '0' * 64, 'workspace_mode': 'personal', 'values': {'STUID': '2026', 'UISPSW': 'pw', 'COURSE_IDS': '101'}},
                    course_ids=['101'],
                )
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['sub_id'], '9001')

    def test_implicit_personal_workspace_mode_and_scan_fallback(self):
        from windows_app import worker

        self.assertTrue(worker._is_personal_workspace({'values': {'STUID': '2030', 'UISPSW': 'pw'}}))
        self.assertFalse(worker._is_personal_workspace({'values': {'DB_ENCRYPTION_KEY': 'x' * 32}}))
        self.assertTrue(worker._is_personal_workspace({'workspace_mode': 'personal', 'values': {'DB_ENCRYPTION_KEY': 'x' * 32}}))
        self.assertFalse(worker._is_personal_workspace({'workspace_mode': 'project', 'values': {}}))

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            fake_client = types.SimpleNamespace(
                get_course_detail=lambda cid: {
                    'title': '自动课表课程',
                    'lectures': [{'sub_id': '9002', 'sub_title': '第 2 讲', 'date': '2026-12-20', 'has_playback': True}],
                },
                get_video_url=lambda _cid, _sid: 'https://example.invalid/v2.m3u8',
                close_media_session=lambda: None,
            )
            fake_vpn = types.SimpleNamespace(session=types.SimpleNamespace(close=lambda: None))
            with patch('src.runtime.config.STUDENT_ID', '2030'), \
                 patch('src.runtime.config.PASSWORD', 'pw'), \
                 patch('src.runtime.config.COURSE_IDS', [202]), \
                 patch('windows_app.worker.current_courses', return_value=[{'id': '202', 'title': '自动课表课程'}]) as mock_courses, \
                 patch('src.api.auth_recovery.initial_authenticated_session', return_value=fake_vpn), \
                 patch('src.api.media_client.create_media_client', return_value=fake_client), \
                 patch('src.runtime.campus_access.choose_access_mode', return_value='direct'), \
                 patch('scripts.local_history.runtime.check_actions', side_effect=AssertionError('must not call check_actions')), \
                 patch('scripts.local_history.scan_baseline.load_scan_catalog', side_effect=AssertionError('must not call load_scan_catalog')):
                rows = worker.scan(
                    ws,
                    {'local_key': '0' * 64, 'values': {'STUID': '2030', 'UISPSW': 'pw'}},
                )
            mock_courses.assert_called_once()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['sub_id'], '9002')

    def test_personal_campus_job_freezes_personal_repository_and_repairs_legacy_manifest(self):
        import os
        from scripts.local_history.storage import Store
        from src.engine.manifest import CHECKPOINT_COMPAT_VERSION, frozen_job
        from windows_app import worker

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            key = '1' * 64
            job = {'id': '1001', 'kind': 'campus', 'course_id': '38146', 'sub_id': '730144', 'date': '2026-12-15'}
            settings = {'local_key': key, 'workspace_mode': 'personal', 'values': {'GITHUB_REPOSITORY': 'owner/repo'}}
            model_dir = root / 'model'
            model_dir.mkdir()
            identity = {'kind': 'torch_cuda', 'name': 'RTX 4050'}
            seen_manifests = []

            def fake_process(st, manifest, target, _deadline, **_kwargs):
                seen_manifests.append(dict(manifest))
                tag = f"{target['course_id']}-{target['sub_id']}"
                cand = st.root / tag / 'candidate.db'
                cand.parent.mkdir(parents=True, exist_ok=True)
                cand.write_bytes(b'sqlite')
                return 'complete'

            def fake_note_payload(_cand, cid, sid):
                return {'course_id': cid, 'sub_id': sid, 'title': '第1讲', 'summary': 'ok'}

            store = Store(root / 'jobs' / job['id'], key)
            with patch('scripts.local_history.runtime.process', side_effect=fake_process), \
                 patch('scripts.local_history.runtime.check_actions', side_effect=AssertionError('must not call check_actions')), \
                 patch('windows_app.library.note_payload', side_effect=fake_note_payload), \
                 patch('windows_app.worker.configure_ai'), \
                 patch('windows_app.worker._summary_provider_snapshot', return_value={'agy_enabled': False, 'agy_model': None, 'routes': None, 'providers': None}), \
                 patch.dict('os.environ', {'GITHUB_REPOSITORY': 'owner/repo'}):
                # Case 1: Fresh personal job freezes repository='personal'
                res1 = worker._campus(store, settings, job, model_dir, identity, lambda: False)
                self.assertEqual(res1, {'status': 'complete'})
                self.assertEqual(seen_manifests[-1]['repository'], 'personal')
                note1 = store.read('note.enc')
                self.assertIs(note1['publishable'], False)

                # Case 2: Unstarted legacy personal manifest with stale repository is repaired
                store2 = Store(root / 'jobs' / '1002', key)
                job2 = dict(job, id='1002')
                target2 = worker._target(job2)
                rules = {name: os.environ.get(name, '') for name in (
                    'COURSE_IDS', 'COURSE_SESSION_RULES', 'COURSE_SESSION_EXCLUSIONS', 'COURSE_SESSION_OVERRIDE_DATES',
                )}
                stale = dict(
                    frozen_job(
                        run_id=job2['id'], model_path=str(model_dir), backend=identity,
                        targets=[target2], repository='owner/repo', cloud_review=False, session_rules=rules,
                    ),
                    baseline_revision='personal',
                    source_sha256='0' * 64,
                    initial_source_sha256='0' * 64,
                    checkpoint_compat_version=CHECKPOINT_COMPAT_VERSION,
                )
                store2.save('manifest.enc', stale)
                res2 = worker._campus(store2, settings, job2, model_dir, identity, lambda: False)
                self.assertEqual(res2, {'status': 'complete'})
                self.assertEqual(seen_manifests[-1]['repository'], 'personal')
                self.assertEqual(store2.read('manifest.enc')['repository'], 'personal')
                self.assertIs(store2.read('note.enc')['publishable'], False)

    def test_pre_asr_manifest_resets_when_frozen_weights_change_but_stays_strict_after_asr(self):
        import os
        from scripts.local_history.storage import Store
        from src.engine.manifest import CHECKPOINT_COMPAT_VERSION, frozen_job
        from windows_app import settings as win_settings, worker

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            key = '2' * 64
            job = {'id': '2001', 'kind': 'campus', 'course_id': '38146', 'sub_id': '730144', 'date': '2026-12-15'}
            settings = {'local_key': key, 'workspace_mode': 'personal', 'values': {}}
            model_dir = root / 'model'
            model_dir.mkdir()
            old_identity = {'kind': 'torch_cuda', 'name': 'RTX 4050', 'weights_hash': 'oldhash'}
            new_identity = {'kind': 'torch_cuda', 'name': 'RTX 4050', 'weights_hash': 'newhash'}
            rules = {name: os.environ.get(name, '') for name in (
                'COURSE_IDS', 'COURSE_SESSION_RULES', 'COURSE_SESSION_EXCLUSIONS', 'COURSE_SESSION_OVERRIDE_DATES',
            )}
            tag = f"{job['course_id']}-{job['sub_id']}"
            seen = []

            def fake_process(st, manifest, target, _deadline, **_kwargs):
                seen.append(dict(manifest))
                cand = st.root / tag / 'candidate.db'
                cand.parent.mkdir(parents=True, exist_ok=True)
                cand.write_bytes(b'sqlite')
                return 'complete'

            def fake_note_payload(_cand, cid, sid):
                return {'course_id': cid, 'sub_id': sid, 'title': '第1讲', 'summary': 'ok'}

            # Case 1: 0 ASR rows -> stale manifest with old weights_hash is cleanly reset.
            store = Store(root / 'jobs' / job['id'], key)
            stale = dict(
                frozen_job(
                    run_id=job['id'], model_path=str(model_dir), backend=old_identity,
                    targets=[worker._target(job)], repository='personal', cloud_review=False, session_rules=rules,
                ),
                baseline_revision='personal',
                source_sha256='0' * 64,
                initial_source_sha256='0' * 64,
                checkpoint_compat_version=CHECKPOINT_COMPAT_VERSION,
            )
            store.save('manifest.enc', stale)
            store.save(tag + '.enc', {'rows': [], 'review': {}})
            (store.root / tag).mkdir(parents=True, exist_ok=True)
            (store.root / tag / 'candidate.db').write_bytes(b'stale')

            with patch('scripts.local_history.runtime.process', side_effect=fake_process), \
                 patch('windows_app.library.note_payload', side_effect=fake_note_payload), \
                 patch('windows_app.worker.configure_ai'), \
                 patch('windows_app.worker._summary_provider_snapshot', return_value={'agy_enabled': False, 'agy_model': None, 'routes': None, 'providers': None}):
                res = worker._campus(store, settings, job, model_dir, new_identity, lambda: False)
            self.assertEqual(res, {'status': 'complete'})
            self.assertEqual(seen[-1]['backend']['weights_hash'], 'newhash')

            # Case 2: non-empty ASR rows -> mismatch still raises ClientError strictly.
            store2 = Store(root / 'jobs' / '2002', key)
            job2 = dict(job, id='2002')
            stale2 = dict(
                frozen_job(
                    run_id=job2['id'], model_path=str(model_dir), backend=old_identity,
                    targets=[worker._target(job2)], repository='personal', cloud_review=False, session_rules=rules,
                ),
                baseline_revision='personal',
                source_sha256='0' * 64,
                initial_source_sha256='0' * 64,
                checkpoint_compat_version=CHECKPOINT_COMPAT_VERSION,
            )
            store2.save('manifest.enc', stale2)
            store2.save(tag + '.enc', {'rows': [{'index': 0, 'text': 'hello'}], 'review': {}})
            with patch('windows_app.worker.configure_ai'), \
                 patch('windows_app.worker._summary_provider_snapshot', return_value={'agy_enabled': False, 'agy_model': None, 'routes': None, 'providers': None}):
                with self.assertRaises(win_settings.ClientError) as ctx:
                    worker._campus(store2, settings, job2, model_dir, new_identity, lambda: False)
            self.assertIn('模型、课程或设置与原任务不一致', str(ctx.exception))


if __name__ == '__main__':
    unittest.main()

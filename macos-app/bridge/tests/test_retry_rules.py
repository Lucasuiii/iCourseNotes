"""Retry/restart rules for failed local lectures, on a temporary project root with a test key.

- "Retry failed" never replays a lecture whose every ASR block is empty (it would stop again);
  the message depends on whether the checkpoint came from older code.
- Other failures still resume; a failed lecture restarted with current code is retired as
  `superseded` (files kept) so its old queue no longer runs it.
Run:  <python> macos-app/bridge/tests/test_retry_rules.py
"""
import json, os, shutil, tempfile, unittest
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bridge_runtime import Workspace
import bridge_queue
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parents[3]


class RetryRuleTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        runtime = self.root/'work/local-runtime'
        source = runtime/'source'; (source/'.local-history-refresh').mkdir(parents=True)
        for name in ('scripts', 'src'):
            (source/name).symlink_to(REPO/name, target_is_directory=True)
        (source/'.git').write_text('gitdir: test\n')  # marks a source checkout
        keyfile = self.root/'key'; keyfile.write_text('k'*40)
        (source/'.local-history-refresh/settings.json').write_text(json.dumps({'key_file': str(keyfile), 'env_files': []}))
        (runtime/'active-source.json').write_text(json.dumps({'path': str(source)}))
        self.b = Workspace(self.root)
        self.queue = self.root/'work/local-latest-new-2026-11-06-000000'; self.queue.mkdir()
        (self.queue/'app_queue.py').write_text('')

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def lecture(self, sid, *, texts, status='failed', sha='old', diagnostics=None):
        control = self.root/f'work/local-latest-1-{sid}-2026-11-06-000000'; control.mkdir()
        self.b.write_json(control/'execution-status.json', {'status': status, 'phase': 'summary'})
        self.b.write_json(control/'source.json', {'sha': sha})
        state = {'stage': 'summary', 'rows': [{'chunk_id': i, 'text': t} for i, t in enumerate(texts)],
                 'spec': {'plan': {'blocks': texts}, 'audio_diagnostics': diagnostics or {}}}
        self.b.store(control/f'lecture-{sid}').save(f'1-{sid}.enc', state)
        return {'course_id': '1', 'sub_id': sid, 'course_title': '课程', 'date': '2026-11-04', 'control': str(control)}

    def test_qwen_width_for_new_queues(self):
        (self.queue/'inventory.json').write_text(json.dumps({'mode':'direct'}))
        self.assertFalse(bridge_queue.summarize_inventory(self.b, self.queue)['supports_eight_lanes'])
        (self.queue/'repo').symlink_to(REPO, target_is_directory=True)
        self.assertTrue(bridge_queue.summarize_inventory(self.b, self.queue)['supports_eight_lanes'])
        self.assertEqual(bridge_queue.qwen_decode_width(REPO, {}), 8)
        self.assertEqual(bridge_queue.qwen_decode_width(REPO, {'ICOURSE_QWEN_LOW_MEMORY': '1'}), 2)
        self.assertEqual(bridge_queue.qwen_decode_width(self.root, {}), 2)

    def test_status_with_aliased_work_directory(self):
        b = self.b
        b.WORK.rename(self.root/'tasks')
        b.WORK.symlink_to(self.root/'tasks')
        with mock.patch.object(b, 'worker_active', return_value=False), mock.patch.object(b, 'out') as out:
            bridge_queue.cmd_status(b, SimpleNamespace(queue=None, limit=1, decrypt_all=False, history_sub=None))
            self.assertIsNone(out.call_args.args[0]['crypto_error'])

    def test_workspace_isolation(self):
        with tempfile.TemporaryDirectory() as other, mock.patch.dict(os.environ, {'ICOURSE_AI_ROUTES': 'private'}):
            root = Path(other)
            (root/'work/local-app').mkdir(parents=True)
            (root/'work/local-app/github-repository').write_text('example/notes')
            second = Workspace(root)
            self.assertNotIn('ICOURSE_AI_ROUTES', second.ENV)
            self.assertEqual(second.CLOUD_REPOSITORY, 'example/notes')
            self.assertEqual(self.b.CLOUD_REPOSITORY, self.b.UPSTREAM)
            self.assertNotEqual(second.LAUNCH, self.b.LAUNCH)
            self.assertEqual(self.b.ENV['ICOURSE_STATE'], str(self.b.STATE))

    def test_reader_rechecks_cached_control_after_repository_switch(self):
        import subprocess
        b = self.b
        b.STATE.mkdir()
        setting = b.STATE / 'github-repository'
        setting.write_text('demo/one')
        control = b.WORK / 'local-latest-10-20-test'
        control.mkdir()
        b.write_json(control / 'source.json', {'repository': 'Demo/One'})
        b.write_json(control / 'selection.json', {
            'course_id': '10', 'course_title': 'Test', 'sub_id': '20', 'date': '2025-01-01', 'title': 'Note'})
        b.write_json(control / 'execution-status.json', {'status': 'awaiting_content_review'})
        output = b.OUTPUTS / control.name
        output.mkdir(parents=True)
        (output / 'summary.md').write_text('Fixture body')

        def invoke(*args):
            result = subprocess.run([sys.executable, str(b.HERE / 'app_bridge.py'), *args],
                                    env={'ICOURSE_PROJECT_ROOT': str(self.root), 'PYTHONDONTWRITEBYTECODE': '1'},
                                    cwd=self.root, capture_output=True, check=True, timeout=20)
            return json.loads(result.stdout)

        cached = invoke('notes-list')['local'][0]['control']
        self.assertEqual(invoke('note', '--control', cached)['note']['summary'], 'Fixture body')
        setting.write_text('demo/two')
        self.assertEqual(invoke('notes-list')['local'], [])
        refused = invoke('note', '--control', cached)
        self.assertFalse(refused['ok'])
        self.assertNotIn('note', refused)
        self.assertIn('其他仓库', refused['message'])
        (output / 'summary.md').rename(output / 'hidden.md')
        self.assertEqual(invoke('note', '--control', cached), refused)

    def test_fork_scope(self):
        b = self.b
        b.STATE.mkdir()
        setting = b.STATE/'github-repository'
        setting.write_text('example/notes')
        b.configure_repository()
        self.assertEqual(b.CLOUD_REPOSITORY, 'example/notes')
        self.assertEqual(b.STATE, setting.parent/'repositories/example/notes')
        self.assertFalse(b.matches_repository(self.queue))
        b.write_json(self.queue/'source.json', {'repository':'Example/Notes'})
        self.assertTrue(b.matches_repository(self.queue))
        with mock.patch.dict(os.environ):
            old = Path.cwd()
            try:
                b.provider_env()
                self.assertEqual(os.environ['GITHUB_REPOSITORY'], 'example/notes')
            finally:
                os.chdir(old)
        setting.write_text('other/notes')
        b.configure_repository()
        with self.assertRaises(b.Refused):
            b.require_repository(self.queue)
        setting.write_text('x/../evil')
        with self.assertRaises(b.Refused):
            b.configure_repository()

    def test_paused_queue_edits(self):
        b = self.b
        targets = [self.lecture(i, texts=['ok']) for i in ('101','102')]
        for t in targets:
            (Path(t['control'])/'execution-status.json').unlink()
        b.write_json(self.queue/'targets.json', targets)
        b.write_json(self.queue/'queue-status.json', {'status':'paused'})
        args = SimpleNamespace(control=str(self.queue), sub_id='102', action='first')
        with mock.patch.object(b, 'worker_active', return_value=False), mock.patch.object(b, 'out'):
            edit = bridge_queue.edit_queue
            edit(b, args)
            self.assertEqual(b.read_json(self.queue/'targets.json')[0]['sub_id'], '102')
            args.action = 'cancel'
            self.assertFalse(bridge_queue.blocks_new_run(b, {'status':'cancelled'}))
            edit(b, args)
            self.assertEqual(bridge_queue.lecture_status(b, targets[1], None)['status'], 'cancelled')
            with self.assertRaises(b.Refused):
                edit(b, args)

    def test_interrupted_stage(self):
        b = self.b
        target = self.lecture('103', texts=['ok'], status='running')
        lecture = Path(target['control'])
        b.write_json(self.queue/'targets.json', [target])
        b.write_json(lecture/'execution-status.json', {'status':'running', 'phase':'asr'})
        checkpoint = b.store(lecture/'lecture-103')
        checkpoint.save('1-103.enc', dict(checkpoint.read('1-103.enc'), stage='asr'))
        stage = lecture/'lecture-103/stage.json'
        args = SimpleNamespace(control=str(self.queue), retry_failed=False, only=None)
        with mock.patch.object(b, 'worker_active', return_value=False), mock.patch.object(b, 'out'), mock.patch.object(bridge_queue, 'launch_queue', return_value=1) as launch:
            b.write_json(stage, {'stage':'summary'})
            with self.assertRaises(b.Refused):
                bridge_queue.cmd_resume(b, args)
            launch.assert_not_called()
            b.write_json(stage, {'stage':'asr'})
            bridge_queue.cmd_resume(b, args)
            self.assertEqual(b.read_json(lecture/'execution-status.json')['status'], 'paused')

    def test_custom_routes_resume_requires_same_destination_but_allows_key_rotation(self):
        b = self.b
        helper = bridge_queue
        target = self.lecture('17', texts=['ok'])
        b.write_json(self.queue/'targets.json', [target])
        def route(key, base='https://service.example/v1'):
            return json.dumps({'summary': dict(kind='openai', base=base, model='note', key=key)})
        b.ENV['ICOURSE_AI_ROUTES'] = route('sensitive')
        marker = self.queue/'ai-routing.json'
        b.write_json(marker, {'digest': helper.route_stamp(b.ENV)})
        self.assertNotIn('sensitive', marker.read_text())
        args = SimpleNamespace(control=str(self.queue), retry_failed=True, only=None)
        with mock.patch.object(b, 'worker_active', return_value=False), mock.patch.object(b, 'out'), mock.patch.object(bridge_queue, 'launch_queue', return_value=1) as launch:
            b.ENV['ICOURSE_AI_ROUTES'] = route('new', 'https://other.example/')
            with self.assertRaises(b.Refused):
                bridge_queue.cmd_resume(b, args)
            launch.assert_not_called()
            b.ENV['ICOURSE_AI_ROUTES'] = route('new')
            bridge_queue.cmd_resume(b, args)
            launch.assert_called_once()

    def test_retry_only(self):
        b = self.b
        targets = [self.lecture('101', texts=['ok']), self.lecture('102', texts=[''])]
        b.write_json(self.queue/'targets.json', targets)
        shutil.copyfile(b.TEMPLATES/'app_queue.py', self.queue/'app_queue.py')
        with mock.patch.object(b, 'worker_active', return_value=False), mock.patch.object(b, 'out'), mock.patch.object(bridge_queue, 'launch_queue', return_value=1) as launch:
            bridge_queue.cmd_resume(b, SimpleNamespace(control=str(self.queue), retry_failed=True, only='101'))
            launch.assert_called_once_with(b, self.queue.resolve(), ['--resume','--retry-failed','--only','101'])

    def resume(self, targets, sha='new'):
        self.b.write_json(self.queue/'targets.json', targets)
        launched = []
        with mock.patch.object(bridge_queue, 'source_identity', return_value=(None, sha)), \
             mock.patch.object(self.b, 'worker_active', return_value=False), \
             mock.patch.object(bridge_queue, 'launch_queue', side_effect=lambda ctx, c, e: launched.append(e) or 1), \
             mock.patch.object(self.b, 'out'):
            bridge_queue.cmd_resume(self.b, mock.Mock(control=str(self.queue), retry_failed=True, only=None))
        return launched

    def test_empty_recognition_from_old_code_points_to_a_fresh_run(self):
        t = self.lecture('11', texts=['', ' '])
        self.assertTrue(bridge_queue.empty_recognition(self.b, Path(t['control']), '1', '11'))
        with self.assertRaises(self.b.Refused) as caught:
            self.resume([t])
        self.assertIn('检查新回放', str(caught.exception))

    def test_empty_recognition_with_current_code_is_not_replayed(self):
        t = self.lecture('12', texts=[''], sha='new', diagnostics={'channel_mix': 'mid'})
        with self.assertRaises(self.b.Refused) as caught:
            self.resume([t])
        self.assertIn('没有识别到语音', str(caught.exception))

    def test_other_failures_still_resume(self):
        t = self.lecture('13', texts=['讲课内容', ''])
        self.assertFalse(bridge_queue.empty_recognition(self.b, Path(t['control']), '1', '13'))
        self.assertEqual(self.resume([t]), [['--resume', '--retry-failed']])

    def test_superseded_lecture_is_retired_but_kept(self):
        t = self.lecture('14', texts=[''])
        control = Path(t['control']); before = sorted(p.name for p in control.rglob('*'))
        bridge_queue.supersede_failed(self.b, control, self.root/'work/local-latest-1-14-2026-11-07-000000')
        status = self.b.read_json(control/'execution-status.json')
        self.assertEqual((status['status'], status['previous_status']), ('superseded', 'failed'))
        self.assertEqual(sorted(p.name for p in control.rglob('*')), before)
        self.assertEqual([r['status'] for r in bridge_queue.local_controls(self.b, '1', '14')], ['superseded'])
        row = bridge_queue.lecture_status(self.b, t, self.b.store)
        self.assertEqual((row['status'], row['superseded_by']), ('superseded', 'local-latest-1-14-2026-11-07-000000'))
        self.assertEqual(row['failure_reason'], 'no_speech_old_downmix')
        # A superseded lecture is neither retried by its old queue nor blocks the retry of others.
        other = self.lecture('15', texts=['讲课内容'])
        self.assertEqual(self.resume([t, other]), [['--resume', '--retry-failed']])

    def test_scan_cleanup_removes_private_scratch_without_a_sqlite_baseline(self):
        scan = self.root/'work/local-latest-new-2026-11-06-010101'
        scratch = scan/'inventory-scratch'
        scratch.mkdir(parents=True)
        log = scan/'inventory-private.log'
        log.write_text('private')
        self.b.write_json(scan/'inventory.json', {'status': 'complete'})
        bridge_queue.cleanup_inventory(self.b, scan)
        self.assertFalse(log.exists())
        self.assertFalse(scratch.exists())
        self.assertEqual(self.b.read_json(scan/'inventory-cleanup.json')['status'], 'complete')

    def test_scan_lets_failed_lectures_be_selected_again(self):
        scan = self.root/'work/local-latest-new-2026-11-06-010101'; scan.mkdir()
        rows = [{'course_id': '1', 'sub_id': sid, 'course_title': '课程', 'date': '2026-11-04'} for sid in ('21', '22', '23')]
        self.b.write_json(scan/'inventory.json', {'status': 'complete', 'unrecognized_available': rows})
        self.lecture('21', texts=[''])                        # failed: may restart
        self.lecture('22', texts=['讲课'], status='paused')    # paused: must resume instead
        ready = {r['sub_id']: r for r in bridge_queue.summarize_inventory(self.b, scan)['ready']}
        self.assertEqual((ready['21']['selectable'], ready['21']['local_restart'], ready['21']['local_existing']), (True, True, False))
        self.assertEqual((ready['22']['selectable'], ready['22']['local_existing']), (False, True))
        self.assertEqual((ready['23']['selectable'], ready['23']['local_restart']), (True, False))

    def test_finished_transcript_is_reusable_without_blocking_full_recognition(self):
        scan = self.root/'work/local-latest-new-2026-11-06-010101'
        scan.mkdir()
        row = self.lecture('24', texts=['讲课内容'], status='transcript_ready')
        self.b.write_json(scan/'inventory.json', {'status': 'complete', 'unrecognized_available': [row]})
        ready = bridge_queue.summarize_inventory(self.b, scan)['ready'][0]
        self.assertTrue(ready['selectable'])
        self.assertTrue(ready['has_local_transcript'])
        self.assertFalse(bridge_queue.blocks_new_run(self.b, {'status': 'transcript_ready'}))
        self.assertFalse(bridge_queue.blocks_new_run(self.b, {'status': 'completed', 'phase': 'agy_summary'}))
        self.assertTrue(bridge_queue.blocks_new_run(self.b, {'status': 'completed', 'phase': 'independent_review'}))

    def test_summary_review_blocked_requires_confirmation_then_forwards_flag(self):
        t = self.lecture('31', texts=['讲课内容'])
        control = Path(t['control'])
        self.b.write_json(control / 'execution-status.json', {'status': 'failed', 'phase': 'summary', 'error_type': 'SummaryReviewBlocked'})
        self.b.write_json(self.queue / 'targets.json', [t])
        shutil.copyfile(self.b.TEMPLATES / 'app_queue.py', self.queue / 'app_queue.py')
        with mock.patch.object(self.b, 'worker_active', return_value=False), \
             mock.patch.object(bridge_queue, 'launch_queue', return_value=1) as launch, \
             mock.patch.object(self.b, 'out') as out:
            bridge_queue.cmd_resume(self.b, SimpleNamespace(control=str(self.queue), retry_failed=True, only=None, confirm_review_retry=False))
            launch.assert_not_called()
            payload = out.call_args[0][0]
            self.assertFalse(payload['ok'])
            self.assertTrue(payload['needs_confirmation'])
            out.reset_mock()
            bridge_queue.cmd_resume(self.b, SimpleNamespace(control=str(self.queue), retry_failed=True, only=None, confirm_review_retry=True))
            launch.assert_called_once_with(self.b, self.queue.resolve(), ['--resume', '--retry-failed', '--confirm-review-retry'])


if __name__ == '__main__':
    unittest.main()

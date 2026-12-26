"""Application approval and publication regressions, using temporary data only."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'macos-app/bridge'))
from bridge_runtime import Workspace
import bridge_notes
import bridge_publish
import bridge_queue
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


bridge = Workspace()
support = module('publication_support_test', ROOT/'macos-app/bridge/templates/publication_support.py')
queue = module('push_queue_test', ROOT/'macos-app/bridge/templates/app_push_queue.py')


class CoverageTests(unittest.TestCase):
    def test_bridge_and_publisher_agree_on_disclosed_gaps(self):
        from src.data.database import Database
        from src.pipeline.prepared_lecture import finalization_material
        from src.pipeline.recognition_coverage import missing_recognition_notice
        from test_short_recognition_gaps import with_gaps

        plan, results = with_gaps({0: [(21.195, 28.695)]})
        material = finalization_material({'plan': plan}, results)
        coverage = material['recognition_coverage']
        disclosed = '课堂笔记\n\n> ' + missing_recognition_notice(coverage)
        state = {'recognition_coverage': coverage, 'spec': {'plan': plan}, 'rows': material['full_chunks']}
        key = '10-1.enc'
        course, sub, date = '10', '1', '2026-10-04'
        target = dict(course_id=course, sub_id=sub, date=date, slot=0, before_hash=None, preview_only=True)
        templates = ROOT/'macos-app/bridge/templates'

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copyfile(templates/'app_publish.py', root/'app_publish.py')
            (root/'finalize.py').write_text(
                'from hashlib import sha256\nfrom types import SimpleNamespace\n'
                'CID, SID, DAY = "10", "1", "2026-10-04"\n'
                'sha = lambda raw: sha256(raw).hexdigest()\n'
                'RECOVERY = SimpleNamespace(exists=lambda name: False)\n')
            publisher = module('coverage_publisher', root/'app_publish.py')
            publisher.f.BASE = root
            runtime_store = Mock()
            runtime_store.exists.side_effect = lambda name: name == key
            runtime_store.read.side_effect = {'manifest.enc': {'targets': [target]}, key: state}.__getitem__
            publisher.f.LOCAL = runtime_store
            run = root/'lesson'
            candidate = run/'lecture-1'/'10-1'/'candidate.db'
            candidate.parent.mkdir(parents=True)
            bridge.write_json(run/'selection.json', dict(target, course_title='合成课程'))
            bridge.write_json(run/'execution-status.json', {'status': 'awaiting_content_review'})
            db = Database(str(candidate))
            db.upsert_course(course, '合成课程', '')
            db.insert_lecture(sub, course, '合成课次', date)
            db.write_meta('qwen_pipeline:1', json.dumps({'recognition_coverage': coverage}))

            with patch.object(bridge, 'WORK', root), patch.object(bridge, 'OUTPUTS', root/'outputs'), \
                 patch.object(bridge, 'known_terms', return_value={}), patch.object(bridge, 'store', return_value=runtime_store), \
                 patch.dict(sys.modules, {'templates.publication_support': support, 'publication_support': support}):
                for summary, eligible in ((disclosed, True), ('课堂笔记', False)):
                    with self.subTest(eligible=eligible):
                        db.update_summary(sub, summary, 'test')
                        sha = hashlib.sha256(summary.encode()).hexdigest()
                        audit = dict(schema=2, course_id=course, sub_id=sub, date=date, summary_sha256=sha,
                                     reviewed_summary=summary, status='passed', review_scope='theory',
                                     result={'verdict': 'pass', 'issues': []})
                        fresh = {'lecture': {'summary': summary},
                                 'meta': [{'key': 'summary_review:1', 'value': json.dumps(audit)}]}
                        note = bridge_notes.local_note(bridge, str(run))
                        self.assertEqual(note['publishable'], eligible)
                        with patch('scripts.local_history.runtime.candidate_files', return_value=(candidate, fresh)):
                            if eligible:
                                self.assertEqual(publisher.load_candidate({'summary_sha256': sha})[-2], summary)
                            else:
                                self.assertIn('笔记缺少', note['publish_block_reason'])
                                with self.assertRaisesRegex(ValueError, '笔记缺少'):
                                    publisher.load_candidate({'summary_sha256': sha})
            db.conn.close()

        with self.assertRaisesRegex(ValueError, '超出范围或记录不一致'):
            support.require_disclosed_coverage(plan, dict(coverage, missing_seconds=0), disclosed)


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.control = self.root/'lesson'
        self.control.mkdir()
        (self.control/'app_publish.py').write_text('')
        self.note = {'publishable': True, 'approved': True, 'summary_sha256': 'a'*64,
                     'sub_id': '12', 'course_title': '示例课程', 'date': '2026-01-01'}
        bridge.write_json(self.control/'app-approval.json', {'summary_sha256': 'a'*64})

    def test_single_confirmation_binds_the_current_text(self):
        args = argparse.Namespace(control=str(self.control), summary_sha256='a'*64, confirm=True, checks=None, notes='')
        with patch.object(bridge, 'lecture_control', return_value=self.control), patch.object(bridge_notes, 'local_note', return_value=self.note), patch.object(bridge, 'out'):
            bridge_publish.cmd_approve(bridge, args)
        saved = bridge.read_json(self.control/'app-approval.json')
        self.assertEqual(saved['approval_mode'], 'single_confirmation')
        self.assertEqual(len(saved['checks']), 1)
        self.assertEqual(saved['summary_sha256'], 'a'*64)

    def test_changed_text_still_requires_review(self):
        args = argparse.Namespace(control=str(self.control), summary_sha256='b'*64, confirm=True, checks=None, notes='')
        with patch.object(bridge, 'lecture_control', return_value=self.control), patch.object(bridge_notes, 'local_note', return_value=self.note):
            with self.assertRaises(bridge.Refused):
                bridge_publish.cmd_approve(bridge, args)

    def test_batch_rejects_duplicate_or_unapproved_lessons(self):
        item = {'control': str(self.control), 'summary_sha256': 'a'*64}
        with patch.object(bridge, 'STATE', self.root/'state'), patch.object(bridge, 'lecture_control', return_value=self.control), patch.object(bridge_notes, 'local_note', return_value=self.note):
            with self.assertRaisesRegex(bridge.Refused, '重复'):
                bridge_publish.cmd_push_many(bridge, argparse.Namespace(items=json.dumps([item, item]), email=False))
            self.note['approved'] = False
            with self.assertRaisesRegex(bridge.Refused, '审核内容'):
                bridge_publish.cmd_push_many(bridge, argparse.Namespace(items=json.dumps([item]), email=False))

    def test_old_approval_stays_supported(self):
        args = argparse.Namespace(control=str(self.control), summary_sha256='a'*64, confirm=False,
                                  checks=json.dumps(['one', 'two', 'three', 'four']), notes='')
        with patch.object(bridge, 'lecture_control', return_value=self.control), patch.object(bridge_notes, 'local_note', return_value=self.note), patch.object(bridge, 'out'):
            bridge_publish.cmd_approve(bridge, args)
        self.assertEqual(bridge.read_json(self.control/'app-approval.json')['approval_mode'], 'checklist')

    def test_failed_push_with_a_journal_or_mail_reservation_is_not_reset(self):
        for journal, mail in [(True, False), (False, True)]:
            with self.subTest(journal=journal, mail=mail):
                (self.control/'notes-publication.json').unlink(missing_ok=True)
                if journal:
                    (self.control/'notes-publication.json').write_text('{}')
                bridge.write_json(self.control/'app-publication-status.json', {'status': 'failed', 'mail_reserved': mail})
                with self.assertRaises(bridge.Refused):
                    bridge_publish.reset_failed_attempt(bridge, self.control)

    def test_batch_runs_each_selected_lesson_once_and_keeps_partial_failure(self):
        fake = self.root/'fake_bridge.py'
        fake.write_text('''import json,sys
from pathlib import Path
p=Path(sys.argv[sys.argv.index('--control')+1])
with (p/'calls').open('a') as log: log.write('push\\n')
ok=p.name=='good'
(p/'app-publication-status.json').write_text(json.dumps({'status':'completed' if ok else 'failed','error_type':None if ok else 'SyntheticFailure'}))
print(json.dumps({'ok':True,'pid':1}))
''')
        items = []
        for name in ('good', 'bad'):
            control = self.root/name; control.mkdir()
            items.append({'control': str(control), 'summary_sha256': 'a'*64, 'status': 'pending'})
        state = self.root/'push-batch.json'
        state.write_text(json.dumps({'items': items, 'email': False, 'bridge': str(fake)}))
        queue.run(state)
        result = json.loads(state.read_text())
        self.assertEqual(result['status'], 'finished_with_failures')
        self.assertEqual([item['status'] for item in result['items']], ['completed', 'failed'])
        self.assertEqual((self.root/'good/calls').read_text(), 'push\n')
        self.assertEqual((self.root/'bad/calls').read_text(), 'push\n')


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.remote = self.root/'remote.git'
        self.seed = self.root/'seed'
        self.command(['git', 'init', '--bare', '-q', str(self.remote)])
        self.command(['git', 'init', '-q', str(self.seed)])
        self.command(['git', 'config', 'user.name', 'Test'], cwd=self.seed)
        self.command(['git', 'config', 'user.email', 'test@example.invalid'], cwd=self.seed)
        (self.seed/'data').mkdir()
        (self.seed/'data/icourse-index.enc').write_bytes(b'before')
        self.command(['git', 'add', '.'], cwd=self.seed)
        self.command(['git', 'commit', '-qm', 'initial'], cwd=self.seed)
        self.command(['git', 'push', '-q', str(self.remote), 'HEAD:refs/heads/data'], cwd=self.seed)
        self.base = self.head()
        self.before = self.root/'before.db'; self.before.write_bytes(b'before')
        self.database = self.root/'candidate.db'; self.database.write_bytes(b'after')

        def shard(database, directory, key):
            Path(directory, 'shards').mkdir(parents=True)
            Path(directory, 'icourse-index.enc').write_bytes(Path(database).read_bytes())

        self.f = SimpleNamespace(ROOT=self.root, URL=str(self.remote), CID='1', SID='12', key='test-key',
            command=self.command, scope=Mock(), validate_database=Mock(), durable_backup=Mock(),
            shard_database=shard, auth_env=lambda: None,
            load_index=lambda path, key: path.read_bytes(),
            reassemble_database=lambda index, shards, restored, key: restored.write_bytes(index),
            verify_equivalent=lambda a, b: self.assertEqual(Path(a).read_bytes(), Path(b).read_bytes()),
            record=lambda name, record: (self.root/name).write_text(json.dumps(record)),
            load_remote=self.load_remote)

    def command(self, args, **kwargs):
        return subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15, **kwargs).stdout

    def head(self):
        return self.command(['git', 'ls-remote', str(self.remote), 'refs/heads/data']).decode().split()[0]

    def load_remote(self, destination):
        revision = self.head()
        destination.write_bytes(self.command(['git', '--git-dir', str(self.remote), 'show', revision+':data/icourse-index.enc']))
        return revision

    def advance(self):
        (self.seed/'data/icourse-index.enc').write_bytes(b'concurrent')
        self.command(['git', 'add', '.'], cwd=self.seed)
        self.command(['git', 'commit', '-qm', 'concurrent'], cwd=self.seed)
        self.command(['git', 'push', '-q', str(self.remote), 'HEAD:refs/heads/data'], cwd=self.seed)

    def test_fresh_checkout_ignores_an_old_failed_workspace(self):
        old = self.root/'notes-checkout'; old.mkdir(); (old/'keep').write_text('old')
        commit = support.publish_snapshot(self.f, self.database, self.before, self.base, 'notes')
        self.assertEqual(self.head(), commit)
        self.assertTrue(json.loads((self.root/'notes-publication.json').read_text())['remote_readback_verified'])
        self.assertEqual((old/'keep').read_text(), 'old')
        self.assertEqual(list(self.root.glob('notes-checkout-*')), [])

    def test_known_race_before_push_has_no_pending_journal(self):
        self.advance()
        with self.assertRaises(support.DataChanged):
            support.publish_snapshot(self.f, self.database, self.before, self.base, 'notes')
        self.assertFalse((self.root/'notes-publication.json').exists())

    def test_confirmed_non_fast_forward_can_merge_again(self):
        def race(args, **kwargs):
            if args[:2] == ['git', 'push']:
                self.advance()
            return self.command(args, **kwargs)
        self.f.command = race
        with self.assertRaises(support.DataChanged):
            support.publish_snapshot(self.f, self.database, self.before, self.base, 'notes')
        self.assertFalse((self.root/'notes-publication.json').exists())
        self.assertEqual(len(list(self.root.glob('notes-rejected-*.json'))), 1)

    def test_unknown_push_retains_journal_and_checkout(self):
        def interrupted(args, **kwargs):
            if args[:2] == ['git', 'push']:
                raise subprocess.CalledProcessError(128, args, stderr=b'connection lost')
            return self.command(args, **kwargs)
        self.f.command = interrupted
        with self.assertRaisesRegex(RuntimeError, 'unconfirmed'):
            support.publish_snapshot(self.f, self.database, self.before, self.base, 'notes')
        journal = json.loads((self.root/'notes-publication.json').read_text())
        self.assertEqual(journal['status'], 'push_pending')
        self.assertTrue((self.root/journal['retained_checkout']/'.git').exists())

    def test_push_timeout_after_remote_landed_completes_verification(self):
        def timed_out_after_land(args, **kwargs):
            out = self.command(args, **kwargs)
            if args[:2] == ['git', 'push']:
                raise subprocess.TimeoutExpired(args, 180)
            return out
        self.f.command = timed_out_after_land
        commit = support.publish_snapshot(self.f, self.database, self.before, self.base, 'notes')
        self.assertEqual(self.head(), commit)
        journal = json.loads((self.root/'notes-publication.json').read_text())
        self.assertEqual(journal['status'], 'published')
        self.assertTrue(journal['remote_readback_verified'])

    def test_bounded_remerge_rebuilds_the_candidate(self):
        build = Mock(return_value=(self.database, None))
        with patch.object(support, 'publish_snapshot', side_effect=[support.DataChanged(), support.DataChanged(), 'commit']):
            self.assertEqual(support.publish_notes(self.f, {}, {}, None, build, Mock()), ('commit', None))
        self.assertEqual(build.call_count, 3)

    def test_cached_checkout_skips_second_fetch_during_snapshot_publication(self):
        import os
        from scripts import production_db

        fetches = []
        base_command = self.command

        def tracked(args, **kwargs):
            if len(args) >= 2 and args[:2] == ['git', 'fetch']:
                fetches.append(args)
            return base_command(args, **kwargs)

        self.f.command = tracked
        with patch.dict(os.environ, {'ICOURSE_GIT_CACHE_DIR': str(self.root/'git-cache')}):
            production_db.checkout_revision(self.f.URL, self.base, self.root/'warm', cmd=tracked, read=tracked, env=None)
            self.assertEqual(len(fetches), 1)
            commit = support.publish_snapshot(self.f, self.database, self.before, self.base, 'notes')
        self.assertEqual(self.head(), commit)
        self.assertEqual(len(fetches), 1)


class QueueStatusTests(unittest.TestCase):
    def snapshot(self, queue_status, lectures):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(bridge_queue, 'lecture_status', side_effect=lambda ctx, t, *a: dict(lectures[t['sub_id']], sub_id=t['sub_id'])):
            root = Path(tmp)
            (root/'queue-status.json').write_text(json.dumps({'status': queue_status, 'pid': None}))
            (root/'targets.json').write_text(json.dumps([{'sub_id': s, 'control': tmp} for s in lectures]))
            return bridge_queue.queue_snapshot(bridge, root, None)['status']

    def test_all_engine_terminal_statuses_settle_a_review_queue(self):
        from src.engine.stages import TERMINAL_STATUSES

        for status in sorted(TERMINAL_STATUSES):
            with self.subTest(status=status):
                self.assertEqual(self.snapshot('awaiting_review', {'1': {'status': status}}), 'completed')

    def test_finished_queue_follows_lecture_review_and_publication(self):
        done = {'status': 'completed', 'publication': {'status': 'completed'}}
        review = {'status': 'awaiting_content_review'}
        self.assertEqual(self.snapshot('awaiting_content_review', {'1': done, '2': done}), 'completed')
        self.assertEqual(self.snapshot('awaiting_content_review', {'1': done, '2': review}), 'awaiting_content_review')
        self.assertEqual(self.snapshot('awaiting_content_review', {'1': done, '2': {'status': 'publishing'}}), 'publishing')
        self.assertEqual(self.snapshot('awaiting_content_review', {'1': {'status': 'awaiting_content_review',
                                                                        'publication': {'status': 'completed'}}}), 'completed')
        # Failures, running and interrupted queues keep their own status.
        self.assertEqual(self.snapshot('finished_with_failures', {'1': done}), 'finished_with_failures')
        self.assertEqual(self.snapshot('running', {'1': done}), 'interrupted')


if __name__ == '__main__':
    unittest.main()

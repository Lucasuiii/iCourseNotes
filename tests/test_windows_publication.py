"""Scoped publication against an isolated, encrypted Git repository."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import production_db
from scripts.local_history.storage import Store
from src.data.database import Database
from src.pipeline.recognition_coverage import recognition_coverage
from windows_app.library import note_payload
from windows_app.publication import perform
from windows_app.settings import ClientError
from windows_app.worker import claim_job

REPOSITORY = 'windows-fixture/notes'
KEY = 'fixture' * 8
TARGET = {'course_id': '10', 'sub_id': '1', 'date': '2026-10-07'}


@unittest.skipUnless(shutil.which('git'), 'Git is required for the publication fixture')
class PublicationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix='笔记 workspace ')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.remote = self.root/'remote.git'
        subprocess.run(['git', 'init', '--bare', '-q', str(self.remote)], check=True)
        command = production_db.command

        def local_git(args, **kwargs):
            return command([str(self.remote) if arg == f'https://github.com/{REPOSITORY}.git' else arg
                            for arg in args], **kwargs)

        self.enterContext(patch.dict(os.environ, {
            'GITHUB_REPOSITORY': REPOSITORY,
            'DB_ENCRYPTION_KEY': KEY,
            'GH_TOKEN': '',
            'ICOURSE_GIT_CACHE_DIR': str(self.root/'git-cache'),
        }))
        self.enterContext(patch.object(production_db, 'command', side_effect=local_git))
        self.settings = {'local_key': KEY, 'values': {'DB_ENCRYPTION_KEY': KEY}}
        self.job = TARGET | {'id': '12'}
        self.store = Store(self.root/'jobs'/self.job['id'], KEY)
        self.seed()
        self.candidate()

    def seed(self):
        def write(path, revision):
            db = Database(str(path))
            with closing(db.conn):
                db.upsert_course('10', '线代', '测试')
                for sid, summary in (('1', '云端旧版'), ('2', '另一课的笔记')):
                    db.insert_lecture(sid, '10', '临时课次', TARGET['date'])
                    db.update_summary(sid, summary, 'fixture')
                    db.mark_processed(sid)
            return True
        self.revision = production_db.update_remote(write, verify=True)

    def candidate(self):
        path = self.root/'fixture.db'
        note = '第一讲的本机摘要'
        transcript = '讲解向量'
        coverage = recognition_coverage([])
        db = Database(str(path))
        with closing(db.conn):
            db.upsert_course('10', '线代', '测试')
            db.insert_lecture('1', '10', '本机课次', TARGET['date'])
            db.update_transcript('1', transcript)
            db.update_summary('1', note, 'fixture')
            db.mark_processed('1')
            approval = hashlib.sha256(note.encode()).hexdigest()
            db.write_meta('summary_review:1', json.dumps({'schema': 3, 'course_id': '10', 'sub_id': '1',
                'date': TARGET['date'], 'status': 'passed', 'review_scope': 'theory', 'reviewed_summary': note,
                'summary_sha256': approval, 'result': {'verdict': 'pass', 'issues': []}}))
            db.write_meta('qwen_pipeline:1', json.dumps({'recognition_coverage': coverage,
                'transcript_sha256': hashlib.sha256(transcript.encode()).hexdigest()}))
        candidate = path.read_bytes()
        self.store.save_bytes('candidate.db.enc', candidate)
        self.store.save('note.enc', note_payload(path, '10', '1') | {'id': 'local:12', 'publishable': True})
        self.store.save('10-1.enc', {'spec': {'plan': {'blocks': []}}, 'recognition_coverage': coverage})
        self.job.update(approval_sha256=approval, approval_candidate_sha256=hashlib.sha256(candidate).hexdigest())

    def action(self, command, **fields):
        return perform(self.root, self.settings, self.job | fields, TARGET, command)

    def snapshot(self):
        path = self.root/'verified.db'
        revision = production_db.load_remote(path)
        with closing(sqlite3.connect(path)) as conn:
            rows = conn.execute('SELECT summary,emailed_at,retry_generation FROM lectures ORDER BY sub_id').fetchall()
        return revision, rows

    def test_overwrite_is_scoped_and_dry_run_writes_nothing(self):
        diff = self.action('compare')
        self.assertTrue(diff['conflict'])
        self.assertEqual(diff['remote']['summary'], '云端旧版')
        with self.assertRaises(ClientError):
            self.action('publish', expected_sha256='invalid')
        with self.assertRaises(ClientError):
            self.action('publish', expected_sha256=diff['local_sha256'])
        with patch('windows_app.publication._deliver_once') as mail:
            result = self.action('publish', expected_sha256=diff['local_sha256'],
                                 overwrite_sha256=diff['remote_sha256'], dry_run=True, email=True)
            self.assertEqual(result['status'], 'checked')
            self.assertEqual(self.snapshot()[0], self.revision)
            mail.assert_not_called()
        self.assertFalse(self.store.exists(f'replaced-{self.revision}.enc'))
        kept = self.action('keep_remote', remote_sha256=diff['remote_sha256'])
        self.assertEqual(kept['status'], 'superseded')
        receipt = self.action('publish', expected_sha256=diff['local_sha256'], overwrite_sha256=diff['remote_sha256'])
        self.assertEqual(receipt['status'], 'published')
        self.assertTrue(self.store.exists(f'replaced-{self.revision}.enc'))
        self.assertEqual(self.snapshot(), (receipt['revision'], [('第一讲的本机摘要', None, 1), ('另一课的笔记', None, 0)]))
        # If the UI lost the response, repeating the same publication adds no second commit.
        repeat = self.action('publish', expected_sha256=diff['local_sha256'], overwrite_sha256=diff['remote_sha256'])
        self.assertEqual(repeat['revision'], receipt['revision'])

    def test_late_cloud_change_and_tombstone_refuse_old_confirmation(self):
        diff = self.action('compare')

        def change(path, revision):
            with closing(sqlite3.connect(path)) as conn, conn:
                conn.execute("UPDATE lectures SET transcript='云端转录已更新' WHERE sub_id='1'")
            return True

        rev = production_db.update_remote(change, verify=True)
        with self.assertRaises(ClientError):
            self.action('publish', expected_sha256=diff['local_sha256'], overwrite_sha256=diff['remote_sha256'])
        with self.assertRaises(ClientError):
            self.action('keep_remote', remote_sha256=diff['remote_sha256'])
        self.assertEqual(self.snapshot()[0], rev)

        def remove(path, revision):
            with closing(sqlite3.connect(path)) as conn, conn:
                conn.execute("UPDATE lectures SET deleted_at='2026-11-01' WHERE sub_id='1'")
            return True
        production_db.update_remote(remove, verify=True)
        self.assertTrue(self.action('compare')['blocked'])

    def test_reserved_mail_is_never_retried_and_claim_only_updates_meta(self):
        diff = self.action('compare')
        fields = {'expected_sha256': diff['local_sha256'], 'overwrite_sha256': diff['remote_sha256'], 'email': True}

        def reserve(note, store):
            store.save('mail-attempt.enc', {'status': 'reserved'})
            raise OSError('ambiguous SMTP result')

        with patch('windows_app.publication._deliver_once', side_effect=reserve) as delivery:
            first = self.action('publish', **fields)
            second = self.action('publish', **fields)
            self.assertEqual(delivery.call_count, 1)
            self.assertEqual(first['email_status'], 'unconfirmed')
            self.assertEqual(second['email_status'], 'unconfirmed')
        before = self.snapshot()[1]
        self.assertEqual(claim_job(self.root, self.settings, self.job), {'status': 'claimed'})
        self.assertEqual(self.snapshot()[1], before)
        from src.runtime.local_claims import is_active
        with closing(sqlite3.connect(self.root/'verified.db')) as conn:
            claim, = conn.execute("SELECT value FROM meta WHERE key='local_claim:10:1'").fetchone()
        self.assertTrue(is_active(claim))

    def test_shared_git_cache_eliminates_duplicate_fetches_and_recovers(self):
        fetches = []
        wrapped = production_db.command

        def tracked(args, **kwargs):
            if len(args) >= 2 and args[:2] == ['git', 'fetch']:
                fetches.append(args)
            return wrapped(args, **kwargs)

        with patch.object(production_db, 'command', side_effect=tracked):
            rev1 = production_db.load_remote(self.root/'r1.db')
            rev2 = production_db.load_remote(self.root/'r2.db')
            production_db.checkout_revision(f'https://github.com/{REPOSITORY}.git', rev1, self.root/'co-check')
            self.assertEqual((rev1, rev2), (self.revision, self.revision))
            self.assertEqual(len(fetches), 1)
            alternates_bytes = (self.root/'co-check'/'.git'/'objects'/'info'/'alternates').read_bytes()
            self.assertTrue(alternates_bytes.endswith(b'\n'))
            self.assertNotIn(b'\r', alternates_bytes)
            cache_head = next((self.root/'git-cache').glob('*.git/HEAD'))
            cache_head.write_text('corrupt')
            rev3 = production_db.load_remote(self.root/'r3.db')
            self.assertEqual(rev3, self.revision)
            self.assertEqual(len(fetches), 2)

    def test_push_timeout_reconciles_landed_commit_like_macos(self):
        diff = self.action('compare')
        fields = {'expected_sha256': diff['local_sha256'], 'overwrite_sha256': diff['remote_sha256']}
        wrapped = production_db.command

        def timeout_after_land(args, **kwargs):
            out = wrapped(args, **kwargs)
            if len(args) >= 2 and args[:2] == ['git', 'push']:
                raise subprocess.TimeoutExpired(args, 600)
            return out

        with patch.object(production_db, 'command', side_effect=timeout_after_land):
            receipt = self.action('publish', **fields)
        self.assertEqual(receipt['status'], 'published')
        self.assertEqual(self.snapshot()[1][0][0], '第一讲的本机摘要')

        def timeout_before_land(args, **kwargs):
            if len(args) >= 2 and args[:2] == ['git', 'push']:
                raise subprocess.TimeoutExpired(args, 600)
            return wrapped(args, **kwargs)

        def undo(path, revision):
            with closing(sqlite3.connect(path)) as conn, conn:
                conn.execute("UPDATE lectures SET summary='回退旧版' WHERE sub_id='1'")
                conn.execute("DELETE FROM meta WHERE key='summary_review:1'")
            return True

        production_db.update_remote(undo, verify=True)
        diff2 = self.action('compare')
        with patch.object(production_db, 'command', side_effect=timeout_before_land):
            with self.assertRaisesRegex(ClientError, '推送结果需要核对'):
                self.action('publish', expected_sha256=diff2['local_sha256'], overwrite_sha256=diff2['remote_sha256'])

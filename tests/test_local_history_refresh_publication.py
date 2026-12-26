import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts import local_history_refresh as entry
from scripts.local_history import runtime, publication
from src.pipeline import history_refresh as policy
from local_history_fixtures import LocalHistoryTestBase


class LocalHistoryPublicationTests(LocalHistoryTestBase):
    def test_partial_review_requires_explicit_switch(self):
        self.candidate(self.targets[0])
        with self.assertRaises(ValueError): entry.review(self.store, self.manifest)
        entry.review(self.store, self.manifest, completed_only=True)
        self.assertEqual(len(self.store.read('approval.enc')['approvals']), 1)
        self.assertIn('原笔记', (self.store.root/'review.md').read_text())
        self.assertEqual((self.store.root/'review.md').stat().st_mode & 0o777, 0o600)

    def test_partial_cli_apply_can_resume_and_publish_only_remaining_lesson(self):
        self.candidate(self.targets[0])
        progress = self.store.read('progress.enc')
        progress['lectures']['10-2'] = {'status':'paused'}
        self.store.save('progress.enc', progress)
        entry.review(self.store, self.manifest, completed_only=True)
        def cli_apply(revision):
            approval = self.store.read('approval.enc')
            with patch.object(entry, 'REPO', self.root), \
                 patch.dict(os.environ, DB_ENCRYPTION_KEY='k'*64, GITHUB_REPOSITORY=self.manifest['repository']), \
                 patch.object(publication, 'apply', return_value=revision):
                self.assertEqual(entry.main(['--run-dir',str(self.store.root),'apply',
                                             '--approval',policy.digest(approval)]), 0)
        cli_apply('c'*40)
        progress = self.store.read('progress.enc')
        self.assertEqual(progress['status'], 'partially_published')
        self.assertEqual(progress['lectures']['10-1']['status'], 'published')
        self.assertEqual(progress['lectures']['10-2']['status'], 'paused')
        # The published candidate may be removed; resumption must never read
        # or regenerate it. Only the unfinished lesson reaches processing.
        shutil.rmtree(self.store.root/'10-1')
        args = SimpleNamespace(hours=1,retry_failed=True)
        with patch.object(entry,'verify_resume'), patch.object(entry,'doctor',return_value=0), \
             patch.object(runtime,'process', side_effect=lambda store, manifest, target, deadline, **kw: self.candidate(target)) as process:
            self.assertEqual(entry.run(self.store,self.manifest,args), 0)
            self.assertEqual([call.args[2]['sub_id'] for call in process.call_args_list], ['2'])
        entry.review(self.store,self.manifest)
        approval = self.store.read('approval.enc')
        self.assertEqual([a['targets'][0]['sub_id'] for a in approval['approvals']], ['2'])
        self.assertTrue(publication.prepare_database(self.store,self.manifest,approval,self.remote))
        cli_apply('d'*40)
        progress = self.store.read('progress.enc')
        self.assertEqual(progress['status'], 'published')
        self.assertEqual(progress['lectures']['10-1']['published_revision'], 'c'*40)
        self.assertEqual(progress['lectures']['10-2']['published_revision'], 'd'*40)

    def test_replacements_preserve_receipts_and_unselected_rows_and_are_idempotent(self):
        for target in self.targets: self.candidate(target)
        entry.review(self.store, self.manifest)
        review = self.store.read('approval.enc')
        self.assertTrue(publication.prepare_database(self.store, self.manifest, review, self.remote))
        self.assertFalse(publication.prepare_database(self.store, self.manifest, review, self.remote))
        with sqlite3.connect(self.remote) as conn:
            row = conn.execute('SELECT summary,emailed_at,failure_notified_at,retry_generation FROM lectures WHERE sub_id="1"').fetchone()
            self.assertEqual(row[0], '新完整摘要'); self.assertTrue(row[1]); self.assertEqual(row[2:], ('old-receipt', 3))
            self.assertEqual(conn.execute('SELECT summary FROM lectures WHERE sub_id="9"').fetchone()[0], '不应改变')
            self.assertEqual(conn.execute('SELECT value FROM meta WHERE key="unrelated"').fetchone()[0], 'preserve')

    def test_stale_selected_data_prevents_push(self):
        for target in self.targets: self.candidate(target)
        entry.review(self.store, self.manifest)
        with sqlite3.connect(self.remote) as conn:
            conn.execute('UPDATE lectures SET summary="远端新内容" WHERE sub_id="1"')
        with self.assertRaises(ValueError):
            publication.prepare_database(self.store, self.manifest, self.store.read('approval.enc'), self.remote)

    def test_candidate_or_checkpoint_changed_after_review_is_rejected(self):
        for target in self.targets: self.candidate(target)
        entry.review(self.store, self.manifest)
        state = self.store.read('10-1.enc'); state['review']['new_field'] = True
        self.store.save('10-1.enc', state)
        with self.assertRaises(ValueError):
            publication.prepare_database(self.store, self.manifest, self.store.read('approval.enc'), self.remote)

    def test_apply_requires_exact_approval_before_remote_access(self):
        with patch('scripts.production_db.load_remote') as load:
            with self.assertRaises(ValueError): publication.apply(self.store, self.manifest, {}, 'bad')
            load.assert_not_called()

    def test_real_encrypted_publication_to_local_bare_git_and_repeat_apply(self):
        from scripts.production_db import command as real_command
        from src.data.sharder import shard_database, load_index, reassemble_database
        bare, checkout = self.root/'remote.git', self.root/'checkout'
        real_command(['git','init','-q','--bare',str(bare)])
        real_command(['git','init','-q',str(checkout)])
        real_command(['git','checkout','-q','-b','data'],cwd=checkout)
        with patch.dict(os.environ, DB_ENCRYPTION_KEY='k'*64, COURSE_IDS='10', GITHUB_REPOSITORY='owner/repository'):
            shard_database(str(self.remote), str(checkout/'data'), 'k'*64)
            real_command(['git','add','data'],cwd=checkout)
            real_command(['git','-c','user.name=test','-c','user.email=test@example.invalid',
                          'commit','-q','-m','initial encrypted data'],cwd=checkout)
            real_command(['git','push',str(bare),'HEAD:refs/heads/data'],cwd=checkout)
            revision = real_command(['git','rev-parse','HEAD'],cwd=checkout).decode().strip()
            self.manifest['baseline_revision'] = revision
            self.store.save('manifest.enc', self.manifest)
            self.store.save_bytes('baseline.db.enc', self.remote.read_bytes())
            for target in self.targets: self.candidate(target)
            entry.review(self.store,self.manifest)
            review = self.store.read('approval.enc')
            url = 'https://github.com/owner/repository.git'
            def local_command(args, **kwargs):
                return real_command([str(bare) if a == url else a for a in args], **kwargs)
            def local_load(path):
                current = real_command(['git','rev-parse','refs/heads/data'],cwd=bare).decode().strip()
                with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                    storage = Path(tmp); (storage/'shards').mkdir()
                    paths = real_command(['git','ls-tree','-r','--name-only',current,'data/'],cwd=bare).decode().splitlines()
                    for name in paths:
                        destination = storage/'icourse-index.enc' if name.endswith('icourse-index.enc') else storage/'shards'/Path(name).name
                        destination.write_bytes(real_command(['git','show',current+':'+name],cwd=bare))
                    reassemble_database(load_index(str(storage/'icourse-index.enc'),'k'*64),str(storage/'shards'),str(path),'k'*64)
                return current
            with patch('scripts.production_db.command', side_effect=local_command), \
                 patch('scripts.production_db.load_remote', side_effect=local_load):
                new_head = publication.apply(self.store,self.manifest,review,policy.digest(review))
                self.assertNotEqual(new_head,revision)
                self.assertEqual(publication.apply(self.store,self.manifest,review,policy.digest(review)),new_head)
            restored = self.root/'readback.db'; self.assertEqual(local_load(restored),new_head)
            with sqlite3.connect(restored) as conn:
                self.assertEqual(conn.execute('SELECT summary FROM lectures WHERE sub_id="1"').fetchone()[0],'新完整摘要')
                self.assertTrue(conn.execute('SELECT emailed_at FROM lectures WHERE sub_id="1"').fetchone()[0])
            self.assertTrue(self.store.exists('backup-'+revision+'.db.enc'))
            self.assertEqual(self.store.read('publication.enc')['status'],'published')

if __name__ == '__main__': unittest.main()

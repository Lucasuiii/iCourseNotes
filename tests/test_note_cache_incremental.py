"""Regression tests for incremental note cache sync and fast no-op skips."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import production_db
from scripts.local_history import annotation_sync, note_cache, title_sync
from scripts.local_history.storage import Store
from src.data import sharder
from src.data.crypto_box import encrypt
from src.data.database import Database


def _git(cwd: Path, *args: str) -> str:
    return subprocess.check_output(
        ['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', *args],
        cwd=cwd,
        text=True,
    ).strip()


class NoteCacheIncrementalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.key = 'incremental-sync-test-key-' + 'x' * 20
        self.remote_bare = self.root / 'remote.git'
        self.work = self.root / 'work'
        self.cache_dir = self.root / 'git-cache'
        self.store = Store(self.root / 'notes-cache', self.key)

        _git(self.root, 'init', '--bare', '-q', str(self.remote_bare))
        _git(self.root, 'clone', '-q', str(self.remote_bare), str(self.work))
        _git(self.work, 'checkout', '-q', '-b', 'data')

        self.db_path = self.root / 'source.db'
        db = Database(str(self.db_path))
        with closing(db.conn):
            db.upsert_course('10', '概率论', '')
            db.insert_lecture('101', '10', '第一讲', '2026-12-01')
            db.insert_lecture('102', '10', '第二讲', '2026-12-02')
            db.insert_lecture('103', '10', '第三讲', '2026-12-03')
            db.update_summary('101', 'Summary 101 v1', 'qwen')
            db.update_summary('102', 'Summary 102 v1', 'qwen')
            db.update_summary('103', 'Summary 103 v1', 'qwen')

    def _commit_db(self, message: str) -> str:
        sharder.replace_shards(str(self.db_path), str(self.work / 'data'), self.key)
        _git(self.work, 'add', '-A', 'data')
        _git(self.work, 'commit', '-q', '-m', message)
        _git(self.work, 'push', '-q', 'origin', 'data')
        return _git(self.work, 'rev-parse', 'HEAD')

    def _env_patch(self):
        return patch.dict(os.environ, {
            'DB_ENCRYPTION_KEY': self.key,
            'GITHUB_REPOSITORY': 'local/notes',
            'ICOURSE_GIT_CACHE_DIR': str(self.cache_dir),
            'GH_TOKEN': '',
        })

    def _run_sync(self):
        remote_url = self.remote_bare.as_uri()

        def data_rev_local(*, read=None):
            refs = production_db.command(['git', 'ls-remote', '--heads', remote_url, 'refs/heads/data']).decode().strip()
            return refs.split()[0] if refs else None

        cfg_env = {
            'GIT_CONFIG_COUNT': '1',
            'GIT_CONFIG_KEY_0': f'url.{remote_url}.insteadOf',
            'GIT_CONFIG_VALUE_0': 'https://github.com/local/notes.git',
        }
        with self._env_patch(), \
             patch.dict(os.environ, cfg_env), \
             patch.object(production_db, 'data_revision', side_effect=data_rev_local):
            return note_cache.sync(self.store)

    def test_unchanged_and_sidecar_only_commits_skip_decrypt_and_single_lecture_change_rewrites_one(self):
        rev1 = self._commit_db('Initial 3 lectures')

        # Initial sync writes all 3 lectures.
        res1 = self._run_sync()
        self.assertEqual(res1['revision'], rev1)
        self.assertEqual(res1['lectures'], 3)
        self.assertEqual(res1['written'], 3)
        self.assertFalse(res1['unchanged'])
        index1 = self.store.read('index.enc')
        files1 = {sid: note_cache.filename(index1, sid) for sid in ('101', '102', '103')}
        bytes1 = {sid: (self.store.root / fname).read_bytes() for sid, fname in files1.items()}

        # Sync again with no changes: skips decrypt and writes zero notes.
        with patch.object(sharder, 'reassemble_database', side_effect=AssertionError('must not decrypt')) as _:
            res2 = self._run_sync()
        self.assertTrue(res2['unchanged'])
        self.assertTrue(res2['skipped_decrypt'])
        self.assertEqual(res2['written'], 0)
        self.assertEqual(res2['reused'], 3)
        for sid, fname in files1.items():
            self.assertEqual((self.store.root / fname).read_bytes(), bytes1[sid])

        # Commit annotations & shared titles without touching `data/`:
        # commit SHA advances, but `data/` tree SHA is identical -> skips decrypt and rewrites zero notes!
        ann_path = self.work / annotation_sync.PATH
        ann_path.parent.mkdir(parents=True, exist_ok=True)
        ann_path.write_bytes(annotation_sync.encode({'schema': 1, 'updated_at': 10.0, 'items': {}}, self.key))
        titles_path = self.work / title_sync.PATH
        titles_path.parent.mkdir(parents=True, exist_ok=True)
        titles_path.write_bytes(encrypt(json.dumps({'schema': 1, 'items': {}}).encode(), self.key, aad=title_sync.PATH.encode()))
        _git(self.work, 'add', annotation_sync.PATH, title_sync.PATH)
        _git(self.work, 'commit', '-q', '-m', 'Update annotations and titles only')
        _git(self.work, 'push', '-q', 'origin', 'data')
        rev2 = _git(self.work, 'rev-parse', 'HEAD')
        self.assertNotEqual(rev2, rev1)

        with patch.object(sharder, 'reassemble_database', side_effect=AssertionError('must not decrypt on sidecar change')):
            res3 = self._run_sync()
        self.assertEqual(res3['revision'], rev2)
        self.assertTrue(res3['unchanged'])
        self.assertTrue(res3['skipped_decrypt'])
        self.assertEqual(res3['written'], 0)
        for sid, fname in files1.items():
            self.assertEqual((self.store.root / fname).read_bytes(), bytes1[sid])

        # Update ONLY lecture 102 in DB -> only 102 is rewritten; 101 and 103 keep exact files!
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("UPDATE lectures SET summary = 'Summary 102 v2' WHERE sub_id = '102'")
        rev3 = self._commit_db('Update lecture 102')

        res4 = self._run_sync()
        self.assertEqual(res4['revision'], rev3)
        self.assertFalse(res4['unchanged'])
        self.assertFalse(res4['skipped_decrypt'])
        self.assertEqual(res4['written'], 1)
        self.assertEqual(res4['reused'], 2)

        index4 = self.store.read('index.enc')
        self.assertEqual(note_cache.filename(index4, '101'), files1['101'])
        self.assertEqual(note_cache.filename(index4, '103'), files1['103'])
        self.assertNotEqual(note_cache.filename(index4, '102'), files1['102'])
        self.assertFalse((self.store.root / files1['102']).exists())
        self.assertEqual((self.store.root / files1['101']).read_bytes(), bytes1['101'])
        self.assertEqual((self.store.root / files1['103']).read_bytes(), bytes1['103'])
        self.assertEqual(note_cache.read_remote(self.store, '102')['summary'], 'Summary 102 v2')
        self.assertEqual(note_cache.read_remote(self.store, '101')['summary'], 'Summary 101 v1')

    def test_empty_or_corrupt_cache_files_are_detected_and_recovered(self):
        self._commit_db('Initial 3 lectures')
        res1 = self._run_sync()
        self.assertEqual(res1['lectures'], 3)
        index1 = self.store.read('index.enc')
        file_101 = self.store.root / note_cache.filename(index1, '101')
        file_102 = self.store.root / note_cache.filename(index1, '102')
        file_103 = self.store.root / note_cache.filename(index1, '103')

        # Case 1: Empty 0-byte lecture file must NOT be treated as up-to-date.
        file_102.write_bytes(b'')
        self.assertFalse(note_cache._cache_complete(self.store, index1))
        recovered_empty = self._run_sync()
        self.assertFalse(recovered_empty['unchanged'])
        self.assertFalse(recovered_empty['skipped_decrypt'])
        self.assertEqual(recovered_empty['written'], 1)
        self.assertEqual(recovered_empty['reused'], 2)
        self.assertEqual(note_cache.read_remote(self.store, '102')['summary'], 'Summary 102 v1')

        # Subsequent sync returns to fast no-op skip.
        fast_again = self._run_sync()
        self.assertTrue(fast_again['unchanged'])
        self.assertTrue(fast_again['skipped_decrypt'])

        # Case 2: Corrupted >=28-byte lecture ciphertext recovers only the corrupted lecture.
        index2 = self.store.read('index.enc')
        file_103 = self.store.root / note_cache.filename(index2, '103')
        file_103.write_bytes(b'corrupted-cipher-payload-' + b'z' * 32)
        self.assertFalse(note_cache._cache_complete(self.store, index2))
        recovered_corrupt = self._run_sync()
        self.assertFalse(recovered_corrupt['unchanged'])
        self.assertEqual(recovered_corrupt['written'], 1)
        self.assertEqual(recovered_corrupt['reused'], 2)
        self.assertEqual(note_cache.read_remote(self.store, '103')['summary'], 'Summary 103 v1')

        # Case 3: Empty / corrupted index.enc automatically recovers the full cache.
        (self.store.root / 'index.enc').write_bytes(b'')
        recovered_index = self._run_sync()
        self.assertFalse(recovered_index['unchanged'])
        self.assertEqual(recovered_index['lectures'], 3)
        self.assertEqual(note_cache.read_remote(self.store, '101')['summary'], 'Summary 101 v1')
        index3 = self.store.read('index.enc')
        self.assertTrue((self.store.root / note_cache.filename(index3, '101')).exists())
        self.assertFalse(file_101.exists())


if __name__ == '__main__':
    unittest.main()

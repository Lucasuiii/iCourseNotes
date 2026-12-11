"""Desktop replay scans must use a verified catalog for the current data revision."""
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts.local_history import scan_baseline
from src.data import crypto_box
from src.data.database import Database
from src.data.replay_catalog import INDEX_KEY, read_catalog
from src.data.sharder import INDEX_VERSION, load_index, shard_database


class ScanCatalogTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.cache = self.root / 'cache'
        self.destination = self.root / 'baseline.db'
        self.password = 'a' * 32
        env = patch.dict(os.environ, {'GITHUB_REPOSITORY': 'owner/notes',
                                     'DB_ENCRYPTION_KEY': self.password})
        env.start()
        self.addCleanup(env.stop)
        self.revision = 'a' * 40
        self.catalog = {'version': 1, 'subscriptions': {'subscribed_course_ids': '1'},
                        'lectures': [['2', '1', True, False]]}
        self.blob = self.encrypt_index(**{INDEX_KEY: self.catalog})

    def encrypt_index(self, **fields):
        return crypto_box.encrypt(json.dumps({'version': INDEX_VERSION, 'shards': [], **fields}).encode(),
                                  self.password)

    def load(self):
        return scan_baseline.load_scan_catalog(self.destination, self.cache)

    def make_db(self, path):
        db = Database(str(path))
        with closing(db.conn):
            db.upsert_course('1', 'Fixture course', '')
            db.insert_lecture('2', '1', 'Lesson', '2026-12-01')
            db.update_summary('2', 'fixture summary', 'fixture')
            db.write_meta('subscribed_course_ids', '1')

    def test_authenticated_catalog_skips_sqlite_and_fetches_only_on_a_new_revision(self):
        next_revision = 'b' * 40
        with patch.object(scan_baseline.production_db, 'data_revision',
                          side_effect=[self.revision, self.revision, next_revision]) as head, \
             patch.object(scan_baseline, '_fetch_index', return_value=self.blob) as index, \
             patch.object(scan_baseline.production_db, 'load_data_revision') as full:
            revision, catalog = self.load()
            self.assertEqual(revision, self.revision)
            self.assertEqual(catalog.subscriptions, self.catalog['subscriptions'])
            self.assertTrue(catalog.lectures['2'].has_summary)
            self.assertEqual(self.load(), (self.revision, catalog))
            self.assertEqual(self.load(), (next_revision, catalog))
        self.assertEqual(head.call_count, 3)
        self.assertEqual([call.args[1] for call in index.call_args_list], [self.revision, next_revision])
        full.assert_not_called()
        self.assertFalse(self.destination.exists())
        self.assertNotIn(b'subscribed_course_ids', (self.cache / 'catalog-v1.enc').read_bytes())

    def test_failed_fetch_or_ref_lookup_cannot_serve_the_previous_revision(self):
        with patch.object(scan_baseline.production_db, 'data_revision', return_value=self.revision), \
             patch.object(scan_baseline, '_fetch_index', return_value=self.blob):
            self.load()
        cache_file = self.cache / 'catalog-v1.enc'
        good = cache_file.read_bytes()

        def partial_write_then_fail(destination, revision, *, read):
            Path(destination).write_bytes(b'partial')
            raise subprocess.TimeoutExpired(['git', 'fetch'], 10)

        with patch.object(scan_baseline.production_db, 'data_revision', return_value='b' * 40), \
             patch.object(scan_baseline, '_fetch_index', return_value=b''), \
             patch.object(scan_baseline.production_db, 'load_data_revision', side_effect=partial_write_then_fail), \
             self.assertRaisesRegex(scan_baseline.ScanBaselineUnavailable, '下载'):
            self.load()
        self.assertFalse(self.destination.exists())
        self.assertEqual(list(self.root.glob('.scan-*')), [])
        self.assertEqual(cache_file.read_bytes(), good)

        with patch.object(scan_baseline.production_db, 'data_revision', side_effect=OSError), \
             patch.object(scan_baseline, '_fetch_index') as index, \
             self.assertRaisesRegex(scan_baseline.ScanBaselineUnavailable, '版本'):
            self.load()
        index.assert_not_called()

    def test_corrupt_or_other_repository_cache_is_reloaded(self):
        with patch.object(scan_baseline.production_db, 'data_revision', return_value=self.revision), \
             patch.object(scan_baseline, '_fetch_index', return_value=self.blob) as index:
            self.load()
            (self.cache / 'catalog-v1.enc').write_bytes(b'corrupt')
            self.load()
            with patch.dict(os.environ, {'GITHUB_REPOSITORY': 'other/notes'}):
                self.load()
        self.assertEqual(index.call_count, 3)

    def test_tampered_or_malformed_authenticated_catalog_cannot_be_used(self):
        bad_tag = self.blob[:-1] + bytes([self.blob[-1] ^ 1])
        malformed = self.encrypt_index(**{INDEX_KEY: {**self.catalog, 'lectures': [['2', '1', 1, False]]}})
        for blob in (bad_tag, malformed):
            with self.subTest(blob=blob[:8]), \
                 patch.object(scan_baseline.production_db, 'data_revision', return_value=self.revision), \
                 patch.object(scan_baseline, '_fetch_index', return_value=blob), \
                 patch.object(scan_baseline.production_db, 'load_data_revision') as full, \
                 self.assertRaisesRegex(scan_baseline.ScanBaselineUnavailable, '验证失败'):
                self.load()
            full.assert_not_called()
            self.assertFalse((self.cache / 'catalog-v1.enc').exists())

    @unittest.skipUnless(shutil.which('git'), 'Git is required for the data-branch fixture')
    def test_legacy_index_falls_back_to_real_git_once_and_matches_the_published_catalog(self):
        repo = self.root / 'upstream'
        repo.mkdir()
        source = self.root / 'upstream.db'
        self.make_db(source)
        with closing(sqlite3.connect(source)) as conn, conn:
            conn.execute("UPDATE lectures SET deleted_at='2026-12-02' WHERE sub_id='2'")
            conn.execute("INSERT INTO lectures(sub_id,course_id,summary) VALUES ('3','1','')")
            conn.execute("INSERT INTO meta VALUES ('course_ids','[1]'), ('private','must not be included')")
        index = shard_database(source, repo / 'data', self.password)
        with closing(sqlite3.connect(source)) as conn:
            self.assertEqual(index[INDEX_KEY], read_catalog(conn))
        self.assertEqual(index[INDEX_KEY]['lectures'], [['2', '1', True, True], ['3', '1', False, False]])
        index_path = repo / 'data' / 'icourse-index.enc'
        self.assertEqual(load_index(index_path, self.password), index)
        modern_blob = index_path.read_bytes()
        index.pop(INDEX_KEY)
        legacy_blob = crypto_box.encrypt(json.dumps(index).encode(), self.password)
        index_path.write_bytes(legacy_blob)

        git = ['git', '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid']
        for args in (['init', '-q', '-b', 'data'], ['add', 'data'], ['commit', '-qm', 'fixture']):
            subprocess.run(git + args, cwd=repo, check=True, capture_output=True, timeout=10)
        revision = subprocess.check_output(git + ['rev-parse', 'HEAD'], cwd=repo, text=True).strip()
        auth = dict(os.environ, GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0=f'url.{repo.as_uri()}.insteadOf',
                    GIT_CONFIG_VALUE_0='https://github.com/owner/notes.git')
        with patch.object(scan_baseline.production_db, 'auth_env', return_value=auth), \
             patch.object(scan_baseline, '_fetch_index', return_value=legacy_blob), \
             patch.object(scan_baseline.production_db, 'command',
                          wraps=scan_baseline.production_db.command) as command:
            first = self.load()
            self.assertEqual(first[0], revision)
            self.assertTrue(self.destination.exists())
            self.destination.unlink()
            self.assertEqual(self.load(), first)
            self.assertFalse(self.destination.exists())
        operations = [call.args[0][1] for call in command.call_args_list]
        self.assertEqual(operations.count('ls-remote'), 2)
        self.assertEqual(operations.count('fetch'), 1)
        with patch.object(scan_baseline.production_db, 'data_revision', return_value=self.revision), \
             patch.object(scan_baseline, '_fetch_index', return_value=modern_blob):
            self.assertEqual(self.load()[1], first[1])

    def test_missing_branch_uses_an_empty_database_without_caching_it(self):
        with patch.object(scan_baseline.production_db, 'data_revision', return_value=None), \
             patch.object(scan_baseline, '_fetch_index') as index:
            revision, catalog = self.load()
        self.assertIsNone(revision)
        self.assertEqual((catalog.subscriptions, catalog.lectures), ({}, {}))
        self.assertFalse((self.cache / 'catalog-v1.enc').exists())
        index.assert_not_called()

    def test_requests_raw_index_at_the_exact_commit(self):
        with patch.object(scan_baseline.requests, 'get') as get:
            response = get.return_value.__enter__.return_value
            response.status_code = 200
            response.iter_content.return_value = [self.blob[:20], self.blob[20:]]
            self.assertEqual(scan_baseline._fetch_index('owner/notes', self.revision,
                                                       scan_baseline.ScanReadBudget(10)), self.blob)
        self.assertEqual(get.call_args.args, ('https://api.github.com/repos/owner/notes/contents/data/icourse-index.enc',))
        self.assertEqual(get.call_args.kwargs['params'], {'ref': self.revision})
        self.assertFalse(get.call_args.kwargs['allow_redirects'])

    def test_network_budget_stops_retries_after_its_deadline(self):
        timeout = subprocess.TimeoutExpired(['git', 'ls-remote'], 3)
        with patch.object(scan_baseline.time, 'monotonic', side_effect=[0, 0, 3]), \
             patch.object(scan_baseline.production_db, 'command', side_effect=timeout) as command, \
             patch.object(scan_baseline.time, 'sleep') as sleep, \
             self.assertRaises(subprocess.TimeoutExpired):
            scan_baseline.ScanReadBudget(3).read(['git', 'ls-remote'])
        self.assertEqual(command.call_args.kwargs['timeout'], 3)
        sleep.assert_not_called()

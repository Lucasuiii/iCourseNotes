"""Authenticated publication and legacy reader interoperability."""
import base64
import os
from contextlib import closing
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from src.data import crypto_box, sharder
from src.data.database import Database


ROOT = Path(__file__).resolve().parents[1]
KEY = 'synthetic-publication-key-' * 2
PLAINTEXT = b'{"fixture":"authenticated"}'


class EncryptionTests(unittest.TestCase):
    def test_ciphertext_has_random_salt_and_rejects_corruption(self):
        blob = crypto_box.encrypt(PLAINTEXT, KEY)
        second = crypto_box.encrypt(PLAINTEXT, KEY)
        self.assertNotEqual(blob[8:24], second[8:24])
        self.assertNotEqual(blob[24:36], second[24:36])
        self.assertEqual(crypto_box.decrypt(blob, KEY), PLAINTEXT)
        for offset in (0, 8, 24, 36, len(blob) - 1):
            tampered = bytearray(blob)
            tampered[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                crypto_box.decrypt(bytes(tampered), KEY)
        with self.assertRaises(ValueError):
            crypto_box.decrypt(blob, KEY + 'wrong')

    @staticmethod
    def _cbc(plaintext):
        return subprocess.run(
            ['openssl', 'enc', '-aes-256-cbc', '-pbkdf2', '-iter', '100000', '-pass', 'pass:' + KEY],
            input=plaintext, stdout=subprocess.PIPE, check=True, timeout=15,
        ).stdout

    @unittest.skipUnless(shutil.which('openssl') and shutil.which('node'), 'OpenSSL and Node.js required')
    def test_legacy_cbc_and_python_to_browser_gcm(self):
        legacy = self._cbc(PLAINTEXT)
        self.assertEqual(crypto_box.decrypt(legacy, KEY), PLAINTEXT)
        with self.assertRaises(ValueError):
            crypto_box.decrypt(legacy, KEY, require_authenticated=True)
        script = r"""
const { webcrypto } = require("node:crypto");
const { readFileSync } = require("node:fs");
const { runInThisContext } = require("node:vm");
global.window = { crypto: webcrypto };
runInThisContext(readFileSync("frontend/js/crypto.js", "utf8"));
Promise.all(process.argv.slice(2).map(blob => window.ICS.crypto.decrypt(Buffer.from(blob, "base64"), process.argv[1])))
  .then(plaintexts => plaintexts.forEach(p => console.log(Buffer.from(p).toString())))
  .catch(error => { console.error(error); process.exitCode = 1; });
"""
        blobs = [crypto_box.encrypt(PLAINTEXT, KEY), legacy]
        result = subprocess.run(
            ['node', '-e', script, KEY, *(base64.b64encode(blob).decode() for blob in blobs)],
            cwd=ROOT, capture_output=True, check=True, timeout=15,
        )
        self.assertEqual(result.stdout.splitlines(), [PLAINTEXT, PLAINTEXT])

    def test_index_rejects_valid_shard_from_another_publication(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = Database(str(root / 'source.db'))
            with closing(db.conn):
                db.upsert_course('10', 'Test', '')
                db.insert_lecture('2', '10', 'Lecture', '2026-10-01')
            sharder.shard_database(root / 'source.db', root / 'first', KEY)
            sharder.shard_database(root / 'source.db', root / 'second', KEY)
            index = sharder.load_index(root / 'first' / 'icourse-index.enc', KEY)
            shards = root / 'first' / 'shards'
            sharder.reassemble_database(index, shards, root / 'good.db', KEY)
            name = index['shards'][0]['name']
            shutil.copyfile(root / 'second' / 'shards' / name, shards / name)
            with self.assertRaisesRegex(ValueError, 'index digest'):
                sharder.reassemble_database(index, shards, root / 'bad.db', KEY)
            with self.assertRaisesRegex(ValueError, 'index digest'):
                sharder.replace_shards(root / 'source.db', root / 'first', KEY)
            self.assertEqual(sharder.load_index(root / 'first/icourse-index.enc', KEY), index)


    def test_incremental_publication_preserves_unmodified_ciphertext_and_noop_index(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'SUBSCRIBED_COURSE_IDS': '10'}):
            root = Path(tmp)
            source = root / 'source.db'
            db = Database(str(source))
            with closing(db.conn):
                for cid, sid in [('10', '1'), ('20', '2')]:
                    db.upsert_course(cid, 'Course ' + cid, '')
                    db.insert_lecture(sid, cid, 'Lesson', '2026-10-01')
                    db.update_summary(sid, 'Initial summary', 'fixture')
            first = root / 'first'
            initial = sharder.shard_database(source, first, KEY)
            # Exercise a publication based on a reassembled data branch, not the original SQLite file.
            restored = root / 'restored.db'
            sharder.reassemble_database(initial, first / 'shards', restored, KEY)
            self.assertEqual(sharder.shard_database(restored, root / 'noop', KEY, previous_dir=first), initial)
            self.assertEqual((first / 'icourse-index.enc').read_bytes(),
                             (root / 'noop/icourse-index.enc').read_bytes())
            db = Database(str(restored))
            with closing(db.conn):
                db.update_summary('1', 'Replacement summary', 'fixture')
            updated = sharder.replace_shards(restored, first, KEY)
            old_entries = {entry['bin']: entry for entry in initial['shards']}
            new_entries = {entry['bin']: entry for entry in updated['shards']}
            self.assertEqual(new_entries['cold'], old_entries['cold'])
            self.assertEqual(new_entries['meta'], old_entries['meta'])
            self.assertNotEqual(new_entries['hot']['sha256'], old_entries['hot']['sha256'])


    @unittest.skipUnless(shutil.which('openssl'), 'OpenSSL is required')
    def test_legacy_shards_round_trip_then_migrate_to_authenticated_format(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'source.db'
            db = Database(str(source))
            with closing(db.conn):
                db.upsert_course('10', 'Legacy course', '')
                db.insert_lecture('1', '10', 'Lesson', '2026-10-01')
                db.update_summary('1', 'Legacy summary', 'fixture')
            data = root / 'data'
            legacy = sharder.shard_database(source, data, KEY)
            legacy['version'] = 4
            for item in legacy['shards']:
                path = data / 'shards' / item['name']
                blob = self._cbc(crypto_box.decrypt(path.read_bytes(), KEY))
                path.write_bytes(blob)
                item.update(sha256=hashlib.sha256(blob).hexdigest(), size=len(blob))
            index = data / 'icourse-index.enc'
            index.write_bytes(self._cbc(json.dumps(legacy).encode()))
            restored = root / 'restored.db'
            sharder.reassemble_database(sharder.load_index(index, KEY), data / 'shards', restored, KEY)
            migrated = sharder.replace_shards(restored, data, KEY)
            self.assertTrue(index.read_bytes().startswith(crypto_box.GCM_MAGIC))
            self.assertTrue(all(path.read_bytes().startswith(crypto_box.GCM_MAGIC)
                                for path in (data / 'shards').iterdir()))
            final_db = root / 'final.db'
            sharder.reassemble_database(migrated, data / 'shards', final_db, KEY)
            with closing(Database(str(final_db)).conn) as conn:
                self.assertEqual(conn.execute("SELECT summary FROM lectures WHERE sub_id='1'").fetchone()[0],
                                 'Legacy summary')

    def test_hot_courses_are_isolated_and_split_legacy_packed_hot_shard(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'SUBSCRIBED_COURSE_IDS': '10,20'}):
            root = Path(tmp)
            source = root / 'source.db'
            db = Database(str(source))
            with closing(db.conn):
                for cid, sid in [('10', '1'), ('20', '2')]:
                    db.upsert_course(cid, 'Course ' + cid, '')
                    db.insert_lecture(sid, cid, 'Lesson', '2026-10-01')
                    db.update_summary(sid, 'Initial summary', 'fixture')
                # Simulate a legacy multi-course hot shard from HOT_MAX_COURSES=10.
                db.conn.execute(
                    "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                    (sharder.META_KEY_PSA, json.dumps({'hot': {'10': 0, '20': 0}, 'cold': {}})),
                )
                db.conn.commit()
            first = root / 'first'
            initial = sharder.shard_database(source, first, KEY)
            hot_entries = [e for e in initial['shards'] if e['bin'] == 'hot']
            self.assertEqual(len(hot_entries), 2)
            restored = root / 'restored.db'
            sharder.reassemble_database(initial, first / 'shards', restored, KEY)
            with closing(Database(str(restored)).conn) as conn:
                conn.execute("UPDATE lectures SET summary='Updated 10' WHERE sub_id='1'")
                conn.commit()
            updated = sharder.replace_shards(restored, first, KEY)
            old_hot = {tuple(e['course_ids']): e for e in initial['shards'] if e['bin'] == 'hot'}
            new_hot = {tuple(e['course_ids']): e for e in updated['shards'] if e['bin'] == 'hot'}
            self.assertEqual(new_hot[('20',)], old_hot[('20',)])
            self.assertNotEqual(new_hot[('10',)]['sha256'], old_hot[('10',)]['sha256'])

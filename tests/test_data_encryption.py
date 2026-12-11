"""Authenticated publication and legacy reader interoperability."""
import base64
from contextlib import closing
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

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

    @unittest.skipUnless(shutil.which('openssl') and shutil.which('node'), 'OpenSSL and Node.js required')
    def test_legacy_cbc_and_python_to_browser_gcm(self):
        legacy = subprocess.run(
            ['openssl', 'enc', '-aes-256-cbc', '-pbkdf2', '-iter', '100000', '-pass', 'pass:' + KEY],
            input=PLAINTEXT, stdout=subprocess.PIPE, check=True, timeout=15,
        ).stdout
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

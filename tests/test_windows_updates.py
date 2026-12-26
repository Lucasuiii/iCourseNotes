"""Exercise the Windows updater offline. No real installer or signing key is used."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from windows_app import updates


class UpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.key = Ed25519PrivateKey.generate()
        self.version = '2.10.0'
        self.name = updates.installer(self.version)
        self.path = self.cache / self.name
        self.body = b'fake installer'
        digest = hashlib.sha256(self.body).hexdigest()
        sums = f'{digest}  {self.name}\n'.encode()
        self.files = {self.name: self.body, 'SHA256SUMS.txt': sums,
                      'SHA256SUMS.sig': self.key.sign(sums)}
        self.release = dict(tag_name=updates.TAG + self.version, draft=False, prerelease=False,
                            assets=[dict(name=self.name, size=len(self.body), digest='sha256:' + digest,
                                         browser_download_url='https://invalid.example/file'),
                                    dict(name='SHA256SUMS.txt'), dict(name='SHA256SUMS.sig')])
        self.downloads = []
        self.enterContext(patch.object(updates, 'chunks', self.chunks))
        self.launch = self.enterContext(patch.object(updates, 'launch'))

    def chunks(self, url, limit):
        if url == updates.FEED:
            yield json.dumps([self.release]).encode()
            return
        self.assertTrue(url.startswith('https://github.com/Lucasuiii/iCourseNotes/releases/download/windows-app-v2.10.0/'))
        name = url.rsplit('/', 1)[1]
        self.downloads.append(name)
        yield self.files[name]

    def call(self, action, version='2.10.0'):
        return updates.update(action, '2.9.0', version, self.key.public_key(), self.cache)

    def test_only_new_stable_windows_release(self):
        self.assertIsNone(updates.latest([self.release], self.version))
        for change in [dict(draft=True), dict(prerelease=True), dict(tag_name='macos-app-v2.10.0'),
                       dict(tag_name='windows-app-v2.10.0/../file'), dict(assets=[])]:
            self.assertIsNone(updates.latest([self.release | change], '2.9.0'))

    def test_signed_cache_reuse_only_launches_after_confirmation(self):
        old = self.cache / updates.installer('2.8.1')
        old.touch()
        self.assertFalse(self.call('check')['downloaded'])
        self.assertTrue(self.call('download')['downloaded'])
        self.assertFalse(old.exists())
        self.assertTrue(self.call('download')['downloaded'])
        self.assertEqual(self.downloads.count(self.name), 1)
        self.launch.assert_not_called()
        self.assertTrue(self.call('install')['launched'])
        self.launch.assert_called_once()

    def test_tampered_cache_and_stale_version_cannot_launch(self):
        self.call('download')
        with self.assertRaises(updates.UpdateError):
            self.call('install', '2.9.1')
        self.path.write_bytes(b'x' * len(self.body))
        with self.assertRaises(updates.UpdateError):
            self.call('install')
        self.launch.assert_not_called()

    def test_bad_download_preserves_previous_file(self):
        self.path.write_bytes(b'original')
        self.files[self.name] = b'x' * len(self.body)
        with self.assertRaises(updates.UpdateError):
            self.call('download')
        self.assertEqual(self.path.read_bytes(), b'original')
        self.assertEqual(list(self.cache.iterdir()), [self.path])

    def test_unsigned_and_tampered_manifest(self):
        self.files['SHA256SUMS.txt'] += b'changed'
        with self.assertRaises(updates.UpdateError):
            self.call('download')
        self.release['assets'].pop()
        self.assertFalse(self.call('check')['verified'])
        with self.assertRaises(updates.UpdateError):
            self.call('download')
        self.assertNotIn(self.name, self.downloads)

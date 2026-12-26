"""Offline local-entry checks: synthetic history, fake ASR and temporary Git only."""
import os
import unittest
from unittest.mock import MagicMock, patch

from scripts import local_history_refresh as entry
from scripts.local_history.storage import Store, atomic
from scripts.local_history import runtime
from local_history_fixtures import LocalHistoryTestBase


class LocalHistoryTests(LocalHistoryTestBase):
    def test_encrypted_atomic_checkpoints_and_wrong_key(self):
        self.store.save('test.enc', {'secret': 'lecture text'})
        self.assertNotIn(b'lecture text', (self.store.root/'test.enc').read_bytes())
        self.assertEqual(self.store.read('test.enc')['secret'], 'lecture text')
        with self.assertRaises(Exception):
            Store(self.store.root, 'x'*64).read('test.enc')
        self.assertEqual((self.store.root/'test.enc').stat().st_mode & 0o777, 0o600)

    def test_process_lock_rejects_second_writer(self):
        with self.store.lock():
            with self.assertRaises(RuntimeError):
                with Store(self.store.root, 'k'*64).lock():
                    self.fail('second lock succeeded')

    def test_status_can_read_while_run_holds_the_writer_lock(self):
        with self.store.lock(), patch.object(entry,'REPO',self.root), \
             patch.dict(os.environ, DB_ENCRYPTION_KEY='k'*64, GITHUB_REPOSITORY=self.manifest['repository']):
            self.assertEqual(entry.main(['--run-dir',str(self.store.root),'status']),0)

    def test_mac_credentials_are_scoped_and_override_legacy_files(self):
        path = self.root/'secrets.env'
        atomic(path, b'STUID=old\nUISPSW=old\nUIS_OTP_SECRET=old\nDEEPSEEK_API_KEY=file\nCOURSE_IDS=42\n')
        with patch.dict(os.environ, STUID='new', UISPSW='new', UIS_OTP_SECRET='',
                        ICOURSE_MAC_CREDENTIALS='STUID,UISPSW,UIS_OTP_SECRET,COURSE_IDS',
                        COURSE_IDS='other', DEEPSEEK_API_KEY='unrelated'):
            entry.load_env(path)
            self.assertEqual(os.environ['STUID'], 'new')
            self.assertEqual(os.environ['UISPSW'], 'new')
            self.assertEqual(os.environ['UIS_OTP_SECRET'], '')
            self.assertEqual(os.environ['COURSE_IDS'], '42')
            self.assertEqual(os.environ['DEEPSEEK_API_KEY'], 'file')
            os.environ.update(ICOURSE_MAC_CREDENTIALS='DEEPSEEK_API_KEY', DEEPSEEK_API_KEY='new')
            entry.load_env(path)
            self.assertEqual(os.environ['STUID'], 'old')
            self.assertEqual(os.environ['DEEPSEEK_API_KEY'], 'new')

    def test_literal_env_never_executes_shell(self):
        path = self.root/'secrets.env'
        atomic(path, b'LOCAL_TEST_VALUE=$(touch /tmp/do-not-run-local-test)\n')
        with patch.dict(os.environ):
            entry.load_env(path)
            self.assertEqual(os.environ['LOCAL_TEST_VALUE'], '$(touch /tmp/do-not-run-local-test)')
        path.chmod(0o644)
        with self.assertRaises(ValueError): entry.load_env(path)

    def test_local_access_auto_uses_direct_only_after_precredential_probe(self):
        for error,expected in ((None,'direct'),(TimeoutError('test'),'webvpn')):
            probe=MagicMock();probe.probe_login_service.side_effect=error
            with patch('src.api.webvpn.WebVPNSession',return_value=probe) as factory:
                self.assertEqual(runtime.choose_access_mode('auto'),expected)
                factory.assert_called_once_with(access_mode='direct')
                probe.session.close.assert_called_once()
                probe.login.assert_not_called();probe.authenticate_icourse.assert_not_called()

    def test_complete_selection_honors_subscription_exclusions_and_limit(self):
        from src.runtime import config
        with patch.object(config, 'COURSE_SESSION_RULES', {}), patch.object(config, 'COURSE_SESSION_EXCLUSIONS', {}):
            selected, _ = entry.select_targets(self.remote, 'a'*40, ['10'], 1)
            self.assertEqual([t['sub_id'] for t in selected], ['1'])
            with patch.object(config, 'COURSE_SESSION_EXCLUSIONS', {'10': None}), self.assertRaises(ValueError):
                entry.select_targets(self.remote, 'a'*40, ['10'])
        with self.assertRaises(ValueError): entry.select_targets(self.remote, 'a'*40, [])

    def test_explicit_lecture_selection_never_substitutes_another_lesson(self):
        with patch('src.runtime.config.COURSE_SESSION_RULES',{}),patch('src.runtime.config.COURSE_SESSION_EXCLUSIONS',{}):
            targets,_=entry.select_targets(self.remote,'a'*40,['10'],lecture_ids=['2'])
            self.assertEqual([t['sub_id'] for t in targets],['2'])
            with self.assertRaises(ValueError):entry.select_targets(self.remote,'a'*40,['10'],lecture_ids=['404'])
            with self.assertRaises(ValueError):entry.select_targets(self.remote,'a'*40,['10'],limit=1,lecture_ids=['1','2'])

if __name__ == '__main__': unittest.main()

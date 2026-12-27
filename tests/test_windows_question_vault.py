"""Synthetic unit tests for windows_app.question_vault."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from windows_app import question_vault
from windows_app.question_vault import MAGIC, QuestionVault, QuestionVaultError
from windows_app.settings import Settings


def _make_thread(
    thread_id: str = 't-1',
    *,
    note_id: str = 'n-1',
    title: str = '新对话',
    updated: int = 1760000000000,
    draft: str = '',
    sources: list | None = None,
    turns: list | None = None,
    context_id: str | None = None,
    scope: str = 'library',
    extras: list | None = None,
    transcript: bool = False,
    annotations: bool = False,
    figures: bool = False,
    web: bool = False,
    archived: bool = False,
    explicitly_created: bool = False,
) -> dict:
    return {
        'id': thread_id,
        'noteID': note_id,
        'title': title,
        'updated': updated,
        'archived': archived,
        'explicitlyCreated': explicitly_created,
        'draft': draft,
        'sources': [] if sources is None else sources,
        'turns': [] if turns is None else turns,
        'contextID': context_id,
        'scope': scope,
        'extras': [] if extras is None else extras,
        'transcript': transcript,
        'annotations': annotations,
        'figures': figures,
        'web': web,
    }


class QuestionVaultTests(unittest.TestCase):
    def test_empty_workspace_load_and_blank_save_do_not_create_files(self) -> None:
        with TemporaryDirectory() as tmp:
            ws = Path(tmp) / 'ws'
            vault = QuestionVault(ws)
            self.assertEqual(vault.load(), [])
            vault.save([
                _make_thread('blank-1', draft=''),
                _make_thread('blank-2', draft='   \n\t\u3000 '),
                _make_thread('blank-3', context_id='n-1', archived=True, explicitly_created=True),
            ])
            self.assertFalse(ws.exists())

    def test_round_trip_encrypts_history_and_filters_empty_drafts(self) -> None:
        with TemporaryDirectory() as tmp:
            ws = Path(tmp) / 'ws'
            thread = _make_thread(
                't-keep',
                title='特征值讨论',
                draft='下一问',
                sources=[{
                    'id': 's-1',
                    'noteID': 'n-1',
                    'title': '第一讲',
                    'quote': '合成摘录文本',
                    'heading': '定义',
                    'anchor': 'sec-1',
                }],
                turns=[{
                    'id': 'turn-1',
                    'question': '什么是特征值？',
                    'sources': [],
                    'model': 'Synth',
                    'answer': '合成回答内容。',
                    'tools': [],
                    'activity': None,
                    'reasoning': None,
                    'references': [],
                    'favorite': True,
                    'error': None,
                    'origin': 'n-1',
                }],
                scope='note',
                figures=True,
            )
            thread['nativeSession'] = 'synthetic-session-checkpoint'
            blank = _make_thread('t-drop', draft='  \n  ')
            vault = QuestionVault(ws)
            vault.save([blank, thread])

            blob = vault.path.read_bytes()
            self.assertTrue(blob.startswith(MAGIC))
            self.assertNotIn(b'synthetic-session-checkpoint', blob)
            self.assertNotIn('什么是特征值'.encode('utf-8'), blob)
            self.assertNotIn('合成回答内容'.encode('utf-8'), blob)
            self.assertNotIn('特征值讨论'.encode('utf-8'), blob)
            self.assertEqual(list(vault.directory.glob('.checkpoint-*')), [])

            loaded = QuestionVault(ws).load()
            self.assertEqual(loaded, [thread])

    def test_has_content_matches_swift_semantics(self) -> None:
        self.assertFalse(question_vault.has_content(_make_thread('e0')))
        self.assertFalse(question_vault.has_content(_make_thread('e1', draft=' \t\n ')))
        self.assertFalse(question_vault.has_content(_make_thread('e2', context_id='n-1')))
        self.assertFalse(question_vault.has_content(_make_thread('e3', archived=True, explicitly_created=True)))
        self.assertTrue(question_vault.has_content(_make_thread('k1', draft='x')))
        self.assertTrue(question_vault.has_content(_make_thread('k2', title='标题')))
        self.assertTrue(question_vault.has_content(_make_thread('k3', context_id='n-2')))
        self.assertTrue(question_vault.has_content(_make_thread('k4', extras=['n-2'])))
        self.assertTrue(question_vault.has_content(_make_thread('k5', scope='course')))
        self.assertTrue(question_vault.has_content(_make_thread('k6', transcript=True)))
        self.assertTrue(question_vault.has_content(_make_thread('k7', annotations=True)))
        self.assertTrue(question_vault.has_content(_make_thread('k8', figures=True)))
        self.assertTrue(question_vault.has_content(_make_thread('k9', web=True)))

    def test_decryption_failure_preserves_original_file(self) -> None:
        with TemporaryDirectory() as tmp:
            ws = Path(tmp) / 'ws'
            vault = QuestionVault(ws)
            vault.save([_make_thread('t-1', draft='原始合成草稿')])
            original = vault.path.read_bytes()

            tampered = bytearray(original)
            tampered[-1] ^= 0x01
            vault.path.write_bytes(bytes(tampered))

            with self.assertRaises(QuestionVaultError):
                QuestionVault(ws).load()
            self.assertEqual(vault.path.read_bytes(), bytes(tampered))

            with self.assertRaises(QuestionVaultError):
                QuestionVault(ws).save([_make_thread('t-2', draft='覆盖尝试')])
            self.assertEqual(vault.path.read_bytes(), bytes(tampered))

            garbage = b'not-a-valid-vault-file'
            vault.path.write_bytes(garbage)
            with self.assertRaises(QuestionVaultError):
                QuestionVault(ws).load()
            self.assertEqual(vault.path.read_bytes(), garbage)

    def test_missing_or_corrupt_settings_key_preserves_history(self) -> None:
        with TemporaryDirectory() as tmp:
            ws = Path(tmp) / 'ws'
            vault = QuestionVault(ws)
            vault.save([_make_thread('t-1', draft='保密合成问题')])
            history_bytes = vault.path.read_bytes()

            settings_path = ws / 'settings.private'
            settings_path.unlink()
            with self.assertRaises(QuestionVaultError):
                QuestionVault(ws).load()
            self.assertFalse(settings_path.exists())
            self.assertEqual(vault.path.read_bytes(), history_bytes)

            settings_path.write_bytes(b'corrupted-settings')
            with self.assertRaises(QuestionVaultError):
                QuestionVault(ws).load()
            self.assertEqual(settings_path.read_bytes(), b'corrupted-settings')
            self.assertEqual(vault.path.read_bytes(), history_bytes)

    def test_cross_vault_unreadable_even_with_copied_settings(self) -> None:
        with TemporaryDirectory() as tmp:
            ws_a = Path(tmp) / 'ws-a'
            ws_b = Path(tmp) / 'ws-b'
            vault_a = QuestionVault(ws_a)
            vault_a.save([_make_thread('t-a', draft='来自库A的问题')])

            # Copy only the encrypted history file into workspace B.
            vault_b = QuestionVault(ws_b)
            vault_b.directory.mkdir(parents=True)
            shutil.copy2(vault_a.path, vault_b.path)
            Settings(ws_b)
            copied = vault_b.path.read_bytes()
            with self.assertRaises(QuestionVaultError):
                QuestionVault(ws_b).load()
            self.assertEqual(vault_b.path.read_bytes(), copied)

            # Copy settings.private as well; workspace identity binding still blocks reading.
            shutil.copy2(ws_a / 'settings.private', ws_b / 'settings.private')
            with self.assertRaises(QuestionVaultError):
                QuestionVault(ws_b).load()
            self.assertEqual(vault_b.path.read_bytes(), copied)

    def test_dpapi_protects_workspace_key_and_rejects_wrong_user(self) -> None:
        prefix = b'DPAPI-SYNTH:'

        def fake_protect(raw, desc, entropy, reserved, prompt, flags):
            assert desc == 'iCourseNotes'
            assert flags == 1
            return prefix + raw[::-1]

        def fake_unprotect(blob, entropy, reserved, prompt, flags):
            assert flags == 1
            if not blob.startswith(prefix):
                raise RuntimeError('DPAPI decrypt failed')
            return ('iCourseNotes', blob[len(prefix):][::-1])

        fake_win32crypt = SimpleNamespace(
            CryptProtectData=fake_protect,
            CryptUnprotectData=fake_unprotect,
        )

        fake_nt_os = SimpleNamespace(name='nt', link=os.link)

        with TemporaryDirectory() as tmp:
            ws = Path(tmp) / 'ws-dpapi'
            thread = _make_thread('t-dpapi', draft='DPAPI合成测试')
            with patch.dict(sys.modules, {'win32crypt': fake_win32crypt}), \
                 patch('windows_app.settings.os', fake_nt_os):
                vault = QuestionVault(ws)
                vault.save([thread])
                settings_blob = (ws / 'settings.private').read_bytes()
                self.assertTrue(settings_blob.startswith(prefix))
                self.assertNotIn(b'local_key', settings_blob)
                self.assertEqual(QuestionVault(ws).load(), [thread])

                history_blob = vault.path.read_bytes()

                def wrong_user_unprotect(*_args):
                    raise RuntimeError('wrong windows user')

                wrong_win32crypt = SimpleNamespace(
                    CryptProtectData=fake_protect,
                    CryptUnprotectData=wrong_user_unprotect,
                )
                with patch.dict(sys.modules, {'win32crypt': wrong_win32crypt}):
                    with self.assertRaises(QuestionVaultError):
                        QuestionVault(ws).load()
                self.assertEqual(vault.path.read_bytes(), history_blob)

    def test_atomic_save_failure_keeps_previous_history(self) -> None:
        with TemporaryDirectory() as tmp:
            ws = Path(tmp) / 'ws'
            vault = QuestionVault(ws)
            first = _make_thread('t-1', draft='第一版')
            second = _make_thread('t-2', draft='第二版')
            vault.save([first])
            before = vault.path.read_bytes()

            with patch('src.runtime.files.os.replace', side_effect=OSError('disk full')):
                with self.assertRaises(QuestionVaultError):
                    vault.save([second])

            self.assertEqual(vault.path.read_bytes(), before)
            self.assertEqual(list(vault.directory.glob('.checkpoint-*')), [])
            self.assertEqual(vault.load(), [first])

            # Instance remains usable after failed save.
            vault.save([second])
            self.assertEqual(QuestionVault(ws).load(), [second])

    def test_stale_writer_conflict_does_not_overwrite(self) -> None:
        with TemporaryDirectory() as tmp:
            ws = Path(tmp) / 'ws'
            v1 = QuestionVault(ws)
            v1.save([_make_thread('t-1', draft='初始内容')])

            v2 = QuestionVault(ws)
            v2.save([_make_thread('t-2', draft='另一窗口更新')])

            with self.assertRaises(QuestionVaultError):
                v1.save([_make_thread('t-3', draft='过期覆盖')])
            self.assertEqual([t['id'] for t in QuestionVault(ws).load()], ['t-2'])

    def test_delete_all_threads_persists_empty_list_on_existing_vault(self) -> None:
        with TemporaryDirectory() as tmp:
            ws = Path(tmp) / 'ws'
            vault = QuestionVault(ws)
            vault.save([_make_thread('t-1', draft='临时草稿')])
            self.assertTrue(vault.path.is_file())
            vault.save([])
            self.assertEqual(QuestionVault(ws).load(), [])

    def test_invalid_schema_and_filters_on_load(self) -> None:
        with TemporaryDirectory() as tmp:
            ws = Path(tmp) / 'ws'
            vault = QuestionVault(ws)
            with self.assertRaises(QuestionVaultError):
                vault.save('not-a-list')  # type: ignore[arg-type]
            with self.assertRaises(QuestionVaultError):
                vault.save([_make_thread(123)])  # type: ignore[arg-type]
            with self.assertRaises(QuestionVaultError):
                vault.save([_make_thread('t-1', draft='ok', updated=True)])  # type: ignore[arg-type]

            # Craft a validly encrypted payload containing a blank draft and verify load filters it.
            settings = Settings(ws)
            key = question_vault._derive_key(settings.load()['local_key'], question_vault._workspace_identity(ws))
            ws_id = question_vault._workspace_identity(ws)
            nonce = os.urandom(question_vault.NONCE_BYTES)
            raw = json.dumps([
                _make_thread('blank', draft='   '),
                _make_thread('kept', draft='保留'),
            ], ensure_ascii=False).encode('utf-8')
            ciphertext = AESGCM(key).encrypt(nonce, raw, question_vault._aad(ws_id))
            vault.directory.mkdir(parents=True, exist_ok=True)
            vault.path.write_bytes(MAGIC + nonce + ciphertext)

            loaded = QuestionVault(ws).load()
            self.assertEqual([t['id'] for t in loaded], ['kept'])

            # Validly encrypted non-list JSON fails cleanly and preserves the file.
            bad_raw = b'{"not":"a-list"}'
            bad_nonce = os.urandom(question_vault.NONCE_BYTES)
            bad_blob = MAGIC + bad_nonce + AESGCM(key).encrypt(bad_nonce, bad_raw, question_vault._aad(ws_id))
            vault.path.write_bytes(bad_blob)
            with self.assertRaises(QuestionVaultError):
                QuestionVault(ws).load()
            self.assertEqual(vault.path.read_bytes(), bad_blob)

    def test_symlink_rejected(self) -> None:
        with TemporaryDirectory() as tmp:
            real_ws = Path(tmp) / 'real'
            real_ws.mkdir()
            link_ws = Path(tmp) / 'link'
            try:
                link_ws.symlink_to(real_ws, target_is_directory=True)
            except OSError:
                self.skipTest('symlinks unavailable')
            with self.assertRaises(QuestionVaultError):
                QuestionVault(link_ws).load()
            with self.assertRaises(QuestionVaultError):
                QuestionVault(link_ws).save([_make_thread('t-1', draft='x')])


if __name__ == '__main__':
    unittest.main()

"""Cross-platform regression tests for AGY theory review, oversized prompt staging, and network-switch resume."""
import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import requests

from scripts.local_history import runtime
from scripts.local_history.storage import Store
from src.ai import agy_provider as agy
from src.api.webvpn import AuthenticationError


def _parts(cwd):
    return sorted((cwd / 'prompt').glob('*.txt'))


def _stream(response, *, read_paths=(), **params):
    lines = []
    for path in read_paths:
        lines.append(json.dumps({
            'event': 'step_update',
            'step_update': {
                'step_type': 'tool',
                'tool_name': 'read_file',
                'state': 'DONE',
                'tool_info': {'parameters': {'Path': str(path), **params}},
            },
        }))
    lines.append(json.dumps({
        'event': 'result',
        'result': {'status': 'SUCCESS', 'response': response, 'usage': {'input_tokens': 10, 'output_tokens': 5}},
    }))
    return ('\n'.join(lines) + '\n').encode('utf-8')


class _FakePopen:
    last_args = None
    last_input = None
    last_staged_payload = None
    reply_factory = None

    def __init__(self, args, *, cwd, **_kwargs):
        _FakePopen.last_args = args
        self._cwd = Path(cwd)
        _FakePopen.last_staged_payload = ''.join(p.read_bytes().decode() for p in _parts(self._cwd))
        self.returncode = 0

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def communicate(self, data=None, timeout=None):
        _FakePopen.last_input = data
        return _FakePopen.reply_factory(self._cwd), b''


class AgyReviewAndPayloadTests(unittest.TestCase):
    def test_theory_review_figure_id_does_not_require_rereading_every_figure(self):
        img = 'data:image/jpeg;base64,' + base64.b64encode(b'\xff\xd8fake').decode()
        review_messages = [{'role': 'user', 'content': [
            {'type': 'text', 'text': 'figure_id=abc123'},
            {'type': 'image_url', 'image_url': {'url': img}},
        ]}]
        selection_messages = [{'role': 'user', 'content': [
            {'type': 'text', 'text': 'image_id=abc123'},
            {'type': 'image_url', 'image_url': {'url': img}},
        ]}]
        homework_messages = [{'role': 'user', 'content': [
            {'type': 'text', 'text': '读取作业板书'},
            {'type': 'image_url', 'image_url': {'url': img}},
        ]}]

        stub = lambda *_a, **_kw: ('{"verdict":"pass","issues":[]}', 'gemini-4-neon-medium', {}, set())
        with patch.object(agy, '_run_agy_turn', side_effect=stub):
            reply = agy.vision_chat_with_agy(review_messages, response_json=True)
            self.assertEqual(json.loads(reply.choices[0].message.content)['verdict'], 'pass')
            with self.assertRaises(agy.AgyProviderError):
                agy.vision_chat_with_agy(selection_messages, response_json=True)
            with self.assertRaises(agy.AgyProviderError):
                agy.vision_chat_with_agy(homework_messages, response_json=True)

    def test_oversized_prompt_stages_payload_into_sandbox_workspace(self):
        huge_prompt = '数学推导材料\n' + ('x' * (agy.INLINE_PROMPT_MAX_BYTES + 4096)) + '\nEND_MARKER'
        _FakePopen.reply_factory = lambda cwd: _stream(
            '{"verdict":"pass","issues":[]}',
            read_paths=_parts(cwd),
        )
        with patch.object(agy, 'find_agy_executable', return_value='agy'), \
                patch.object(agy.subprocess, 'Popen', _FakePopen):
            text, model = agy.summarize_with_agy(huge_prompt, extract_json=True, quiet=True)
        self.assertEqual(json.loads(text)['verdict'], 'pass')
        self.assertEqual(model, f'antigravity/{agy.DEFAULT_AGY_MODEL}')
        self.assertEqual(_FakePopen.last_staged_payload, huge_prompt)
        self.assertLess(len(_FakePopen.last_input), 4096)
        settings = json.loads(_FakePopen.last_args[_FakePopen.last_args.index('--settings') + 1])
        self.assertFalse(settings['allowNonWorkspaceAccess'])
        self.assertNotIn('read_file(*)', settings['permissions']['deny'])
        self.assertIn('command(*)', settings['permissions']['deny'])

    def test_unicode_parts_are_bounded_and_lossless(self):
        data = ('课😀' * 6000 + '\r\n' + '核验\n' * 800 + '结尾').encode()
        parts = agy._prompt_parts(data)
        self.assertEqual(b''.join(parts.values()), data)
        for part in parts.values():
            self.assertLessEqual(len(part), agy._PART_BYTES)
            self.assertLessEqual(len(part.decode().splitlines()), agy._PART_LINES)

    def test_missing_middle_or_reading_only_first_line_rejects_success(self):
        huge = 'lecture line\n' * 5000
        for partial in (False, True):
            def reply(cwd):
                paths = _parts(cwd)
                self.assertGreater(len(paths), 2)
                if not partial:
                    paths.pop(1)
                return _stream('{"verdict":"pass"}', read_paths=paths,
                               **({'StartLine': 1, 'EndLine': 1} if partial else {}))
            _FakePopen.reply_factory = reply
            with self.subTest(partial=partial), patch.object(agy, 'find_agy_executable', return_value='agy'), \
                    patch.object(agy.subprocess, 'Popen', _FakePopen):
                with self.assertRaises(agy.AgyProviderError):
                    agy.summarize_with_agy(huge, extract_json=True, quiet=True)

    def test_oversized_prompt_rejected_when_payload_file_was_not_read(self):
        huge_prompt = 'y' * (agy.INLINE_PROMPT_MAX_BYTES + 1024)
        _FakePopen.reply_factory = lambda _cwd: _stream('{"verdict":"pass","issues":[]}')
        with patch.object(agy, 'find_agy_executable', return_value='agy'), \
                patch.object(agy.subprocess, 'Popen', _FakePopen):
            with self.assertRaises(agy.AgyProviderError):
                agy.summarize_with_agy(huge_prompt, extract_json=True, quiet=True)

    def test_oversized_vision_payload_does_not_bypass_candidate_image_read_gate(self):
        img = 'data:image/jpeg;base64,' + base64.b64encode(b'\xff\xd8fake').decode()
        padding = '材料' * (agy.INLINE_PROMPT_MAX_BYTES // 4)
        review_messages = [{'role': 'user', 'content': [
            {'type': 'text', 'text': padding},
            {'type': 'text', 'text': 'figure_id=fig1'},
            {'type': 'image_url', 'image_url': {'url': img}},
        ]}]
        selection_messages = [{'role': 'user', 'content': [
            {'type': 'text', 'text': padding},
            {'type': 'text', 'text': 'image_id=img1'},
            {'type': 'image_url', 'image_url': {'url': img}},
        ]}]
        _FakePopen.reply_factory = lambda cwd: _stream(
            '{"verdict":"pass","issues":[],"figures":[]}',
            read_paths=_parts(cwd),
        )
        with patch.object(agy, 'find_agy_executable', return_value='agy'), \
                patch.object(agy.subprocess, 'Popen', _FakePopen):
            reply = agy.vision_chat_with_agy(review_messages, response_json=True)
            self.assertEqual(json.loads(reply.choices[0].message.content)['verdict'], 'pass')
            with self.assertRaises(agy.AgyProviderError):
                agy.vision_chat_with_agy(selection_messages, response_json=True)


class AccessModeResumeTests(unittest.TestCase):
    def _run_process_until_detail(self, *, campus_access, cached_mode, auth_side_effect, probe_return):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root / 'job', 'k' * 64)
            store.save('40103-100.enc', {'rows': [], 'review': {}, 'access_mode': cached_mode})
            manifest = {
                'repository': 'personal',
                'audio_acquisition': 'aac_auto',
                'campus_access': campus_access,
                'mlx_batch_size': 1,
                'backend': {'kind': 'torch_cuda'},
                'model_path': '/unused',
                'transcript_only': True,
            }
            target = {'course_id': '40103', 'sub_id': '100', 'date': '2026-12-14'}
            seen_modes = []

            class _StopAfterAuth(RuntimeError):
                pass

            def fake_auth(*, factory, **_kw):
                mode = factory.keywords['access_mode']
                seen_modes.append(mode)
                return auth_side_effect(mode)

            fake_client = MagicMock()
            fake_client.get_course_detail.side_effect = _StopAfterAuth('reached_detail')

            with patch.object(runtime, 'choose_access_mode', return_value=probe_return) as probe, \
                    patch('src.api.auth_recovery.initial_authenticated_session', side_effect=fake_auth), \
                    patch('src.api.media_client.create_media_client', return_value=fake_client), \
                    patch('scripts.local_history.providers.supports_batch', return_value=True):
                try:
                    runtime.process(store, manifest, target, deadline=1e12, transcriber_factory=lambda _p: MagicMock())
                except _StopAfterAuth:
                    return seen_modes, store.read('40103-100.enc')['access_mode'], probe.call_count
                except Exception as exc:
                    return seen_modes, store.read('40103-100.enc')['access_mode'], (probe.call_count, type(exc))

    @staticmethod
    def _audit(*flags):
        return dict(precredential_failure=flags[-1], auth_attempts=len(flags),
                    attempt_failures=[dict(precredential_failure=flag) for flag in flags])

    def test_no_route_change_after_mixed_or_incomplete_auth_history(self):
        for audit in (None, self._audit(False, True, True), dict(self._audit(True), auth_attempts=3)):
            def fail(mode):
                error = requests.exceptions.SSLError('transport failed')
                error.auth_failure_diagnostics = audit
                raise error
            seen, saved, info = self._run_process_until_detail(
                campus_access='auto', cached_mode='direct', auth_side_effect=fail, probe_return='webvpn')
            self.assertEqual((seen, saved, info), (['direct'], 'direct', (0, requests.exceptions.SSLError)))

    def test_explicit_mode_overrides_stale_checkpoint(self):
        seen, saved, _ = self._run_process_until_detail(
            campus_access='direct', cached_mode='webvpn', auth_side_effect=lambda mode: MagicMock(),
            probe_return='direct')
        self.assertEqual((seen, saved), (['direct'], 'direct'))

    def test_auto_access_mode_switches_from_stale_direct_on_ssl_error(self):
        def auth(mode):
            if mode == 'direct':
                error = requests.exceptions.SSLError('EOF occurred in violation of protocol')
                error.auth_failure_diagnostics = self._audit(True)
                raise error
            return MagicMock(session=MagicMock())

        seen, saved, probe_calls = self._run_process_until_detail(
            campus_access='auto', cached_mode='direct', auth_side_effect=auth, probe_return='webvpn'
        )
        self.assertEqual(seen, ['direct', 'webvpn'])
        self.assertEqual(saved, 'webvpn')
        self.assertEqual(probe_calls, 1)

    def test_explicit_access_mode_does_not_switch_and_auth_error_never_retries(self):
        def ssl_fail(_mode):
            raise requests.exceptions.SSLError('tls failed')

        seen, saved, info = self._run_process_until_detail(
            campus_access='direct', cached_mode='direct', auth_side_effect=ssl_fail, probe_return='webvpn'
        )
        self.assertEqual(seen, ['direct'])
        self.assertEqual(saved, 'direct')
        self.assertEqual(info, (0, requests.exceptions.SSLError))

        def bad_creds(_mode):
            raise AuthenticationError('bad credentials')

        seen2, saved2, info2 = self._run_process_until_detail(
            campus_access='auto', cached_mode='direct', auth_side_effect=bad_creds, probe_return='webvpn'
        )
        self.assertEqual(seen2, ['direct'])
        self.assertEqual(saved2, 'direct')
        self.assertEqual(info2, (0, AuthenticationError))

    def test_precredential_diagnostic_controls_auto_fallback_after_login_starts(self):
        def precredential_unavailable(mode):
            if mode == 'direct':
                err = AuthenticationError('service_unavailable')
                err.auth_failure_diagnostics = self._audit(True, True)
                raise err
            return MagicMock(session=MagicMock())

        seen, saved, probe_calls = self._run_process_until_detail(
            campus_access='auto', cached_mode='direct',
            auth_side_effect=precredential_unavailable, probe_return='webvpn',
        )
        self.assertEqual(seen, ['direct', 'webvpn'])
        self.assertEqual(saved, 'webvpn')
        self.assertEqual(probe_calls, 1)

        def postcredential_ssl(_mode):
            err = requests.exceptions.SSLError('reset after password submission')
            err.auth_failure_diagnostics = {'precredential_failure': False}
            raise err

        seen2, saved2, info2 = self._run_process_until_detail(
            campus_access='auto', cached_mode='direct',
            auth_side_effect=postcredential_ssl, probe_return='webvpn',
        )
        self.assertEqual(seen2, ['direct'])
        self.assertEqual(saved2, 'direct')
        self.assertEqual(info2, (0, requests.exceptions.SSLError))


if __name__ == '__main__':
    unittest.main()

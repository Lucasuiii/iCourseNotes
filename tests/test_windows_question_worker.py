"""Synthetic unit and integration tests for windows_app.question_worker."""
from __future__ import annotations

import base64
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from src.ai import agy_provider, cli_provider, side_context, side_question
from windows_app import question_worker as qw
from windows_app.mcp_server import NotesRepository, Refused
from windows_app.settings import ClientError, Settings

_HAS_CRYPTO = importlib.util.find_spec('Crypto') is not None
_EXPECTED_MODEL_KEYS = {'id', 'label', 'kind', 'model', 'efforts'}
_FAKE_API_KEY = 'sk-synthsecret1234567890'
_FAKE_DB_KEY = 'd' * 40
_FAKE_PASS = 'SynthCampusPass99!'


def _write_settings(ws: Path, *, ai: dict | None = None, values: dict | None = None) -> str:
    from scripts.local_history.storage import atomic
    from windows_app.settings import _encode

    s = Settings(ws)
    data = s.load()
    if ai is not None:
        data['ai'] = ai
    if values is not None:
        data['values'] = values
    atomic(s.path, _encode(json.dumps(data, ensure_ascii=False).encode('utf-8')))
    return data['local_key']


def _synthetic_fixtures():
    fig_bytes = base64.b64encode(b'\x89PNG\r\n\x1a\nsynth').decode('ascii')
    items = [
        {
            'note_id': 'data:101', 'sub_id': '101', 'course_id': 'c1',
            'course_title': '合成课程甲', 'date': '2026-12-01', 'title': '第一讲',
            'term': '2026-1', 'term_label': '2026 秋', 'source': 'data',
            'status': 'published', 'approved': True, 'figure_count': 1,
            'summary_chars': 20, 'transcript_chars': 24, '_job_id': None,
        },
        {
            'note_id': 'local:303', 'sub_id': '303', 'course_id': 'c1',
            'course_title': '合成课程甲', 'date': '2026-12-03', 'title': '本机笔记',
            'term': '', 'term_label': '本机笔记', 'source': 'local',
            'status': 'complete', 'approved': False, 'figure_count': 0,
            'summary_chars': 24, 'transcript_chars': 0, '_job_id': '303',
        },
        {
            'note_id': 'data:202', 'sub_id': '202', 'course_id': 'c2',
            'course_title': '合成课程乙', 'date': '2026-12-02', 'title': '跨课程讲义',
            'term': '2026-1', 'term_label': '2026 秋', 'source': 'data',
            'status': 'published', 'approved': True, 'figure_count': 0,
            'summary_chars': 26, 'transcript_chars': 0, '_job_id': None,
        },
    ]
    payloads = {
        'data:101': {
            'summary': '# 第一讲标题\nALPHA_BODY',
            'transcript': 'ALPHA_TRANSCRIPT_SECRET',
            'asr_transcript': 'ALPHA_ASR_SECRET',
            'annotations': [{'quote': 'ALPHA_BODY', 'note': 'ALPHA_ANN_SECRET'}],
            'figures': [{
                'index': 1, 'figure_id': 'fig101', 'caption': 'ALPHA_FIG_SECRET',
                'seconds': 10, 'timestamp': '00:10', 'mime': 'image/png',
            }],
        },
        'local:303': {
            'summary': '# 本机小节\nPEER_LOCAL_BODY',
            'transcript': '', 'asr_transcript': '', 'annotations': [], 'figures': [],
        },
        'data:202': {
            'summary': '# 跨课程标题\nOTHER_COURSE_SECRET',
            'transcript': '', 'asr_transcript': '', 'annotations': [], 'figures': [],
        },
    }
    return items, payloads, fig_bytes


def _patch_repo_backend():
    items, payloads, fig_bytes = _synthetic_fixtures()

    def fake_catalog(self):
        return [dict(r) for r in items], ['2026 秋', '本机笔记']

    def fake_read_note(self, *, note_id, include_transcript=False, include_asr=False, include_annotations=True):
        canonical_id, item, others = self._resolve_target(note_id)
        p = payloads[canonical_id]
        result = {
            'note_id': canonical_id, 'sub_id': item['sub_id'], 'course_id': item['course_id'],
            'course_title': item['course_title'], 'date': item['date'], 'title': item['title'],
            'term_label': item['term_label'], 'source': item['source'], 'other_versions': others,
            'summary': p['summary'], 'figures': list(p['figures']),
            'transcript_chars': len(p['transcript']), 'asr_transcript_chars': len(p['asr_transcript']),
        }
        if include_transcript:
            result['transcript'] = p['transcript']
        if include_asr:
            result['asr_transcript'] = p['asr_transcript']
        if include_annotations:
            result['annotations'] = list(p['annotations'])
        return result

    def fake_get_figure(self, *, note_id, figure_id):
        canonical_id, _, _ = self._resolve_target(note_id)
        if (canonical_id, figure_id) != ('data:101', '#1'):
            raise Refused('未找到配图')
        return {
            'note_id': 'data:101', 'index': 1, 'total': 1,
            'figure_id': 'fig101', 'caption': 'ALPHA_FIG_SECRET',
            'mime': 'image/png', 'data': fig_bytes,
        }

    return (
        patch.object(NotesRepository, 'catalog', fake_catalog),
        patch.object(NotesRepository, 'read_note', fake_read_note),
        patch.object(NotesRepository, 'get_note_figure', fake_get_figure),
    )


def _seed_encrypted_workspace(ws: Path) -> None:
    from scripts.local_history import annotations as ann_mod
    from scripts.local_history.storage import Store

    key = _write_settings(ws)
    _, _, fig_bytes = _synthetic_fixtures()
    cache = Store(ws / 'notes-cache', key)
    cache.save('lecture-101.enc', {
        'id': 'data:101', 'sub_id': '101', 'course_id': 'c1', 'course_title': '合成课程甲',
        'date': '2026-12-01', 'title': '第一讲', 'term_label': '2026 秋', 'source': 'data',
        'summary': '# 第一讲标题\nALPHA_BODY', 'transcript': 'ALPHA_TRANSCRIPT_SECRET',
        'asr_transcript': 'ALPHA_ASR_SECRET',
        'figures': {'figures': [{'id': 'fig101', 'caption': 'ALPHA_FIG_SECRET', 'seconds': 10, 'mime': 'image/png', 'data': fig_bytes}]},
    })
    cache.save('lecture-202.enc', {
        'id': 'data:202', 'sub_id': '202', 'course_id': 'c2', 'course_title': '合成课程乙',
        'date': '2026-12-02', 'title': '跨课程讲义', 'term_label': '2026 秋', 'source': 'data',
        'summary': '# 跨课程标题\nOTHER_COURSE_SECRET', 'transcript': '', 'figures': {'figures': []},
    })
    cache.save('index.enc', {
        'lectures': [
            {'id': 'data:101', 'sub_id': '101', 'course_id': 'c1', 'course_title': '合成课程甲', 'date': '2026-12-01', 'title': '第一讲', 'term_label': '2026 秋', 'source': 'data', 'figures': 1},
            {'id': 'data:202', 'sub_id': '202', 'course_id': 'c2', 'course_title': '合成课程乙', 'date': '2026-12-02', 'title': '跨课程讲义', 'term_label': '2026 秋', 'source': 'data', 'figures': 0},
        ],
    })
    Store(ws / 'queue', key).save('queue.enc', {
        'paused': False,
        'jobs': [{'id': '303', 'kind': 'campus', 'course_id': 'c1', 'sub_id': '303', 'title': '本机笔记', 'course_title': '合成课程甲', 'date': '2026-12-03', 'status': 'complete'}],
    })
    Store(ws / 'jobs' / '303', key).save('note.enc', {
        'id': 'local:303', 'sub_id': '303', 'course_id': 'c1', 'course_title': '合成课程甲',
        'date': '2026-12-03', 'title': '本机笔记', 'term_label': '本机笔记', 'source': 'local',
        'summary': '# 本机小节\nPEER_LOCAL_BODY', 'transcript': '',
    })
    ann_mod.upsert_item(Store(ws / 'annotations', key), {
        'note_id': 'data:101', 'sub_id': '101', 'course_id': 'c1', 'course_title': '合成课程甲',
        'date': '2026-12-01', 'lecture_title': '第一讲', 'kind': 'highlight', 'tag': '待复习',
        'quote': 'ALPHA_BODY', 'note': 'ALPHA_ANN_SECRET',
    })


def _thread(
    scope: str = 'note',
    note_id: str = 'data:101',
    *,
    extras: list[str] | None = None,
    transcript: bool = False,
    annotations: bool = False,
    figures: bool = False,
    question: str = '合成问题',
) -> dict:
    return {
        'id': 'thread-1', 'noteID': note_id, 'title': '新对话', 'updated': 1700000000000,
        'archived': False, 'explicitlyCreated': True, 'draft': '', 'sources': [],
        'turns': [{'id': 'turn-1', 'question': question, 'sources': [], 'model': 'm', 'answer': ''}],
        'scope': scope, 'extras': extras or [],
        'transcript': transcript, 'annotations': annotations, 'figures': figures, 'web': False,
    }


class ModelsCatalogTests(unittest.TestCase):
    def test_configured_services_and_redaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            ai = {
                'primary': 'ds',
                'services': [
                    {'id': 'oa', 'name': f'OpenAI {_FAKE_API_KEY}', 'kind': 'openai', 'base': 'https://api.example.invalid/v1', 'key': _FAKE_API_KEY, 'model': 'gpt-synth', 'maxTokens': 4096},
                    {'id': 'ds', 'name': 'DeepSeek 官方', 'kind': 'deepseek', 'base': 'https://api.deepseek.com/v1', 'key': 'sk-dskey99999999', 'model': 'deepseek-chat', 'maxTokens': 4096, 'effort': 'low'},
                    {'id': 'broken', 'name': '缺少密钥', 'kind': 'openai', 'base': 'https://api.example.invalid/v1', 'key': '', 'model': 'bad-model', 'maxTokens': 4096},
                    {'id': 'local-agy', 'name': '本机 AGY', 'kind': 'antigravity', 'base': 'https://bad.invalid', 'key': 'sk-shouldignore1234', 'model': 'gemini-4-neon-medium'},
                    {'id': 'local-codex', 'name': '本机 Codex', 'kind': 'codex', 'base': '', 'key': '', 'model': 'default'},
                ],
            }
            _write_settings(ws, ai=ai, values={'DB_ENCRYPTION_KEY': _FAKE_DB_KEY, 'UISPSW': _FAKE_PASS})
            with patch.object(agy_provider, 'find_agy_executable', return_value=None), \
                 patch.object(cli_provider, 'executable', side_effect=RuntimeError('missing')):
                rows = qw.models(ws)

            self.assertEqual(rows[0]['id'], 'service:ds')
            by_id = {row['id']: row for row in rows}
            self.assertEqual(set(by_id), {'service:ds', 'service:oa', 'service:local-agy', 'service:local-codex'})
            for row in rows:
                self.assertEqual(set(row.keys()), _EXPECTED_MODEL_KEYS)
            self.assertEqual(by_id['service:ds']['efforts'], ['off', 'low', 'high', 'max'])
            self.assertEqual(by_id['service:oa']['efforts'], [])
            self.assertEqual(by_id['service:local-agy']['kind'], 'agy')
            self.assertEqual(by_id['service:local-codex']['efforts'], list(cli_provider.EFFORTS['codex']))
            serialized = json.dumps(rows, ensure_ascii=False)
            for secret in (_FAKE_API_KEY, 'sk-dskey99999999', 'sk-shouldignore1234', _FAKE_DB_KEY, _FAKE_PASS):
                self.assertNotIn(secret, serialized)
            self.assertIn('[已脱敏]', by_id['service:oa']['label'])

    def test_cli_fallback_and_corrupt_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            with patch.object(agy_provider, 'find_agy_executable', return_value='/usr/bin/agy'), \
                 patch.object(agy_provider, 'available_models', side_effect=agy_provider.AgyProviderError('login')), \
                 patch.object(cli_provider, 'executable', side_effect=lambda k: f'/usr/bin/{k}'), \
                 patch.object(cli_provider, 'catalog', side_effect=lambda k: (
                     {'models': {'sonnet-4': 'Sonnet 4'}, 'efforts': {'sonnet-4': ['low', 'high']}}
                     if k == 'claude' else (_ for _ in ()).throw(RuntimeError('offline'))
                 )):
                rows = qw.models(ws)
            self.assertFalse((ws / 'settings.private').exists())
            by_id = {r['id']: r for r in rows}
            self.assertIn(f'agy:{agy_provider.AGY_MODELS[0][0]}', by_id)
            self.assertEqual(by_id['codex:default']['efforts'], list(cli_provider.EFFORTS['codex']))
            self.assertEqual(by_id['claude:sonnet-4']['efforts'], ['low', 'high'])

            (ws / 'settings.private').write_bytes(b'corrupt')
            with patch.object(Settings, 'load', side_effect=ClientError('decrypt')), \
                 patch.object(agy_provider, 'find_agy_executable', return_value=None), \
                 patch.object(cli_provider, 'executable', side_effect=RuntimeError('missing')):
                self.assertEqual(qw.models(ws), [])


class ResolveConfigTests(unittest.TestCase):
    def test_resolve_and_reject_invalid(self):
        settings = {
            'ai': {
                'services': [
                    {'id': 'ds', 'name': 'DS', 'kind': 'deepseek', 'base': 'https://api.deepseek.com/v1', 'key': _FAKE_API_KEY, 'model': 'deepseek-chat', 'maxTokens': 8192, 'effort': 'low'},
                    {'id': 'oa', 'name': 'OA', 'kind': 'openai', 'base': 'https://api.example.invalid/v1', 'key': _FAKE_API_KEY, 'model': 'gpt-synth', 'maxTokens': 4096},
                    {'id': 'local-agy', 'name': 'AGY', 'kind': 'antigravity', 'base': 'https://bad.invalid', 'key': _FAKE_API_KEY, 'model': 'gemini-4-neon-medium'},
                ],
            },
        }
        self.assertEqual(qw.resolve_config(settings, 'service:ds', 'high')['effort'], 'high')
        self.assertEqual(qw.resolve_config(settings, 'service:ds', None)['effort'], 'low')
        self.assertEqual(qw.resolve_config(settings, 'service:ds', 'off')['effort'], 'off')
        self.assertEqual(qw.resolve_config(settings, 'service:local-agy', None), {'kind': 'agy', 'model': 'gemini-4-neon-medium', 'base': '', 'key': '', 'effort': None})
        self.assertEqual(qw.resolve_config({}, 'codex:default', 'medium'), {'kind': 'codex', 'model': 'default', 'effort': 'medium', 'base': '', 'key': ''})
        for bad_id, bad_effort in (
            ('service:oa', 'high'),
            ('service:ds', 'bogus'),
            ('agy:gemini-4-neon-medium', 'high'),
            ('claude:default', 'invalid-effort'),
            ('claude:bad model id!', None),
            ('service:missing', None),
            ('unknown:model', None),
        ):
            with self.assertRaises(ValueError):
                qw.resolve_config(settings, bad_id, bad_effort)


class ContextPermissionTests(unittest.TestCase):
    def _assert_context_permissions(self, ws: Path) -> None:
        repo = qw.QuestionRepository(ws)
        self.assertIs(repo.bridge.Refused, Refused)
        self.assertEqual(repo.reader_id({'note_id': 'data:101', 'sub_id': '101'}), 'data:101')
        self.assertEqual(repo.reader_id({'note_id': 'local:303', 'sub_id': '303'}), 'local:303')

        # selection scope never reads Settings or notes repository.
        with patch.object(Settings, 'load', side_effect=AssertionError('must not decrypt')):
            sel_ctx = side_context.Context(repo, _thread('selection', 'data:101', transcript=True, annotations=True, figures=True))
            sel_prompt = sel_ctx.prompt()
        self.assertNotIn('ALPHA_BODY', sel_prompt)
        with self.assertRaises(ValueError):
            sel_ctx.read({'read': 'data:101', 'kind': 'summary', 'offset': 0})

        # Mac-style short IDs (d101/l303) must NOT match Windows note IDs.
        with self.assertRaises(ValueError):
            side_context.Context(repo, _thread('note', 'd101'))

        # note scope: only current note and explicitly requested extras; default summary only.
        note_ctx = side_context.Context(repo, _thread('note', 'data:101'))
        self.assertIn('ALPHA_BODY', note_ctx.prompt())
        for denied_id in ('local:303', 'data:202'):
            with self.assertRaises(ValueError):
                note_ctx.read({'read': denied_id, 'kind': 'summary', 'offset': 0})
        for denied_kind in ('transcript', 'annotations', 'figures'):
            with self.assertRaises(ValueError):
                note_ctx.read({'read': 'data:101', 'kind': denied_kind, 'offset': 0})

        # course scope with opt-in kinds allows peer local:303, blocks other course data:202.
        course_ctx = side_context.Context(repo, _thread('course', 'data:101', transcript=True, annotations=True, figures=True))
        self.assertIn('PEER_LOCAL_BODY', course_ctx.read({'read': 'local:303', 'kind': 'summary', 'offset': 0})[1])
        self.assertIn('ALPHA_TRANSCRIPT_SECRET', course_ctx.read({'read': 'data:101', 'kind': 'transcript', 'offset': 0})[1])
        self.assertIn('ALPHA_ANN_SECRET', course_ctx.read({'read': 'data:101', 'kind': 'annotations', 'offset': 0})[1])
        self.assertIn('ALPHA_FIG_SECRET', course_ctx.read({'read': 'data:101', 'kind': 'figures', 'offset': 0})[1])
        with self.assertRaises(ValueError):
            course_ctx.read({'read': 'data:202', 'kind': 'summary', 'offset': 0})
        self.assertGreaterEqual(repo.catalog.cache_info().hits, 1)

        # library scope exposes data:202.
        lib_ctx = side_context.Context(repo, _thread('library', 'data:101'))
        self.assertIn('OTHER_COURSE_SECRET', lib_ctx.read({'read': 'data:202', 'kind': 'summary', 'offset': 0})[1])

    def test_permissions_with_synthetic_backend(self):
        p1, p2, p3 = _patch_repo_backend()
        with tempfile.TemporaryDirectory() as tmp, p1, p2, p3:
            ws = Path(tmp)
            _write_settings(ws)
            self._assert_context_permissions(ws)

    @unittest.skipUnless(_HAS_CRYPTO, 'pycryptodome not installed')
    def test_permissions_with_encrypted_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            _seed_encrypted_workspace(ws)
            self._assert_context_permissions(ws)


class WorkerProtocolTests(unittest.TestCase):
    def test_run_request_streams_redacted_ndjson(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            local_key = _write_settings(
                ws,
                ai={'primary': 'ds', 'services': [{'id': 'ds', 'name': 'DS', 'kind': 'deepseek', 'base': 'https://api.deepseek.com/v1', 'key': _FAKE_API_KEY, 'model': 'deepseek-chat', 'maxTokens': 4096}]},
                values={'DB_ENCRYPTION_KEY': _FAKE_DB_KEY, 'UISPSW': _FAKE_PASS},
            )
            captured = {}

            def fake_answer(repo, thread, config):
                captured['repo'], captured['config'] = repo, config
                print('debug_ignored')
                print(json.dumps({'kind': 'answer', 'text': f'ok {_FAKE_API_KEY} {local_key} {_FAKE_DB_KEY} {_FAKE_PASS}'}, ensure_ascii=False))
                print(json.dumps({'kind': 'error', 'text': 'Authorization: Bearer supersecret999'}, ensure_ascii=False))

            req = json.dumps({'workspacePath': str(ws), 'thread': _thread('selection', 'data:101'), 'modelId': 'service:ds', 'effort': 'high'})
            out, err = io.StringIO(), io.StringIO()
            with patch.object(side_question, 'answer', side_effect=fake_answer), \
                 patch.object(sys, 'stdout', out), patch.object(sys, 'stderr', err):
                qw.run_request(req)

            self.assertIsInstance(captured['repo'], qw.QuestionRepository)
            self.assertEqual(captured['config']['effort'], 'high')
            self.assertIn('debug_ignored', err.getvalue())
            events = [json.loads(line) for line in out.getvalue().splitlines()]
            for secret in (_FAKE_API_KEY, local_key, _FAKE_DB_KEY, _FAKE_PASS, 'supersecret999'):
                self.assertNotIn(secret, out.getvalue())
            self.assertEqual(events[1], {'kind': 'error', 'text': 'Authorization: [已脱敏]'})

    def test_main_error_mapping_and_invalid_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            _write_settings(ws)
            for exc, model_id, expected in (
                (side_question.LoginRequired('raw'), 'claude:default', 'Claude Code'),
                (side_question.LoginRequired('raw'), 'codex:default', 'Codex CLI'),
                (side_context.ContextFull('too big'), 'agy:gemini-4-neon-medium', '上下文'),
                (agy_provider.AgyProviderError('请先登录'), 'agy:gemini-4-neon-medium', 'Antigravity'),
                (RuntimeError(f'boom {_FAKE_API_KEY}'), 'agy:gemini-4-neon-medium', '未能完成提问'),
            ):
                req = json.dumps({'workspacePath': str(ws), 'thread': _thread('selection'), 'modelId': model_id, 'effort': None}) + '\n'
                out = io.StringIO()
                with patch.object(side_question, 'answer', side_effect=exc), \
                     patch.object(sys, 'stdin', io.StringIO(req)), patch.object(sys, 'stdout', out):
                    self.assertEqual(qw.main(), 1)
                event = json.loads(out.getvalue().strip())
                self.assertEqual(event['kind'], 'error')
                self.assertIn(expected, event['text'])
                self.assertNotIn(_FAKE_API_KEY, out.getvalue())

            out = io.StringIO()
            with patch.object(sys, 'stdin', io.StringIO('{bad json\n')), patch.object(sys, 'stdout', out):
                self.assertEqual(qw.main(), 1)
            self.assertEqual(json.loads(out.getvalue())['kind'], 'error')

    def test_module_cli_single_stdin_line(self):
        repo_root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / 'ws'
            ws.mkdir()
            bad = subprocess.run(
                [sys.executable, '-m', 'windows_app.question_worker'],
                input='{invalid\n', text=True, encoding='utf-8', capture_output=True, cwd=str(repo_root), timeout=15,
            )
            self.assertEqual(bad.returncode, 1)
            self.assertEqual(json.loads(bad.stdout.strip())['kind'], 'error')

            shim = Path(tmp) / 'shim'
            shim.mkdir()
            (shim / 'sitecustomize.py').write_text(
                'from src.ai import side_question\n'
                'side_question.generate = lambda config, prompt, web, image: config["kind"] + ":" + config["model"]\n',
                encoding='utf-8',
            )
            req = json.dumps({'workspacePath': str(ws), 'thread': _thread('selection'), 'modelId': 'agy:gemini-4-neon-medium', 'effort': None}) + '\n'
            ok = subprocess.run(
                [sys.executable, '-m', 'windows_app.question_worker'],
                input=req, text=True, encoding='utf-8', capture_output=True,
                env=dict(os.environ, PYTHONPATH=f'{shim}{os.pathsep}{repo_root}'), cwd=str(repo_root), timeout=15,
            )
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertEqual(json.loads(ok.stdout.splitlines()[-1]), {'kind': 'answer', 'text': 'agy:gemini-4-neon-medium'})


if __name__ == '__main__':
    unittest.main()

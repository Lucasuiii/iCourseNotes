"""Unified local Antigravity (agy) provider tests across summary, vision, macOS bridge, and fallbacks."""
import base64
import io
import json
import os
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'macos-app/bridge'))
from bridge_runtime import Workspace
import bridge_external
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PIL import Image

from src.ai import agy_provider as agy
from src.ai.summarizer import Summarizer


def _stream(response, status='SUCCESS', *, read_paths=(), read_state='DONE'):
    lines = []
    for index, rel in enumerate(read_paths, 1):
        lines.append(json.dumps({
            'event': 'step_update',
            'step_update': {
                'step_index': index,
                'state': read_state,
                'step_type': 'tool',
                'tool_name': 'read_file',
                'tool_info': {'name': 'read_file', 'parameters': {'Path': str(rel)}},
            },
        }))
    lines.append(json.dumps({
        'event': 'result',
        'result': {'status': status, 'response': response, 'usage': {'input_tokens': 3, 'output_tokens': 2}},
    }))
    return ('\n'.join(lines) + '\n').encode('utf-8')


class FakeProcess:
    last_args = None
    last_input = None
    last_env = None
    last_cwd = None
    last_kwargs = None
    reply_factory = None
    reply = b''

    def __init__(self, args, **kwargs):
        FakeProcess.last_args = args
        FakeProcess.last_env = kwargs.get('env')
        FakeProcess.last_cwd = kwargs.get('cwd')
        FakeProcess.last_kwargs = kwargs
        self.returncode = 0
        self.pid = 42424

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def poll(self):
        return self.returncode

    def kill(self):
        pass

    def communicate(self, data=None, timeout=None):
        FakeProcess.last_input = data
        if FakeProcess.reply_factory is not None:
            return FakeProcess.reply_factory(FakeProcess.last_cwd), b''
        return self.reply, b''


class AgyProviderTests(unittest.TestCase):
    def setUp(self):
        FakeProcess.reply_factory = None
        FakeProcess.reply = b''

    def test_model_discovery_and_exact_selection(self):
        output = b'Fetching...\ngemini-helium-medium\tGemini Helium (Medium)\n--unsafe\tbad\n'
        with patch.object(agy, 'find_agy_executable', return_value='/bin/agy'), \
                patch.object(agy.subprocess, 'run', return_value=SimpleNamespace(stdout=output)) as run:
            self.assertEqual(agy.available_models(), {'gemini-helium-medium': 'Gemini Helium (Medium)'})
            self.assertEqual(run.call_args.args[0], ['/bin/agy', 'models'])
        FakeProcess.reply = _stream('ok')
        with patch.object(agy.subprocess, 'Popen', FakeProcess):
            agy._run_agy_turn('test', model='gemini-helium-medium', exact_model=True, executable='/bin/agy')
            self.assertEqual(FakeProcess.last_args[FakeProcess.last_args.index('--model')+1], 'gemini-helium-medium')
            with self.assertRaises(agy.AgyProviderError):
                agy._run_agy_turn('test', model='--unsafe', exact_model=True, executable='/bin/agy')

    def test_model_whitelist_and_flag(self):
        self.assertEqual(agy.normalize_agy_model('gemini-4-neon-high'), 'gemini-4-neon-high')
        self.assertEqual(agy.normalize_agy_model('evil; rm -rf'), agy.DEFAULT_AGY_MODEL)
        self.assertTrue(agy.is_agy_enabled({'AGY_ENABLED': 'True'}))
        self.assertFalse(agy.is_agy_enabled({}))

    def test_find_agy_executable_prefers_home_local_bin_before_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            local_bin = fake_home / '.local' / 'bin' / ('agy.exe' if os.name == 'nt' else 'agy')
            local_bin.parent.mkdir(parents=True)
            local_bin.write_text('#!/bin/sh\n')
            local_bin.chmod(0o700)
            with patch('src.ai.agy_provider.Path.home', return_value=fake_home), \
                    patch('src.ai.agy_provider.shutil.which', return_value='/usr/local/bin/agy'):
                self.assertEqual(agy.find_agy_executable(), str(local_bin))

    def test_json_object_is_extracted_including_unescaped_latex(self):
        self.assertEqual(json.loads(agy._extract_json_object('```json\n{"a": 1}\n```')), {'a': 1})
        self.assertEqual(json.loads(agy._extract_json_object('前言 {"a": 2} 后记')), {'a': 2})
        raw_latex = '{"summary": "公式 $\\frac{1}{2}$", "keywords": []}'
        extracted = agy._extract_json_object(f'```json\n{raw_latex}\n```')
        self.assertIn('summary', extracted)
        with self.assertRaises(ValueError):
            agy._extract_json_object('no json here')

    def test_summary_runs_in_tool_free_sandbox_without_leaking_credentials(self):
        FakeProcess.reply = _stream('# 笔记')
        with patch.dict(os.environ, {'STUID': 'secret-id', 'UISPSW': 'secret-pw', 'DB_ENCRYPTION_KEY': 'secret-key'}), \
                patch.object(agy, 'find_agy_executable', return_value='agy'), \
                patch.object(agy.subprocess, 'Popen', FakeProcess):
            text, model = agy.summarize_with_agy('prompt', model='gemini-4-neon-medium')
        self.assertEqual((text, model), ('# 笔记', 'antigravity/gemini-4-neon-medium'))
        self.assertIn('--sandbox', FakeProcess.last_args)
        settings = json.loads(FakeProcess.last_args[FakeProcess.last_args.index('--settings') + 1])
        self.assertFalse(settings['allowNonWorkspaceAccess'])
        self.assertIn('read_file(*)', settings['permissions']['deny'])
        self.assertIn('command(*)', settings['permissions']['deny'])
        self.assertNotIn('STUID', FakeProcess.last_env)
        self.assertNotIn('UISPSW', FakeProcess.last_env)
        self.assertNotIn('DB_ENCRYPTION_KEY', FakeProcess.last_env)

    def test_timeout_cleans_process_group_on_posix_and_process_tree_on_windows(self):
        class TimeoutProc:
            def __init__(self, *_a, **_kw):
                self.pid = 9876
                self.returncode = None
                self.killed = False

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def poll(self):
                return None

            def kill(self):
                self.killed = True

            def communicate(self, data=None, timeout=None):
                if data is not None:
                    raise subprocess.TimeoutExpired('agy', timeout)
                return b'', b''

        with patch.object(agy, 'find_agy_executable', return_value='agy'), \
                patch.object(agy.subprocess, 'Popen', TimeoutProc), \
                patch.object(agy, '_is_windows', return_value=False), \
                patch.object(agy.os, 'killpg', create=True) as killpg:
            with self.assertRaisesRegex(agy.AgyProviderError, '超时'):
                agy.summarize_with_agy('prompt')
            killpg.assert_called_once()

        with patch.object(agy, 'find_agy_executable', return_value='agy'), \
                patch.object(agy.subprocess, 'Popen', TimeoutProc), \
                patch.object(agy, '_is_windows', return_value=True), \
                patch.object(agy.subprocess, 'run') as win_run:
            with self.assertRaisesRegex(agy.AgyProviderError, '超时'):
                agy.summarize_with_agy('prompt')
            win_run.assert_called_once()
            self.assertEqual(win_run.call_args.args[0], ['taskkill', '/F', '/T', '/PID', '9876'])

    def test_vision_client_stages_images_verifies_read_file_and_returns_openai_shape(self):
        img_id = 'a' * 64
        FakeProcess.reply_factory = lambda cwd: _stream(
            json.dumps({'figures': [{'image_id': img_id, 'section_id': 0, 'caption': '示意图',
                                     'visible_evidence': '坐标系', 'kind': 'diagram', 'legible': True}]}),
            read_paths=[Path(cwd) / 'candidate_01.jpg'],
        )
        image = 'data:image/jpeg;base64,' + base64.b64encode(b'\xff\xd8fake').decode()
        messages = [{'role': 'user', 'content': [
            {'type': 'text', 'text': 'pick'},
            {'type': 'text', 'text': f'image_id={img_id}'},
            {'type': 'image_url', 'image_url': {'url': image}},
        ]}]
        with patch.object(agy, 'find_agy_executable', return_value='agy'), \
                patch.object(agy.subprocess, 'Popen', FakeProcess):
            client = agy.AgyVisionClient(model='gemini-4-neon-low')
            reply = client.with_options(max_retries=0).chat.completions.create(
                model='antigravity/gemini-4-neon-low', messages=messages,
                response_format={'type': 'json_object'})
        self.assertEqual(reply.choices[0].finish_reason, 'stop')
        self.assertEqual(json.loads(reply.choices[0].message.content)['figures'][0]['image_id'], img_id)
        self.assertIn(b'candidate_01.jpg', FakeProcess.last_input)
        settings = json.loads(FakeProcess.last_args[FakeProcess.last_args.index('--settings') + 1])
        self.assertNotIn('read_file(*)', settings['permissions']['deny'])
        self.assertIn('write_file(*)', settings['permissions']['deny'])

    def test_vision_client_rejects_unread_or_failed_image_reads(self):
        img_id = 'b' * 64
        image = 'data:image/jpeg;base64,' + base64.b64encode(b'\xff\xd8fake').decode()
        messages = [{'role': 'user', 'content': [
            {'type': 'text', 'text': f'image_id={img_id}'},
            {'type': 'image_url', 'image_url': {'url': image}},
        ]}]

        # Case 1: no read_file tool step observed at all.
        FakeProcess.reply_factory = lambda _cwd: _stream('{"figures": []}')
        with patch.object(agy, 'find_agy_executable', return_value='agy'), \
                patch.object(agy.subprocess, 'Popen', FakeProcess):
            client = agy.AgyVisionClient(model='gemini-4-neon-low')
            with self.assertRaisesRegex(agy.AgyProviderError, '未实际读取'):
                client.chat.completions.create(model='antigravity/gemini-4-neon-low', messages=messages,
                                             response_format={'type': 'json_object'})

        # Case 2: read_file failed (state=ERROR).
        FakeProcess.reply_factory = lambda cwd: _stream(
            '{"figures": []}',
            read_paths=[Path(cwd) / 'candidate_01.jpg'],
            read_state='ERROR',
        )
        with patch.object(agy, 'find_agy_executable', return_value='agy'), \
                patch.object(agy.subprocess, 'Popen', FakeProcess):
            with self.assertRaisesRegex(agy.AgyProviderError, '未实际读取'):
                client.chat.completions.create(model='antigravity/gemini-4-neon-low', messages=messages,
                                             response_format={'type': 'json_object'})

        # Case 3: candidate_01 was read, but model cited unread candidate_02.
        img_id_2 = 'c' * 64
        messages_two = [{'role': 'user', 'content': [
            {'type': 'text', 'text': f'image_id={img_id}'},
            {'type': 'image_url', 'image_url': {'url': image}},
            {'type': 'text', 'text': f'image_id={img_id_2}'},
            {'type': 'image_url', 'image_url': {'url': image}},
        ]}]
        FakeProcess.reply_factory = lambda cwd: _stream(
            json.dumps({'figures': [{'image_id': img_id_2, 'section_id': 0, 'caption': '未看',
                                     'visible_evidence': '无', 'kind': 'diagram', 'legible': True}]}),
            read_paths=[Path(cwd) / 'candidate_01.jpg'],
        )
        with patch.object(agy, 'find_agy_executable', return_value='agy'), \
                patch.object(agy.subprocess, 'Popen', FakeProcess):
            with self.assertRaisesRegex(agy.AgyProviderError, '未实际读取'):
                client.chat.completions.create(model='antigravity/gemini-4-neon-low', messages=messages_two,
                                             response_format={'type': 'json_object'})

    def test_macos_bridge_stages_figures_and_verifies_read_before_saving(self):
        from scripts.local_history.storage import Store


        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            bridge = Workspace(root)
            bridge.store = lambda path: Store(path, 'synthetic-fixture-key-' * 3)
            name = 'local-latest-15-123-2026-12-08-000000'
            control = bridge.WORK / name
            output = bridge.OUTPUTS / name
            control.mkdir(parents=True)
            output.mkdir(parents=True)
            (output / 'figures').mkdir()
            Image.new('RGB', (40, 40), 'white').save(output / 'figures' / 'board.png')
            bridge.write_json(control / 'selection.json', {
                'course_id': '15', 'sub_id': '123', 'transcript_only': True,
                'course_title': '数值分析', 'date': '2026-12-08', 'title': '第1节',
            })
            bridge.write_json(control / 'execution-status.json', {'status': 'transcript_ready'})
            (output / 'transcript.md').write_text('讲解矩阵条件数。', encoding='utf-8')
            args = SimpleNamespace(control=str(control), model='gemini-4-neon-medium')

            # Unread figure cited -> refused without saving note.
            FakeProcess.reply_factory = lambda _cwd: _stream('### 笔记\n\n![板书](figures/board.png)')
            with patch.object(agy, 'find_agy_executable', return_value='/fake/agy'), \
                    patch.object(agy.subprocess, 'Popen', FakeProcess):
                with self.assertRaises(bridge.Refused):
                    bridge_external.cmd_generate_agy_summary(bridge, args)
            self.assertEqual(bridge_external.external_summary_index(bridge_external.external_summary_store(bridge)), {})

            # Read verified via read_file DONE -> accepted and saved with embedded figure.
            FakeProcess.reply_factory = lambda cwd: _stream(
                '### 笔记\n\n![板书](figures/board.png)',
                read_paths=[Path(cwd) / 'figures' / 'board.png'],
            )
            buf = io.StringIO()
            with patch.object(agy, 'find_agy_executable', return_value='/fake/agy'), \
                    patch.object(agy.subprocess, 'Popen', FakeProcess), \
                    patch('sys.stdout', buf):
                bridge_external.cmd_generate_agy_summary(bridge, args)
            packet = json.loads(buf.getvalue())
            self.assertTrue(packet['ok'])
            index = bridge_external.external_summary_index(bridge_external.external_summary_store(bridge))
            self.assertEqual(index['123']['figures'], 1)

    def test_summarizer_preserves_automatic_glossary_cloud_fallback_and_boundaries(self):
        # 1. AGY-only mode preserves automatic glossary when structured JSON succeeds,
        #    and supports figure selection, homework vision and theory review.
        FakeProcess.reply = _stream(json.dumps({
            'summary': '### 条件数\n\n矩阵的条件数定义如下。',
            'keywords': [{'term': '条件数', 'source': 'ppt', 'quote': '矩阵的条件数'}],
        }))
        with patch.dict(os.environ, {'AGY_ENABLED': 'true', 'AGY_MODEL': 'gemini-4-neon-low'}), \
                patch('src.ai.summarizer.config.resolve_model_providers', return_value=[]), \
                patch.object(agy, 'find_agy_executable', return_value='agy'), \
                patch.object(agy.subprocess, 'Popen', FakeProcess):
            summarizer = Summarizer()
            summary, model_id, keywords = summarizer.summarize_with_keywords(
                '数值分析', '材料', {'ppt': ['矩阵的条件数']}, ['范数']
            )
            self.assertEqual(model_id, 'antigravity/gemini-4-neon-low')
            self.assertEqual([k['term'] for k in keywords], ['条件数'])
            self.assertEqual(summarizer.find_unclear_windows([], [], set()), [])
            self.assertTrue(callable(summarizer.homework_image_reader([], lambda: None)))
            review_client, review_model = summarizer.summary_review_client()
            self.assertIsInstance(review_client, agy.AgyVisionClient)
            self.assertEqual(review_model, model_id)
            FakeProcess.reply = _stream('{"verdict":"pass","issues":[]}')
            response = review_client.chat.completions.create(
                model=review_model, messages=[{'role': 'user', 'content': '检查公式'}],
                response_format={'type': 'json_object'},
            )
            self.assertEqual(json.loads(response.choices[0].message.content)['verdict'], 'pass')
            fig_client, fig_model = summarizer.summary_figure_client()
            self.assertIsInstance(fig_client, agy.AgyVisionClient)
            self.assertEqual(fig_model, 'antigravity/gemini-4-neon-low')

        # 2. When AGY fails and cloud provider is configured, falls back to cloud provider with keywords.
        cloud_client = MagicMock()
        cloud_client.chat.completions.create.return_value = SimpleNamespace(choices=[SimpleNamespace(
            finish_reason='stop',
            message=SimpleNamespace(content=json.dumps({
                'summary': '### 奇异值分解\n\n奇异值分解性质。',
                'keywords': [{'term': '奇异值分解', 'source': 'ppt', 'quote': '奇异值分解性质'}],
            })),
        )])
        with patch.dict(os.environ, {'AGY_ENABLED': 'true'}), \
                patch('src.ai.summarizer.config.resolve_model_providers', return_value=[
                    {'name': 'deepseek', 'api_key': 'k', 'base_url': 'https://example.invalid/v1', 'models': ['m']}
                ]), \
                patch('src.ai.summarizer.OpenAI', return_value=cloud_client), \
                patch('src.ai.summarizer.enrich_summary', side_effect=lambda s, **_kw: s), \
                patch('src.ai.summarizer.summarize_with_agy', side_effect=agy.AgyProviderError('429 quota')):
            summarizer = Summarizer()
            summary, model_id, keywords = summarizer.summarize_with_keywords(
                '数值分析', '材料', {'ppt': ['奇异值分解性质']}, []
            )
        self.assertEqual(model_id, 'deepseek/m')
        self.assertEqual([k['term'] for k in keywords], ['奇异值分解'])
        self.assertIn('奇异值分解', summary)


if __name__ == '__main__':
    unittest.main()

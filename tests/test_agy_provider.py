"""Local Antigravity (agy) provider: model whitelist, JSON extraction and the sandboxed vision facade."""
import base64
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.ai import agy_provider as agy
from src.ai.summarizer import Summarizer


def _stream(response, status='SUCCESS'):
    event = {'event': 'result', 'result': {'status': status, 'response': response,
                                           'usage': {'input_tokens': 3, 'output_tokens': 2}}}
    return (json.dumps(event) + '\n').encode()


class FakeProcess:
    last_args = None
    last_input = None

    def __init__(self, args, **_kwargs):
        FakeProcess.last_args = args
        self.returncode = 0

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def communicate(self, data=None, timeout=None):
        FakeProcess.last_input = data
        return self.reply, b''


class AgyProviderTests(unittest.TestCase):
    def test_model_whitelist_and_flag(self):
        self.assertEqual(agy.normalize_agy_model('gemini-4-neon-high'), 'gemini-4-neon-high')
        self.assertEqual(agy.normalize_agy_model('evil; rm -rf'), agy.DEFAULT_AGY_MODEL)
        self.assertTrue(agy.is_agy_enabled({'AGY_ENABLED': 'True'}))
        self.assertFalse(agy.is_agy_enabled({}))

    def test_json_object_is_extracted_from_fenced_reply(self):
        self.assertEqual(json.loads(agy._extract_json_object('```json\n{"a": 1}\n```')), {'a': 1})
        self.assertEqual(json.loads(agy._extract_json_object('前言 {"a": 2} 后记')), {'a': 2})
        with self.assertRaises(ValueError):
            agy._extract_json_object('no json here')

    def test_summary_runs_in_tool_free_sandbox(self):
        FakeProcess.reply = _stream('# 笔记')
        with patch.object(agy, 'find_agy_executable', return_value='agy'), \
                patch.object(agy.subprocess, 'Popen', FakeProcess):
            text, model = agy.summarize_with_agy('prompt', model='gemini-4-neon-medium')
        self.assertEqual((text, model), ('# 笔记', 'antigravity/gemini-4-neon-medium'))
        self.assertIn('--sandbox', FakeProcess.last_args)
        settings = json.loads(FakeProcess.last_args[FakeProcess.last_args.index('--settings') + 1])
        self.assertFalse(settings['allowNonWorkspaceAccess'])
        self.assertIn('command(*)', settings['permissions']['deny'])

    def test_vision_client_stages_images_and_returns_openai_shape(self):
        FakeProcess.reply = _stream('```json\n{"figures": []}\n```')
        image = 'data:image/jpeg;base64,' + base64.b64encode(b'\xff\xd8fake').decode()
        messages = [{'role': 'user', 'content': [
            {'type': 'text', 'text': 'pick'}, {'type': 'image_url', 'image_url': {'url': image}}]}]
        with patch.object(agy, 'find_agy_executable', return_value='agy'), \
                patch.object(agy.subprocess, 'Popen', FakeProcess):
            client = agy.AgyVisionClient(model='gemini-4-neon-low')
            reply = client.with_options(max_retries=0).chat.completions.create(
                model='antigravity/gemini-4-neon-low', messages=messages,
                response_format={'type': 'json_object'})
        self.assertEqual(reply.choices[0].finish_reason, 'stop')
        self.assertEqual(json.loads(reply.choices[0].message.content), {'figures': []})
        self.assertIn(b'candidate_01.jpg', FakeProcess.last_input)

    def test_summarizer_falls_back_to_agy_figure_client_without_deepseek(self):
        with patch.dict('os.environ', {'AGY_ENABLED': 'true', 'AGY_MODEL': 'gemini-4-neon-low'}), \
                patch('src.ai.summarizer.config.resolve_model_providers', return_value=[]):
            client, model = Summarizer().summary_figure_client()
        self.assertIsInstance(client, agy.AgyVisionClient)
        self.assertEqual(model, 'antigravity/gemini-4-neon-low')


if __name__ == '__main__':
    unittest.main()

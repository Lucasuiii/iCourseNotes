"""No external calls. Exercise both protocols through real HTTP on loopback."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import unittest
from unittest.mock import patch

from src.ai import desktop_api as api
from src.ai.summarizer import Summarizer
from src.pipeline.summary_review import _model_id


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(api.configure, None)
        self.calls = []
        calls = self.calls

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                calls.append((self.path, self.headers, {}))
                if self.path.startswith('/redirect'):
                    self.send_response(302)
                    self.send_header('Location', '/v1/models')
                    self.end_headers()
                    return
                self.reply({'data': [{'id': 'example'}, {'id': 'example'}, {}]})

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                calls.append((self.path, self.headers, data))
                if self.path.endswith('/messages'):
                    self.reply({'content': [{'type': 'thinking'}, {'type': 'text', 'text': '{"answer":1}'}],
                                'stop_reason': 'end_turn', 'usage': {'input_tokens': 9, 'output_tokens': 4}})
                else:
                    self.reply({'choices': [{'message': {'content': '课程笔记'}, 'finish_reason': 'stop'}]})

            def reply(self, body):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True).start()
        self.base = 'http://127.0.0.1:' + str(server.server_port)
        self.oai = dict(kind='openai', base=self.base+'/v1/', key='oai-test', model='text', maxTokens=4096)
        self.claude = dict(kind='anthropic', base=self.base, key='claude-test', model='vision', maxTokens=8192)
        routes = {name: dict(self.oai, model=name) for name in api.TASKS}
        routes.update(vision=self.claude, review=dict(self.claude, model='critic'))
        api.configure(json.dumps(routes))

    def test_deepseek_effort_overrides_task_as_a_pair(self):
        service = dict(self.oai, kind='deepseek', base='https://api.deepseek.com/v1')
        reply = dict(choices=[dict(message=dict(content='ok'), finish_reason='stop')])
        for effort in (None, 'off', 'low', 'high', 'max'):
            profile = dict(service, effort=effort) if effort else service
            api.configure(json.dumps(dict.fromkeys(api.TASKS, profile)))
            self.assertEqual(api.route_snapshot('summary').get('effort'), effort)
            for mode, level in [('enabled', 'high'), ('disabled', None), (None, None)]:
                with self.subTest(effort=effort, task=mode), patch.object(api, 'request', return_value=reply) as request:
                    client, model = api.route('summary')
                    client.create(model=model, messages=[], max_tokens=2048,
                                  extra_body={'thinking': {'type': mode}} if mode else None,
                                  reasoning_effort=level)
                    body = request.call_args.kwargs['body']
                    self.assertEqual(body['max_tokens'], 2048)
                    expected_mode = mode if effort is None else 'disabled' if effort == 'off' else 'enabled'
                    self.assertEqual(body.get('thinking', {}).get('type'), expected_mode)
                    if effort == 'off':
                        self.assertNotIn('reasoning_effort', body)
                    else:
                        self.assertEqual(body.get('reasoning_effort'), effort or level)
        with self.assertRaises(ValueError):
            api.configure(json.dumps(dict.fromkeys(api.TASKS, dict(service, effort='invalid'))))

    def test_models_and_redirect(self):
        self.assertEqual(api.models(self.oai), ['example'])
        self.assertEqual(api.models(dict(self.claude, base=self.base+'/v1')), ['example'])
        self.assertEqual([x[0] for x in self.calls], ['/v1/models']*2)
        with self.assertRaises(RuntimeError):
            api.models(dict(self.oai, base=self.base+'/redirect'))
        self.assertEqual(len(self.calls), 3)

    def test_mixed_agent_routes(self):
        routes = {name: dict(self.oai, model=name) for name in api.TASKS}
        routes['summary'] = dict(kind='antigravity', key='', base='', model='new-model-2027', maxTokens=32768)
        api.configure(json.dumps(routes))
        client, model = api.route('summary')
        with patch('src.ai.agy_provider.vision_chat_with_agy') as turn:
            client.create(model=model, messages=[{'role':'user', 'content':'example'}])
            self.assertEqual(turn.call_args.kwargs['model'], 'new-model-2027')
            self.assertNotIn('oai-test', str(turn.call_args))
            with self.assertRaises(ValueError):
                client.create(model='wrong', messages=[])
            turn.assert_called_once()
        self.assertEqual(self.calls, [])
        client, model = api.route('review')
        client.create(model=model, messages=[{'role':'user', 'content':'example'}])
        self.assertEqual(self.calls[0][2]['model'], 'review')
        for invalid in [{'key':'secret'}, {'base':'https://example.org'}, {'model':'invalid id'}]:
            with self.assertRaises(ValueError):
                api.configure(json.dumps(dict(routes, summary=dict(routes['summary'], **invalid))))

    def test_routes(self):
        summary = Summarizer()
        with patch('src.ai.summarizer.enrich_summary', side_effect=lambda text, **kw: text):
            self.assertEqual(summary.summarize('模拟课', '内容'), ('课程笔记', 'openai/summary'))
        path, headers, body = self.calls.pop()
        self.assertEqual((path, headers['Authorization'], body['model']), ('/v1/chat/completions','Bearer oai-test','summary'))
        self.assertNotIn('x-api-key', headers)
        self.assertEqual(_model_id(*summary.summary_review_client()), 'anthropic/critic')
        self.assertEqual(api.route('revision')[1], 'revision')
        self.assertEqual(api.route('transcript')[1], 'transcript')
        client, model = summary.summary_figure_client()
        r = client.with_options(max_retries=0).chat.completions.create(model=model, messages=[
            {'role':'system','content':'instructions'}, {'role':'user','content':[
                {'type':'text','text':'read'}, {'type':'image_url','image_url':{'url':'data:image/png;base64,YQ=='}}]}],
            extra_body={'thinking':{'type':'disabled'}}, response_format={'type':'json_object'}, reasoning_effort='high')
        path, headers, body = self.calls.pop()
        self.assertEqual((path, headers['x-api-key'], headers['anthropic-version']), ('/v1/messages','claude-test','2023-06-01'))
        self.assertNotIn('Authorization', headers)
        self.assertEqual(set(body), {'model','system','messages','max_tokens'})
        self.assertEqual(body['messages'][0]['content'][1]['source']['data'], 'YQ==')
        self.assertEqual(r.choices[0].message.content, '{"answer":1}')
        self.assertEqual(r.usage.prompt_tokens, 9)

    def test_compatibility_switches(self):
        client = api.Client(dict(self.oai, completionTokens=True, jsonMode=False))
        client.create(model='test', messages=[], max_tokens=6000, extra_body={'thinking':{}}, reasoning_effort='high',
                      response_format={'type':'json_object'})
        self.assertEqual(self.calls[-1][2], {'model':'test','messages':[], 'max_completion_tokens':4096})

    def test_incomplete_response_fails_once(self):
        with patch.object(api, 'request', return_value={'content': [], 'stop_reason':'max_tokens'}) as request:
            with self.assertRaises(ValueError):
                api.Client(self.claude).create(model='test', messages=[])
            request.assert_called_once()

    def test_invalid_addresses_and_incomplete_routes(self):
        for address in ['http://example.org', 'https://a:b@example.org', 'https://example.org?key=1',
                        'https://example.org/v1/messages', 'http://127.0.0.1.evil.org', 'file:///tmp']:
            with self.assertRaises(ValueError):
                api.endpoint(dict(self.oai, base=address))
        with self.assertRaises(ValueError):
            api.configure('{"summary":{}}')
        self.assertIsNone(api.route('summary'))

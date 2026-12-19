"""Exercise CLI protocols without a real sign-in or paid requests."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from src.ai import cli_provider as cli, desktop_api as api

FAKE = r'''
import json, sys, os
from pathlib import Path
args = sys.argv[1:]
def value(k): return args[args.index(k)+1]
assert not {'ICOURSE_AI_ROUTES','DEEPSEEK_API_KEY','STUID','UISPSW','DB_ENCRYPTION_KEY'} & os.environ.keys()
assert not any('练习' in a for a in args)
if args[0]=='app-server':
    assert [json.loads(input())['method'] for _ in range(3)] == ['initialize','initialized','model/list']
    print(json.dumps(dict(id=2,result=dict(data=[dict(model='test-2',displayName='Test Model', supportedReasoningEfforts=[dict(reasoningEffort='high'), dict(reasoningEffort='ultra')])]))),flush=True)
elif args[0]=='exec':
    assert args[args.index('model_reasoning_effort="high"')-1] == '-c'
    assert '--ephemeral' in args and '--ignore-user-config' in args and value('--sandbox')=='read-only'
    assert 'shell_tool' in args and 'apps' in args and '--no-subagents' in args
    assert Path(value('--image')).read_bytes()==b'picture'
    assert '练习' in sys.stdin.read()
    Path(value('--output-last-message')).write_text('{"ok":true}')
else:
    assert value('--input-format') == value('--output-format') == 'stream-json'
    assert '--safe-mode' in args and value('--tools')=='' and '--no-session-persistence' in args
    item=json.loads(input())
    if item['type']=='control_request':
        print(json.dumps(dict(type='control_response',response=dict(response=dict(models=[
            dict(value='test-3[1m]',displayName='Claude Example', supportedEffortLevels=['max'])])))),flush=True)
    else:
        assert value('--effort') == 'max'
        assert value('--model')=='test-3[1m]'
        content=item['message']['content']
        assert content[0]['text']=='练习' and content[1]['source']['data']=='cGljdHVyZQ=='
        print(json.dumps(dict(type='system',subtype='init')))
        print(json.dumps(dict(type='result',subtype='success',result='{"ok":true}')))
'''


@unittest.skipUnless(os.name == 'posix', 'macOS CLI adapter')
class AgentTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(api.configure, None)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        exe = Path(temp.name)/'fake'
        exe.write_text('#!' + sys.executable + '\n' + FAKE)
        exe.chmod(0o700)
        stub = patch.object(cli, 'executable', return_value=exe)
        stub.start()
        self.addCleanup(stub.stop)

    def test_catalog_and_per_task_multimodal(self):
        routes = {}
        for task in api.TASKS:
            kind = 'codex' if task == 'summary' else 'claude'
            routes[task] = dict(kind=kind, model='test-2' if kind=='codex' else 'test-3[1m]',
                                base='', key='', maxTokens=4096, effort='high' if kind == 'codex' else 'max')
        api.configure(json.dumps(routes))
        with patch.dict(os.environ, {'STUID':'secret', 'DEEPSEEK_API_KEY':'secret', 'ICOURSE_AI_ROUTES':'private'}):
            for task in ['summary','review']:
                client, model = api.route(task)
                catalog = cli.catalog(client.protocol)
                self.assertIn(model, catalog['models'])
                self.assertEqual(catalog['efforts'][model], [routes[task]['effort']])
                self.assertEqual(api.route_snapshot(task)['effort'], routes[task]['effort'])
                response = client.create(model=model, messages=[dict(role='user', content=[
                    dict(type='text', text='练习'),
                    dict(type='image_url', image_url=dict(url='data:image/jpeg;base64,cGljdHVyZQ=='))])])
                self.assertEqual(json.loads(response.choices[0].message.content), {'ok':True})
                with self.assertRaises(ValueError):
                    client.create(model='other', messages=[])
        for bad in [dict(effort='--bad'), dict(key='private'),dict(base='https://example.org'),dict(model='--model')]:
            with self.assertRaises(ValueError):
                api.configure(json.dumps(dict(routes, summary=dict(routes['summary'], **bad))))

    def test_default_omits_effort(self):
        for kind in cli.KINDS:
            with patch.object(cli, 'launch', side_effect=RuntimeError('stop')) as launch:
                with self.assertRaisesRegex(RuntimeError, 'stop'):
                    api.Client(dict(kind=kind, model='example')).create(
                        model='example', messages=[], reasoning_effort='high')
                args = launch.call_args.args[1]
                self.assertFalse(any('effort' in arg for arg in args))

    def test_deepseek_metadata_preserves_service_id(self):
        result = dict(data=[dict(id='deepseek-flash', name='DeepSeek-V4.1-Flash', context_window=1048576),
                            dict(id='future-id'),dict(id='bad id')])
        with patch.object(api, 'request', return_value=result):
            self.assertEqual(api.model_catalog({}), {'deepseek-flash':'DeepSeek-V4.1-Flash · 1024K 上下文',
                                                      'future-id':'future-id'})

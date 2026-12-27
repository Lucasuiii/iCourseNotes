import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from src.ai.codex_thread import CodexThread
from src.ai import side_question


def start_result():
    return dict(thread=dict(id='t1', ephemeral=True), sandbox=dict(type='readOnly', networkAccess=False),
                isolatedDynamicTools=True, modelProvider='openai', approvalPolicy='never', instructionSources=[])


def fake_process(start, *messages):
    replies = [dict(id=1, result={}), dict(id=2, result=start), *messages]
    return Mock(stdout=iter(json.dumps(msg).encode() for msg in replies))


def notification(method, **params):
    return dict(method=method, params=dict(threadId='t1', **params))


class CodexThreadTests(unittest.TestCase):
    def test_verify_isolation_before_sending(self):
        for change in [dict(thread=dict(id='t1')), dict(thread=dict(id='t1', ephemeral=True, path='/saved')),
                       dict(isolatedDynamicTools=False), dict(sandbox=dict(type='workspaceWrite', networkAccess=False)),
                       dict(sandbox=dict(type='readOnly', networkAccess=True)), dict(approvalPolicy='onRequest'),
                       dict(modelProvider='custom'), dict(instructionSources=['repo'])]:
            proc = fake_process({**start_result(), **change})
            with self.subTest(change=change), self.assertRaises(ValueError):
                CodexThread(proc).start(dict(model='default'), '/tmp')
            self.assertEqual([json.loads(c.args[0])['method'] for c in proc.stdin.write.call_args_list],
                             ['initialize', 'initialized', 'thread/start'])

    def test_only_matching_events_and_final_answer(self):
        proc = fake_process(start_result(), dict(id=3, result=dict(turn=dict(id='u1'))),
            dict(method='item/agentMessage/delta', params=dict(threadId='other', turnId='u1', delta='wrong')),
            notification('item/agentMessage/delta', turnId='other', delta='wrong'),
            notification('item/agentMessage/delta', turnId='u1', delta='hello'),
            notification('item/completed', turnId='u1', item=dict(type='reasoning', summary=['summary'], content=['private'])),
            notification('item/completed', turnId='u1', item=dict(type='agentMessage', text='hello')),
            notification('thread/tokenUsage/updated', turnId='u1', tokenUsage=dict(last=dict(cachedInputTokens=31))),
            notification('turn/completed', turn=dict(id='u1', status='completed')))
        rpc = CodexThread(proc)
        rpc.start(dict(model='default'), '/tmp')
        self.assertEqual(list(rpc.events('ping', 'medium', dict(mime='image/png', data='YQ=='))), [
            ('delta', 'hello'), ('summary', 'summary'), ('cache', '31'), ('final', 'hello')])

        inputs = json.loads(proc.stdin.write.call_args.args[0])['params']['input']
        self.assertEqual(inputs[-1], dict(type='image', url='data:image/png;base64,YQ=='))

    def test_resume_verifies_last_turn_and_tools_before_submission(self):
        saved = dict(session='t1', cursor='expected')
        for change in ('ok', 'wrong thread', 'new turn', 'tools'):
            thread = dict(id='other' if change == 'wrong thread' else 't1', ephemeral=False,
                          path='/fixture', turns=[dict(status='completed', id='new' if change == 'new turn' else 'expected')])
            start = dict(start_result(), thread=thread, isolatedDynamicTools=None)
            servers = [dict(tools={'unexpected': {}}, resources=[], resourceTemplates=[])] if change == 'tools' else []
            proc = fake_process(start, dict(id=3, result=dict(data=servers)))
            rpc = CodexThread(proc)
            rpc.initialize()
            with self.subTest(change=change):
                if change == 'ok':
                    rpc.start(dict(model='default'), '/tmp', persistent=True, saved=saved)
                    self.assertEqual(rpc.thread, 't1')
                else:
                    with self.assertRaises(ValueError):
                        rpc.start(dict(model='default'), '/tmp', persistent=True, saved=saved)
                self.assertNotIn('turn/start', [json.loads(c.args[0])['method'] for c in proc.stdin.write.call_args_list])

    def test_fallback_only_before_submission(self):
        config = dict(kind='codex', model='default')
        request = dict(id='chat', noteID='d1', scope='selection', turns=[dict(id='q', question='private')])
        for ready in (True, False):
            proc = fake_process(start_result() if ready else {}, dict(id=3, error=dict(code=-1)))
            live = side_question.LiveAgent()
            with patch('src.ai.cli_provider.launch', return_value=proc), patch('src.ai.cli_provider.stop'), \
                    patch.object(side_question, 'emit'), patch.object(side_question, 'launch', side_effect=RuntimeError) as fallback:
                try:
                    with self.assertRaises(ValueError if ready else RuntimeError):
                        side_question.answer(None, request, config, live)
                    self.assertEqual(fallback.call_count, 0 if ready else 1)
                    self.assertEqual(sum(b'private' in c.args[0] for c in proc.stdin.write.call_args_list), int(ready))
                finally:
                    live.close()

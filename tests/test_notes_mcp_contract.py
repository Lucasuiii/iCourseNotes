"""Exercise both desktop MCP entry points with the same requests."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

from windows_app import mcp_server as windows

if sys.platform == 'win32':
    raise unittest.SkipTest('The macOS bridge requires fcntl. Run this contract suite on Linux or macOS.')

BRIDGE = Path(__file__).resolve().parents[1] / 'macos-app' / 'bridge'
with patch.object(sys, 'path', [str(BRIDGE), *sys.path]):
    import notes_mcp as mac
    from bridge_runtime import Refused as MacRefused

READ_ONLY = {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False}
EXPECTED_TOOLS = ['list_notes', 'search_notes', 'read_note', 'list_annotations', 'get_note_figure']


def request(server, method, **params):
    return server.handle_message({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params})


def call(server, name, **arguments):
    return request(server, 'tools/call', name=name, arguments=arguments)['result']


class NotesMCPContractTest(unittest.TestCase):
    targets = [
        (mac, ['all', 'data', 'local', 'archive', 'external'], (MacRefused,)),
        (windows, ['all', 'data', 'local'], (windows.Refused, windows.ClientError)),
    ]

    def test_initialize_tools_and_notifications(self):
        for mod, sources, _ in self.targets:
            with self.subTest(platform=mod.__name__):
                server = mod.MCPServer(Mock(bridge=Mock(Refused=MacRefused)))
                for version, expected in (('2025-06-18', '2025-06-18'), ('2024-11-05', '2024-11-05'),
                                          ('1999-01-01', '2025-03-26')):
                    res = request(server, 'initialize', protocolVersion=version)['result']
                    self.assertEqual(res['protocolVersion'], expected)
                    self.assertEqual(res['capabilities'], {'tools': {'listChanged': False}})
                    self.assertEqual(res['serverInfo']['name'], 'icoursenotes-local')
                tools = request(server, 'tools/list')['result']['tools']
                self.assertEqual([t['name'] for t in tools], EXPECTED_TOOLS)
                self.assertTrue(all(t['annotations'] == READ_ONLY for t in tools))
                self.assertEqual(tools[0]['inputSchema']['properties']['source']['enum'], sources)
                self.assertIsNone(server.handle_message({'jsonrpc': '2.0', 'method': 'notifications/initialized'}))
                self.assertEqual(request(server, 'ping')['result'], {})
                self.assertEqual(request(server, 'no/such')['error']['code'], -32601)
                self.assertEqual(request(server, 'tools/call', name='no_tool')['error']['code'], -32602)

    def test_dispatch_formatting_and_errors(self):
        for mod, _, refusals in self.targets:
            with self.subTest(platform=mod.__name__):
                repo = Mock(bridge=Mock(Refused=MacRefused))
                server = mod.MCPServer(repo)
                repo.search_notes.return_value = {'results': [{'note_id': 'data:42'}]}
                result = call(server, 'search_notes', query='极限', include_transcript=True)
                self.assertEqual(json.loads(result['content'][0]['text']), repo.search_notes.return_value)
                repo.search_notes.assert_called_once_with(
                    query='极限', course=None, term=None, include_transcript=True, limit=12,
                )
                repo.read_note.return_value = dict(
                    note_id='data:42', sub_id='42', course_title='高等数学', date='2026-10-12',
                    title='极限', term_label='2026秋', source='data', summary='正文内容',
                    transcript_chars=6, asr_transcript_chars=0, transcript='整理转录文本',
                    annotations=[dict(kind='highlight', display_tag='待复习', quote='ε-δ', note='第一行\n第二行')],
                )
                note = call(server, 'read_note', note_id='data:42', include_transcript=True)
                repo.read_note.assert_called_once_with(
                    note_id='data:42', include_transcript=True, include_asr=False, include_annotations=True,
                )
                for text in ('# 高等数学 — 2026-10-12 极限', '**[待复习] 重点摘录**：「ε-δ」', '> 第二行', '## 课堂整理转录'):
                    self.assertIn(text, note['content'][0]['text'])
                repo.get_note_figure.return_value = dict(
                    course_title='高等数学', date='', title='极限', index=1, total=2,
                    timestamp='01:05', mime='image/png', data='aGVsbG8=', figure_id='abc123', caption='',
                )
                fig = call(server, 'get_note_figure', note_id='data:42', figure_id='abc123')
                self.assertEqual(fig['content'][1], {'type': 'image', 'data': 'aGVsbG8=', 'mimeType': 'image/png'})
                for exc in refusals:
                    repo.list_notes.side_effect = exc('无权访问此笔记')
                    result = call(server, 'list_notes')
                    self.assertTrue(result['isError'])
                    self.assertEqual(result['content'][0]['text'], '无权访问此笔记')
                repo.list_notes.side_effect = ValueError('secret-token-leak')
                err = call(server, 'list_notes')
                self.assertTrue(err['isError'])
                self.assertEqual(err['content'][0]['text'], '读取失败（ValueError）')

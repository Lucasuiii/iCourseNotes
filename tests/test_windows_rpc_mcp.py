import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


class McpAndCliTests(unittest.TestCase):
    def test_windows_mcp_server_read_only_tools_and_concurrent_controller_lock(self):
        import base64
        from scripts.local_history import annotations as ann_mod
        from scripts.local_history.storage import Store
        from windows_app.controller import Controller
        from windows_app.mcp_server import MCPServer, NotesRepository
        from windows_app.settings import Settings

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            key = Settings(ws).load()['local_key']
            # Seed one encrypted remote note with a figure and one encrypted local note
            cache_store = Store(ws / 'notes-cache', key)
            fig_bytes = base64.b64encode(b'\x89PNG\r\n\x1a\nfake').decode('ascii')
            remote_payload = {
                'id': 'data:555',
                'sub_id': '555',
                'course_id': '101',
                'course_title': '数值分析',
                'date': '2026-12-10',
                'title': '牛顿迭代法',
                'term_label': '2026-2027 秋季学期',
                'source': 'data',
                'summary': '## 收敛阶\n\n牛顿法具有局部二阶收敛性。',
                'transcript': '老师讲解了二阶收敛证明。',
                'figures': {
                    'figures': [{
                        'id': 'abcdef1234567890',
                        'caption': '收敛曲线示意',
                        'seconds': 125,
                        'mime': 'image/png',
                        'data': fig_bytes,
                    }],
                },
            }
            cache_store.save('lecture-555.enc', remote_payload)
            cache_store.save('index.enc', {
                'lectures': [{
                    'id': 'data:555',
                    'figures': 1,
                    'sub_id': '555',
                    'course_id': '101',
                    'course_title': '数值分析',
                    'date': '2026-12-10',
                    'title': '牛顿迭代法',
                    'term_label': '2026-2027 秋季学期',
                    'source': 'data',
                }],
            })

            q_store = Store(ws / 'queue', key)
            q_store.save('queue.enc', {
                'paused': False,
                'jobs': [{'id': '9001', 'kind': 'campus', 'course_id': '202', 'sub_id': '888', 'title': '特征值', 'course_title': '矩阵论', 'date': '2026-12-12', 'status': 'complete'}],
            })
            Store(ws / 'jobs' / '9001', key).save('note.enc', {
                'id': 'local:9001',
                'sub_id': '888',
                'course_id': '202',
                'course_title': '矩阵论',
                'date': '2026-12-12',
                'title': '特征值',
                'term_label': '个人笔记',
                'source': 'local',
                'summary': '## 谱定理\n\n实对称矩阵可正交对角化。',
                'transcript': '',
            })

            ann_store = Store(ws / 'annotations', key)
            ann_mod.upsert_item(ann_store, {
                'note_id': 'data:555',
                'sub_id': '555',
                'course_id': '101',
                'course_title': '数值分析',
                'date': '2026-12-10',
                'lecture_title': '牛顿迭代法',
                'kind': 'highlight',
                'tag': '待复习',
                'quote': '局部二阶收敛性',
                'note': '考试常考',
            })

            ann_mod.upsert_item(ann_store, {
                'note_id': 'g555', 'kind': 'highlight', 'quote': 'sample', 'note': '外部独有',
            })

            # Hold the live Controller open (locking queue/run.lock) while MCP queries all tools!
            ctrl = Controller(ws)
            try:
                srv = MCPServer(NotesRepository(ws))
                init = srv.handle_message({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-03-26'}})
                self.assertEqual(init['result']['serverInfo']['name'], 'icoursenotes-local')
                tools = srv.handle_message({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'})['result']['tools']
                self.assertEqual([t['name'] for t in tools], ['list_notes', 'search_notes', 'read_note', 'list_annotations', 'get_note_figure'])

                listed = json.loads(srv.handle_message({
                    'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
                    'params': {'name': 'list_notes', 'arguments': {}},
                })['result']['content'][0]['text'])
                self.assertEqual(listed['total'], 2)
                remote = next(n for n in listed['notes'] if n['note_id'] == 'data:555')
                self.assertEqual(remote['figure_count'], 1)

                searched = json.loads(srv.handle_message({
                    'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call',
                    'params': {'name': 'search_notes', 'arguments': {'query': '二阶收敛'}},
                })['result']['content'][0]['text'])
                self.assertEqual(searched['count'], 1)
                self.assertEqual(searched['results'][0]['note_id'], 'data:555')

                read_res = srv.handle_message({
                    'jsonrpc': '2.0', 'id': 5, 'method': 'tools/call',
                    'params': {'name': 'read_note', 'arguments': {'note_id': 'data:555'}},
                })['result']['content'][0]['text']
                self.assertIn('收敛曲线示意', read_res)
                self.assertNotIn(fig_bytes, read_res)
                self.assertIn('考试常考', read_res)
                self.assertNotIn('外部独有', read_res)
                self.assertEqual([a['note'] for a in ctrl.annotations_for_note('data:555')], ['考试常考'])

                anns = json.loads(srv.handle_message({
                    'jsonrpc': '2.0', 'id': 6, 'method': 'tools/call',
                    'params': {'name': 'list_annotations', 'arguments': {'unresolved_only': True}},
                })['result']['content'][0]['text'])
                self.assertEqual(anns['total'], 1)
                self.assertEqual(anns['unresolved_count'], 1)

                fig_res = srv.handle_message({
                    'jsonrpc': '2.0', 'id': 7, 'method': 'tools/call',
                    'params': {'name': 'get_note_figure', 'arguments': {'note_id': 'data:555', 'figure_id': 'abcdef'}},
                })['result']
                self.assertFalse(fig_res['isError'])
                self.assertEqual(fig_res['content'][1]['type'], 'image')
                self.assertEqual(fig_res['content'][1]['mimeType'], 'image/png')
                self.assertEqual(fig_res['content'][1]['data'], fig_bytes)
            finally:
                ctrl.close()

    def test_windows_mcp_config_install_uninstall_and_rpc_handlers(self):
        import os
        import tomllib
        from windows_app import mcp_config, rpc

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            ws = base / 'workspace'
            ws.mkdir()
            home = base / 'home'
            appdata = base / 'appdata'
            (home / '.gemini' / 'config').mkdir(parents=True)
            (home / '.codex').mkdir(parents=True)
            appdata.mkdir(parents=True)

            # Seed existing user settings in JSON and TOML
            ag_cfg = home / '.gemini' / 'config' / 'mcp_config.json'
            ag_cfg.write_text(json.dumps({'mcpServers': {'other': {'command': 'foo'}}}), encoding='utf-8')
            codex_cfg = home / '.codex' / 'config.toml'
            codex_cfg.write_text('model = "gpt-5"\n\n[mcp_servers.other]\ncommand = "bar"\n', encoding='utf-8')

            with patch.dict(os.environ, {'ICOURSE_MCP_HOME': str(home), 'ICOURSE_MCP_APPDATA': str(appdata)}):
                status0 = mcp_config.mcp_status_payload(ws)
                self.assertEqual(status0['detected_count'], 2)
                self.assertEqual(status0['connected_count'], 0)

                srv = rpc.RpcServer(lambda _w: None, ws, max_workers=1)
                try:
                    installed = srv.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'mcp.install'})['result']
                    self.assertTrue(installed['up_to_date'])
                    self.assertEqual(installed['connected_count'], 2)

                    ag_data = json.loads(ag_cfg.read_text(encoding='utf-8'))
                    self.assertIn('other', ag_data['mcpServers'])
                    self.assertEqual(ag_data['mcpServers']['icoursenotes']['args'][1], 'windows_app.mcp_server')

                    codex_data = tomllib.loads(codex_cfg.read_text(encoding='utf-8'))
                    self.assertEqual(codex_data['model'], 'gpt-5')
                    self.assertIn('other', codex_data['mcp_servers'])
                    self.assertEqual(codex_data['mcp_servers']['icoursenotes']['args'][1], 'windows_app.mcp_server')

                    # Idempotent re-install
                    installed2 = srv.dispatch({'jsonrpc': '2.0', 'id': 2, 'method': 'mcp.install'})['result']
                    self.assertTrue(installed2['up_to_date'])

                    # Uninstall preserves unrelated entries
                    uninstalled = srv.dispatch({'jsonrpc': '2.0', 'id': 3, 'method': 'mcp.uninstall', 'params': {'agent': 'codex'}})['result']
                    self.assertEqual(uninstalled['connected_count'], 1)
                    codex_after = tomllib.loads(codex_cfg.read_text(encoding='utf-8'))
                    self.assertIn('other', codex_after['mcp_servers'])
                    self.assertNotIn('icoursenotes', codex_after['mcp_servers'])

                    # Malformed JSON/TOML refused without overwriting
                    ag_cfg.write_text('{bad json', encoding='utf-8')
                    err = srv.dispatch({'jsonrpc': '2.0', 'id': 4, 'method': 'mcp.install', 'params': {'agent': 'antigravity'}})
                    self.assertIn('error', err)
                    self.assertEqual(ag_cfg.read_text(encoding='utf-8'), '{bad json')
                finally:
                    srv.close()

            # Verify Windows npm-installed codex.exe detection uses host Path class
            host_path_cls = type(Path())
            codex_exe = (
                appdata / 'npm' / 'node_modules' / '@openai' / 'codex' / 'node_modules' / '@openai'
                / 'codex-win32-x64' / 'vendor' / 'x86_64-pc-windows-msvc' / 'bin' / 'codex.exe'
            )
            codex_exe.parent.mkdir(parents=True, exist_ok=True)
            codex_exe.write_bytes(b'MZ')
            with patch('src.ai.cli_provider.os.name', 'nt'), \
                 patch('src.ai.cli_provider.Path', host_path_cls), \
                 patch('windows_app.mcp_config.os.name', 'nt'), \
                 patch('windows_app.mcp_config.Path', host_path_cls), \
                 patch('src.ai.cli_provider.shutil.which', return_value=None), \
                 patch.dict(os.environ, {'APPDATA': str(appdata), 'HOME': str(home), 'USERPROFILE': str(home), 'ICOURSE_MCP_HOME': ''}):
                catalog = {a['id']: a for a in mcp_config.mcp_agents_catalog()}
                self.assertTrue(catalog['codex']['detected'])

    def test_cli_provider_finds_windows_npm_native_codex_exe(self):
        from src.ai import cli_provider

        with tempfile.TemporaryDirectory() as tmp:
            appdata = Path(tmp)
            codex_exe = (
                appdata
                / 'npm'
                / 'node_modules'
                / '@openai'
                / 'codex'
                / 'node_modules'
                / '@openai'
                / 'codex-win32-x64'
                / 'vendor'
                / 'x86_64-pc-windows-msvc'
                / 'bin'
                / 'codex.exe'
            )
            codex_exe.parent.mkdir(parents=True, exist_ok=True)
            codex_exe.write_bytes(b'MZ')
            host_path_cls = type(Path())
            with patch('src.ai.cli_provider.os.name', 'nt'), \
                 patch('src.ai.cli_provider.Path', host_path_cls), \
                 patch('src.ai.cli_provider.shutil.which', return_value=None), \
                 patch.dict('os.environ', {'APPDATA': str(appdata), 'HOME': str(appdata), 'USERPROFILE': str(appdata)}):
                found = cli_provider.executable('codex')
            self.assertEqual(found, codex_exe)
            self.assertTrue(str(found).endswith('.exe'))


if __name__ == '__main__':
    unittest.main()

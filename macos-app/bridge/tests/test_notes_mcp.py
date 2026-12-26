"""Unit tests for the read-only notes MCP stdio server and bridge MCP config helpers."""
import base64
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bridge_runtime import Workspace
import bridge_mcp
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from scripts.local_history.storage import Store


BRIDGE_DIR = Path(__file__).resolve().parents[1]
MCP_PATH = BRIDGE_DIR / 'notes_mcp.py'


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _jpeg_b64(color: str) -> tuple[str, str]:
    buf = io.BytesIO()
    Image.new('RGB', (24, 24), color).save(buf, format='JPEG')
    raw = buf.getvalue()
    return hashlib.sha256(raw).hexdigest(), base64.b64encode(raw).decode('ascii')


class NotesMCPTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

        self.bridge = Workspace(self.root)
        self.notes_mcp = _load_module('mcp_test_server', MCP_PATH)

        self.bridge.WORK.mkdir(parents=True)
        self.bridge.OUTPUTS.mkdir(parents=True)

        password = 'synthetic-mcp-test-key-' * 2
        self.bridge.store = lambda path: Store(path, password)

        self.fig1_id, self.fig1_b64 = _jpeg_b64('navy')
        self.fig2_id, self.fig2_b64 = _jpeg_b64('teal')

        # 1. Seed published/cached notes store
        cache = self.bridge.notes_store()
        n1_summary = (
            '### 高斯消元法\n\n矩阵初等行变换化为**阶梯形矩阵**。\n\n'
            f'![主元消元板书](#icourse-figure-{self.fig1_id})\n\n'
            f'![秩的不变性证明](#icourse-figure-{self.fig2_id})\n'
        )
        n1 = {
            'sub_id': '1001',
            'course_id': '38404',
            'course_title': '高等代数Ⅰ',
            'date': '2026-11-10',
            'title': '2026-11-10第3-4节',
            'term': '2026-20271',
            'term_label': '2026–2027 秋季学期',
            'source': 'data',
            'summary_model': 'deepseek/deepseek-reasoner',
            'review': {'status': 'passed'},
            'summary': n1_summary,
            'transcript': '老师口述补充：奇异矩阵行列式为零。',
            'figures': {
                'status': 'complete',
                'figures': [
                    {'id': self.fig1_id, 'caption': '主元消元板书', 'seconds': 125.0, 'mime': 'image/jpeg', 'data': self.fig1_b64},
                    {'id': self.fig2_id, 'caption': '秩的不变性证明', 'seconds': 3725.0, 'mime': 'image/jpeg', 'data': self.fig2_b64},
                ],
            },
        }
        n2 = {
            'sub_id': '1002',
            'course_id': '40329',
            'course_title': '概率论基础',
            'date': '2026-11-12',
            'title': '2026-11-12第2-5节',
            'term': '2026-20271',
            'term_label': '2026–2027 秋季学期',
            'source': 'data',
            'summary': '### 柯西-施瓦茨不等式\n\n随机变量二阶矩有界时，$[E(XY)]^2 \\le E(X^2)E(Y^2)$。',
            'transcript': '课堂讨论均方收敛与几乎处处收敛。',
            'figures': {'status': 'complete', 'figures': []},
        }
        cache.save('lecture-1001.enc', n1)
        cache.save('lecture-1002.enc', n2)
        cache.save('index.enc', {
            'revision': 'deadbeef',
            'synced_at': 1700000000.0,
            'course_terms': {'38404': '2026-20271', '40329': '2026-20271'},
            'lectures': [
                {
                    'sub_id': '1001', 'course_id': '38404', 'course_title': '高等代数Ⅰ',
                    'date': '2026-11-10', 'title': '2026-11-10第3-4节',
                    'term': '2026-20271', 'term_label': '2026–2027 秋季学期',
                    'figures': 2, 'summary_chars': len(n1_summary), 'transcript_chars': len(n1['transcript']),
                },
                {
                    'sub_id': '1002', 'course_id': '40329', 'course_title': '概率论基础',
                    'date': '2026-11-12', 'title': '2026-11-12第2-5节',
                    'term': '2026-20271', 'term_label': '2026–2027 秋季学期',
                    'figures': 0, 'summary_chars': len(n2['summary']), 'transcript_chars': len(n2['transcript']),
                },
            ],
        })

        # 2. Seed an unpushed local lecture (no candidate.db needed when summary.md exists)
        ctrl = self.bridge.WORK / 'local-latest-40392-2001-2026-12-06-110000'
        out_dir = self.bridge.OUTPUTS / ctrl.name
        ctrl.mkdir(parents=True)
        out_dir.mkdir(parents=True)
        self.bridge.write_json(ctrl / 'selection.json', {
            'course_id': '40392', 'sub_id': '2001', 'course_title': '算法与数据结构（H）',
            'date': '2026-12-05', 'title': '2026-12-05第6-8节',
        })
        self.bridge.write_json(ctrl / 'execution-status.json', {'status': 'awaiting_content_review'})
        (out_dir / 'summary.md').write_text('### 红黑树旋转与平衡\n\n插入修复只需至多两次旋转。')
        (out_dir / 'transcript.md').write_text('# 课堂整理转录\n\n红黑树黑高保持不变。')

        self.repo = self.notes_mcp.NotesRepository(self.bridge)
        self.server = self.notes_mcp.MCPServer(self.repo)

    def test_stdio_protocol_and_read_only_tools(self):
        msgs = [
            {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18'}},
            {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'ping'},
            {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/list'},
            {'jsonrpc': '2.0', 'id': 4, 'method': 'unknown/method'},
        ]
        raw_in = '\n'.join(json.dumps(m) for m in msgs) + '\n'
        buf_out = io.BytesIO()
        with patch.object(sys, 'path', [str(BRIDGE_DIR), *sys.path]):
            self.notes_mcp.serve_stdio(self.server, stdin=io.BytesIO(raw_in.encode()), stdout=buf_out)
        responses = [json.loads(line) for line in buf_out.getvalue().decode().splitlines()]
        self.assertEqual([r['id'] for r in responses], [1, 2, 3, 4])
        self.assertEqual(responses[0]['result']['protocolVersion'], '2025-06-18')
        self.assertEqual(responses[1]['result'], {})
        tools = responses[2]['result']['tools']
        self.assertEqual(
            [t['name'] for t in tools],
            ['list_notes', 'search_notes', 'read_note', 'list_annotations', 'get_note_figure'],
        )
        for tool in tools:
            self.assertTrue(tool['annotations']['readOnlyHint'])
            self.assertFalse(tool['annotations']['destructiveHint'])
        self.assertEqual(responses[3]['error']['code'], -32601)

    def test_local_title_overlay_matches_original_and_never_rewrites_the_lecture(self):
        store = self.bridge.notes_store()
        entry = dict(course_id='38404', date='2026-11-10', title='2026-11-10第3-4节', topic='矩阵与主元')
        with patch.object(sys, 'path', [str(BRIDGE_DIR), *sys.path]):
            original = self.repo.read_note(note_id='data:1001')
            store.save('titles.enc', {'schema':1, 'items':{'1001':entry}})
            edited = self.repo.read_note(note_id='data:1001')
            self.assertEqual(edited['title'], entry['topic'])
            self.assertEqual(edited['summary'], original['summary'])
            store.save('titles.enc', {'schema':1, 'items':{'1001':dict(entry, title='过期的原题')}})
            self.assertEqual(self.repo.read_note(note_id='data:1001')['title'], original['title'])
            (store.root / 'titles.enc').write_bytes(b'broken')
            self.assertEqual(self.repo.read_note(note_id='data:1001')['title'], original['title'])

    def _sidecar(self, suffix, text, repository=None):
        name = 'local-latest-38404-1001-' + suffix
        control = self.bridge.WORK / name
        control.mkdir()
        (control / 'source.json').write_text(json.dumps({'repository': repository or self.bridge.CLOUD_REPOSITORY}))
        path = self.bridge.OUTPUTS / name / 'asr-transcript.md'
        path.parent.mkdir()
        path.write_text(text)
        return path

    def test_published_asr_uses_only_the_active_repository(self):
        self.bridge.PERSONAL = False
        local = self._sidecar('001', '当前仓库')
        self._sidecar('002', 'other repository', 'fixture/another')
        with patch.object(sys, 'path', [str(BRIDGE_DIR), *sys.path]):
            note = self.repo.read_note(note_id='data:1001', include_asr=True)
            self.assertEqual(note['asr_transcript'], '当前仓库')
            self.assertEqual(note['asr_transcript_chars'], 4)
            with patch.object(self.bridge, 'out') as out:
                self.notes_mcp.bridge_notes.cmd_note(self.bridge, SimpleNamespace(control=None, sub_id='1001'))
                self.assertEqual(out.call_args.args[0]['note']['asr_transcript'], '当前仓库')
            local.unlink()
            self.assertEqual(self.repo.read_note(note_id='data:1001', include_asr=True)['asr_transcript'], '')

    def test_asr_changes_independently_of_cached_note(self):
        with patch.object(sys, 'path', [str(BRIDGE_DIR), *sys.path]):
            def read():
                return self.repo.read_note(note_id='data:1001', include_asr=True)['asr_transcript']
            self.assertEqual(read(), '')
            path = self._sidecar('001', 'first')
            self.assertEqual(read(), 'first')
            path.write_text('second')
            metadata = self.repo.read_note(note_id='data:1001')
            self.assertNotIn('asr_transcript', metadata)
            self.assertEqual(metadata['asr_transcript_chars'], 6)
            self.assertEqual(read(), 'second')
            path.unlink()
            self.assertEqual(read(), '')

    def test_broken_optional_asr_does_not_break_summary_search(self):
        self._sidecar('001', '').write_bytes(b'\xff')
        with patch.object(sys, 'path', [str(BRIDGE_DIR), *sys.path]):
            self.assertGreater(self.repo.search_notes(query='高斯消元法')['count'], 0)
            self.assertIn('高斯消元法', self.repo.read_note(note_id='data:1001')['summary'])

    def test_catalog_read_and_search_follow_published_generation(self):
        with patch.object(sys, 'path', [str(BRIDGE_DIR), *sys.path]):
            self.assertIn('柯西', self.repo.read_note(note_id='data:1002')['summary'])
            self.assertEqual(self.repo.search_notes(query='新版缓存标记')['count'], 0)

            store = self.bridge.notes_store()
            cache = self.bridge.note_cache_module()
            with cache.snapshot(store) as index:
                generation = dict(index, generation='a' * 32)
                for row in generation['lectures']:
                    sid = row['sub_id']
                    note = store.read(cache.filename(index, sid))
                    if sid == '1002':
                        note['summary'] = '新版缓存标记'
                    store.save(cache.filename(generation, sid), note)
                store.save('index.enc', generation)

            self.assertEqual(self.repo.read_note(note_id='data:1002')['summary'], '新版缓存标记')
            hits = self.repo.search_notes(query='新版缓存标记')['results']
            self.assertEqual([row['note_id'] for row in hits], ['data:1002'])

    def test_list_search_read_and_lazy_image_loading(self):
        with patch.object(sys, 'path', [str(BRIDGE_DIR), *sys.path]):
            listed = self.repo.list_notes()
            self.assertEqual(listed['total'], 3)
            # Never leaks local filesystem paths or image payloads
            serialized = json.dumps(listed, ensure_ascii=False)
            self.assertNotIn(str(self.root), serialized)
            self.assertNotIn(self.fig1_b64, serialized)

            filtered = self.repo.list_notes(course='概率论')
            self.assertEqual([x['note_id'] for x in filtered['notes']], ['data:1002'])

            # Heading/summary search excludes transcript unless requested
            s1 = self.repo.search_notes(query='奇异矩阵')
            self.assertEqual(s1['count'], 0)
            s2 = self.repo.search_notes(query='奇异矩阵', include_transcript=True)
            self.assertEqual([r['note_id'] for r in s2['results']], ['data:1001'])

            s3 = self.repo.search_notes(query='红黑树 旋转')
            self.assertEqual(s3['results'][0]['sub_id'], '2001')

            # read_note omits base64 images & transcript by default
            read_resp = self.server.handle_message({
                'jsonrpc': '2.0', 'id': 10, 'method': 'tools/call',
                'params': {'name': 'read_note', 'arguments': {'note_id': 'data:1001'}},
            })
            text_out = read_resp['result']['content'][0]['text']
            self.assertIn('主元消元板书', text_out)
            self.assertIn(self.fig1_id, text_out)
            self.assertIn('[1:02:05]', text_out)
            self.assertNotIn(self.fig1_b64, text_out)
            self.assertNotIn('奇异矩阵行列式为零', text_out)

            # Explicit include_transcript=True unlocks transcript
            read_tr = self.server.handle_message({
                'jsonrpc': '2.0', 'id': 11, 'method': 'tools/call',
                'params': {'name': 'read_note', 'arguments': {'note_id': '1001', 'include_transcript': True}},
            })
            self.assertIn('奇异矩阵行列式为零', read_tr['result']['content'][0]['text'])

            # get_note_figure lazy-loads only the requested image as native MCP ImageContent
            fig_by_idx = self.server.handle_message({
                'jsonrpc': '2.0', 'id': 12, 'method': 'tools/call',
                'params': {'name': 'get_note_figure', 'arguments': {'note_id': 'data:1001', 'figure_id': '1'}},
            })
            self.assertFalse(fig_by_idx['result']['isError'])
            c1 = fig_by_idx['result']['content']
            self.assertEqual([x['type'] for x in c1], ['text', 'image'])
            self.assertEqual(c1[1]['mimeType'], 'image/jpeg')
            self.assertEqual(c1[1]['data'], self.fig1_b64)

            fig_by_prefix = self.server.handle_message({
                'jsonrpc': '2.0', 'id': 13, 'method': 'tools/call',
                'params': {'name': 'get_note_figure', 'arguments': {'note_id': 'data:1001', 'figure_id': self.fig2_id[:10]}},
            })
            self.assertEqual(fig_by_prefix['result']['content'][1]['data'], self.fig2_b64)

            bad_fig = self.server.handle_message({
                'jsonrpc': '2.0', 'id': 14, 'method': 'tools/call',
                'params': {'name': 'get_note_figure', 'arguments': {'note_id': 'data:1001', 'figure_id': '99'}},
            })
            self.assertTrue(bad_fig['result']['isError'])

    def test_bridge_mcp_install_preserves_other_servers_and_rejects_bad_json(self):
        cfg_file = self.root / 'mcp_config.json'
        cfg_file.write_text(json.dumps({
            'mcpServers': {
                'other-server': {'command': 'npx', 'args': ['-y', 'demo']},
            },
            'extraSetting': True,
        }))
        fake_py = self.bridge.WORK / 'qwen-local-asr-test-env' / 'bin' / 'python'
        fake_py.parent.mkdir(parents=True)
        fake_py.write_text('#!/bin/sh\n')
        os.chmod(fake_py, 0o755)
        self.bridge.PY = fake_py

        def run_cmd(fn):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), patch.dict(os.environ, {'ICOURSE_MCP_CONFIG': str(cfg_file)}), \
                 patch.object(sys, 'path', [str(BRIDGE_DIR), *sys.path]):
                fn(self.bridge, None)
            return json.loads(buf.getvalue())

        st0 = run_cmd(bridge_mcp.cmd_mcp_status)
        self.assertFalse(st0['configured'])
        self.assertEqual(st0['notes_count'], 3)

        st1 = run_cmd(bridge_mcp.cmd_mcp_install)
        self.assertTrue(st1['configured'])
        self.assertTrue(st1['up_to_date'])
        saved = json.loads(cfg_file.read_text())
        self.assertEqual(saved['extraSetting'], True)
        self.assertIn('other-server', saved['mcpServers'])
        self.assertIn('icoursenotes', saved['mcpServers'])
        self.assertEqual(saved['mcpServers']['icoursenotes']['env']['ICOURSE_PROJECT_ROOT'], str(self.root))

        st2 = run_cmd(bridge_mcp.cmd_mcp_uninstall)
        self.assertFalse(st2['configured'])
        after_rm = json.loads(cfg_file.read_text())
        self.assertIn('other-server', after_rm['mcpServers'])
        self.assertNotIn('icoursenotes', after_rm['mcpServers'])

        # Broken JSON must fail closed instead of clobbering user config
        cfg_file.write_text('{broken json')
        with self.assertRaises(self.bridge.Refused):
            run_cmd(bridge_mcp.cmd_mcp_install)
        self.assertEqual(cfg_file.read_text(), '{broken json')

    def test_multi_agent_mcp_install_json_and_toml_preservation(self):
        import types
        fake_home = self.root / 'fake_home'
        (fake_home / '.gemini' / 'config').mkdir(parents=True)
        (fake_home / '.claude.json').write_text(json.dumps({
            'installMethod': 'global',
            'projects': {'/tmp/demo': {'allowedTools': []}},
        }))
        desktop_dir = fake_home / 'Library' / 'Application Support' / 'Claude'
        desktop_dir.mkdir(parents=True)
        (desktop_dir / 'claude_desktop_config.json').write_text(json.dumps({
            'deploymentMode': '1p',
            'mcpServers': {'fs': {'command': 'npx', 'args': ['fs']}},
        }))
        codex_dir = fake_home / '.codex'
        codex_dir.mkdir(parents=True)
        codex_toml = codex_dir / 'config.toml'
        codex_toml.write_text(
            '# Codex settings\nmodel = "gpt-5"\n\n'
            '[mcp_servers]\n\n'
            '[mcp_servers.other]\ncommand = "/usr/bin/true"\nargs = ["--ok"]\n\n'
            '[projects."/tmp/p"]\ntrust_level = "trusted"\n'
        )
        fake_py = self.bridge.WORK / 'qwen-local-asr-test-env' / 'bin' / 'python'
        fake_py.parent.mkdir(parents=True)
        fake_py.write_text('#!/bin/sh\n')
        os.chmod(fake_py, 0o755)
        self.bridge.PY = fake_py

        def run_cmd(fn, agent=None):
            buf = io.StringIO()
            args = types.SimpleNamespace(agent=agent) if agent else None
            with contextlib.redirect_stdout(buf), patch.dict(os.environ, {'ICOURSE_MCP_HOME': str(fake_home)}), \
                 patch.object(sys, 'path', [str(BRIDGE_DIR), *sys.path]):
                fn(self.bridge, args)
            return json.loads(buf.getvalue())

        st0 = run_cmd(bridge_mcp.cmd_mcp_status)
        self.assertEqual(st0['detected_count'], 4)
        self.assertEqual(st0['connected_count'], 0)
        by_id0 = {a['id']: a for a in st0['agents']}
        self.assertTrue(by_id0['antigravity']['detected'])
        self.assertTrue(by_id0['claude_code']['detected'])
        self.assertTrue(by_id0['claude_desktop']['detected'])
        self.assertTrue(by_id0['codex']['detected'])
        self.assertFalse(by_id0['cursor']['detected'])

        # Install single agent (codex) cleanly
        st1 = run_cmd(bridge_mcp.cmd_mcp_install, agent='codex')
        self.assertEqual(st1['connected_count'], 1)
        import tomllib
        parsed_toml = tomllib.loads(codex_toml.read_text())
        self.assertEqual(parsed_toml['model'], 'gpt-5')
        self.assertEqual(parsed_toml['projects']['/tmp/p']['trust_level'], 'trusted')
        self.assertIn('other', parsed_toml['mcp_servers'])
        self.assertEqual(parsed_toml['mcp_servers']['icoursenotes']['env']['ICOURSE_PROJECT_ROOT'], str(self.root))
        self.assertIn('# Codex settings', codex_toml.read_text())

        # Install all detected agents
        st2 = run_cmd(bridge_mcp.cmd_mcp_install, agent='all')
        self.assertEqual(st2['connected_count'], 4)
        self.assertEqual(st2['up_to_date_count'], 4)
        self.assertTrue(st2['up_to_date'])
        claude_data = json.loads((fake_home / '.claude.json').read_text())
        self.assertEqual(claude_data['installMethod'], 'global')
        self.assertEqual(claude_data['mcpServers']['icoursenotes']['type'], 'stdio')
        desktop_data = json.loads((desktop_dir / 'claude_desktop_config.json').read_text())
        self.assertIn('fs', desktop_data['mcpServers'])
        self.assertIn('icoursenotes', desktop_data['mcpServers'])

        # Uninstall just claude_code
        st3 = run_cmd(bridge_mcp.cmd_mcp_uninstall, agent='claude_code')
        self.assertEqual(st3['connected_count'], 3)
        claude_after = json.loads((fake_home / '.claude.json').read_text())
        self.assertNotIn('icoursenotes', claude_after['mcpServers'])
        self.assertEqual(claude_after['projects'], {'/tmp/demo': {'allowedTools': []}})

        # Uninstall all
        st4 = run_cmd(bridge_mcp.cmd_mcp_uninstall, agent='all')
        self.assertEqual(st4['connected_count'], 0)
        parsed_after = tomllib.loads(codex_toml.read_text())
        self.assertIn('other', parsed_after['mcp_servers'])
        self.assertNotIn('icoursenotes', parsed_after['mcp_servers'])
        self.assertIn('[projects."/tmp/p"]', codex_toml.read_text())

        # Malformed TOML fails closed without overwriting
        codex_toml.write_text('[unclosed')
        with self.assertRaises(self.bridge.Refused):
            run_cmd(bridge_mcp.cmd_mcp_install, agent='codex')
        self.assertEqual(codex_toml.read_text(), '[unclosed')

    def test_imported_archive_notes_and_figures_accessible(self):
        archive = self.bridge.library_store()
        bundle_name = 'collection-demo.enc'
        sid = 'archive-nla-2025-fall-F01'
        archive.save('index.enc', {
            'schema': 1,
            'collections': {
                'nla-2025-fall': {
                    'collection_id': 'nla-2025-fall',
                    'bundle': bundle_name,
                    'lectures': [{
                        'sub_id': sid,
                        'course_id': 'archive-nla-2025-fall',
                        'course_title': '数值线性代数',
                        'date': '2025-09-15',
                        'title': '2025-09-15第1-3节',
                        'term': '2025-20261',
                        'term_label': '2025–2026 秋季学期',
                        'order': 1,
                        'figures': 1,
                        'summary_chars': 24,
                        'transcript_chars': 16,
                    }],
                },
            },
        })
        archive.save(bundle_name, {
            'notes': {
                sid: {
                    'sub_id': sid,
                    'course_id': 'archive-nla-2025-fall',
                    'course_title': '数值线性代数',
                    'date': '2025-09-15',
                    'title': '2025-09-15第1-3节',
                    'term': '2025-20261',
                    'term_label': '2025–2026 秋季学期',
                    'source': 'archive',
                    'order': 1,
                    'summary': f'### Householder 变换\n\n![QR板书](#icourse-figure-{self.fig1_id})',
                    'transcript': '正交矩阵保持欧氏范数不变。',
                    'figures': {
                        'status': 'complete',
                        'figures': [
                            {'id': self.fig1_id, 'caption': 'QR板书', 'seconds': 310.0, 'mime': 'image/jpeg', 'data': self.fig1_b64},
                        ],
                    },
                },
            },
        })

        with patch.object(sys, 'path', [str(BRIDGE_DIR), *sys.path]):
            listed = self.repo.list_notes(course='数值线性代数')
            self.assertEqual(listed['total'], 1)
            self.assertEqual(listed['notes'][0]['note_id'], f'archive:{sid}')
            self.assertEqual(listed['notes'][0]['term_label'], '2025–2026 秋季学期')

            hit = self.repo.search_notes(query='Householder')
            self.assertEqual([r['note_id'] for r in hit['results']], [f'archive:{sid}'])

            doc = self.repo.read_note(note_id=f'archive:{sid}')
            self.assertIn('Householder 变换', doc['summary'])
            self.assertEqual(doc['figures'][0]['figure_id'], self.fig1_id)

            fig = self.server.handle_message({
                'jsonrpc': '2.0', 'id': 31, 'method': 'tools/call',
                'params': {'name': 'get_note_figure', 'arguments': {'note_id': f'archive:{sid}', 'figure_id': '1'}},
            })
            self.assertEqual(fig['result']['content'][1]['data'], self.fig1_b64)

            self.assertEqual(bridge_mcp.mcp_status_payload(self.bridge)['notes_count'], 4)

    def test_same_number_annotations_keep_their_source(self):
        for nid in ('d1001', 'l1001', 'g1001', 'archive:1001'):
            self.bridge.annotations_module().upsert_item(
                self.bridge.annotations_store(), dict(note_id=nid, quote='sample', note=nid))
        expected = {'data:1001': {'d1001', 'l1001'}, 'external:1001': {'g1001'},
                    'archive:1001': {'archive:1001'}}
        for target, notes in expected.items():
            rows = self.repo.list_annotations(note_id=target)['annotations']
            self.assertEqual({(a['note_id'], a['note']) for a in rows}, {(target, n) for n in notes})
        rows = self.repo.list_annotations()['annotations']
        self.assertEqual({(a['note_id'], a['note']) for a in rows},
                         {(target, n) for target, notes in expected.items() for n in notes})
        read = self.repo.read_note(note_id='data:1001')
        self.assertEqual({a['note'] for a in read['annotations']}, expected['data:1001'])

    def test_annotations_mcp_tool_and_read_note_enrichment(self):
        ann_mod = self.bridge.annotations_module()
        ann_store = self.bridge.annotations_store()
        ann_mod.upsert_item(ann_store, {
            'id': 'ann_mcp_1',
            'note_id': 'data:1001',
            'course_id': '38404',
            'course_title': '高等代数Ⅰ',
            'lecture_title': '2026-11-10第3-4节',
            'date': '2026-11-10',
            'kind': 'highlight',
            'heading': '高斯消元法',
            'quote': '阶梯形矩阵',
            'tag': '没看懂',
            'note': '主元列唯一性证明再推一遍',
        })
        ann_mod.upsert_item(ann_store, {
            'id': 'ann_mcp_2',
            'note_id': 'data:1002',
            'course_id': '40329',
            'course_title': '概率论基础',
            'lecture_title': '大数定律',
            'date': '2026-11-12',
            'kind': 'formula',
            'heading': '切比雪夫不等式',
            'formula_tex': r'P(|X-\mu|\ge\varepsilon)\le \sigma^2/\varepsilon^2',
            'tag': '考试重点',
            'note': '二阶矩上界',
        })

        tools_resp = self.server.handle_message({'jsonrpc': '2.0', 'id': 40, 'method': 'tools/list'})
        tool_names = [t['name'] for t in tools_resp['result']['tools']]
        self.assertIn('list_annotations', tool_names)

        unresolved_resp = self.server.handle_message({
            'jsonrpc': '2.0', 'id': 41, 'method': 'tools/call',
            'params': {'name': 'list_annotations', 'arguments': {'unresolved_only': True}},
        })
        payload = json.loads(unresolved_resp['result']['content'][0]['text'])
        self.assertEqual(payload['total'], 1)
        self.assertEqual(payload['unresolved_count'], 1)
        self.assertEqual(payload['annotations'][0]['id'], 'ann_mcp_1')
        self.assertEqual(payload['annotations'][0]['note_id'], 'data:1001')

        read_with = self.server.handle_message({
            'jsonrpc': '2.0', 'id': 42, 'method': 'tools/call',
            'params': {'name': 'read_note', 'arguments': {'note_id': 'data:1001'}},
        })
        text_with = read_with['result']['content'][0]['text']
        self.assertIn('个人批注与标记: 1 条', text_with)
        self.assertIn('## 个人批注与重点标记', text_with)
        self.assertIn('[待复习] 重点摘录', text_with)
        self.assertIn('主元列唯一性证明再推一遍', text_with)

        read_without = self.server.handle_message({
            'jsonrpc': '2.0', 'id': 43, 'method': 'tools/call',
            'params': {'name': 'read_note', 'arguments': {'note_id': 'data:1001', 'include_annotations': False}},
        })
        text_without = read_without['result']['content'][0]['text']
        self.assertNotIn('## 个人批注与重点标记', text_without)

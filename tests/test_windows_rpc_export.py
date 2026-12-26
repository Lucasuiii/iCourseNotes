from pathlib import Path
import tempfile
import unittest

from windows_app import rpc

if __package__:
    from .windows_rpc_support import FakeController
else:
    from windows_rpc_support import FakeController


class NotesExportRpcTests(unittest.TestCase):
    def test_plan_export_paths_protects_existing_files_and_reserved_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            # Pre-existing PDF matching the first note's name.
            (out_dir / '2026-12-24 · 数据结构 · 第 1 讲.pdf').write_bytes(b'%PDF-existing')
            server = rpc.RpcServer(FakeController, out_dir, max_workers=1)
            try:
                res = server.dispatch({
                    'jsonrpc': '2.0', 'id': 1, 'method': 'notes.plan_export_paths',
                    'params': {
                        'directory': str(out_dir),
                        'suffix': '.pdf',
                        'notes': [
                            {'date': '2026-12-24', 'course_title': '数据结构', 'title': '第 1 讲'},
                            {'date': '2026-12-24', 'course_title': '数据结构', 'title': '第 1 讲'},
                            {'title': 'CON'},
                        ],
                    },
                })['result']
                names = [Path(p).name for p in res['paths']]
                self.assertEqual(names[0], '2026-12-24 · 数据结构 · 第 1 讲 (2).pdf')
                self.assertEqual(names[1], '2026-12-24 · 数据结构 · 第 1 讲 (3).pdf')
                self.assertEqual(names[2], '_CON.pdf')
            finally:
                server.close()

    def test_export_payload_and_merge_pdf_rpc_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            class ExportController(FakeController):
                def display_note(self, note_id):
                    return {
                        'id': note_id,
                        'course_title': '数据结构',
                        'title': '第 1 讲',
                        'date': '2026-12-24',
                        'summary': '正文内容 [图 1]\n\n讲义补充',
                        'transcript': '转录片段',
                        'figures': {'figures': [{'id': 'f1', 'caption': '图'}]},
                    }

                def read_note(self, note_id):
                    return {
                        'id': note_id,
                        'course_title': '数据结构',
                        'title': '第 1 讲',
                        'date': '2026-12-24',
                        'summary': '正文内容 [图 1]',
                        'transcript': '转录片段',
                        'figures': {'figures': [{'id': 'f1', 'caption': '图'}]},
                    }

                def annotations_for_note(self, note_id, _note):
                    return [{'id': 'a1', 'note_id': note_id, 'text': '重点标记'}]

            server = rpc.RpcServer(ExportController, root, max_workers=1)
            try:
                full = server.dispatch({
                    'jsonrpc': '2.0', 'id': 1, 'method': 'notes.export_payload',
                    'params': {'note_id': 'local:1', 'handouts': True, 'images': True, 'transcript': True, 'include_annotations': True},
                })['result']
                self.assertIn('讲义补充', full['note']['summary'])
                self.assertEqual(full['note']['transcript'], '转录片段')
                self.assertEqual(len(full['note']['figures']['figures']), 1)
                self.assertEqual(len(full['annotations']), 1)

                clean = server.dispatch({
                    'jsonrpc': '2.0', 'id': 2, 'method': 'notes.export_payload',
                    'params': {'note_id': 'local:1', 'handouts': False, 'images': False, 'transcript': False, 'include_annotations': False},
                })['result']
                self.assertNotIn('讲义补充', clean['note']['summary'])
                self.assertNotIn('transcript', clean['note'])
                self.assertEqual(clean['note']['figures'], {'figures': []})
                self.assertEqual(clean['annotations'], [])

                # Create two tiny valid PDFs and merge via RPC dict-item shape.
                from pypdf import PdfReader, PdfWriter
                p1, p2, merged = root / 'a.pdf', root / 'b.pdf', root / 'merged.pdf'
                for p in (p1, p2):
                    w = PdfWriter()
                    w.add_blank_page(width=200, height=200)
                    w.write(str(p))

                res = server.dispatch({
                    'jsonrpc': '2.0', 'id': 3, 'method': 'notes.merge_pdf',
                    'params': {
                        'items': [
                            {'note': {'title': '第一讲', 'date': '2026-12-20'}, 'path': str(p1)},
                            {'note': {'title': '第二讲', 'date': '2026-12-22'}, 'path': str(p2)},
                        ],
                        'output_path': str(merged),
                    },
                })
                self.assertIn('result', res, f'Expected merge success, got: {res}')
                reader = PdfReader(str(merged))
                self.assertEqual(len(reader.pages), 2)
                self.assertEqual(len(reader.outline), 2)
            finally:
                server.close()

    def test_real_controller_export_markdown_batch_dedup_and_no_overwrite(self):
        from windows_app.controller import Controller

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_dir = root / 'exports'
            out_dir.mkdir()
            ctrl = Controller(root)
            server = rpc.RpcServer(lambda _ws: ctrl, root, max_workers=2)
            try:
                notes_seed = [
                    ('1', {'id': 'local:1', 'sub_id': '1', 'course_id': '101', 'course_title': '数据结构', 'date': '2026-12-24', 'title': '图论', 'term_label': '2026–2027 秋季学期', 'summary': '# 第一份图论笔记', 'source': 'local', 'publishable': True}),
                    ('2', {'id': 'local:2', 'sub_id': '2', 'course_id': '101', 'course_title': '数据结构', 'date': '2026-12-24', 'title': '图论', 'term_label': '2026–2027 秋季学期', 'summary': '# 第二份同名图论笔记', 'source': 'local', 'publishable': True}),
                    ('3', {'id': 'local:3', 'sub_id': '3', 'course_id': '', 'course_title': '', 'date': '', 'title': 'CON', 'term_label': '本机导入', 'summary': '# 保留文件名测试', 'source': 'local', 'publishable': False}),
                ]
                for jid, payload in notes_seed:
                    ctrl._state['jobs'].append({'id': jid, 'kind': 'campus' if jid != '3' else 'file', 'course_id': payload.get('course_id', ''), 'sub_id': payload.get('sub_id', ''), 'course_title': payload['course_title'], 'title': payload['title'], 'date': payload['date'], 'status': 'awaiting_content_review' if jid != '3' else 'complete'})
                    ctrl._job_store(jid).save('note.enc', payload)
                ctrl._save()

                existing = out_dir / '2026-12-24 · 数据结构 · 图论.md'
                existing.write_text('do-not-overwrite', encoding='utf-8')

                res = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 1,
                    'method': 'notes.export_markdown_batch',
                    'params': {
                        'note_ids': ['local:1', 'local:2', 'local:3'],
                        'directory': str(out_dir),
                        'include_annotations': True,
                        'handouts': False,
                        'images': False,
                        'transcript': False,
                    },
                })
                self.assertIn('result', res, f'Expected batch export success, got {res}')
                paths = [Path(p) for p in res['result']['paths']]
                self.assertEqual(res['result']['count'], 3)
                self.assertEqual(len(set(paths)), 3)
                self.assertEqual(existing.read_text(encoding='utf-8'), 'do-not-overwrite')
                self.assertTrue(paths[0].name.endswith('(2).md'))
                self.assertTrue(paths[1].name.endswith('(3).md'))
                self.assertTrue(paths[2].name.startswith('_CON'))
                self.assertIn('第一份图论笔记', paths[0].read_text(encoding='utf-8'))
                self.assertIn('第二份同名图论笔记', paths[1].read_text(encoding='utf-8'))
                self.assertIn('保留文件名测试', paths[2].read_text(encoding='utf-8'))
            finally:
                server.close()


if __name__ == '__main__':
    unittest.main()

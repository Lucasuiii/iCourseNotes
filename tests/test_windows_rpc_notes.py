from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from windows_app import rpc, rpc_contracts as contracts

if __package__:
    from .windows_rpc_support import FakeController
else:
    from windows_rpc_support import FakeController


class NotesAndSyncRpcTests(unittest.TestCase):
    def test_compare_remote_normalization(self):
        with tempfile.TemporaryDirectory() as tmp:
            class CompareController(FakeController):
                def compare_remote(self, note_id):
                    return {
                        'local': {'course_title': '数据结构', 'title': '第 8 讲', 'summary': '本地摘要', 'summary_model': 'm-local', 'figures': {'figures': [{}, {}]}},
                        'remote': {'summary': '云端', 'summary_model': 'm-remote', 'figures': [{}], 'emailed_at': '2026-12-20'},
                        'local_sha256': 'local-sha-1',
                        'remote_sha256': 'remote-sha-1',
                        'blocked': False,
                        'conflict': True,
                    }

            server = rpc.RpcServer(CompareController, Path(tmp), max_workers=1)
            try:
                cmp = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'sync.compare_remote', 'params': {'note_id': 'local:1'}})['result']
                self.assertEqual(cmp['local_sha'], 'local-sha-1')
                self.assertEqual(cmp['remote_sha'], 'remote-sha-1')
                self.assertEqual(cmp['local_figures'], 2)
                self.assertEqual(cmp['remote_figures'], 1)
                self.assertTrue(cmp['conflict'])
                self.assertNotIn('remote_emailed', cmp)
            finally:
                server.close()

    def test_note_capabilities_and_strict_status_mapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            class MixedNotesController(FakeController):
                def list_notes(self):
                    return [
                        {'id': 'local:1', 'status': 'failed', 'publishable': False, 'approved': False},
                        {'id': 'local:2', 'status': 'blocked', 'publishable': False, 'approved': False},
                        {'id': 'local:3', 'status': 'complete', 'publishable': False, 'approved': False},
                        {'id': 'local:4', 'status': 'awaiting_content_review', 'publishable': True, 'can_reprocess': True, 'review_version': 'v4'},
                        {'id': 'local:5', 'status': 'awaiting_publication', 'publishable': True, 'approved': True, 'review_version': 'v5'},
                    ]

            server = rpc.RpcServer(MixedNotesController, Path(tmp), max_workers=1)
            try:
                rows = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'notes.list'})['result']
                by_id = {r['id']: r for r in rows}
                self.assertEqual(by_id['local:1']['status'], 'failed')
                self.assertFalse(by_id['local:1']['publishable'])
                self.assertEqual(by_id['local:2']['status'], 'failed')
                self.assertEqual(by_id['local:3']['status'], 'local_only')
                self.assertFalse(by_id['local:3']['publishable'])
                self.assertEqual(by_id['local:4']['status'], 'awaiting_review')
                self.assertTrue(by_id['local:4']['can_reprocess'])
                self.assertTrue(by_id['local:4']['publishable'])
                self.assertEqual(by_id['local:5']['status'], 'approved')
                self.assertTrue(by_id['local:5']['approved'])
            finally:
                server.close()

    def test_real_controller_local_titles_courses_and_sync_state(self):
        from scripts.local_history.storage import Store
        from windows_app.controller import Controller

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctrl = Controller(root)
            server = rpc.RpcServer(lambda _ws: ctrl, root, max_workers=2)
            try:
                notes_store = Store(root / 'notes-cache', ctrl._key)
                notes_store.save('index.enc', {
                    'generation': 'a' * 32,
                    'revision': 'abcdef1234567890',
                    'synced_at': 1766540000.0,
                    'lectures': [
                        {
                            'id': 'data:501',
                            'sub_id': '501',
                            'course_id': '101',
                            'course_title': '数据结构',
                            'date': '2026-12-20',
                            'title': '原始标题',
                            'term_label': '2026–2027 秋季学期',
                            'source': 'remote',
                            'publishable': False,
                        }
                    ],
                })
                notes_store.save('shared-titles.enc', {
                    'schema': 1,
                    'items': {
                        '501': {'course_id': '101', 'date': '2026-12-20', 'title': '原始标题', 'topic': '云端共享主题'}
                    },
                })
                notes_store.save('titles.enc', {
                    'schema': 1,
                    'items': {
                        '501': {'course_id': '101', 'date': '2026-12-20', 'title': '原始标题', 'topic': '本机自定义主题'}
                    },
                })

                titles = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'sync.local_titles'})['result']
                self.assertEqual(len(titles), 1)
                self.assertEqual(titles[0]['lecture_date'], '2026-12-20')
                self.assertEqual(titles[0]['date'], '2026-12-20')
                self.assertEqual(titles[0]['title'], '原始标题')
                self.assertEqual(titles[0]['shared_topic'], '云端共享主题')
                self.assertEqual(titles[0]['local_topic'], '本机自定义主题')

                server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 2,
                    'method': 'sync.save_local_title',
                    'params': {'sub_id': '501', 'topic': '新课次主题'},
                })
                updated = server.dispatch({'jsonrpc': '2.0', 'id': 3, 'method': 'sync.local_titles'})['result']
                self.assertEqual(updated[0]['local_topic'], '新课次主题')

                # courses.list receives raw personal_courses shape without term.
                raw_courses = [{'id': '101', 'title': '数据结构', 'teacher': '王教授', 'count': 12}]
                with patch.object(ctrl, '_request', return_value=raw_courses):
                    courses = server.dispatch({'jsonrpc': '2.0', 'id': 4, 'method': 'courses.list'})['result']
                self.assertEqual(courses[0]['id'], '101')
                self.assertEqual(courses[0]['count'], 12)
                self.assertTrue(courses[0]['term'])

                # Before sync.notes: local SHA known, remote SHA unknown => sync_state must be 'unknown'.
                st_before = server.dispatch({'jsonrpc': '2.0', 'id': 5, 'method': 'status.get'})['result']
                self.assertEqual(st_before['sync_local_sha'], 'abcdef1234567890')
                self.assertIsNone(st_before['sync_remote_sha'])
                self.assertEqual(st_before['sync_state'], 'unknown')

                # After successful sync.notes: both SHAs match => 'up_to_date'.
                sync_reply = {
                    'ok': True,
                    'partial_failure': False,
                    'revision': 'abcdef1234567890',
                    'notes': {'ok': True, 'status': 'unchanged', 'revision': 'abcdef1234567890'},
                    'message': '笔记已是最新（1 堂）',
                }
                with patch.object(ctrl, '_request', return_value=sync_reply):
                    server.dispatch({'jsonrpc': '2.0', 'id': 6, 'method': 'sync.notes'})
                st_after = server.dispatch({'jsonrpc': '2.0', 'id': 7, 'method': 'status.get'})['result']
                self.assertEqual(st_after['sync_state'], 'up_to_date')
                self.assertEqual(st_after['sync_local_sha'], 'abcdef1234567890')
                self.assertEqual(st_after['sync_remote_sha'], 'abcdef1234567890')

                # Dry-run publish must NOT invalidate cached remote SHA.
                with patch.object(ctrl, 'publish', return_value={'status': 'published', 'message': '检查通过'}):
                    server.dispatch({
                        'jsonrpc': '2.0',
                        'id': 8,
                        'method': 'sync.publish',
                        'params': {'note_id': 'local:1', 'dry_run': True},
                    })
                st_dry = server.dispatch({'jsonrpc': '2.0', 'id': 9, 'method': 'status.get'})['result']
                self.assertEqual(st_dry['sync_state'], 'up_to_date')
                self.assertEqual(st_dry['sync_remote_sha'], 'abcdef1234567890')

                # Real publish invalidates cached remote SHA so UI reports 'unknown' instead of stale 'up_to_date'.
                with patch.object(ctrl, 'publish', return_value={'status': 'published', 'message': '已推送'}):
                    server.dispatch({
                        'jsonrpc': '2.0',
                        'id': 10,
                        'method': 'sync.publish',
                        'params': {'note_id': 'local:1', 'dry_run': False},
                    })
                st_pub = server.dispatch({'jsonrpc': '2.0', 'id': 11, 'method': 'status.get'})['result']
                self.assertEqual(st_pub['sync_state'], 'unknown')
                self.assertIsNone(st_pub['sync_remote_sha'])

                # Spring/fall academic-year code mapping matches note_cache.term_label.
                with patch('src.api.personal_courses.terms', return_value=[(2026, 'spring')]):
                    self.assertEqual(contracts.current_term_label(), '2025–2026 春季学期')
                with patch('src.api.personal_courses.terms', return_value=[(2026, 'fall')]):
                    self.assertEqual(contracts.current_term_label(), '2026–2027 秋季学期')
            finally:
                server.close()

    def test_real_controller_related_corpus_accepts_normalized_catalog_and_default(self):
        from scripts.local_history.storage import Store
        from windows_app.controller import Controller

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            ctrl = Controller(ws)
            Store(ws / 'jobs' / '2026122401', ctrl._key).save('note.enc', {
                'id': 'local:2026122401',
                'course_id': '101',
                'course_title': '数据结构',
                'term_label': '2026-2027 秋季学期',
                'title': '第 08 讲 图与网络流',
                'date': '2026-12-24',
                'source': 'local',
                'publishable': True,
                'summary': '## 最大流最小割\n\n残差网络增广路径定理。',
                'figures': {'figures': []},
            })
            ctrl._state = {
                'paused': False,
                'jobs': [{
                    'id': '2026122401',
                    'kind': 'file',
                    'title': '第 08 讲 图与网络流',
                    'course_title': '数据结构',
                    'date': '2026-12-24',
                    'status': 'awaiting_content_review',
                }],
            }
            ctrl._save()
            server = rpc.RpcServer(lambda _ws: ctrl, ws, max_workers=2)
            try:
                listed = server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'notes.list'})['result']
                normalized_meta = [{
                    'id': row['id'],
                    'course_id': row['course_id'],
                    'course_title': row['course_title'],
                    'title': row['title'],
                    'lecture_date': row['lecture_date'],
                    'term': row['term'],
                } for row in listed]

                corpus = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 2,
                    'method': 'notes.related_corpus',
                    'params': {'catalog': normalized_meta},
                })['result']
                self.assertEqual(len(corpus), 1)
                self.assertEqual(corpus[0]['id'], 'local:2026122401')
                self.assertEqual(corpus[0]['date'], '2026-12-24')
                self.assertEqual(corpus[0]['term'], '2026-2027 秋季学期')
                self.assertIn('残差网络', corpus[0]['summary'])

                default_corpus = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 3,
                    'method': 'notes.related_corpus',
                    'params': {},
                })['result']
                self.assertEqual(len(default_corpus), 1)
                self.assertEqual(default_corpus[0]['term'], '2026-2027 秋季学期')
            finally:
                server.close()

    def test_real_controller_notes_list_preserves_sub_id_and_matches_display(self):
        from windows_app.controller import Controller

        cases = [
            ('1001', 'campus', '43', '5001', '5001'),
            ('1002', 'campus', '43', None, '43'),
            ('1003', 'file', '1003', None, None),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            ctrl = Controller(ws)
            raw_notes = {}
            for jid, kind, job_sub, note_sub, _ in cases:
                job = {
                    'id': jid, 'kind': kind, 'course_id': '101', 'title': f'课{jid}',
                    'course_title': '数据结构', 'date': '2026-12-22',
                    'status': 'awaiting_content_review' if kind == 'campus' else 'complete',
                }
                if job_sub is not None:
                    job['sub_id'] = job_sub
                ctrl._state['jobs'].append(job)
                note = {
                    'id': f'local:{jid}', 'course_id': '101', 'title': f'课{jid}',
                    'course_title': '数据结构', 'term_label': '2026 秋', 'date': '2026-12-22',
                    'source': 'local', 'publishable': kind == 'campus',
                    'summary': f'# {jid}', 'figures': {'figures': []},
                }
                if note_sub is not None:
                    note['sub_id'] = note_sub
                raw_notes[f'local:{jid}'] = note
                ctrl._job_store(jid).save('note.enc', note)
            ctrl._save()

            server = rpc.RpcServer(lambda _ws: ctrl, ws, max_workers=1)
            try:
                by_id = {row['id']: row for row in server.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'notes.list'})['result']}
                for idx, (jid, _kind, _job_sub, _note_sub, expected) in enumerate(cases, start=2):
                    nid = f'local:{jid}'
                    row = by_id[nid]
                    display = server.dispatch({'jsonrpc': '2.0', 'id': idx, 'method': 'notes.display', 'params': {'note_id': nid}})['result']
                    expected_ver = Controller._review_version(raw_notes[nid])
                    self.assertEqual(row.get('sub_id'), expected)
                    self.assertEqual(display.get('sub_id'), expected)
                    if expected is None:
                        self.assertNotIn('sub_id', row)
                        self.assertNotIn('sub_id', ctrl.read_note(nid))
                    self.assertEqual(row['version'], expected_ver)
                    self.assertEqual(ctrl.read_note(nid)['review_version'], expected_ver)
            finally:
                server.close()


class AnnotationsRpcTests(unittest.TestCase):
    def test_real_controller_annotations_round_trip_and_validation_errors(self):
        from windows_app.controller import Controller

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            ctrl = Controller(ws)
            server = rpc.RpcServer(lambda _ws: ctrl, ws, max_workers=2)
            try:
                created = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 1,
                    'method': 'annotations.upsert',
                    'params': {
                        'payload': {
                            'id': 'ann_stage3_01',
                            'note_id': 'local:2026122401',
                            'lecture_key': '556677',
                            'course_id': '101',
                            'course_title': '数据结构',
                            'lecture_title': '第 08 讲 图与网络流',
                            'date': '2026-12-24',
                            'term_label': '2026-2027 秋季学期',
                            'kind': 'highlight',
                            'heading': '三、最大流最小割定理',
                            'quote': '最大流等于最小割容量',
                            'note': '期末重点证明',
                            'tag': '考试重点',
                            'priority': 1,
                        }
                    },
                })
                self.assertIn('result', created)
                ann = created['result']
                self.assertEqual(ann['lecture_key'], '556677')
                self.assertIsInstance(ann['created_at'], (int, float))
                self.assertIsInstance(ann['updated_at'], (int, float))

                # Matching by sub_id works identically for local: and data: note IDs.
                for_local = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 2,
                    'method': 'annotations.for_note',
                    'params': {'note_id': 'local:2026122401', 'note': {'sub_id': '556677'}},
                })['result']
                for_remote = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 3,
                    'method': 'annotations.for_note',
                    'params': {'note_id': 'data:556677', 'note': {'sub_id': '556677'}},
                })['result']
                self.assertEqual([a['id'] for a in for_local], ['ann_stage3_01'])
                self.assertEqual([a['id'] for a in for_remote], ['ann_stage3_01'])

                # Validation error for overly long note body surfaces INVALID_PARAMS + Chinese message.
                too_long = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 4,
                    'method': 'annotations.upsert',
                    'params': {
                        'payload': {
                            'note_id': 'local:2026122401',
                            'kind': 'highlight',
                            'quote': '摘录',
                            'note': 'x' * 8001,
                        }
                    },
                })
                self.assertEqual(too_long['error']['code'], rpc.INVALID_PARAMS)
                self.assertIn('8000', too_long['error']['message'])

                # Validation error for missing quote/formula_tex surfaces INVALID_PARAMS.
                missing_quote = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 5,
                    'method': 'annotations.upsert',
                    'params': {
                        'payload': {
                            'note_id': 'local:2026122401',
                            'kind': 'highlight',
                            'quote': '',
                        }
                    },
                })
                self.assertEqual(missing_quote['error']['code'], rpc.INVALID_PARAMS)
                self.assertIn('quote', missing_quote['error']['message'])

                # Invalid delete ID surfaces INVALID_PARAMS.
                bad_del = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 6,
                    'method': 'annotations.delete',
                    'params': {'id': ''},
                })
                self.assertEqual(bad_del['error']['code'], rpc.INVALID_PARAMS)

                # Deleting existing annotation removes it from active list.
                deleted = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 7,
                    'method': 'annotations.delete',
                    'params': {'id': 'ann_stage3_01'},
                })
                self.assertTrue(deleted['result'])
                remaining = server.dispatch({'jsonrpc': '2.0', 'id': 8, 'method': 'annotations.list'})['result']
                self.assertEqual(remaining, [])
            finally:
                server.close()

    def test_real_controller_export_annotations_markdown_filtered_and_title(self):
        from windows_app.controller import Controller

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            ctrl = Controller(ws)
            server = rpc.RpcServer(lambda _ws: ctrl, ws, max_workers=2)
            try:
                first = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 1,
                    'method': 'annotations.upsert',
                    'params': {'payload': {
                        'id': 'ann_keep_01',
                        'note_id': 'data:1001',
                        'course_id': '101',
                        'course_title': '数据结构',
                        'lecture_title': '最大流',
                        'date': '2026-12-20',
                        'kind': 'highlight',
                        'quote': 'KEEP-TOKEN-111',
                        'tag': '考试重点',
                    }},
                })['result']
                server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 2,
                    'method': 'annotations.upsert',
                    'params': {'payload': {
                        'id': 'ann_skip_02',
                        'note_id': 'data:1002',
                        'course_id': '102',
                        'course_title': '操作系统',
                        'lecture_title': '分页',
                        'date': '2026-12-21',
                        'kind': 'highlight',
                        'quote': 'SKIP-TOKEN-222',
                        'tag': '已掌握',
                    }},
                })

                filtered_path = ws / 'filtered.md'
                res_filtered = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 3,
                    'method': 'annotations.export_markdown',
                    'params': {'path': str(filtered_path), 'items': [first], 'title': '数据结构 · 考前清单'},
                })
                self.assertTrue(res_filtered['result']['ok'])
                text_filtered = filtered_path.read_text(encoding='utf-8')
                self.assertIn('数据结构 · 考前清单', text_filtered)
                self.assertIn('KEEP-TOKEN-111', text_filtered)
                self.assertNotIn('SKIP-TOKEN-222', text_filtered)

                all_path = ws / 'all.md'
                server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 4,
                    'method': 'annotations.export_markdown',
                    'params': {'path': str(all_path)},
                })
                text_all = all_path.read_text(encoding='utf-8')
                self.assertIn('KEEP-TOKEN-111', text_all)
                self.assertIn('SKIP-TOKEN-222', text_all)

                bad_items = server.dispatch({
                    'jsonrpc': '2.0',
                    'id': 5,
                    'method': 'annotations.export_markdown',
                    'params': {'path': str(ws / 'bad.md'), 'items': 'not-a-list'},
                })
                self.assertEqual(bad_items['error']['code'], rpc.INVALID_PARAMS)
            finally:
                server.close()


if __name__ == '__main__':
    unittest.main()

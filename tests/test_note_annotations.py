"""Unit tests for encrypted personal note annotations, LWW-tombstone merge, and export helpers."""
from pathlib import Path
import tempfile
import unittest

from scripts.local_history import annotations
from scripts.local_history.storage import Store
from windows_app.note_features import write_markdown


class NoteAnnotationsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.key = 'unit-test-annotations-encryption-key-32+'
        self.store = Store(self.root / 'annotations', self.key)

    def test_isolated_identity_overrides_lecture_key_but_legacy_records_use_it(self):
        annotations.upsert_item(self.store, dict(note_id='aarchive-42', sub_id='42', quote='archive'))
        annotations.upsert_item(self.store, dict(lecture_key='42', quote='legacy'))
        archive = annotations.list_active(self.store, note_id='archive:archive-42', lecture_key='archive-42')
        self.assertEqual([a['quote'] for a in archive], ['archive'])
        campus = annotations.list_active(self.store, note_id='data:42', lecture_key='42')
        self.assertEqual([a['quote'] for a in campus], ['legacy'])

    def test_passage_links_are_validated_and_preserved(self):
        ref = dict(note_id='d22', heading='定理', anchor='证明', caption='第2讲', excerpt='证明概要')
        record = dict(id='ann_x', lecture_key='12', quote='原文', passages=[ref])
        annotations.upsert_item(self.store, record)
        updated = annotations.upsert_item(self.store, dict(id='ann_x', note='新想法'))
        self.assertEqual(updated['passages'], [ref])
        for invalid in ([ref, ref], [dict(ref, anchor='')], [{}], [dict(ref, excerpt='a'*201)], [None]):
            with self.assertRaises(ValueError):
                annotations.upsert_item(self.store, dict(record, passages=invalid))
        self.assertEqual(annotations.upsert_item(self.store, dict(record, passages=[]))['passages'], [])

    def test_links_survive_partial_edits_and_merge(self):
        a = annotations.upsert_item(self.store, dict(id='ann_a', lecture_key='12', quote='重点', links=['ann_b']))
        b = annotations.upsert_item(self.store, dict(id='ann_a', note='补充'))
        self.assertEqual(b['links'], ['ann_b'])
        left, right = [{'items': {'ann_a': dict(a, links=ids)}} for ids in (['ann_b'], ['ann_c'])]
        self.assertEqual(annotations.merge_documents(left, right), annotations.merge_documents(right, left))
        for links in (['ann_a'], ['ann_b', 'ann_b'], [1], 'ann_b', ['<invalid>'], ['ann_'+str(i) for i in range(33)]):
            with self.assertRaises(ValueError):
                annotations.upsert_item(self.store, dict(id='ann_a', links=links))

    def test_priority_labels_and_review_are_independent(self):
        record = annotations.upsert_item(self.store, dict(
            lecture_key='77', quote='摘录', tag='需要重做', priority=2, labels=['证明', '期末']))
        self.assertEqual(annotations.display_tag(record), '★★ 核心 · 待复习 · #证明 · #期末')
        for tag in ('待复习', '重点', '核心', '#证明'):
            self.assertEqual(annotations.list_active(self.store, tag=tag), [record])
        done = annotations.upsert_item(self.store, dict(id=record['id'], tag='已掌握'))
        self.assertEqual(annotations.display_tag(done), '★★ 核心 · 已掌握 · #证明 · #期末')
        self.assertFalse(annotations.list_active(self.store, unresolved_only=True))
        for bad in ({'labels':['<a>']}, {'priority':3}, {'labels':['x']*6}, {'labels':'abc'}):
            with self.assertRaises(ValueError):
                annotations.upsert_item(self.store, dict(id=record['id'], **bad))

    def test_canonical_lecture_key_across_clients_and_sources(self):
        # Campus lecture transitions across local review, external agy, and published data
        self.assertEqual(annotations.canonical_lecture_key(sub_id='727709', note_id='d727709'), '727709')
        self.assertEqual(annotations.canonical_lecture_key(note_id='data:727709'), '727709')
        self.assertEqual(annotations.canonical_lecture_key(note_id='d727709'), '727709')
        self.assertEqual(annotations.canonical_lecture_key(note_id='g727709'), '727709')
        self.assertEqual(annotations.canonical_lecture_key(note_id='l727709'), '727709')
        self.assertEqual(
            annotations.canonical_lecture_key(note_id='local:local-latest-40329-727709-20261211'),
            '727709',
        )
        # Old 2025 archive courses
        old_sid = 'archive-numerical-linear-algebra-2025-fall-F13'
        self.assertEqual(annotations.canonical_lecture_key(note_id=f'archive:{old_sid}'), old_sid)
        self.assertEqual(annotations.canonical_lecture_key(note_id=f'a{old_sid}'), old_sid)
        # Imported local audio files without campus sub_id
        self.assertEqual(annotations.canonical_lecture_key(note_id='local:1765600001'), 'local:1765600001')

    def test_encrypted_crud_filters_and_tombstone_delete(self):
        a1 = annotations.upsert_item(self.store, {
            'id': 'ann_prob_1',
            'note_id': 'data:727709',
            'course_id': '40329',
            'course_title': '概率论基础',
            'lecture_title': '强大数定律与中心极限定理',
            'date': '2026-12-11',
            'kind': 'highlight',
            'heading': 'Hájek–Rényi 不等式',
            'quote': '利用独立性与望远镜求和即可完成放缩',
            'tag': '没看懂',
            'note': '核对独立增量下标范围',
        })
        a2 = annotations.upsert_item(self.store, {
            'id': 'ann_nla_1',
            'note_id': 'archive:archive-nla-2025-fall-F13',
            'course_id': 'archive-nla-2025-fall',
            'course_title': '数值线性代数',
            'lecture_title': '2025-12-22第1-3节',
            'date': '2025-12-22',
            'kind': 'formula',
            'heading': '仿射子空间拟合',
            'formula_tex': r'\min_{b,V} \sum \mathrm{dist}(x_i, b+V)^2',
            'tag': '考试重点',
            'note': '最优平移过样本均值',
        })

        self.assertEqual(a1['lecture_key'], '727709')
        self.assertEqual(a2['lecture_key'], 'archive-nla-2025-fall-F13')

        all_active = annotations.list_active(self.store)
        self.assertEqual([x['id'] for x in all_active], ['ann_nla_1', 'ann_prob_1'])

        unresolved = annotations.list_active(self.store, unresolved_only=True)
        self.assertEqual([x['id'] for x in unresolved], ['ann_prob_1'])

        by_course = annotations.list_active(self.store, course='数值线性代数')
        self.assertEqual([x['id'] for x in by_course], ['ann_nla_1'])

        # Resolve tag update preserves created_at and advances updated_at
        resolved = annotations.upsert_item(self.store, {
            **a1,
            'tag': '已掌握',
        })
        self.assertEqual(resolved['created_at'], a1['created_at'])
        self.assertGreater(resolved['updated_at'], a1['updated_at'])
        self.assertEqual(annotations.list_active(self.store, unresolved_only=True), [])

        # Soft delete writes tombstone and hides from active list
        self.assertTrue(annotations.delete_item(self.store, 'ann_prob_1'))
        self.assertFalse(annotations.delete_item(self.store, 'ann_prob_1'))
        self.assertEqual([x['id'] for x in annotations.list_active(self.store)], ['ann_nla_1'])

        raw_doc = annotations.load_document(self.store)
        self.assertIsNotNone(raw_doc['items']['ann_prob_1']['deleted_at'])
        self.assertNotIn('note', raw_doc['items']['ann_prob_1'])

    def test_lww_and_tombstone_merge_convergence(self):
        local_doc = {
            'schema': 1,
            'updated_at': 200.0,
            'items': {
                'ann_keep_newer': {
                    'id': 'ann_keep_newer', 'lecture_key': '100', 'quote': 'A',
                    'tag': '没看懂', 'note': '旧理解', 'created_at': 100.0, 'updated_at': 150.0, 'deleted_at': None,
                },
                'ann_deleted_remotely': {
                    'id': 'ann_deleted_remotely', 'lecture_key': '100', 'quote': 'B',
                    'tag': '考试重点', 'note': '', 'created_at': 100.0, 'updated_at': 120.0, 'deleted_at': None,
                },
            },
        }
        remote_doc = {
            'schema': 1,
            'updated_at': 250.0,
            'items': {
                'ann_keep_newer': {
                    'id': 'ann_keep_newer', 'lecture_key': '100', 'quote': 'A',
                    'tag': '已掌握', 'note': '新理解', 'created_at': 100.0, 'updated_at': 210.0, 'deleted_at': None,
                },
                'ann_deleted_remotely': {
                    'id': 'ann_deleted_remotely', 'lecture_key': '100',
                    'created_at': 100.0, 'updated_at': 180.0, 'deleted_at': 180.0,
                },
                'ann_old_tombstone': {
                    'id': 'ann_old_tombstone', 'lecture_key': '100',
                    'created_at': 10.0, 'updated_at': 20.0, 'deleted_at': 20.0,
                },
            },
        }
        merged_ab = annotations.merge_documents(local_doc, remote_doc)
        merged_ba = annotations.merge_documents(remote_doc, local_doc)
        self.assertEqual(merged_ab, merged_ba)
        self.assertEqual(merged_ab['items']['ann_keep_newer']['tag'], '已掌握')
        self.assertEqual(merged_ab['items']['ann_deleted_remotely']['deleted_at'], 180.0)
        self.assertEqual(merged_ab['items']['ann_old_tombstone']['deleted_at'], 20.0)

    def test_markdown_export_toggle_and_summary_checklist(self):
        note = {'summary': '### 定理 1\n\n设 $X$ 独立。', 'figures': {'figures': []}}
        anns = [{
            'id': 'ann_1',
            'course_title': '概率论基础',
            'lecture_title': '大数定律',
            'date': '2026-12-11',
            'lecture_key': '727709',
            'kind': 'formula',
            'heading': '定理 1',
            'quote': 'EX = 0',
            'formula_tex': 'E[X] = 0',
            'tag': '考试重点',
            'note': '中心化关键步骤',
            'created_at': 10.0,
        }]
        clean_md = self.root / 'clean.md'
        annotated_md = self.root / 'annotated.md'
        write_markdown(note, clean_md, annotations=anns, include_annotations=False)
        write_markdown(note, annotated_md, annotations=anns, include_annotations=True)

        self.assertNotIn('个人批注与重点标记', clean_md.read_text(encoding='utf-8'))
        rendered = annotated_md.read_text(encoding='utf-8')
        self.assertIn('### 个人批注与重点标记', rendered)
        self.assertIn('[★ 重点] 公式理解', rendered)
        self.assertIn('$E[X] = 0$', rendered)
        self.assertIn('> 中心化关键步骤', rendered)

        checklist = annotations.render_summary_markdown(anns, title='概率论考前清单')
        self.assertIn('# 概率论考前清单', checklist)
        self.assertIn('## 概率论基础（1 条）', checklist)
        self.assertIn('**[★ 重点]** 公式（定理 1）：$E[X] = 0$', checklist)

    def test_note_length_limit_rejects_instead_of_truncating(self):
        exact = annotations.upsert_item(self.store, {
            'id': 'ann_len_ok',
            'lecture_key': '77',
            'quote': '摘录',
            'note': '字' * annotations.MAX_NOTE_LENGTH,
        })
        self.assertEqual(len(exact['note']), annotations.MAX_NOTE_LENGTH)

        with self.assertRaisesRegex(ValueError, str(annotations.MAX_NOTE_LENGTH)):
            annotations.upsert_item(self.store, {
                'id': 'ann_len_ok',
                'note': '字' * (annotations.MAX_NOTE_LENGTH + 1),
            })
        # Existing stored annotation must remain untouched on validation failure.
        stored = annotations.list_active(self.store, lecture_key='77')
        self.assertEqual(stored[0]['note'], '字' * annotations.MAX_NOTE_LENGTH)


if __name__ == '__main__':
    unittest.main()

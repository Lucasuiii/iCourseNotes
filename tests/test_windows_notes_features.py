from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from windows_app.note_features import lecture_label, search_notes, unique_path


class Fixture:
    def read_note(self, note_id):
        if note_id == 'bad':
            raise ValueError('unreadable')
        return {'summary': '数学与几何', 'transcript': '教授讲解 Fourier 变换'}


class NotesFeatureTests(unittest.TestCase):
    def test_search_notes_and_lecture_label(self):
        notes = [
            {'id': 'data:1', 'date': '2026-12-01', 'title': '2026-12-01 鞅论', 'course_title': '概率论'},
            {'id': 'data:2', 'date': '2026-12-03', 'title': '大数定律', 'course_title': '概率论'},
        ]
        self.assertEqual(lecture_label(notes[0]), '12月1日  鞅论')
        self.assertEqual(lecture_label(notes[1]), '12月3日  大数定律')

        class Controller:
            def read_note(self, nid):
                if nid == 'data:1':
                    return {'summary': '一致可积鞅与停时定理', 'transcript': ''}
                return {'summary': '强大数定律证明', 'transcript': 'Chebyshev 不等式'}

        matches, omitted = search_notes(Controller(), notes, '停时定理')
        self.assertEqual(omitted, 0)
        self.assertEqual(list(dict(matches).keys()), ['data:1'])

    def test_lecture_label_and_date_search(self):
        row = {'id': 'ok', 'date': '2026-12-04', 'title': '母函数与特征函数'}
        self.assertEqual(lecture_label(row), '12月4日  母函数与特征函数')
        self.assertEqual(search_notes(Fixture(), [row], '12月4日')[0], [('ok', '')])
        self.assertEqual(lecture_label(dict(row, title='2026-12-04 第2-5节')), '12月4日  第2-5节')
        self.assertEqual(lecture_label(dict(row, title=None)), '12月4日')
        self.assertEqual(lecture_label({'title': '本机录音'}), '本机录音')

    def test_searches_summary_transcript_metadata_and_reports_unreadable(self):
        rows = [{'id': 'ok', 'title': '第一讲'}, {'id': 'bad', 'title': '坏课'}]
        self.assertEqual(search_notes(Fixture(), rows, 'fourier')[0][0][0], 'ok')
        self.assertEqual(search_notes(Fixture(), rows, '几何')[0][0][0], 'ok')
        found, omitted = search_notes(Fixture(), rows, '坏课')
        self.assertEqual(found, [('bad', '')])
        self.assertEqual(omitted, 1)

    def test_unique_export_names_do_not_overwrite_existing_files(self):
        note = {'date': '2026-01-01', 'course_title': '课/程', 'title': '第一讲'}
        with TemporaryDirectory() as temp:
            path = Path(temp)
            first = unique_path(path, note, '.md', set())
            first.write_text('existing', encoding='utf-8')
            used = set()
            second = unique_path(path, note, '.md', used)
            third = unique_path(path, note, '.md', used)
            self.assertEqual(len({first, second, third}), 3)
            self.assertEqual(first.read_text(encoding='utf-8'), 'existing')
            self.assertNotIn('/', second.name)

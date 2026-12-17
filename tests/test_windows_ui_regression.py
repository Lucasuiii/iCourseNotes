"""Behavioral regression tests for Windows UI window, reader, search, and recognize interactions."""
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from windows_app.note_features import lecture_label, search_notes


class WindowsUiHelperRegressionTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec('PySide6') is not None, 'Qt is a desktop-only dependency')
    def test_theme_normalizers_and_reader_script_contract(self):
        from windows_app.theme import normalize_accent, normalize_appearance, normalize_surface, reader_theme_script
        self.assertEqual(normalize_appearance('unknown'), 'system')
        self.assertEqual(normalize_surface('unknown'), 'clean')
        self.assertEqual(normalize_accent('unknown'), 'things')
        script = reader_theme_script(dark=True, accent='linear', surface='sage', scale=1.15)
        self.assertIn('r.style.colorScheme="dark"', script)
        self.assertIn('ICSApp.setAccent("linear")', script)
        self.assertIn('ICSApp.setScale(1.15)', script)

    def test_search_notes_and_lecture_label_without_qt(self):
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


@unittest.skipUnless(importlib.util.find_spec('PySide6') is not None, 'Qt is a desktop-only dependency')
class WindowsUiQtRegressionTests(unittest.TestCase):
    def test_recognize_selection_and_notes_term_switching(self):
        import os
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        os.environ.setdefault('QTWEBENGINE_CHROMIUM_FLAGS', '--disable-gpu')
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        from windows_app.ui import MainWindow
        from tests.test_windows_ui import _cleanup_window, _wait_until

        root = Path(__file__).resolve().parents[1]
        tmp = TemporaryDirectory(prefix='qt reg ')
        self.addCleanup(tmp.cleanup)

        class Fixture:
            web_root = root / 'frontend/reader'
            workspace = tmp.name

            def settings(self):
                return {'configured': ['DB_ENCRYPTION_KEY']}

            def status(self):
                return {'running': False, 'jobs': [], 'busy': False}

            def list_notes(self):
                return [
                    {'id': 'data:1', 'date': '2026-12-01', 'title': '第一讲', 'course_title': '概率论', 'term_label': '2026秋'},
                    {'id': 'data:2', 'date': '2026-05-01', 'title': '第二讲', 'course_title': '代数', 'term_label': '2026春'},
                ]

            def read_note(self, nid):
                return {'title': nid, 'summary': '正文', 'date': '2026-12-01', 'course_title': '概率论', 'source': 'data'}

            def scan(self):
                return [
                    {'id': '501', 'course_title': '概率论', 'date': '2026-12-10', 'title': '第12讲'},
                    {'id': '502', 'course_title': '概率论', 'date': '2026-12-12', 'title': '第13讲'},
                ]

        app = QApplication.instance() or QApplication([])
        window = MainWindow(Fixture())
        try:
            self.assertTrue(_wait_until(app, lambda: len(window._notes) == 2, timeout=10))
            self.assertEqual(window.terms.currentText(), '2026秋')
            self.assertEqual(window.note_tree.topLevelItemCount(), 1)
            window.terms.setCurrentText('2026春')
            self.assertEqual(window.note_tree.topLevelItem(0).data(0, Qt.ItemDataRole.UserRole + 1), '代数')

            window._switch(0)
            window.scan()
            self.assertTrue(_wait_until(app, lambda: window.lecture_list.count() == 2, timeout=10))
            window._toggle_select_all_lectures()
            self.assertEqual(window.start_button.text(), '开始识别 2 堂')
            window._toggle_select_all_lectures()
            self.assertFalse(window.start_button.isEnabled())
        finally:
            _cleanup_window(app, window)

    def test_batch_export_dialog_selection_course_filter_and_cancel(self):
        import os
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        os.environ.setdefault('QTWEBENGINE_CHROMIUM_FLAGS', '--disable-gpu')
        from PySide6.QtCore import QTimer, Qt
        from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QListWidget, QPushButton
        from windows_app.ui import MainWindow
        from tests.test_windows_ui import _cleanup_window, _wait_until

        root = Path(__file__).resolve().parents[1]
        tmp = TemporaryDirectory(prefix='qt batch ')
        self.addCleanup(tmp.cleanup)
        export_calls = []

        class Fixture:
            web_root = root / 'frontend/reader'
            workspace = tmp.name

            def settings(self):
                return {'configured': ['DB_ENCRYPTION_KEY']}

            def status(self):
                return {'running': False, 'jobs': [], 'busy': False}

            def list_notes(self):
                return [
                    {'id': 'data:1', 'date': '2026-12-01', 'title': '第一讲', 'course_title': '概率论', 'term_label': '2026秋'},
                    {'id': 'data:2', 'date': '2026-12-03', 'title': '第二讲', 'course_title': '概率论', 'term_label': '2026秋'},
                    {'id': 'data:3', 'date': '2026-05-01', 'title': '第十讲', 'course_title': '代数', 'term_label': '2026春'},
                ]

            def read_note(self, nid):
                return {'title': nid, 'summary': '正文', 'date': '2026-12-01', 'course_title': '概率论', 'source': 'data'}

            def export_markdown(self, *args, **kwargs):
                export_calls.append((args, kwargs))

        app = QApplication.instance() or QApplication([])
        window = MainWindow(Fixture())
        try:
            self.assertTrue(_wait_until(app, lambda: len(window._notes) == 3, timeout=10))

            outcome = {'ran': False, 'error': None}

            def drive_dialog():
                dialog = next((d for d in window.findChildren(QDialog) if d.windowTitle() == '批量导出'), None)
                if dialog is None:
                    QTimer.singleShot(20, drive_dialog)
                    return
                try:
                    listing = dialog.findChild(QListWidget, 'cardList')
                    combos = dialog.findChildren(QComboBox)
                    buttons = {b.text(): b for b in dialog.findChildren(QPushButton)}
                    assert listing is not None and listing.count() == 3
                    assert all(listing.item(i).checkState() == Qt.CheckState.Checked for i in range(listing.count()))

                    buttons['取消全选'].click()
                    assert all(listing.item(i).checkState() == Qt.CheckState.Unchecked for i in range(listing.count()))

                    buttons['全选'].click()
                    assert all(listing.item(i).checkState() == Qt.CheckState.Checked for i in range(listing.count()))

                    course_combo = next(c for c in combos if c.itemText(0) == '全部课程')
                    course_combo.setCurrentText('概率论')
                    assert listing.count() == 2
                    assert all(listing.item(i).data(Qt.ItemDataRole.UserRole)['course_title'] == '概率论'
                               for i in range(listing.count()))
                    assert all(listing.item(i).checkState() == Qt.CheckState.Checked for i in range(listing.count()))

                    course_combo.setCurrentText('全部课程')
                    assert listing.count() == 3

                    outcome['ran'] = True
                    buttons['取消'].click()
                except BaseException as exc:
                    outcome['error'] = exc
                    dialog.reject()

            QTimer.singleShot(0, drive_dialog)
            window.batch_export()
            self.assertIsNone(outcome['error'])
            self.assertTrue(outcome['ran'])
            self.assertIsNone(window._batch)
            self.assertEqual(export_calls, [])
        finally:
            _cleanup_window(app, window)


if __name__ == '__main__':
    unittest.main()

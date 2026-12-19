"""Launch Qt and load the actual Mac reader assets with an offline note."""
import importlib.util
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch


def _wait_until(app, predicate, *, timeout=15.0, interval=0.03):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and not predicate():
        app.processEvents()
        time.sleep(interval)
    return bool(predicate())


def _cleanup_window(app, window, *, clear_positions=True):
    window._was_running = False
    window._closing_when_paused = False
    for timer_name in ('timer', 'hardware_timer', 'message_timer', 'search_timer'):
        timer = getattr(window, timer_name, None)
        if timer is not None:
            timer.stop()
    window.pool.waitForDone(3000)
    if clear_positions:
        window._reader_positions.remove(window._position_prefix)
    window.close()
    app.processEvents()


@unittest.skipUnless(importlib.util.find_spec('PySide6') is not None, 'Qt is a desktop-only dependency')
class WindowsUiTests(unittest.TestCase):
    def _qt_setup(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        os.environ.setdefault('QTWEBENGINE_CHROMIUM_FLAGS', '--disable-gpu')
        from PySide6.QtWidgets import QApplication
        return QApplication.instance() or QApplication([])

    def test_course_drag_excludes_local_and_children(self):
        app = self._qt_setup()
        from PySide6.QtWidgets import QTreeWidgetItem
        from windows_app.sidebar import CourseTree
        tree = CourseTree()
        results = []
        tree.reordered.connect(results.append)
        QTreeWidgetItem(tree, ['local'])
        for key in ('A', 'B', 'C'):
            item = QTreeWidgetItem(tree, [key])
            item.setData(0, tree.role, key)
            QTreeWidgetItem(item, ['lecture'])
        self.assertFalse(tree.move_course('local', 'A'))
        self.assertFalse(tree.move_course('lecture', 'A'))
        self.assertTrue(tree.move_course('A', 'C'))
        self.assertEqual(results, [['B', 'C', 'A']])
        tree.close()

    def test_account_uses_cli_identity_and_survives_missing_avatar(self):
        from windows_app.sidebar import github_profile
        from subprocess import CompletedProcess
        with patch('windows_app.sidebar.shutil.which', return_value=None):
            self.assertIsNone(github_profile())
        with patch('windows_app.sidebar.shutil.which', return_value='gh'), \
                patch('windows_app.sidebar.subprocess.run', return_value=CompletedProcess(
                    [], 0, b'{"login":"demo","name":null,"id":42}')), \
                patch('windows_app.sidebar.urllib.request.urlopen', side_effect=OSError):
            self.assertEqual(github_profile(), ('demo', 'demo', b''))

    def test_compatible_service_editor_and_routing(self):
        app = self._qt_setup()
        from windows_app.setup_ui import SetupDialog
        from windows_app.ai_ui import ServiceEditor
        from unittest.mock import Mock
        controller = Mock()
        controller.list_models.return_value = ['model-a', 'model-b']
        dialog = SetupDialog(controller, lambda run, done, **kw: done(run()), {})
        editor = ServiceEditor(dialog, {})
        editor.name.setText('test')
        editor.kind.setCurrentIndex(1)
        editor.base.setText('https://example.org/v1')
        editor.key.setText('fake')
        editor.refresh()
        self.assertEqual(editor.model.currentText(), 'model-a')
        profile = editor.value()
        self.assertEqual(profile['kind'], 'anthropic')
        dialog.routing.load(dict(primary=profile['id'], services=[profile]))
        dialog.routing.tasks['vision'][1].setText('model-b')
        self.assertEqual(dialog.routing.value()['tasks']['vision']['model'], 'model-b')
        dialog.routing.remove()
        self.assertFalse(dialog.routing.value()['primary'])
        editor.close()
        dialog.close()

    def test_course_picker_filters_and_preserves_outside_courses(self):
        from PySide6.QtCore import Qt
        from windows_app.course_picker import CoursePicker
        app = self._qt_setup()
        rows = [dict(id='3', title='概率论', teacher='李老师'), dict(id='8', title='代数')]
        picker = CoursePicker(None, rows)
        self.assertFalse(picker.confirm.isEnabled())
        picker.search.setText('李老师')
        picker._mark(Qt.CheckState.Checked)
        self.assertEqual(picker.selected(), ['3'])
        picker.search.clear()
        picker._mark(Qt.CheckState.Unchecked)
        self.assertFalse(picker.confirm.isEnabled())
        saved = CoursePicker(None, rows, saved=['9', '8'])
        self.assertEqual(saved.selected(), ['9', '8'])
        saved._mark(Qt.CheckState.Unchecked)
        self.assertEqual(saved.selected(), ['9'])
        saved.cloud['3'].setChecked(True)
        self.assertEqual(saved.selected_cloud(), ['3'])
        self.assertEqual(saved.selected(), ['9'])
        saved.local['3'].setChecked(True)
        self.assertEqual(saved.selected(), ['9', '3'])
        self.assertEqual(saved.selected_cloud(), ['3'])

    def test_main_window_compose_and_reader_load(self):
        from PySide6.QtWidgets import QMessageBox
        from windows_app.ui import MainWindow

        root = Path(__file__).resolve().parents[1]
        workspace_dir = TemporaryDirectory(prefix='qt workspace ')
        self.addCleanup(workspace_dir.cleanup)

        class Fixture:
            web_root = root/'frontend/reader'
            workspace = workspace_dir.name

            def settings(self):
                return {'configured':['DB_ENCRYPTION_KEY']}

            def status(self):
                return {'running':False, 'jobs':[], 'busy':False}

            def list_notes(self):
                return [{'id':'data:1', 'date':'2026-12-02', 'title':'离线笔记',
                         'course_title':'样例课程', 'term_label':'秋季学期'}]

            def related_corpus(self, catalog):
                return [dict(row, **self.read_note(row['id'])) for row in catalog]

            def read_note(self, _):
                return {'title':'离线笔记', 'summary':'**样例正文** $x^2$ Riemann积分 Lebesgue积分', 'date':'2026-12-02',
                        'course_title':'样例课程', 'source':'data'}

        app = self._qt_setup()
        window = MainWindow(Fixture())
        window.show()
        try:
            self.assertTrue(_wait_until(app, lambda: window._reader_ready and window._notes, timeout=15))
            self.assertEqual(window.note_tree.topLevelItemCount(), 1)
            group = window.note_tree.topLevelItem(0)
            self.assertFalse(group.icon(0).isNull())
            self.assertEqual(group.child(0).text(0), '12月2日  离线笔记')
            self.assertTrue(window.account.settings.isVisible())
            window._switch(0)
            self.assertFalse(window.toolbar_settings.isVisible())
            window._switch(2)
            self.assertFalse(window.toolbar_settings.isVisible())
            window._switch(1)
            self.assertFalse(window.toolbar_settings.isVisible())
            window._toggle_sidebar()
            self.assertTrue(window.toolbar_settings.isVisible())
            window._toggle_sidebar()
            window.account.show_profile(('林秋', 'demo', b''))
            self.assertEqual(window.account.name.text(), '林秋')
            window.account.show_profile(None)
            self.assertEqual(window.account.name.text(), '项目工作区')
            self.assertEqual([b.text() for b in window.tabs], ['笔记', '工作台'])
            window.tabs[1].click()
            self.assertTrue(window.work_sidebar.isVisible())
            window.work_buttons[3].click()
            self.assertTrue(window.materials_page.isVisible())
            window.tabs[0].click()
            self.assertFalse(window.work_sidebar.isVisible())
            window.note_tree.setCurrentItem(window.note_tree.topLevelItem(0).child(0))
            self.assertTrue(_wait_until(app, lambda: window._note_payload is not None, timeout=15))
            live = []
            window.reader.page().runJavaScript(
                'document.querySelector(".note-title").textContent.includes("离线笔记") && '
                'document.querySelector(".prose").textContent.includes("样例正文")', live.append)
            self.assertTrue(_wait_until(app, lambda: bool(live), timeout=15))
            self.assertEqual(live, [True])
            window.reader.page().runJavaScript(
                'window.ICSAnnotations.receiveRelatedResults = r => window.testHit = r.notes[0]?.noteId;'
                'window.webkit.messageHandlers.ics.postMessage({type:"lookupRelated",requestId:"test",'
                'sourceNoteId:"data:1",query:"样例正文",scope:"all"})')
            hits = []

            def has_hit():
                window.reader.page().runJavaScript('window.testHit', hits.append)
                return 'data:1' in hits

            self.assertTrue(_wait_until(app, has_hit))
            window.search.setText('拉贝格')
            self.assertTrue(_wait_until(app, lambda: 'lebesgue' in (window._search_matches or {}).get('data:1', '').lower()))
            window.search.clear()
            self.assertTrue(_wait_until(app, lambda: not window._search_matches))
            window.search.setText('Rimaan积分')
            self.assertTrue(_wait_until(app, lambda: '相关概念' in (window._search_matches or {}).get('data:1', '')))
            window.search.clear()
            window.reader.page().runJavaScript(
                'window.webkit.messageHandlers.ics.postMessage({type:"position",readerID:"data:1",position:{offset:33}})')
            position_key = window._position_prefix+'/data:1'
            self.assertTrue(_wait_until(app, lambda: bool(window._reader_positions.value(position_key)), timeout=15))
            self.assertIn('33', window._reader_positions.value(position_key))
            with TemporaryDirectory() as temp, patch.object(QMessageBox, 'information') as export_result:
                paths = [Path(temp)/f'第{i}讲.pdf' for i in (1, 2)]
                window._start_export([({'id': 'data:1'}, str(path)) for path in paths], 'PDF')
                self.assertTrue(_wait_until(app, lambda: window._batch is None, timeout=20))
                self.assertIn('2/2', export_result.call_args.args[-1])
                for path in paths:
                    self.assertTrue(path.read_bytes().startswith(b'%PDF'))
        finally:
            _cleanup_window(app, window)

    def test_hardware_monitoring_and_queue_stage_transitions(self):
        from windows_app.ui import MainWindow

        root = Path(__file__).resolve().parents[1]
        workspace_dir = TemporaryDirectory(prefix='qt hardware ')
        self.addCleanup(workspace_dir.cleanup)

        class Fixture:
            web_root = root/'frontend/reader'
            workspace = workspace_dir.name
            current_status = {'running':False, 'jobs':[], 'busy':False}

            def settings(self):
                return {'configured':['DB_ENCRYPTION_KEY']}

            def status(self):
                return dict(self.current_status)

            def list_notes(self):
                return []

            def hardware_sample(self):
                return {'job_id': '2', 'time': time.monotonic(), 'gpu_state': 'ok', 'gpu_name': '示例显卡',
                        'gpu_percent': 86, 'gpu_watts': None, 'vram_used': 5.2, 'vram_total': 12,
                        'gpu_temp': 62, 'cpu_percent': 15, 'ram_used': 9, 'ram_total': 32}

        fixture = Fixture()
        app = self._qt_setup()
        window = MainWindow(fixture)
        window.show()
        try:
            self.assertTrue(_wait_until(app, lambda: not window._status_pending, timeout=10))
            window._switch(0)
            current = {'id':'2', 'kind':'campus', 'status':'running', 'stage':'asr', 'saved_blocks':6,
                       'planned_blocks':10, 'elapsed_seconds':75, 'eta_seconds':25, 'title':'课次 2'}
            old = {'id':'1', 'status':'paused', 'stage':'asr', 'saved_blocks':1, 'planned_blocks':10}
            fixture.current_status = {'running': True, 'active_job': '2', 'jobs': [old, current], 'busy': True}
            window._status_loaded(fixture.current_status)
            self.assertTrue(_wait_until(app, lambda: bool(window.hardware_panel.samples), timeout=10))
            self.assertTrue(window.hardware_panel.isVisible())
            self.assertEqual(window.hardware_panel.tiles[0].value.text(), '86 %')
            self.assertEqual(window.hardware_panel.tiles[1].value.text(), '—')
            self.assertEqual(window.progress_card.count.text(), '6 / 10 块 · 60%')
            self.assertIn('识别剩余约 25 秒', window.progress_card.facts.text())
            self.assertEqual(window.progress_card.steps.accessibleName(), '当前阶段 识别')

            fixture.current_status = {'running': True, 'active_job': '2',
                                      'jobs': [dict(current, stage='summary')], 'busy': True}
            window._status_loaded(fixture.current_status)
            self.assertFalse(window.progress_card.bar.isVisible())
            self.assertIn('生成笔记', window.progress_card.stage_label.text())

            fixture.current_status = {'running': False, 'jobs': [dict(current, status='paused')], 'busy': False}
            window._status_loaded(fixture.current_status)
            self.assertFalse(window.hardware_panel.isVisible())
            self.assertEqual(window.progress_card.badge.text(), '已暂停')
            self.assertEqual(window.progress_card.count.text(), '6 / 10 块 · 60%')
            self.assertNotIn('识别剩余约', window.progress_card.facts.text())
        finally:
            _cleanup_window(app, window)

    def test_stale_status_poll_does_not_overwrite_newer_state(self):
        import threading
        from windows_app.ui import MainWindow

        root = Path(__file__).resolve().parents[1]
        workspace_dir = TemporaryDirectory(prefix='qt status race ')
        self.addCleanup(workspace_dir.cleanup)

        poll_started = threading.Event()
        release_poll = threading.Event()
        calls = 0

        class Fixture:
            web_root = root/'frontend/reader'
            workspace = workspace_dir.name

            def settings(self):
                return {'configured':['DB_ENCRYPTION_KEY']}

            def list_notes(self):
                return []

            def status(self):
                nonlocal calls
                calls += 1
                if calls == 1:
                    return {'running': False, 'jobs': [], 'busy': False}
                poll_started.set()
                release_poll.wait(5)
                return {'running': False, 'jobs': [], 'busy': False}

        app = self._qt_setup()
        window = MainWindow(Fixture())
        window.show()
        try:
            self.assertTrue(_wait_until(app, lambda: calls >= 1 and not window._status_pending, timeout=10))
            window.timer.stop()
            window._switch(0)
            window.refresh_status()
            self.assertTrue(poll_started.wait(3))
            current = {'id':'2', 'kind':'campus', 'status':'running', 'stage':'asr', 'saved_blocks':1,
                       'planned_blocks':4, 'elapsed_seconds':5, 'eta_seconds':15, 'title':'课次 2'}
            window._status_loaded({'running': True, 'active_job': '2', 'jobs': [current], 'busy': True})
            self.assertTrue(window.hardware_panel.isVisible())
            release_poll.set()
            self.assertTrue(_wait_until(app, lambda: not window._status_pending, timeout=10))
            self.assertTrue(window._was_running)
            self.assertTrue(window.hardware_panel.isVisible())
        finally:
            release_poll.set()
            _cleanup_window(app, window)

    def test_theme_accent_and_reader_controls(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        os.environ.setdefault('QTWEBENGINE_CHROMIUM_FLAGS', '--disable-gpu')
        from PySide6.QtWidgets import QApplication
        from windows_app.theme import ACCENTS, SURFACES, build_stylesheet, reader_theme_script
        from windows_app.ui import MainWindow

        for dark in (False, True):
            for surface_key, _, _, _ in SURFACES:
                for key, _, _, _ in ACCENTS:
                    css = build_stylesheet(dark=dark, accent=key, surface=surface_key)
                    self.assertIn('QPushButton#primary', css)
                    js = reader_theme_script(dark=dark, accent=key, surface=surface_key)
                    self.assertIn('ICSApp.setAccent', js)

        root = Path(__file__).resolve().parents[1]
        workspace_dir = TemporaryDirectory(prefix='qt theme ')
        self.addCleanup(workspace_dir.cleanup)

        class Fixture:
            web_root = root / 'frontend/reader'
            workspace = workspace_dir.name
            def settings(self): return {'configured': ['DB_ENCRYPTION_KEY']}
            def status(self): return {'running': False, 'jobs': [], 'busy': False}
            def list_notes(self): return []

        app = QApplication.instance() or QApplication([])
        window = MainWindow(Fixture())
        try:
            self.assertTrue(window._sidebar_visible)
            window._toggle_sidebar()
            self.assertFalse(window._sidebar_visible)
            self.assertEqual(window.sidebar_button.text(), '展开列表')
            window._toggle_sidebar()
            self.assertTrue(window._sidebar_visible)

            window._reset_scale()
            self.assertEqual(window._reader_scale, 1.0)
            window._adjust_scale(0.08)
            self.assertAlmostEqual(window._reader_scale, 1.08)
            self.assertEqual(window.scale_reset_button.text(), '108%')

            window._set_surface('sage')
            self.assertEqual(window._surface, 'sage')
            window._set_appearance_mode('light')
            self.assertFalse(window._is_dark)
            window._set_appearance_mode('dark')
            self.assertTrue(window._is_dark)
            window._set_accent('linear')
            self.assertEqual(window._accent, 'linear')

            reopened = MainWindow(window.controller)
            try:
                self.assertEqual(reopened._surface, 'sage')
                self.assertEqual(reopened._appearance, 'dark')
                self.assertEqual(reopened._accent, 'linear')
                self.assertAlmostEqual(reopened._reader_scale, 1.08)
                reopened.progress_card.present(
                    {'id': '99', 'course_title': '测试课', 'title': '第1节', 'date': '2026-12-08',
                     'status': 'running', 'stage': 'acquisition', 'resuming': True},
                    '获取课程音频',
                )
                self.assertEqual(reopened.progress_card.badge.text(), '断点恢复中')
                self.assertIn('断点', reopened.progress_card.stage_label.text())
            finally:
                _cleanup_window(app, reopened, clear_positions=False)
        finally:
            _cleanup_window(app, window)

    def test_notes_refresh_coalescing_pending_jump_and_tree_state(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        os.environ.setdefault('QTWEBENGINE_CHROMIUM_FLAGS', '--disable-gpu')
        import threading
        from PySide6.QtWidgets import QApplication
        from windows_app.ui import MainWindow

        root = Path(__file__).resolve().parents[1]
        workspace_dir = TemporaryDirectory(prefix='qt race ')
        self.addCleanup(workspace_dir.cleanup)

        first_started = threading.Event()
        release_first = threading.Event()
        call_count = 0

        initial_notes = [
            {'id': 'data:1', 'date': '2026-12-01', 'title': '第一讲', 'course_title': '概率论', 'term_label': '秋季学期'},
            {'id': 'data:2', 'date': '2026-12-02', 'title': '第二讲', 'course_title': '概率论', 'term_label': '秋季学期'},
        ]
        updated_notes = initial_notes + [
            {'id': 'local:9', 'date': '2026-12-08', 'title': '第三讲', 'course_title': '概率论', 'term_label': '本机', 'source': 'local', 'status': 'awaiting_content_review'},
        ]

        class Fixture:
            web_root = root / 'frontend/reader'
            workspace = workspace_dir.name
            def settings(self): return {'configured': ['DB_ENCRYPTION_KEY']}
            def status(self): return {'running': False, 'jobs': [], 'busy': False}
            def read_note(self, nid): return {'title': nid, 'summary': '正文', 'date': '2026-12-02', 'course_title': '概率论', 'source': 'data'}
            def list_notes(self):
                nonlocal call_count
                call_count += 1
                if call_count == 1:
                    return list(initial_notes)
                if call_count == 2:
                    first_started.set()
                    release_first.wait(5)
                    return [{'id': 'stale:1', 'date': '2026-12-01', 'title': '过期数据', 'course_title': '旧课', 'term_label': '秋季学期'}]
                return list(updated_notes)

        app = QApplication.instance() or QApplication([])
        window = MainWindow(Fixture())
        try:
            expires = time.monotonic() + 10
            while time.monotonic() < expires and len(window._notes) != 2:
                app.processEvents()
                time.sleep(.02)
            self.assertEqual([n['id'] for n in window._notes], ['data:1', 'data:2'])

            group = window.note_tree.topLevelItem(0)
            group.setExpanded(False)
            window._fill_notes()
            self.assertFalse(window.note_tree.topLevelItem(0).isExpanded())

            # Reordering changes only the sidebar, including after a rebuild.
            window._notes.append(dict(initial_notes[0], id='data:3', course_title='分析'))
            window._fill_notes()
            self.assertTrue(window.note_tree.move_course('分析', '概率论'))
            window._fill_notes()
            self.assertEqual(window.note_tree.course_keys(), ['分析', '概率论'])
            self.assertFalse(window.note_tree.topLevelItem(1).isExpanded())
            window._save_course_order([])
            self.assertEqual(window.note_tree.course_keys(), ['概率论', '分析'])
            window._notes.pop()
            window._fill_notes()

            window._open_attention({'note_id': 'local:9'})
            self.assertTrue(first_started.wait(3))
            window.refresh_notes()
            window.refresh_notes()
            window.note_tree.setCurrentItem(window.note_tree.topLevelItem(0).child(1))
            self.assertIsNone(window._pending_open_note)
            self.assertEqual(window._selected_note, 'data:2')
            release_first.set()
            while time.monotonic() < expires and (window._notes_in_flight or len(window._notes) != 3):
                app.processEvents()
                time.sleep(.02)
            self.assertEqual(call_count, 3)
            self.assertEqual([n['id'] for n in window._notes], ['data:1', 'data:2', 'local:9'])
            self.assertEqual(window._selected_note, 'data:2')
        finally:
            release_first.set()
            _cleanup_window(app, window)

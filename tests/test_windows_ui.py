"""Launch Qt and load the actual Mac reader assets with an offline note."""
import importlib.util
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec('PySide6') is not None, 'Qt is a desktop-only dependency')
class WindowsUiTests(unittest.TestCase):
    def test_main_window_compose_and_reader_load(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        os.environ.setdefault('QTWEBENGINE_CHROMIUM_FLAGS', '--disable-gpu')
        from PySide6.QtWidgets import QApplication, QMessageBox
        from windows_app.ui import MainWindow

        root = Path(__file__).resolve().parents[1]
        workspace_dir = TemporaryDirectory(prefix='qt workspace ')
        self.addCleanup(workspace_dir.cleanup)

        class Fixture:
            web_root = root/'macos-app/web'
            workspace = workspace_dir.name

            def settings(self):
                return {'configured':['DB_ENCRYPTION_KEY']}

            def status(self):
                return {'running':False, 'jobs':[], 'busy':False}

            def list_notes(self):
                return [{'id':'data:1', 'date':'2026-12-02', 'title':'离线笔记',
                         'course_title':'样例课程', 'term_label':'秋季学期'}]

            def read_note(self, _):
                return {'title':'离线笔记', 'summary':'**样例正文** $x^2$', 'date':'2026-12-02',
                        'course_title':'样例课程', 'source':'data'}

            def hardware_sample(self):
                return {'job_id': '2', 'time': time.monotonic(), 'gpu_state': 'ok', 'gpu_name': '示例显卡',
                        'gpu_percent': 86, 'gpu_watts': None, 'vram_used': 5.2, 'vram_total': 12,
                        'gpu_temp': 62, 'cpu_percent': 15, 'ram_used': 9, 'ram_total': 32}

        app = QApplication.instance() or QApplication([])
        window = MainWindow(Fixture())
        window.show()
        try:
            expires = time.monotonic()+15
            while time.monotonic() < expires and not (window._reader_ready and window._notes):
                app.processEvents()
                time.sleep(.03)
            self.assertTrue(window._reader_ready)
            self.assertEqual(window.note_tree.topLevelItemCount(), 1)
            self.assertEqual([b.text() for b in window.tabs], ['识别','笔记','同步'])
            window.note_tree.setCurrentItem(window.note_tree.topLevelItem(0).child(0))
            while window._note_payload is None and time.monotonic() < expires:
                app.processEvents()
                time.sleep(.03)
            self.assertIsNotNone(window._note_payload)
            live = []
            window.reader.page().runJavaScript(
                'document.querySelector(".note-title").textContent.includes("离线笔记") && '
                'document.querySelector(".prose").textContent.includes("样例正文")', live.append)
            while not live and time.monotonic() < expires:
                app.processEvents()
                time.sleep(.03)
            self.assertEqual(live, [True])
            window.reader.page().runJavaScript(
                'window.webkit.messageHandlers.ics.postMessage({type:"position",readerID:"data:1",position:{offset:33}})')
            position_key = window._position_prefix+'/data:1'
            while not window._reader_positions.value(position_key) and time.monotonic() < expires:
                app.processEvents()
                time.sleep(.03)
            self.assertIn('33', window._reader_positions.value(position_key))
            with TemporaryDirectory() as temp, patch.object(QMessageBox, 'information') as export_result:
                paths = [Path(temp)/f'第{i}讲.pdf' for i in (1, 2)]
                window._start_export([({'id': 'data:1'}, str(path)) for path in paths], 'PDF')
                while window._batch is not None and time.monotonic() < expires:
                    app.processEvents()
                    time.sleep(.03)
                self.assertIsNone(window._batch)
                self.assertIn('2/2', export_result.call_args.args[-1])
                for path in paths:
                    self.assertTrue(path.read_bytes().startswith(b'%PDF'))
            window._switch(0)
            current = {'id':'2', 'kind':'campus', 'status':'running', 'stage':'asr', 'saved_blocks':6,
                       'planned_blocks':10, 'elapsed_seconds':75, 'eta_seconds':25, 'title':'课次 2'}
            old = {'id':'1', 'status':'paused', 'stage':'asr', 'saved_blocks':1, 'planned_blocks':10}
            window._status_loaded({'running': True, 'active_job': '2', 'jobs': [old, current], 'busy': True})
            while not window.hardware_panel.samples and time.monotonic() < expires:
                app.processEvents()
                time.sleep(.03)
            self.assertTrue(window.hardware_panel.isVisible())
            self.assertEqual(window.hardware_panel.tiles[0].value.text(), '86 %')
            self.assertEqual(window.hardware_panel.tiles[1].value.text(), '—')
            self.assertEqual(window.progress_card.count.text(), '6 / 10 块 · 60%')
            self.assertIn('识别剩余约 25 秒', window.progress_card.facts.text())
            self.assertEqual(window.progress_card.steps.accessibleName(), '当前阶段 识别')
            window._status_loaded({'running': True, 'active_job': '2',
                                   'jobs': [dict(current, stage='summary')], 'busy': True})
            self.assertFalse(window.progress_card.bar.isVisible())
            self.assertIn('生成笔记', window.progress_card.stage_label.text())
            window._status_loaded({'running': False, 'jobs': [dict(current, status='paused')], 'busy': False})
            self.assertFalse(window.hardware_panel.isVisible())
            self.assertEqual(window.progress_card.badge.text(), '已暂停')
            self.assertEqual(window.progress_card.count.text(), '6 / 10 块 · 60%')
            self.assertNotIn('识别剩余约', window.progress_card.facts.text())
        finally:
            window.timer.stop()
            window.pool.waitForDone(3000)
            window._reader_positions.remove(window._position_prefix)
            window.close()
            app.processEvents()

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
            web_root = root / 'macos-app/web'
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
                reopened.timer.stop()
                reopened.pool.waitForDone(3000)
                reopened.close()
                app.processEvents()
        finally:
            window.timer.stop()
            window.pool.waitForDone(3000)
            window._reader_positions.remove(window._position_prefix)
            window.close()
            app.processEvents()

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
            web_root = root / 'macos-app/web'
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
            window.timer.stop()
            window.pool.waitForDone(3000)
            window._reader_positions.remove(window._position_prefix)
            window.close()
            app.processEvents()

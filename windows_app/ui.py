"""Windows main window coordinator for iCourseNotes."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

from PySide6.QtCore import QSettings, QThreadPool, QTimer, Qt, QUrl
from PySide6.QtGui import QAction, QActionGroup, QDesktopServices, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from windows_app.notes_sidebar import NotesSidebar
from windows_app.reader_view import ReaderPane
from windows_app.recognize_view import RecognizePane
from windows_app.setup_ui import SetupDialog
from windows_app.sidebar import AccountFooter, github_profile
from windows_app.materials_ui import MaterialsPage
from windows_app.sync_ui import AttentionButton, SyncPanel
from windows_app.theme import (
    ACCENTS,
    APPEARANCES,
    SURFACES,
    apply_window_chrome,
    build_stylesheet,
    normalize_accent,
    normalize_appearance,
    normalize_surface,
    palette_tokens,
)
from windows_app.ui_widgets import (
    DARK_STYLE,
    STAGES,
    STYLE,
    _Signals,
    _Task,
    _button,
    _card,
    _label,
    _load_app_icon,
    _set_windows_app_id,
    _swatch_icon,
)


class MainWindow(QMainWindow):
    def __init__(self, controller, web_root=None):
        super().__init__()
        self.controller = controller
        self.web_root = Path(web_root or controller.web_root)
        self.pool = QThreadPool.globalInstance()
        self._tasks = set()
        self._reader_positions = QSettings('iCourseNotes', 'WindowsReader')
        self._position_prefix = str(controller.workspace)
        self._prefs_path = Path(controller.workspace) / 'ui-preferences.json'
        prefs = self._load_ui_preferences()
        self._appearance = normalize_appearance(prefs.get('appearance'))
        self._surface = normalize_surface(prefs.get('surface', 'paper'))
        self._accent = normalize_accent(prefs.get('accent', 'clay'))
        try:
            scale = float(prefs.get('reader_scale', 1.0))
        except (TypeError, ValueError):
            scale = 1.0
        self._reader_scale = max(0.8, min(1.4, round(scale, 2)))
        self._include_annotations_export = bool(prefs.get('include_annotations_export', True))
        self._sidebar_visible = True
        self._sidebar_width = 296 if sys.platform == 'win32' else 252
        self._system_dark = QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
        self._is_dark = self._resolve_dark()
        self._closing_when_paused = False
        self._settings_prompted = False
        self._settings_data = {}

        self.recognize_pane = RecognizePane(
            controller=controller,
            parent=self,
            call_async=self._call,
            accent_hex=self._current_accent_hex,
            status_message=self._status_message,
            is_active_tab=lambda: self.stack.currentIndex() == 0,
            can_finish_paused_close=lambda: bool(self._closing_when_paused and not self._tasks),
            on_finish_paused_close=self._finish_paused_close,
            on_notes_changed=self.refresh_notes,
        )
        self.notes_sidebar_pane = NotesSidebar(
            controller=controller,
            parent=self,
            call_async=self._call,
            status_message=self._status_message,
            reader_positions=lambda: self._reader_positions,
            position_prefix=lambda: self._position_prefix,
            open_settings=self.open_settings,
            get_selected_note=lambda: self.reader_pane.selected_note,
            is_reader_ready=lambda: self.reader_pane.reader_ready,
            eval_reader_js=lambda script, cb=None: self.reader_pane.eval_js(script, cb),
            on_annotations_loaded=lambda anns: self.reader_pane.set_annotations(anns),
            on_notes_synced=self._handle_notes_synced,
            on_note_selected=lambda nid: self.reader_pane.load_selected_note(nid),
            on_focus_notes_tab=self._ensure_notes_sidebar_focused,
        )
        self.reader_pane = ReaderPane(
            controller=controller,
            web_root=self.web_root,
            parent=self,
            call_async=self._call,
            status_message=self._status_message,
            reader_positions=lambda: self._reader_positions,
            position_prefix=lambda: self._position_prefix,
            get_theme_params=lambda: (self._is_dark, self._accent, self._surface, self._reader_scale),
            get_scale=lambda: self._reader_scale,
            set_scale=self._set_reader_scale_value,
            get_include_annotations_export=lambda: self._include_annotations_export,
            set_include_annotations_export=self._set_export_annotations,
            get_notes=lambda: self.notes_sidebar_pane.notes,
            get_neighbors=lambda nid: self.notes_sidebar_pane.neighbors(nid),
            get_search_query=lambda: self.notes_sidebar_pane.search.text().strip(),
            get_lookup_generation=lambda: self.notes_sidebar_pane.lookup_generation,
            on_toggle_sidebar=self._toggle_sidebar,
            on_open_note_id=lambda nid: self.notes_sidebar_pane.open_note_id(nid),
            on_refresh_notes=self.refresh_notes,
            on_clear_pending_open_note=lambda: setattr(self.notes_sidebar_pane, 'pending_open_note', None),
        )

        self.setWindowTitle('iCourseNotes')
        self.resize(1220, 780)
        self.setMinimumSize(1040, 680)
        icon = _load_app_icon(controller.workspace)
        if icon is not None:
            self.setWindowIcon(icon)
            if (app := QApplication.instance()) is not None:
                app.setWindowIcon(icon)
        self._build()
        QApplication.styleHints().colorSchemeChanged.connect(self._apply_appearance)
        self._apply_appearance(QApplication.styleHints().colorScheme())

        self._call(self.controller.settings, self._show_settings)
        self.refresh_status()
        self.message_timer = QTimer(self)
        self.message_timer.timeout.connect(self._poll_reader)
        self.message_timer.start(250)
        self.search_timer = self.notes_sidebar_pane.search_timer
        self.timer = self.recognize_pane.timer
        self.hardware_timer = self.recognize_pane.hardware_timer
        self.recognize_pane.start_timers(self.attention_button)

    def _status_message(self, text: str | None, timeout: int = 0):
        if text is None:
            self.statusBar().clearMessage()
        else:
            self.statusBar().showMessage(text, timeout)

    def _finish_paused_close(self):
        self._closing_when_paused = False
        self.close()

    def _handle_notes_synced(self, notes: list):
        self.sync_panel.set_notes(notes)
        self.reader_pane.reconcile_notes(notes)

    def _ensure_notes_sidebar_focused(self):
        self._switch(1)
        if not self._sidebar_visible:
            self._toggle_sidebar()

    def _set_reader_scale_value(self, value: float):
        self._reader_scale = value
        self._save_ui_preferences()

    def _resolve_dark(self) -> bool:
        if self._appearance == 'dark':
            return True
        if self._appearance == 'light':
            return False
        return self._system_dark

    def _current_accent_hex(self) -> str:
        return palette_tokens(dark=self._is_dark, accent=self._accent, surface=self._surface)['accent']

    def showEvent(self, event):
        super().showEvent(event)
        apply_window_chrome(self, dark=self._is_dark, accent=self._accent, surface=self._surface)

    def _apply_appearance(self, scheme=None):
        if scheme is not None:
            self._system_dark = scheme == Qt.ColorScheme.Dark
        self._is_dark = self._resolve_dark()
        self.setStyleSheet(build_stylesheet(dark=self._is_dark, accent=self._accent, surface=self._surface))
        apply_window_chrome(self, dark=self._is_dark, accent=self._accent, surface=self._surface)
        accent_hex = self._current_accent_hex()
        self.recognize_pane.apply_accent(accent_hex)
        if hasattr(self, 'theme_button'):
            self._refresh_theme_menu()
        if self._reader_ready:
            self._sync_reader_preferences()

    def _load_ui_preferences(self) -> dict:
        if self._prefs_path.is_file():
            try:
                data = json.loads(self._prefs_path.read_text(encoding='utf-8'))
                if isinstance(data, dict):
                    return data
            except (OSError, ValueError):
                pass
        return {
            'appearance': self._reader_positions.value('ui/appearance', 'system', type=str),
            'surface': self._reader_positions.value('ui/surface', 'paper', type=str),
            'accent': self._reader_positions.value('ui/accent', 'clay', type=str),
            'reader_scale': self._reader_positions.value('ui/reader_scale', 1.0),
        }

    def _save_ui_preferences(self):
        payload = {
            'appearance': self._appearance,
            'surface': self._surface,
            'accent': self._accent,
            'reader_scale': self._reader_scale,
            'include_annotations_export': self._include_annotations_export,
        }
        try:
            self._prefs_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._prefs_path.with_suffix('.json.tmp')
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
            tmp.replace(self._prefs_path)
        except OSError:
            pass

    def _set_appearance_mode(self, mode: str):
        next_mode = normalize_appearance(mode)
        if next_mode != self._appearance:
            self._appearance = next_mode
            self._save_ui_preferences()
            self._apply_appearance()

    def _set_surface(self, surface: str):
        next_surface = normalize_surface(surface)
        if next_surface != self._surface:
            self._surface = next_surface
            self._save_ui_preferences()
            self._apply_appearance()

    def _set_accent(self, value):
        if isinstance(value, int):
            if not (0 <= value < len(ACCENTS)):
                return
            key = ACCENTS[value][0]
        else:
            key = normalize_accent(str(value))
        if key != self._accent:
            self._accent = key
            self._save_ui_preferences()
            self._apply_appearance()

    def _build_theme_menu(self):
        menu = QMenu(self)
        self._appearance_actions = {}
        app_group = QActionGroup(menu)
        app_group.setExclusive(True)
        for key, title in APPEARANCES:
            act = QAction(title, menu)
            act.setCheckable(True)
            act.triggered.connect(lambda checked=False, k=key: self._set_appearance_mode(k))
            app_group.addAction(act)
            menu.addAction(act)
            self._appearance_actions[key] = act

        menu.addSeparator()
        self._surface_actions = {}
        surf_group = QActionGroup(menu)
        surf_group.setExclusive(True)
        for key, title, light_hex, dark_hex in SURFACES:
            act = QAction(_swatch_icon(dark_hex if self._is_dark else light_hex), f'画布 · {title}', menu)
            act.setCheckable(True)
            act.triggered.connect(lambda checked=False, k=key: self._set_surface(k))
            surf_group.addAction(act)
            menu.addAction(act)
            self._surface_actions[key] = act

        menu.addSeparator()
        self._accent_actions = {}
        acc_group = QActionGroup(menu)
        acc_group.setExclusive(True)
        for key, title, light_hex, dark_hex in ACCENTS:
            act = QAction(_swatch_icon(dark_hex if self._is_dark else light_hex), f'强调色 · {title}', menu)
            act.setCheckable(True)
            act.triggered.connect(lambda checked=False, k=key: self._set_accent(k))
            acc_group.addAction(act)
            menu.addAction(act)
            self._accent_actions[key] = act
        return menu

    def _refresh_theme_menu(self):
        surf_label = next((title for key, title, _, _ in SURFACES if key == self._surface), '清朗')
        acc_label = next((title for key, title, _, _ in ACCENTS if key == self._accent), '晴蓝')
        self.theme_button.setIcon(_swatch_icon(self._current_accent_hex()))
        self.theme_button.setText(f'{surf_label} · {acc_label}')
        for key, act in self._appearance_actions.items():
            act.setChecked(key == self._appearance)
        for key, _title, light_hex, dark_hex in SURFACES:
            act = self._surface_actions[key]
            act.setIcon(_swatch_icon(dark_hex if self._is_dark else light_hex))
            act.setChecked(key == self._surface)
        for key, _title, light_hex, dark_hex in ACCENTS:
            act = self._accent_actions[key]
            act.setIcon(_swatch_icon(dark_hex if self._is_dark else light_hex))
            act.setChecked(key == self._accent)

    def _sync_reader_preferences(self):
        self.reader_pane.sync_preferences()

    def _call(self, call, done=None, *, error=True, on_error=None):
        task = _Task(call)
        self._tasks.add(task)

        def finish(value):
            self._tasks.discard(task)
            if done:
                done(value)

        def failed(message):
            self._tasks.discard(task)
            if on_error:
                on_error()
            if error:
                QMessageBox.warning(self, '操作未完成', message)

        task.signals.done.connect(finish)
        task.signals.failed.connect(failed)
        self.pool.start(task)

    def _build(self):
        root = QWidget()
        root.setObjectName('body')
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        toolbar = QWidget()
        toolbar.setObjectName('toolbar')
        bar = QHBoxLayout(toolbar)
        bar.setContentsMargins(18, 10, 18, 10)
        bar.setSpacing(10)

        left_slot = QHBoxLayout()
        left_slot.setSpacing(8)
        self.attention_button = None
        if callable(getattr(self.controller, 'attention', None)):
            self.attention_button = AttentionButton(self.controller, self._call, self._open_attention, parent=self)
            left_slot.addWidget(self.attention_button)
        left_slot.addStretch()
        bar.addLayout(left_slot, 1)

        self.stack = QStackedWidget()
        self.tabs = []
        rail = QFrame()
        rail.setObjectName('mainSegments')
        segments = QHBoxLayout(rail)
        segments.setSpacing(2)
        segments.setContentsMargins(3, 3, 3, 3)
        self.work_index = 0
        for i, title in enumerate(('笔记', '工作台')):
            b = QPushButton(title)
            b.setObjectName('mainSegment')
            b.setCheckable(True)
            b.clicked.connect(lambda checked=False, index=i: self._switch(self.work_index if index else 1))
            segments.addWidget(b)
            self.tabs.append(b)
        bar.addWidget(rail, 0, Qt.AlignmentFlag.AlignCenter)

        right_slot = QHBoxLayout()
        right_slot.setSpacing(8)
        right_slot.addStretch()
        self.theme_button = QPushButton('外观')
        self.theme_button.setToolTip('切换浅/深外观、画布风格与 6 套强调色（同步联动阅读器）')
        self.theme_button.setMenu(self._build_theme_menu())
        right_slot.addWidget(self.theme_button)
        self.toolbar_settings = _button('设置', self.open_settings, object_name='ghostButton')
        right_slot.addWidget(self.toolbar_settings)
        bar.addLayout(right_slot, 1)

        outer.addWidget(toolbar)
        content = QHBoxLayout()
        content.setSpacing(0)
        outer.addLayout(content, 1)
        self.work_sidebar = QWidget()
        self.work_sidebar.setObjectName('sidebar')
        self.work_sidebar.setFixedWidth(202)
        nav = QVBoxLayout(self.work_sidebar)
        nav.setContentsMargins(14, 18, 14, 12)
        nav.setSpacing(5)
        self.work_buttons = {}
        self.settings_page = None
        for heading, entries in (
            ('工作台', [(0, '识别'), (2, '同步'), (3, '课程资料')]),
            ('配置', [(6, 'AI 服务'), (5, '校园账号与订阅'), (7, '摘要风格')]),
            ('设置', [(4, '账号与工作区'), (8, '本地识别与诊断')]),
        ):
            nav.addSpacing(8)
            nav.addWidget(_label(heading, 'muted'))
            for index, title in entries:
                button = _button(title, lambda checked=False, i=index: self._switch(i), object_name='setupNav')
                button.setCheckable(True)
                nav.addWidget(button)
                self.work_buttons[index] = button
        nav.addWidget(_button('软件更新 ↗', lambda: QDesktopServices.openUrl(
            QUrl('https://github.com/Lucasuiii/iCourseNotes/releases?q=windows-app')), object_name='ghostButton'))
        nav.addStretch()
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        nav.addWidget(line)
        self.work_account = AccountFooter(self.open_settings)
        nav.addWidget(self.work_account)
        content.addWidget(self.work_sidebar)
        content.addWidget(self.stack, 1)
        self.stack.addWidget(self._recognize_page())
        self.stack.addWidget(self._notes_page())
        self.stack.addWidget(self._sync_page())
        self.materials_page = MaterialsPage(self)
        self.stack.addWidget(self.materials_page)
        self._switch(1)
        self.statusBar().showMessage('就绪')

        QShortcut(QKeySequence.StandardKey.Find, self, activated=self._focus_search)
        QShortcut(QKeySequence('Ctrl+\\'), self, activated=self._toggle_sidebar)

    def course_rank(self, term, title):
        order = self._reader_positions.value(self._position_prefix + '/course_order/' + term, [], type=list)
        return order.index(title) if title in order else len(order)

    def _switch(self, index):
        if index >= 4:
            if not self._settings_data:
                self.statusBar().showMessage('正在读取配置，请稍后重试。', 3000)
                return
            if self.settings_page is None:
                page = SetupDialog(self.controller, self._call, self._settings_data, notes=self._notes, parent=self)
                page.setWindowFlags(Qt.WindowType.Widget)
                page.sidebar.hide()
                page.close_button.setText('取消')
                page.finished.connect(self._finish_settings)
                self.stack.addWidget(page)
                self.settings_page = page
            self.settings_page._show_page(index-4)
        if index != 1:
            self.work_index = index
        if index == 3 and self.materials_page.isEnabled():
            self.materials_page.load(self._notes + self.recognize_pane.lectures)
        self.work_sidebar.setVisible(index != 1)
        for key, button in self.work_buttons.items():
            button.setChecked(key == index)
        self.stack.setCurrentIndex(min(4, index))
        self.toolbar_settings.setVisible(index == 1 and not self._sidebar_visible)
        for i, button in enumerate(self.tabs):
            button.setChecked(i == int(index != 1))
        if index == 0:
            self.refresh_hardware()
        elif index == 1:
            self.refresh_notes()

    def _open_attention(self, item):
        note_id = item.get('note_id')
        if item.get('url'):
            QDesktopServices.openUrl(QUrl(item['url']))
        elif note_id:
            if any(n.get('id') == note_id for n in self._notes):
                self._pending_open_note = None
                self._switch(1)
                self._open_note_id(note_id)
            else:
                self._pending_open_note = note_id
                self._switch(1)
                if not self._notes_in_flight:
                    self.refresh_notes()
        elif item.get('kind') in ('publication', 'sync', 'publish'):
            self._switch(2)
        else:
            self._switch(0)

    def _recognize_page(self):
        page = self.recognize_pane.build_page()
        self.course_button = self.recognize_pane.course_button
        self.scan_button = self.recognize_pane.scan_button
        self.lecture_frame = self.recognize_pane.lecture_frame
        self.lecture_list = self.recognize_pane.lecture_list
        self.select_all_lectures_button = self.recognize_pane.select_all_lectures_button
        self.select_info = self.recognize_pane.select_info
        self.start_button = self.recognize_pane.start_button
        self.queue_panel = self.recognize_pane.queue_panel
        self.queue_title = self.recognize_pane.queue_title
        self.pause_button = self.recognize_pane.pause_button
        self.resume_button = self.recognize_pane.resume_button
        self.hardware_panel = self.recognize_pane.hardware_panel
        self.progress_card = self.recognize_pane.progress_card
        self.job_card = self.recognize_pane.job_card
        self.job_list = self.recognize_pane.job_list
        return page

    def _notes_page(self):
        self.notes_splitter = QSplitter()
        self.notes_splitter.setChildrenCollapsible(False)
        self.notes_sidebar = self.notes_sidebar_pane.build_widget()
        self.terms = self.notes_sidebar_pane.terms
        self.search = self.notes_sidebar_pane.search
        self.note_tree = self.notes_sidebar_pane.note_tree
        self.account = self.notes_sidebar_pane.account
        self.notes_splitter.addWidget(self.notes_sidebar)

        reader_area = self.reader_pane.build_area()
        self.sidebar_button = self.reader_pane.sidebar_button
        self.return_button = self.reader_pane.return_button
        self.toc_button = self.reader_pane.toc_button
        self.summary_button = self.reader_pane.summary_button
        self.ann_vis_button = self.reader_pane.ann_vis_button
        self.scale_down_button = self.reader_pane.scale_down_button
        self.scale_reset_button = self.reader_pane.scale_reset_button
        self.scale_up_button = self.reader_pane.scale_up_button
        self.reprocess_button = self.reader_pane.reprocess_button
        self.approve_button = self.reader_pane.approve_button
        self.export_ann_check = self.reader_pane.export_ann_check
        self.batch_button = self.reader_pane.batch_button
        self.pdf_button = self.reader_pane.pdf_button
        self.export_button = self.reader_pane.export_button
        self.reader = self.reader_pane.reader

        self.notes_splitter.addWidget(reader_area)
        self.notes_splitter.setStretchFactor(1, 1)
        self.notes_splitter.setSizes([self._sidebar_width, 960])
        return self.notes_splitter

    def _toggle_sidebar(self):
        if self._sidebar_visible:
            sizes = self.notes_splitter.sizes()
            if sizes and sizes[0] > 120:
                self._sidebar_width = sizes[0]
            self.notes_sidebar.hide()
            self._sidebar_visible = False
            self.sidebar_button.setText('展开列表')
        else:
            self.notes_sidebar.show()
            self.notes_splitter.setSizes([self._sidebar_width, max(600, self.width() - self._sidebar_width)])
            self._sidebar_visible = True
            self.sidebar_button.setText('收起列表')
        self.toolbar_settings.setVisible(self.stack.currentIndex() == 1 and not self._sidebar_visible)

    def _focus_search(self):
        self.notes_sidebar_pane.focus_search()

    def _set_export_annotations(self, checked: bool):
        self._include_annotations_export = bool(checked)
        self._save_ui_preferences()

    def _sync_page(self):
        self.sync_panel = SyncPanel(self.controller, self._call, self.refresh_notes, parent=self)
        return self.sync_panel

    # --- State properties forwarding to domain panes ---
    @property
    def _notes(self):
        return self.notes_sidebar_pane.notes

    @_notes.setter
    def _notes(self, value):
        self.notes_sidebar_pane.notes = value

    @property
    def _notes_in_flight(self):
        return self.notes_sidebar_pane.notes_in_flight

    @_notes_in_flight.setter
    def _notes_in_flight(self, value):
        self.notes_sidebar_pane.notes_in_flight = value

    @property
    def _pending_open_note(self):
        return self.notes_sidebar_pane.pending_open_note

    @_pending_open_note.setter
    def _pending_open_note(self, value):
        self.notes_sidebar_pane.pending_open_note = value

    @property
    def _search_matches(self):
        return self.notes_sidebar_pane.search_matches

    @_search_matches.setter
    def _search_matches(self, value):
        self.notes_sidebar_pane.search_matches = value

    @property
    def _lookup_generation(self):
        return self.notes_sidebar_pane.lookup_generation

    @_lookup_generation.setter
    def _lookup_generation(self, value):
        self.notes_sidebar_pane.lookup_generation = value

    @property
    def _reader_ready(self):
        return self.reader_pane.reader_ready

    @_reader_ready.setter
    def _reader_ready(self, value):
        self.reader_pane.reader_ready = value

    @property
    def _selected_note(self):
        return self.reader_pane.selected_note

    @_selected_note.setter
    def _selected_note(self, value):
        self.reader_pane.selected_note = value

    @property
    def _note_payload(self):
        return self.reader_pane.note_payload

    @_note_payload.setter
    def _note_payload(self, value):
        self.reader_pane.note_payload = value

    @property
    def _annotations(self):
        return self.reader_pane.annotations

    @_annotations.setter
    def _annotations(self, value):
        self.reader_pane.annotations = value

    @property
    def _batch(self):
        return self.reader_pane.batch

    @_batch.setter
    def _batch(self, value):
        self.reader_pane.batch = value

    @property
    def _status_pending(self):
        return self.recognize_pane.status_pending

    @_status_pending.setter
    def _status_pending(self, value):
        self.recognize_pane.status_pending = value

    @property
    def _was_running(self):
        return self.recognize_pane.was_running

    @_was_running.setter
    def _was_running(self, value):
        self.recognize_pane.was_running = value

    # --- Delegated methods preserving MainWindow interface ---
    def _adjust_scale(self, delta):
        self.reader_pane.adjust_scale(delta)

    def _reset_scale(self):
        self.reader_pane.reset_scale()

    def _render_note(self):
        self.reader_pane.render_note()

    def refresh_notes(self):
        self.notes_sidebar_pane.refresh_notes()

    def _notes_loaded(self, notes, *, generation=None):
        self.notes_sidebar_pane.notes_loaded(notes, generation=generation)

    def _save_course_order(self, order):
        self.notes_sidebar_pane.save_course_order(order)

    def _fill_notes(self):
        self.notes_sidebar_pane.fill_notes()

    def _queue_search(self):
        self.notes_sidebar_pane.queue_search()

    def _search_notes(self):
        self.notes_sidebar_pane.search_notes()

    def _neighbors(self):
        return self.notes_sidebar_pane.neighbors(self._selected_note)

    def _poll_reader(self):
        self.reader_pane.poll_reader()

    def _lookup_related(self, message):
        self.reader_pane.lookup_related(message)

    def _open_related(self, message):
        self.reader_pane.open_related(message)

    def _return_from_related(self):
        self.reader_pane.return_from_related()

    def _on_annotation_upsert(self, item: dict):
        self.reader_pane.on_annotation_upsert(item)

    def _on_annotation_delete(self, ann_id: str):
        self.reader_pane.on_annotation_delete(ann_id)

    def _on_open_annotation_target(self, message: dict):
        self.reader_pane.on_open_annotation_target(message)

    def _on_export_annotation_summary(self, message: dict):
        self.reader_pane.on_export_annotation_summary(message)

    def _open_note_id(self, note_id):
        self.notes_sidebar_pane.open_note_id(note_id)

    def _select_note(self):
        self.notes_sidebar_pane.select_note()

    def _load_selected_note(self, note_id):
        self.reader_pane.load_selected_note(note_id)

    def choose_courses(self):
        self.recognize_pane.choose_courses()

    def scan(self, *, course_ids=None):
        self.recognize_pane.scan(course_ids=course_ids)

    def _toggle_select_all_lectures(self):
        self.recognize_pane.toggle_select_all_lectures()

    def _selection_changed(self, *_):
        self.recognize_pane.selection_changed(*_)

    def _call_status_change(self, action, callback=None, **kwargs):
        self.recognize_pane.call_status_change(action, callback, **kwargs)

    def start(self):
        self.recognize_pane.start()

    def import_audio(self):
        self.recognize_pane.import_audio()

    def pause(self):
        self.recognize_pane.pause()

    def resume(self):
        self.recognize_pane.resume()

    def refresh_status(self):
        self.recognize_pane.refresh_status()

    def refresh_hardware(self):
        self.recognize_pane.refresh_hardware()

    def _status_loaded(self, status):
        self.recognize_pane.status_loaded(status)

    def reprocess_note(self, stage, label, detail):
        self.reader_pane.reprocess_note(stage, label, detail)

    def approve(self):
        self.reader_pane.approve()

    def export_note(self):
        self.reader_pane.export_note()

    def batch_export(self):
        self.reader_pane.batch_export()

    def _start_export(self, entries, kind, *, include_annotations=None, summary_print=None):
        self.reader_pane.start_export(entries, kind, include_annotations=include_annotations, summary_print=summary_print)

    def _wait_batch_print(self, batch, path, attempt):
        self.reader_pane.wait_batch_print(batch, path, attempt)

    def export_pdf(self):
        self.reader_pane.export_pdf()

    def closeEvent(self, event):
        if self._closing_when_paused:
            event.ignore()
            return
        if self._was_running:
            answer = QMessageBox.question(self, '暂停识别并退出', '识别正在进行。暂停后等待当前识别块完成，再关闭窗口？')
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            event.ignore()
            self._closing_when_paused = True
            self.statusBar().showMessage('正在等待识别安全暂停…')

            def paused(status):
                self._status_loaded(status)
                if self._closing_when_paused:
                    self.refresh_status()

            def failed():
                self._closing_when_paused = False

            self._call_status_change(self.controller.pause, paused, on_error=failed)
            return
        if self._tasks or self._batch:
            self.statusBar().showMessage('等待当前操作完成后退出。', 5000)
            event.ignore()
            return
        event.accept()

    def _show_settings(self, settings):
        self._settings_data = settings or {}
        self._refresh_account()
        if not self._settings_prompted:
            self._settings_prompted = True
            first_run_key = self._position_prefix + '/setup_seen'
            if (
                'DB_ENCRYPTION_KEY' not in self._settings_data.get('configured', [])
                and not self._reader_positions.value(first_run_key, False, type=bool)
            ):
                QTimer.singleShot(0, lambda: self.open_settings(first_launch=True))

    def _refresh_account(self):
        self._profile_request = request = object()
        self.account.show_profile(None)
        self.work_account.show_profile(None)
        if self._settings_data.get('repository') and 'DB_ENCRYPTION_KEY' in self._settings_data.get('configured', []):
            def loaded(profile):
                if request is self._profile_request:
                    self.account.show_profile(profile)
                    self.work_account.show_profile(profile)
            self._call(github_profile, loaded, error=False)

    def _finish_settings(self, result):
        page = self.settings_page
        self._settings_data = page.status
        if self.work_index >= 4:
            self.work_index = 0
            if self.stack.currentWidget() == page:
                self._switch(0)
        self.stack.removeWidget(page)
        page.deleteLater()
        self.settings_page = None
        self._refresh_account()

    def open_settings(self, *, first_launch=False):
        if not first_launch:
            self._switch(4)
            return
        dialog = SetupDialog(
            self.controller,
            self._call,
            self._settings_data,
            first_launch=first_launch,
            notes=self._notes,
            parent=self,
        )
        dialog.exec()
        self._settings_data = dialog.status
        self._refresh_account()
        if first_launch:
            self._reader_positions.setValue(self._position_prefix + '/setup_seen', True)
        dialog.deleteLater()


def run(controller):
    local_bin = str(Path.home() / '.local' / 'bin')
    if Path(local_bin).is_dir() and local_bin.casefold() not in os.environ.get('PATH', '').casefold():
        os.environ['PATH'] = local_bin + os.pathsep + os.environ.get('PATH', '')
    _set_windows_app_id()
    app = QApplication.instance() or QApplication([])
    font = app.font()
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.PreferQuality)
    app.setFont(font)
    icon = _load_app_icon(controller.workspace)
    if icon is not None:
        app.setWindowIcon(icon)
    window = MainWindow(controller)
    window.show()
    return app.exec()

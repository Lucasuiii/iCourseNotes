"""Windows UI for iCourseNotes, using the same offline reader as the Mac app."""
from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import sys

from PySide6.QtCore import QMarginsF, QObject, QRunnable, QSettings, QThreadPool, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QDesktopServices, QFont, QIcon, QKeySequence, QPageLayout, QPageSize, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog,
    QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
    QMenu, QMessageBox, QPushButton, QScrollArea, QSplitter, QStackedWidget, QStyleFactory,
    QTreeWidgetItem, QTreeWidgetItemIterator, QVBoxLayout, QWidget)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWebEngineCore import QWebEngineScript

from windows_app.course_picker import CoursePicker
from windows_app.hardware_ui import HardwarePanel
from windows_app.note_features import lecture_label, search_notes, unique_path
from windows_app.sidebar import AccountFooter, CourseTree, github_profile
from windows_app.progress_ui import ProgressCard
from windows_app.setup_ui import SetupDialog
from windows_app.sync_ui import AttentionButton, SyncPanel
from windows_app.theme import (
    ACCENTS, APPEARANCES, SURFACES, apply_window_chrome, build_stylesheet,
    normalize_accent, normalize_appearance, normalize_surface, palette_tokens,
    reader_theme_script,
)

STYLE = build_stylesheet(dark=False, accent='things', surface='clean')
DARK_STYLE = build_stylesheet(dark=True, accent='things', surface='clean')

STAGES = {'queued': '等待识别', 'starting': '正在准备', 'running': '识别中', 'authentication': '登录校园',
          'source_selection': '核对回放', 'acquisition': '获取音频', 'vad': '切分音频', 'ppt': '读取课件',
          'gpu_wait': '等待 GPU', 'asr': '本机识别', 'asr_fallback': '检查识别缺口', 'summary': '生成笔记',
          'candidate_validation': '验证结果', 'awaiting_content_review': '待审核', 'awaiting_publication': '待推送',
          'paused': '已暂停', 'blocked': '等待云端任务', 'failed': '未完成', 'complete': '已完成',
          'no_content': '没有可整理的内容', 'published': '已推送', 'superseded': '已保留云端'}


class _Signals(QObject):
    done = Signal(object)
    failed = Signal(str)


class _Task(QRunnable):
    def __init__(self, call):
        super().__init__()
        self.call = call
        self.signals = _Signals()

    def run(self):
        try:
            self.signals.done.emit(self.call())
        except Exception as exc:
            self.signals.failed.emit(str(exc))


def _label(text, name=None):
    label = QLabel(text)
    if name:
        label.setObjectName(name)
    label.setWordWrap(True)
    return label


def _button(text, slot, primary=False, *, object_name=None, tooltip=None):
    button = QPushButton(text)
    if primary:
        button.setObjectName('primary')
    elif object_name:
        button.setObjectName(object_name)
    if tooltip:
        button.setToolTip(tooltip)
    button.clicked.connect(slot)
    return button


def _card():
    frame = QFrame()
    frame.setObjectName('card')
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(20, 18, 20, 18)
    layout.setSpacing(12)
    return frame, layout


def _load_app_icon(workspace: Path | str | None = None) -> QIcon | None:
    candidates = []
    if workspace:
        ws = Path(workspace)
        candidates.extend((ws / 'app_icon.ico', ws / 'app_icon.png'))
    root = Path(__file__).resolve().parents[1]
    candidates.extend((root / 'windows_app' / 'app_icon.ico', root / 'assets' / 'app_icon.ico'))
    for path in candidates:
        if path.is_file():
            icon = QIcon(str(path))
            if not icon.isNull():
                return icon
    return None


def _set_windows_app_id():
    if sys.platform != 'win32':
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('iCourseNotes.Windows.Client')
    except Exception:
        pass
def _swatch_icon(hex_color: str) -> QIcon:
    pix = QPixmap(12, 12)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(hex_color))
    painter.drawEllipse(1, 1, 10, 10)
    painter.end()
    return QIcon(pix)


class MainWindow(QMainWindow):
    def __init__(self, controller, web_root=None):
        super().__init__()
        self.controller = controller
        self.web_root = Path(web_root or controller.web_root)
        self.pool = QThreadPool.globalInstance()
        self._tasks = set()
        self._notes = []
        self._lookup_generation = 0
        self._indexed_generation = None
        self._related_return = None
        self._lectures = []
        self._selected_note = None
        self._note_payload = None
        self._reader_ready = False
        self._search_generation = 0
        self._search_matches = None
        self._notes_generation = 0
        self._notes_in_flight = False
        self._notes_refresh_queued = False
        self._last_filled_term = None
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
        self._annotations = []
        self._pending_annotation_request = None
        self._sidebar_visible = True
        self._sidebar_width = 296 if sys.platform == 'win32' else 252
        self._system_dark = QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
        self._is_dark = self._resolve_dark()
        self._batch = None
        self._status_pending = False
        self._status_epoch = 0
        self._was_running = False
        self._ready_note_jobs = None
        self._pending_open_note = None
        self._queue_lines = None
        self._hardware_job = None
        self._hardware_pending = False
        self._closing_when_paused = False
        self._settings_prompted = False
        self._settings_data = {}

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
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.timeout.connect(self._search_notes)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_status)
        if self.attention_button:
            self.timer.timeout.connect(self.attention_button.refresh)
        self.timer.start(4000)
        self.hardware_timer = QTimer(self)
        self.hardware_timer.timeout.connect(self.refresh_hardware)
        self.hardware_timer.start(2000)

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
        if hasattr(self, 'progress_card'):
            self.progress_card.set_accent(accent_hex)
        if hasattr(self, 'hardware_panel'):
            self.hardware_panel.set_accent(accent_hex)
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
        for key, title, light_hex, dark_hex in SURFACES:
            act = self._surface_actions[key]
            act.setIcon(_swatch_icon(dark_hex if self._is_dark else light_hex))
            act.setChecked(key == self._surface)
        for key, title, light_hex, dark_hex in ACCENTS:
            act = self._accent_actions[key]
            act.setIcon(_swatch_icon(dark_hex if self._is_dark else light_hex))
            act.setChecked(key == self._accent)

    def _sync_reader_preferences(self):
        if not self._reader_ready:
            return
        self.reader.page().runJavaScript(
            reader_theme_script(dark=self._is_dark, accent=self._accent, surface=self._surface, scale=self._reader_scale)
        )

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
        for i, title in enumerate(('识别', '笔记', '同步')):
            b = QPushButton(title)
            b.setObjectName('mainSegment')
            b.setCheckable(True)
            b.clicked.connect(lambda checked=False, index=i: self._switch(index))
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
        outer.addWidget(self.stack, 1)
        self.stack.addWidget(self._recognize_page())
        self.stack.addWidget(self._notes_page())
        self.stack.addWidget(self._sync_page())
        self._switch(1)
        self.statusBar().showMessage('就绪')

        QShortcut(QKeySequence.StandardKey.Find, self, activated=self._focus_search)
        QShortcut(QKeySequence('Ctrl+\\'), self, activated=self._toggle_sidebar)

    def _switch(self, index):
        self.stack.setCurrentIndex(index)
        self.toolbar_settings.setVisible(index == 1 and not self._sidebar_visible)
        for i, button in enumerate(self.tabs):
            button.setChecked(i == index)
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

    def _scroll_page(self, width=880):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        page = QWidget()
        page.setObjectName('body')
        scroll.setWidget(page)
        outer = QHBoxLayout(page)
        outer.setContentsMargins(32, 26, 32, 28)
        content = QWidget()
        content.setMaximumWidth(width)
        outer.addStretch()
        outer.addWidget(content, 1)
        outer.addStretch()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(24)
        return scroll, layout

    def _recognize_page(self):
        page, layout = self._scroll_page()
        self._recognize_layout = layout

        scan_card, box = _card()
        layout.addWidget(scan_card)
        row = QHBoxLayout()
        row.setSpacing(10)
        titles = QVBoxLayout()
        titles.setSpacing(3)
        titles.addWidget(_label('新回放', 'section'))
        titles.addWidget(_label('按默认订阅检查，或从本学期课表临时选课。', 'muted'))
        row.addLayout(titles, 1)
        self.course_button = _button('本学期选课', self.choose_courses)
        row.addWidget(self.course_button)
        self.scan_button = _button('检查新回放', self.scan, primary=True)
        row.addWidget(self.scan_button)
        box.addLayout(row)

        self.lecture_frame = QFrame()
        self.lecture_frame.setObjectName('subCard')
        lecture_wrap = QVBoxLayout(self.lecture_frame)
        lecture_wrap.setContentsMargins(6, 6, 6, 6)
        self.lecture_list = QListWidget()
        self.lecture_list.setObjectName('cardList')
        self.lecture_list.setFixedHeight(176)
        lecture_wrap.addWidget(self.lecture_list)
        self.lecture_frame.hide()
        self.lecture_list.hide()
        box.addWidget(self.lecture_frame)

        action_row = QHBoxLayout()
        action_row.setSpacing(8)
        self.select_all_lectures_button = _button('全选', self._toggle_select_all_lectures)
        self.select_all_lectures_button.hide()
        action_row.addWidget(self.select_all_lectures_button)
        self.select_info = _label('', 'muted')
        action_row.addWidget(self.select_info)
        action_row.addStretch()
        action_row.addWidget(_button('导入音频…', self.import_audio))
        self.start_button = _button('开始识别', self.start, True)
        action_row.addWidget(self.start_button)
        box.addLayout(action_row)
        self.lecture_list.itemChanged.connect(self._selection_changed)
        self.start_button.hide()

        self.queue_panel = QWidget()
        layout.addWidget(self.queue_panel)
        queue_layout = QVBoxLayout(self.queue_panel)
        queue_layout.setContentsMargins(0, 0, 0, 0)
        queue_layout.setSpacing(14)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.queue_title = _label('识别状态', 'section')
        row.addWidget(self.queue_title)
        row.addStretch()
        self.pause_button = _button('暂停', self.pause)
        row.addWidget(self.pause_button)
        self.resume_button = _button('继续', self.resume)
        row.addWidget(self.resume_button)
        queue_layout.addLayout(row)

        accent_hex = self._current_accent_hex()
        self.hardware_panel = HardwarePanel(accent=accent_hex)
        self.hardware_panel.hide()
        queue_layout.addWidget(self.hardware_panel)
        self.progress_card = ProgressCard(accent=accent_hex)
        self.progress_card.hide()
        queue_layout.addWidget(self.progress_card)

        self.job_card, job_box = _card()
        queue_layout.addWidget(self.job_card)
        self.job_list = QListWidget()
        self.job_list.setObjectName('cardList')
        self.job_list.setFixedHeight(44)
        job_box.addWidget(self.job_list)
        layout.addStretch()
        return page

    def _notes_page(self):
        self.notes_splitter = QSplitter()
        self.notes_splitter.setChildrenCollapsible(False)

        self.notes_sidebar = QWidget()
        self.notes_sidebar.setObjectName('sidebar')
        panel = QVBoxLayout(self.notes_sidebar)
        panel.setContentsMargins(14, 14, 14, 14)
        panel.setSpacing(10)
        panel.addWidget(_label('iCourseNotes', 'section'))
        self.terms = QComboBox()
        self.terms.currentTextChanged.connect(self._fill_notes)
        panel.addWidget(self.terms)
        self.search = QLineEdit()
        self.search.setPlaceholderText('搜索笔记、课程或日期')
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._queue_search)
        panel.addWidget(self.search)
        self.note_tree = CourseTree()
        self.note_tree.reordered.connect(self._save_course_order)
        # Windows 11 draws an accent stripe on every selected branch level.
        if sys.platform == 'win32':
            tree_style = QStyleFactory.create('Fusion')
            tree_style.setParent(self.note_tree)
            self.note_tree.setStyle(tree_style)
        self.note_tree.setHeaderHidden(True)
        self.note_tree.setIndentation(14)
        self.note_tree.setAnimated(True)
        self.note_tree.setExpandsOnDoubleClick(False)
        self.note_tree.itemClicked.connect(self._toggle_course)
        self.note_tree.itemSelectionChanged.connect(self._select_note)
        panel.addWidget(self.note_tree, 1)
        self.account = AccountFooter(self.open_settings)
        panel.addWidget(self.account)
        self.notes_splitter.addWidget(self.notes_sidebar)

        reader_area = QWidget()
        body = QVBoxLayout(reader_area)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        reader_bar = QWidget()
        reader_bar.setObjectName('readerBar')
        row = QHBoxLayout(reader_bar)
        row.setContentsMargins(14, 8, 16, 8)
        row.setSpacing(6)
        self.sidebar_button = _button('收起列表', self._toggle_sidebar, object_name='ghostButton', tooltip='显示或隐藏左侧课程列表 (Ctrl+\\)')
        row.addWidget(self.sidebar_button)
        self.return_button = _button('返回阅读', self._return_from_related, object_name='ghostButton')
        self.return_button.hide()
        row.addWidget(self.return_button)
        self.toc_button = _button('目录', self._toggle_toc, object_name='ghostButton', tooltip='展开或收起当前笔记目录')
        self.toc_button.setEnabled(False)
        row.addWidget(self.toc_button)
        self.summary_button = _button('标记汇总', self._toggle_annotations_summary, object_name='ghostButton', tooltip='按课程汇总所有重点标记与疑点')
        row.addWidget(self.summary_button)
        self.ann_vis_button = _button('隐去批注', self._toggle_annotations_visible, object_name='ghostButton', tooltip='暂时隐藏或恢复显示个人批注 (M)')
        row.addWidget(self.ann_vis_button)
        self.scale_down_button = _button('A-', lambda: self._adjust_scale(-0.08), object_name='ghostButton', tooltip='缩小阅读字号')
        self.scale_reset_button = _button(f'{round(self._reader_scale * 100)}%', self._reset_scale, object_name='ghostButton', tooltip='重置默认字号')
        self.scale_up_button = _button('A+', lambda: self._adjust_scale(0.08), object_name='ghostButton', tooltip='放大阅读字号')
        row.addWidget(self.scale_down_button)
        row.addWidget(self.scale_reset_button)
        row.addWidget(self.scale_up_button)
        row.addStretch()
        self._reprocessing = False
        self.reprocess_button = QPushButton('重新处理')
        menu = QMenu(self.reprocess_button)
        for stage, label, detail in (
            ('summary', '重新生成摘要', '沿用转录，重新生成摘要、配图和审核。'),
            ('figures', '重新配图', '沿用摘要草稿，重新选图和审核。'),
            ('review', '重新理论核验', '沿用摘要和配图，只重新审核，必要时修订正文。'),
        ):
            menu.addAction(label + '…').triggered.connect(
                lambda checked=False, key=stage, name=label, info=detail: self.reprocess_note(key, name, info))
        self.reprocess_button.setMenu(menu)
        self.reprocess_button.hide()
        row.addWidget(self.reprocess_button)
        self.approve_button = _button('审核通过', self.approve)
        row.addWidget(self.approve_button)
        self.export_ann_check = QCheckBox('含批注')
        self.export_ann_check.setChecked(self._include_annotations_export)
        self.export_ann_check.setToolTip('导出 PDF 或 Markdown 时附带个人高亮与批注')
        self.export_ann_check.toggled.connect(self._set_export_annotations)
        row.addWidget(self.export_ann_check)
        self.batch_button = _button('批量导出…', self.batch_export)
        row.addWidget(self.batch_button)
        self.pdf_button = _button('导出 PDF…', self.export_pdf)
        row.addWidget(self.pdf_button)
        self.export_button = _button('导出 Markdown…', self.export_note)
        row.addWidget(self.export_button)
        body.addWidget(reader_bar)

        self.reader = QWebEngineView()
        self.reader.loadFinished.connect(self._reader_loaded)
        bridge = QWebEngineScript()
        bridge.setName('windows-reader-bridge')
        bridge.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        bridge.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        bridge.setRunsOnSubFrames(False)
        bridge.setSourceCode('window._icsMessages=[]; window.webkit={messageHandlers:{ics:{postMessage:function(m){window._icsMessages.push(m)}}}};')
        self.reader.page().scripts().insert(bridge)
        self.reader.setUrl(QUrl.fromLocalFile(str((self.web_root / 'reader.html').resolve())))
        body.addWidget(self.reader, 1)

        self.notes_splitter.addWidget(reader_area)
        self.notes_splitter.setStretchFactor(1, 1)
        self.notes_splitter.setSizes([self._sidebar_width, 960])
        self.approve_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self.pdf_button.setEnabled(False)
        return self.notes_splitter

    def _toggle_course(self, item, column):
        if item.childCount():
            item.setExpanded(not item.isExpanded())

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
        self._switch(1)
        if not self._sidebar_visible:
            self._toggle_sidebar()
        self.search.setFocus()
        self.search.selectAll()

    def _toggle_toc(self):
        if self._reader_ready and self._note_payload is not None:
            self.reader.page().runJavaScript('ICSApp.toggleToc()')

    def _toggle_annotations_summary(self):
        if self._reader_ready:
            anns = json.dumps(self._annotations, ensure_ascii=True)
            self.reader.page().runJavaScript(f'ICSApp.toggleAnnotationsSummary({anns}, {{course:"ALL"}})')

    def _toggle_annotations_visible(self):
        if self._reader_ready and self._note_payload is not None:
            self.reader.page().runJavaScript('ICSApp.toggleAnnotationsVisible()')

    def _set_export_annotations(self, checked: bool):
        self._include_annotations_export = bool(checked)
        self._save_ui_preferences()

    def _adjust_scale(self, delta):
        self._reader_scale = max(0.8, min(1.4, round(self._reader_scale + delta, 2)))
        self._save_ui_preferences()
        self.scale_reset_button.setText(f'{round(self._reader_scale * 100)}%')
        if self._reader_ready:
            self.reader.page().runJavaScript(f'ICSApp.setScale({self._reader_scale:.2f})')

    def _reset_scale(self):
        self._reader_scale = 1.0
        self._save_ui_preferences()
        self.scale_reset_button.setText('100%')
        if self._reader_ready:
            self.reader.page().runJavaScript('ICSApp.setScale(1.0)')

    def _sync_page(self):
        self.sync_panel = SyncPanel(self.controller, self._call, self.refresh_notes, parent=self)
        return self.sync_panel

    def _reader_loaded(self, ok):
        self._reader_ready = ok
        self._indexed_generation = None
        if not ok:
            self.statusBar().showMessage('无法加载笔记阅读器')
            return
        self._sync_reader_preferences()
        self._render_note()

    def _render_note(self):
        if self._reader_ready:
            if self._note_payload is None:
                self.toc_button.setEnabled(False)
                self.reader.page().runJavaScript('ICSApp.clear()')
            else:
                self.toc_button.setEnabled(True)
                payload = json.dumps(self._note_payload, ensure_ascii=True)
                position = self._reader_positions.value(self._position_prefix + '/' + str(self._selected_note), '')
                try:
                    position = json.loads(position) if position else None
                except (TypeError, ValueError):
                    position = None
                if self._pending_annotation_request is not None:
                    request = self._pending_annotation_request
                    self._pending_annotation_request = None
                else:
                    request = {'query': self.search.text().strip()} if self.search.text().strip() else None
                options = json.dumps({
                    'readerID': self._selected_note, 'relatedLookup': True,
                    'position': position,
                    'request': request,
                    'allAnnotations': self._annotations,
                }, ensure_ascii=True)
                ids = self._neighbors()
                neighbors = json.dumps({direction: next((str(n.get('title') or n.get('date') or '') for n in self._notes if n.get('id') == ident), None) for direction, ident in ids.items()}, ensure_ascii=True)
                self.reader.page().runJavaScript(
                    reader_theme_script(dark=self._is_dark, accent=self._accent, surface=self._surface, scale=self._reader_scale)
                    + f'ICSApp.load({payload}, {options}); ICSApp.setNeighbors({neighbors})'
                )

    def refresh_notes(self):
        self._notes_generation += 1
        if self._notes_in_flight:
            self._notes_refresh_queued = True
            return
        self._start_notes_refresh()

    def _start_notes_refresh(self):
        self._notes_in_flight = True
        self._notes_refresh_queued = False
        generation = self._notes_generation

        def fetch_all():
            notes = self.controller.list_notes()
            list_anns = getattr(self.controller, 'list_annotations', None)
            anns = list_anns() if callable(list_anns) else []
            return notes, anns

        def done(bundle):
            notes, anns = bundle
            self._notes_in_flight = False
            stale = generation != self._notes_generation
            queued = self._notes_refresh_queued
            if not stale:
                self._annotations = list(anns or [])
                if self._reader_ready:
                    self.reader.page().runJavaScript(f'ICSApp.setAnnotations({json.dumps(self._annotations, ensure_ascii=True)})')
                self._notes_loaded(notes, generation=generation)
            if queued or stale:
                self._start_notes_refresh()

        def failed():
            self._notes_in_flight = False
            stale = generation != self._notes_generation
            queued = self._notes_refresh_queued
            if queued or stale:
                self._start_notes_refresh()

        self._call(fetch_all, done, on_error=failed)

    def _notes_loaded(self, notes, *, generation=None):
        if generation is not None and generation != self._notes_generation:
            return
        self._notes = notes or []
        self._lookup_generation += 1
        previous = self.terms.currentText()
        terms = list(dict.fromkeys(note.get('term_label') for note in self._notes
                                  if note.get('term_label') and note.get('source') != 'local'))
        self.terms.blockSignals(True)
        self.terms.clear()
        self.terms.addItems(terms or ['全部学期'])
        if previous in terms:
            self.terms.setCurrentText(previous)
        self.terms.blockSignals(False)
        self._fill_notes()
        self.sync_panel.set_notes(self._notes)
        if self._note_payload and self._selected_note and self._selected_note.startswith('local:'):
            current = next((n for n in self._notes if n['id'] == self._selected_note), {})
            if current.get('review_version') != self._note_payload.get('review_version'):
                if current:
                    self._load_selected_note(self._selected_note)
            elif current.get('status') != 'awaiting_content_review':
                self._set_approve_state(False)
                self.reprocess_button.hide()
        if self.search.text().strip():
            self._queue_search()
        if self._pending_open_note and any(n.get('id') == self._pending_open_note for n in self._notes):
            target_id = self._pending_open_note
            self._pending_open_note = None
            self._open_note_id(target_id)
        else:
            if self._pending_open_note and not self._notes_refresh_queued:
                self._pending_open_note = None
            if self._selected_note is None:
                last = self._reader_positions.value(self._position_prefix + '/last_note', '')
                if last and any(n.get('id') == last for n in self._notes):
                    self._open_note_id(last)

    def _course_order_key(self):
        return self._position_prefix + '/course_order/' + self.terms.currentText()

    def _save_course_order(self, order):
        self._reader_positions.setValue(self._course_order_key(), order)
        self._fill_notes()

    def _fill_notes(self):
        query = self.search.text().strip().casefold()
        current_term = self.terms.currentText()
        same_term = current_term == self._last_filled_term
        self._last_filled_term = current_term
        selected = self._selected_note
        scroll_bar = self.note_tree.verticalScrollBar()
        scroll_pos = scroll_bar.value() if scroll_bar is not None and same_term and not query else 0
        collapsed_groups = set()
        for idx in range(self.note_tree.topLevelItemCount()):
            top = self.note_tree.topLevelItem(idx)
            key = top.data(0, Qt.ItemDataRole.UserRole + 1)
            if key and not top.isExpanded():
                collapsed_groups.add(key)
        self.note_tree.blockSignals(True)
        self.note_tree.clear()
        groups = {}
        group_counts = {}
        saved = self._reader_positions.value(self._course_order_key(), [], type=list) if not query else []
        ranks = {key: i for i, key in enumerate(saved)}
        def rank(note):
            if note.get('source') == 'local' or note.get('control'):
                return -1
            return ranks.get(str(note.get('course_title') or '其他课程'), len(ranks))
        for note in sorted(self._notes, key=rank) if ranks else self._notes:
            course = str(note.get('course_title') or '其他课程')
            title = lecture_label(note)
            if query and (self._search_matches is None or note.get('id') not in self._search_matches):
                continue
            local = note.get('source') == 'local' or bool(note.get('control'))
            if not query and not local and note.get('term_label') and note['term_label'] != self.terms.currentText():
                continue
            group = f'本机新结果 · {course}' if local else course
            if group not in groups:
                header_item = QTreeWidgetItem(self.note_tree, [group])
                colors = ('#ce7084', '#598be0', '#a181d1', '#dc9058', '#83a263')
                header_item.setIcon(0, _swatch_icon(colors[sum(map(ord, course)) % len(colors)]))
                header_item.setData(0, Qt.ItemDataRole.UserRole + 1, group)
                if not query and not local:
                    header_item.setData(0, CourseTree.role, group)
                    header_item.setToolTip(0, '拖到另一门课程上调整顺序')
                header_item.setExpanded(group not in collapsed_groups)
                font = header_item.font(0)
                font.setBold(True)
                header_item.setFont(0, font)
                groups[group] = header_item
                group_counts[group] = 0
            group_counts[group] += 1
            excerpt = self._search_matches.get(note.get('id'), '') if query and self._search_matches is not None else ''
            badge = ''
            if local:
                status = note.get('status')
                badge = {'awaiting_content_review': '待审核', 'awaiting_publication': '待推送',
                         'complete': '已完成'}.get(status, '')
            label = (f'[{badge}] ' if badge else '') + title
            item = QTreeWidgetItem(groups[group], [label + ('  ·  ' + excerpt if excerpt else '')])
            item.setData(0, Qt.ItemDataRole.UserRole, note.get('id'))
            item.setToolTip(0, item.text(0))
            if note.get('id') == selected:
                self.note_tree.setCurrentItem(item)
        for group, header_item in groups.items():
            header_item.setText(0, f'{group}  ({group_counts[group]})')
        self.note_tree.blockSignals(False)
        if scroll_bar is not None and same_term and not query:
            scroll_bar.setValue(min(scroll_pos, scroll_bar.maximum()))

    def _queue_search(self):
        self._search_generation += 1
        self._search_matches = None
        self._fill_notes()
        if self.search.text().strip():
            self.statusBar().showMessage('正在搜索笔记正文与转录…')
            self.search_timer.start(220)
        else:
            self.search_timer.stop()
            self.statusBar().clearMessage()

    def _search_notes(self):
        generation, query, rows = self._search_generation, self.search.text().strip(), list(self._notes)

        def done(result):
            if generation != self._search_generation:
                return
            matches, omitted = result
            self._search_matches = dict(matches)
            self._fill_notes()
            if self._reader_ready:
                def accept(raw):
                    if generation != self._search_generation:
                        return
                    suggestions = json.loads(raw or '[]')
                    combined = dict(matches)
                    for hit in suggestions:
                        combined.setdefault(hit['id'], '相关概念 · ' + hit['excerpt'])
                    if len(combined) > len(matches):
                        self._search_matches = combined
                        self._fill_notes()
                    self.statusBar().showMessage(f'找到 {len(combined)} 条' + (f' · {omitted} 条无法读取' if omitted else ''), 8000)

                def suggest(corpus):
                    if generation == self._search_generation:
                        self.reader.page().runJavaScript(
                            f'JSON.stringify(ICS.retrieval.conceptMatches({json.dumps(query)}, {json.dumps(corpus)}))', accept)

                def expand(enabled):
                    if generation != self._search_generation:
                        return
                    if not enabled:
                        accept('[]')
                        return
                    self._call(lambda: self.controller.related_corpus(rows), suggest,
                               error=False, on_error=lambda: accept('[]'))

                self.reader.page().runJavaScript(f'ICS.retrieval.mayExpand({json.dumps(query)})', expand)
                return
            self.statusBar().showMessage(f'找到 {len(matches)} 条' + (f' · {omitted} 条无法读取' if omitted else ''), 8000)

        self._call(lambda: search_notes(self.controller, rows, query), done)

    def _neighbors(self):
        note = next((n for n in self._notes if n.get('id') == self._selected_note), None)
        if not note:
            return {'previous': None, 'next': None}
        # Match by course ID when available, retaining term boundaries.
        rows = [n for n in self._notes if (n.get('course_id') or n.get('course_title')) == (note.get('course_id') or note.get('course_title')) and n.get('term_label') == note.get('term_label')]
        rows.sort(key=lambda n: (n.get('date') or '', n.get('title') or '', n.get('id') or ''))
        index = next((i for i, n in enumerate(rows) if n.get('id') == self._selected_note), -1)
        return {'previous': rows[index - 1]['id'] if index > 0 else None, 'next': rows[index + 1]['id'] if 0 <= index < len(rows) - 1 else None}

    def _poll_reader(self):
        if not self._reader_ready:
            return

        def received(raw):
            try:
                messages = json.loads(raw or '[]')
            except (ValueError, TypeError):
                return
            for message in messages:
                if not isinstance(message, dict):
                    continue
                if message.get('type') == 'position':
                    ident, pos = message.get('readerID'), message.get('position')
                    if isinstance(ident, str) and isinstance(pos, dict):
                        self._reader_positions.setValue(self._position_prefix + '/' + ident, json.dumps(pos, ensure_ascii=True))
                elif message.get('type') == 'navigate':
                    ident = self._neighbors().get(message.get('direction'))
                    if ident:
                        self._open_note_id(ident)
                elif message.get('type') == 'annotationUpsert':
                    item = message.get('item')
                    if isinstance(item, dict):
                        self._on_annotation_upsert(item)
                elif message.get('type') == 'annotationDelete':
                    aid = message.get('id')
                    if isinstance(aid, str) and aid:
                        self._on_annotation_delete(aid)
                elif message.get('type') == 'lookupRelated':
                    self._lookup_related(message)
                elif message.get('type') == 'openRelatedTarget':
                    self._open_related(message)
                elif message.get('type') == 'openAnnotationTarget':
                    self._on_open_annotation_target(message)
                elif message.get('type') == 'summaryViewChanged':
                    self.summary_button.setText('返回正文' if message.get('open') else '标记汇总')
                elif message.get('type') == 'annotationsVisibility':
                    self.ann_vis_button.setText('显示批注' if message.get('hidden') else '隐去批注')
                elif message.get('type') == 'exportAnnotationSummary':
                    self._on_export_annotation_summary(message)

        self.reader.page().runJavaScript('JSON.stringify(window._icsMessages ? window._icsMessages.splice(0) : [])', received)

    def _lookup_related(self, message):
        source = self._selected_note
        if not source or message.get('sourceNoteId') != source:
            return
        generation = self._lookup_generation
        request = json.dumps(message, ensure_ascii=True)

        def submit(rows):
            if source != self._selected_note or generation != self._lookup_generation:
                return
            payload = json.dumps(rows, ensure_ascii=True)
            self.reader.page().runJavaScript(f'void ICS.retrieval.respond({request}, {payload})')
            if isinstance(rows, list):
                self._indexed_generation = generation

        if message.get('annotationsOnly') or generation == self._indexed_generation:
            submit(None)
            return
        catalog = list(self._notes)

        self._call(lambda: self.controller.related_corpus(catalog), submit,
                   error=False, on_error=lambda: submit(False))

    def _show_location(self, target, request):
        if target == self._selected_note:
            self.reader.page().runJavaScript(f'ICSApp.openLocation({json.dumps(request, ensure_ascii=True)})')
        else:
            self._pending_annotation_request = request
            self._open_note_id(target)

    def _open_related(self, message):
        ident = str(message.get('noteId') or '')
        if ident.startswith('mac-local:'):
            ident = 'data:' + ident.split(':', 1)[1]
        if not any(row['id'] == ident for row in self._notes):
            self.statusBar().showMessage('该段落的原笔记不在本机，仍可查看引用摘录', 5000)
            return
        if self._related_return is None:
            self._related_return = (self._selected_note, message.get('returnPosition'))
            self.return_button.show()
        self.reader.page().runJavaScript('ICSApp.closeAnnotationsSummary()')
        self._show_location(ident, {'query': message.get('anchor'), 'heading': message.get('heading')})

    def _return_from_related(self):
        if self._related_return:
            ident, pos = self._related_return
            self._related_return = None
            self.return_button.hide()
            if any(row['id'] == ident for row in self._notes):
                self._show_location(ident, {'position': pos})

    def _on_annotation_upsert(self, item: dict):
        aid = item.get('id')
        if aid:
            self._annotations = [a for a in self._annotations if a.get('id') != aid] + [item]
        fn = getattr(self.controller, 'upsert_annotation', None)
        if callable(fn):
            def synced(saved):
                if isinstance(saved, dict) and saved.get('id'):
                    self._annotations = [a for a in self._annotations if a.get('id') != saved['id']] + [saved]
            def rollback():
                list_anns = getattr(self.controller, 'list_annotations', None)
                if callable(list_anns):
                    self._annotations = list(list_anns() or [])
                    if self._reader_ready:
                        self.reader.page().runJavaScript(f'ICSApp.setAnnotations({json.dumps(self._annotations, ensure_ascii=True)})')
            self._call(lambda payload=dict(item): fn(payload), synced, error=True, on_error=rollback)

    def _on_annotation_delete(self, ann_id: str):
        self._annotations = [a for a in self._annotations if a.get('id') != ann_id]
        fn = getattr(self.controller, 'delete_annotation', None)
        if callable(fn):
            self._call(lambda ident=ann_id: fn(ident), error=False)

    def _on_open_annotation_target(self, message: dict):
        lkey = str(message.get('lectureKey') or '')
        nid = str(message.get('noteId') or '')
        target = None
        if nid:
            target = next((n for n in self._notes if n.get('id') == nid), None)
        if target is None and lkey:
            target = next((n for n in self._notes if n.get('id') == f'data:{lkey}' or str(n.get('sub_id') or '') == lkey), None)
        if not target:
            self.statusBar().showMessage('未在本机笔记库中找到对应课次', 5000)
            return
        req = {
            'annotationId': message.get('annotationId') or '',
            'heading': message.get('heading') or '',
            'query': message.get('quote') or '',
        }
        if self._selected_note == target['id'] and self._reader_ready:
            self.reader.page().runJavaScript(
                f'ICSApp.closeAnnotationsSummary(); ICSApp.openLocation({json.dumps(req, ensure_ascii=True)})'
            )
        else:
            self._pending_annotation_request = req
            self._open_note_id(target['id'])

    def _on_export_annotation_summary(self, message: dict):
        fmt = message.get('format') or 'markdown'
        title = str(message.get('title') or '课程标记与疑点汇总')
        items = message.get('items') if isinstance(message.get('items'), list) else list(self._annotations)
        if not items:
            return
        if fmt == 'pdf':
            if self._batch:
                QMessageBox.information(self, '导出清单', '已有导出正在进行。')
                return
            path, _ = QFileDialog.getSaveFileName(self, '导出标记汇总 PDF', f'{title}.pdf', 'PDF (*.pdf)')
            if path:
                self._start_export([({'id': '__summary__'}, path)], 'SummaryPDF', summary_print=(items, title))
        else:
            path, _ = QFileDialog.getSaveFileName(self, '导出标记汇总 Markdown', f'{title}.md', 'Markdown (*.md)')
            if path:
                from scripts.local_history.annotations import render_summary_markdown
                Path(path).write_text(render_summary_markdown(items, title=title), encoding='utf-8')
                self.statusBar().showMessage('已导出标记汇总 Markdown', 5000)

    def _open_note_id(self, note_id):
        self._pending_open_note = None
        for adjust_filters in (True, False):
            iterator = QTreeWidgetItemIterator(self.note_tree)
            while iterator.value():
                item = iterator.value()
                if item.data(0, Qt.ItemDataRole.UserRole) == note_id:
                    if item.parent() is not None:
                        item.parent().setExpanded(True)
                    self.note_tree.setCurrentItem(item)
                    return
                iterator += 1
            note = next((n for n in self._notes if n.get('id') == note_id), None)
            if not note or not adjust_filters:
                return
            self.search.clear()
            term = self.terms.findText(note.get('term_label') or '')
            if term >= 0:
                self.terms.setCurrentIndex(term)
            self._fill_notes()

    def _set_approve_state(self, can_approve: bool):
        can_approve = can_approve and not self._reprocessing
        self.approve_button.setEnabled(can_approve)
        self.approve_button.setObjectName('primary' if can_approve else '')
        self.approve_button.style().unpolish(self.approve_button)
        self.approve_button.style().polish(self.approve_button)

    def _select_note(self):
        items = self.note_tree.selectedItems()
        note_id = items[0].data(0, Qt.ItemDataRole.UserRole) if items else None
        if not note_id:
            return
        self._load_selected_note(note_id)

    def _load_selected_note(self, note_id):
        self._pending_open_note = None
        self._selected_note = note_id
        self._reader_positions.setValue(self._position_prefix + '/last_note', note_id)
        self._note_payload = None
        self._render_note()
        self.export_button.setEnabled(False)
        self.pdf_button.setEnabled(False)
        self._set_approve_state(False)
        self.reprocess_button.hide()

        def loaded(payload):
            if self._selected_note == note_id:
                self._note_payload = payload
                self._render_note()
                self.export_button.setEnabled(True)
                self.pdf_button.setEnabled(True)
                self._update_review_actions()

        self._call(lambda: self.controller.read_note(note_id), loaded)

    def _scan_busy(self, busy):
        self.scan_button.setEnabled(not busy)
        self.course_button.setEnabled(not busy)

    def choose_courses(self):
        self._scan_busy(True)
        self.statusBar().showMessage('正在读取本学期个人课表…')

        def done(rows):
            self._scan_busy(False)
            self.statusBar().clearMessage()
            if not rows:
                self.statusBar().showMessage('本学期暂无课程，可使用默认订阅检查。', 6000)
                return
            picker = CoursePicker(self, rows)
            if picker.exec():
                self.scan(course_ids=picker.selected())
            picker.deleteLater()

        def failed():
            self._scan_busy(False)
            self.statusBar().clearMessage()

        self._call(self.controller.courses, done, on_error=failed)

    def scan(self, *, course_ids=None):
        self._scan_busy(True)
        self.statusBar().showMessage('正在检查新回放…')

        def done(items):
            self._scan_busy(False)
            self._lectures = items or []
            self.lecture_list.clear()
            for lecture in self._lectures:
                item = QListWidgetItem(f"{lecture.get('course_title', '')}  ·  {lecture.get('date', '')}  {lecture.get('title', '')}")
                item.setData(Qt.ItemDataRole.UserRole, lecture.get('id'))
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Unchecked)
                self.lecture_list.addItem(item)
            has_items = bool(self._lectures)
            self.lecture_frame.setVisible(has_items)
            self.lecture_list.setVisible(has_items)
            self.select_all_lectures_button.setVisible(has_items)
            self.start_button.setVisible(has_items)
            self._selection_changed()
            self.statusBar().showMessage(f'找到 {len(self._lectures)} 堂新回放', 5000)

        scan = self.controller.scan if course_ids is None else lambda: self.controller.scan(course_ids)
        self._call(scan, done, on_error=lambda: self._scan_busy(False))

    def _toggle_select_all_lectures(self):
        total = self.lecture_list.count()
        if not total:
            return
        checked = sum(self.lecture_list.item(i).checkState() == Qt.CheckState.Checked for i in range(total))
        target_state = Qt.CheckState.Unchecked if checked == total else Qt.CheckState.Checked
        self.lecture_list.blockSignals(True)
        for i in range(total):
            self.lecture_list.item(i).setCheckState(target_state)
        self.lecture_list.blockSignals(False)
        self._selection_changed()

    def _selection_changed(self, *_):
        total = self.lecture_list.count()
        n = sum(self.lecture_list.item(i).checkState() == Qt.CheckState.Checked for i in range(total))
        self.select_info.setText(f'已选择 {n} / {total} 堂课次' if total else '')
        self.select_all_lectures_button.setText('取消全选' if total and n == total else '全选')
        self.start_button.setEnabled(n > 0)
        self.start_button.setText(f'开始识别 {n} 堂' if n > 0 else '开始识别')

    def _call_status_change(self, action, callback=None, **kwargs):
        self._status_epoch += 1
        self._call(action, callback or self._status_loaded, **kwargs)

    def start(self):
        ids = [self.lecture_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.lecture_list.count())
               if self.lecture_list.item(i).checkState() == Qt.CheckState.Checked]
        if ids and QMessageBox.question(self, '开始识别', f'开始识别选中的 {len(ids)} 堂课？完成后需审核。') == QMessageBox.StandardButton.Yes:
            self._call_status_change(lambda: self.controller.enqueue(ids))

    def import_audio(self):
        path, _ = QFileDialog.getOpenFileName(self, '选择音频或视频', '', '音视频文件 (*.wav *.mp3 *.m4a *.aac *.flac *.mp4 *.mkv);;所有文件 (*)')
        if path:
            self._call_status_change(lambda: self.controller.enqueue_file(path, title=Path(path).stem))

    def pause(self):
        self.pause_button.setEnabled(False)
        self.pause_button.setText('正在暂停…')
        self.queue_title.setText('正在保存检查点并暂停…')
        self.statusBar().showMessage('已请求暂停，正在等待当前语音块完成并保存检查点…')
        self._call_status_change(self.controller.pause)

    def resume(self):
        blocked = [
            job for job in getattr(self, '_last_jobs', ())
            if job.get('status') == 'failed' and 'SummaryReviewBlocked' in str(job.get('error') or '')
        ]
        confirm_review_retry = False
        if blocked:
            names = '、'.join(str(j.get('title') or j.get('course_title') or j.get('id')) for j in blocked)
            answer = QMessageBox.question(
                self,
                '确认重新执行摘要审查',
                f'{names} 上次因摘要审查或修订状态未明确（SummaryReviewBlocked）而停止。\n'
                '重试将保留已有转录和初稿，重新调用 AI 审查/配图。请确认上一次请求无需保留且网络与额度正常后继续。',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            confirm_review_retry = True
        self._call_status_change(lambda: self.controller.resume(confirm_review_retry=confirm_review_retry))

    def refresh_status(self):
        if self._status_pending:
            return
        self._status_pending = True
        epoch = self._status_epoch

        def done(status):
            self._status_pending = False
            if epoch != self._status_epoch:
                return
            self._status_loaded(status)

        def call():
            try:
                return self.controller.status()
            except Exception:
                return None

        self._call(call, done, error=False)

    def refresh_hardware(self):
        reader = getattr(self.controller, 'hardware_sample', None)
        if (self._hardware_pending or self._hardware_job is None or self.stack.currentIndex() != 0
                or self._closing_when_paused or not callable(reader)):
            return
        self._hardware_pending = True

        def received(sample):
            self._hardware_pending = False
            if sample is not None and sample['job_id'] == self._hardware_job:
                self.hardware_panel.feed(sample)

        self._call(reader, received, error=False, on_error=lambda: received(None))

    def _status_loaded(self, status):
        if not status:
            return
        self._status_epoch += 1
        jobs = status.get('jobs', [])
        self._last_jobs = list(jobs)
        running = bool(status.get('running'))
        pausing = running and bool(status.get('paused'))
        active_job = status.get('active_job') if running else None
        current = next((job for job in jobs if active_job is not None and job.get('id') == active_job), None)
        if current is None and not running:
            current = next((job for job in reversed(jobs) if job.get('status') in ('paused', 'failed', 'blocked')), None)
        self.progress_card.setVisible(current is not None)
        if current is not None:
            phase = current.get('stage') or current.get('status')
            self.progress_card.present(current, STAGES.get(phase, '准备课次'))
        lines = []
        for job in jobs:
            if job is current:
                continue
            state = (job.get('stage') or 'starting') if job.get('status') == 'running' else job.get('status')
            lines.append(' · '.join(str(x) for x in (job.get('course_title'), job.get('title'), STAGES.get(state, state), job.get('error')) if x))
        if not jobs:
            lines = ['暂无识别任务 · 点击上方「检查新回放」或「导入音频」开始']
        self.job_card.setVisible(bool(lines))
        if lines != self._queue_lines:
            self._queue_lines = lines
            self.job_list.clear()
            self.job_list.addItems(lines)
            self.job_list.setFixedHeight(max(38, min(226, len(lines) * 38 + 6)))
        if running != self._was_running:
            self.timer.setInterval(1000 if running else 4000)
            self._recognize_layout.removeWidget(self.queue_panel)
            self._recognize_layout.insertWidget(0 if running else 1, self.queue_panel)
            self.hardware_panel.setVisible(running)
        self.queue_title.setText('正在保存检查点并暂停…' if pausing else ('正在识别' if running else '最近一次识别'))
        if active_job != self._hardware_job:
            self._hardware_job = active_job
            self.hardware_panel.reset()
            self.refresh_hardware()
        ready_note_jobs = tuple(sorted(
            (str(j.get('id')), str(j.get('status')))
            for j in jobs
            if j.get('status') in ('awaiting_content_review', 'awaiting_publication', 'complete')
        ))
        notes_changed = self._ready_note_jobs is not None and ready_note_jobs != self._ready_note_jobs
        self._ready_note_jobs = ready_note_jobs
        if (self._was_running and not running) or notes_changed:
            self.refresh_notes()
            if self._was_running and not running and status.get('paused'):
                self.statusBar().showMessage('已安全暂停，检查点已保存', 5000)
        self._was_running = running
        if self._closing_when_paused and not running and not status.get('busy') and not self._tasks:
            self._closing_when_paused = False
            self.close()
            return
        self.pause_button.setText('正在暂停…' if pausing else '暂停')
        self.pause_button.setEnabled(running and not pausing)
        self.resume_button.setEnabled(not running and any(j.get('status') in ('queued', 'paused', 'failed', 'blocked') for j in status.get('jobs', [])))

    def _update_review_actions(self):
        payload = self._note_payload or {}
        self._set_approve_state(payload.get('status') == 'awaiting_content_review' and bool(payload.get('publishable')))
        self.reprocess_button.setVisible(bool(payload.get('can_reprocess')))
        self.reprocess_button.setEnabled(not self._reprocessing)
        self.reprocess_button.setText('处理中…' if self._reprocessing else '重新处理')

    def reprocess_note(self, stage, label, detail):
        note_id = self._selected_note
        version = (self._note_payload or {}).get('review_version')
        if not version or self._reprocessing:
            return
        if QMessageBox.question(self, label, detail + '\n使用设置中的 AI 服务，可能产生费用。成功后替换本机笔记，仍需人工审核。',
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self._reprocessing = True
        self._update_review_actions()
        self.statusBar().showMessage('正在' + label + '…')

        def finished(success):
            self._reprocessing = False
            self._update_review_actions()
            self.statusBar().showMessage('本机笔记已更新，请重新审核' if success else '处理未完成', 5000)
            if self._selected_note == note_id:
                self._load_selected_note(note_id)
            self.refresh_notes()

        self._call(lambda: self.controller.reprocess(note_id, stage, version),
                   lambda _: finished(True), on_error=lambda: finished(False))

    def approve(self):
        note_id = self._selected_note
        version = (self._note_payload or {}).get('review_version')
        if note_id and QMessageBox.question(self, '审核通过', '确认已阅读并审核这份笔记？') == QMessageBox.StandardButton.Yes:
            self._set_approve_state(False)
            self._call(lambda: self.controller.approve(note_id, version), lambda _: self.refresh_notes(),
                       on_error=self._update_review_actions)

    def export_note(self):
        note_id = self._selected_note
        if not note_id:
            return
        path, _ = QFileDialog.getSaveFileName(self, '导出 Markdown', '笔记.md', 'Markdown (*.md)')
        if path:
            inc = self._include_annotations_export
            def do_export():
                try:
                    return self.controller.export_markdown(note_id, path, include_annotations=inc)
                except TypeError:
                    return self.controller.export_markdown(note_id, path)
            self._call(do_export, lambda _: self.statusBar().showMessage('已导出 Markdown', 5000))

    def batch_export(self):
        from PySide6.QtWidgets import QAbstractItemView, QDialog
        dialog = QDialog(self)
        dialog.setWindowTitle('批量导出')
        dialog.resize(660, 540)
        apply_window_chrome(dialog, dark=self._is_dark, accent=self._accent, surface=self._surface)

        outer = QVBoxLayout(dialog)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        body = QWidget()
        body.setObjectName('body')
        layout = QVBoxLayout(body)
        layout.setContentsMargins(24, 22, 24, 16)
        layout.setSpacing(14)
        layout.addWidget(_label('批量导出', 'heading'))
        layout.addWidget(_label('按学期与课程筛选，将多堂课笔记批量导出为 Markdown 或 A4 PDF。', 'muted'))

        filters = QHBoxLayout()
        filters.setSpacing(8)
        term = QComboBox()
        course = QComboBox()
        kind = QComboBox()
        term.addItems(['全部学期'] + sorted({str(n.get('term_label')) for n in self._notes if n.get('term_label')}, reverse=True))
        course.addItems(['全部课程'] + sorted({str(n.get('course_title')) for n in self._notes if n.get('course_title')}))
        kind.addItems(['Markdown', 'PDF'])
        filters.addWidget(term, 1)
        filters.addWidget(course, 1)
        filters.addWidget(kind)
        layout.addLayout(filters)

        card = QFrame()
        card.setObjectName('subCard')
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(6, 6, 6, 6)
        listing = QListWidget()
        listing.setObjectName('cardList')
        listing.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        card_layout.addWidget(listing)
        layout.addWidget(card, 1)

        def fill():
            listing.clear()
            for note in self._notes:
                if term.currentIndex() and note.get('term_label') != term.currentText():
                    continue
                if course.currentIndex() and note.get('course_title') != course.currentText():
                    continue
                item = QListWidgetItem(' · '.join(str(note.get(k) or '') for k in ('date', 'course_title', 'title')))
                item.setData(Qt.ItemDataRole.UserRole, note)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked)
                listing.addItem(item)

        term.currentIndexChanged.connect(fill)
        course.currentIndexChanged.connect(fill)
        fill()

        select_row = QHBoxLayout()
        select_row.setSpacing(8)
        select_row.addWidget(_button('全选', lambda: [listing.item(i).setCheckState(Qt.CheckState.Checked) for i in range(listing.count())]))
        select_row.addWidget(_button('取消全选', lambda: [listing.item(i).setCheckState(Qt.CheckState.Unchecked) for i in range(listing.count())]))
        include_ann = QCheckBox('包含个人高亮与批注')
        include_ann.setChecked(self._include_annotations_export)
        select_row.addSpacing(12)
        select_row.addWidget(include_ann)
        select_row.addStretch()
        layout.addLayout(select_row)
        outer.addWidget(body, 1)

        footer = QWidget()
        footer.setObjectName('footerPanel')
        actions = QHBoxLayout(footer)
        actions.setContentsMargins(24, 12, 24, 12)
        actions.setSpacing(8)
        actions.addStretch()
        cancel_btn = _button('取消', dialog.reject)
        save_btn = _button('选择目录并导出', dialog.accept, primary=True)
        actions.addWidget(cancel_btn)
        actions.addWidget(save_btn)
        outer.addWidget(footer)

        if not dialog.exec():
            return
        rows = [listing.item(i).data(Qt.ItemDataRole.UserRole) for i in range(listing.count())
                if listing.item(i).checkState() == Qt.CheckState.Checked]
        if not rows:
            return
        directory = QFileDialog.getExistingDirectory(self, '选择导出目录')
        if not directory:
            return
        if self._batch is not None:
            QMessageBox.information(self, '批量导出', '已有导出正在进行。')
            return
        used = set()
        suffix = '.md' if kind.currentIndex() == 0 else '.pdf'
        entries = [(n, str(unique_path(directory, n, suffix, used))) for n in rows]
        self._start_export(entries, kind.currentText(), include_annotations=include_ann.isChecked())

    def _start_export(self, entries, kind, *, include_annotations=None, summary_print=None):
        inc = self._include_annotations_export if include_annotations is None else bool(include_annotations)
        self._batch = {
            'entries': entries,
            'index': 0,
            'errors': [],
            'kind': kind,
            'view': None,
            'include_annotations': inc,
            'summary_print': summary_print,
        }
        if kind in ('PDF', 'SummaryPDF'):
            self.pdf_button.setEnabled(False)
            view = QWebEngineView(self)
            view.page().pdfPrintingFinished.connect(self._batch_pdf_done)
            bridge = QWebEngineScript()
            bridge.setName('windows-print-bridge')
            bridge.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
            bridge.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
            bridge.setSourceCode('window._printReady=false; window.webkit={messageHandlers:{ics:{postMessage:function(m){if(m.type==="printReady") window._printReady=true}}}};')
            view.page().scripts().insert(bridge)
            self._batch['view'] = view
            view.loadFinished.connect(self._batch_pdf_ready)
            view.setUrl(QUrl.fromLocalFile(str((self.web_root / 'reader.html').resolve())))
        else:
            self._batch_next()

    def _batch_pdf_ready(self, ok):
        if not self._batch:
            return
        if not ok:
            self._batch['errors'].extend(path for _, path in self._batch['entries'])
            self._batch_finish()
            return
        self._batch_next()

    def _batch_next(self):
        batch = self._batch
        if not batch:
            return
        if batch['index'] >= len(batch['entries']):
            self._batch_finish()
            return
        note, path = batch['entries'][batch['index']]
        self.statusBar().showMessage(f"正在导出 {batch['index'] + 1}/{len(batch['entries'])}…")
        if batch['kind'] == 'Markdown':
            def done(_):
                batch['index'] += 1
                self._batch_next()

            def failed():
                batch['errors'].append(path)
                batch['index'] += 1
                self._batch_next()

            inc = batch['include_annotations']
            def run_md():
                try:
                    return self.controller.export_markdown(note['id'], path, include_annotations=inc)
                except TypeError:
                    return self.controller.export_markdown(note['id'], path)

            self._call(run_md, done, error=False, on_error=failed)
        elif batch['kind'] == 'SummaryPDF':
            items, title = batch['summary_print']
            items_js = json.dumps(items, ensure_ascii=True)
            title_js = json.dumps(title, ensure_ascii=True)
            batch['view'].page().runJavaScript(
                f'window._printReady=false; ICSApp.loadAnnotationsSummaryForPrint({items_js}, {title_js})'
            )
            self._wait_batch_print(batch, path, 0)
        else:
            def loaded(payload):
                if self._batch is not batch:
                    return
                from scripts.local_history.annotations import canonical_lecture_key
                inc = batch['include_annotations']
                lkey = canonical_lecture_key(sub_id=(payload or {}).get('sub_id'), note_id=note['id'])
                anns = [a for a in self._annotations if a.get('lecture_key') == lkey] if inc else []
                data = json.dumps(payload, ensure_ascii=True)
                opts = json.dumps({'print': True, 'includeAnnotations': inc, 'annotations': anns}, ensure_ascii=True)
                batch['view'].page().runJavaScript(f'window._printReady=false; ICSApp.load({data}, {opts})')
                self._wait_batch_print(batch, path, 0)

            def failed():
                batch['errors'].append(path)
                batch['index'] += 1
                self._batch_next()

            self._call(lambda: self.controller.read_note(note['id']), loaded, error=False, on_error=failed)

    def _wait_batch_print(self, batch, path, attempt):
        if self._batch is not batch:
            return

        def ready(value):
            if self._batch is not batch:
                return
            if value:
                layout = QPageLayout(QPageSize(QPageSize.PageSizeId.A4), QPageLayout.Orientation.Portrait,
                                     QMarginsF(14, 16, 14, 16), QPageLayout.Unit.Millimeter)
                batch['view'].page().printToPdf(path, layout)
            elif attempt >= 100:
                batch['errors'].append(path + '（排版超时）')
                batch['index'] += 1
                self._batch_next()
            else:
                QTimer.singleShot(100, lambda: self._wait_batch_print(batch, path, attempt + 1))

        batch['view'].page().runJavaScript('window._printReady === true', ready)

    def _batch_pdf_done(self, path, ok):
        if not self._batch:
            return
        if not ok:
            self._batch['errors'].append(path)
        self._batch['index'] += 1
        self._batch_next()

    def _batch_finish(self):
        batch = self._batch
        self._batch = None
        if batch['view']:
            batch['view'].deleteLater()
        self.pdf_button.setEnabled(self._note_payload is not None)
        count = len(batch['entries'])
        errors = batch['errors']
        QMessageBox.information(self, '批量导出', f'已导出 {count - len(errors)}/{count} 份。' + ('\n未完成：\n' + '\n'.join(errors) if errors else ''))

    def export_pdf(self):
        if not self._note_payload or self._batch:
            return
        path, _ = QFileDialog.getSaveFileName(self, '导出 PDF', '笔记.pdf', 'PDF (*.pdf)')
        if path:
            self._start_export([({'id': self._selected_note}, path)], 'PDF')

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
            if ('DB_ENCRYPTION_KEY' not in self._settings_data.get('configured', [])
                    and not self._reader_positions.value(first_run_key, False, type=bool)):
                QTimer.singleShot(0, lambda: self.open_settings(first_launch=True))

    def _refresh_account(self):
        self._profile_request = request = object()
        self.account.show_profile(None)
        if self._settings_data.get('repository') and 'DB_ENCRYPTION_KEY' in self._settings_data.get('configured', []):
            def loaded(profile):
                if request is self._profile_request:
                    self.account.show_profile(profile)
            self._call(github_profile, loaded, error=False)

    def open_settings(self, *, first_launch=False):
        dialog = SetupDialog(self.controller, self._call, self._settings_data,
                             first_launch=first_launch, notes=self._notes, parent=self)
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

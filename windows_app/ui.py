"""Windows UI for iCourseNotes, using the same offline reader as the Mac app."""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QMarginsF, QObject, QRunnable, QSettings, QThreadPool, QTimer, Qt, QUrl, Signal
from PySide6.QtWidgets import (QApplication, QComboBox, QFileDialog,
    QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
    QMessageBox, QPushButton, QScrollArea, QSplitter, QStackedWidget,
    QTreeWidget, QTreeWidgetItem, QTreeWidgetItemIterator, QVBoxLayout, QWidget)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWebEngineCore import QWebEngineScript
from windows_app.note_features import search_notes, unique_path
from PySide6.QtGui import QDesktopServices, QPageLayout, QPageSize
from windows_app.sync_ui import SyncPanel, AttentionButton
from windows_app.hardware_ui import HardwarePanel
from windows_app.progress_ui import ProgressCard
from windows_app.setup_ui import SetupDialog

STYLE = """
QWidget { font-family: 'Microsoft YaHei UI', 'Segoe UI', sans-serif; font-size: 13px; color: #302f2c; }
QMainWindow, QWidget#body, QDialog#setup { background: #fbf9f4; }
QWidget#toolbar { background: #f5f1e9; border-bottom: 1px solid #dedcd8; }
QWidget#sidebar { background: #f3efe7; border-right: 1px solid #ded9ce; }
QTreeWidget, QListWidget { border: 0; background: transparent; outline: 0; show-decoration-selected: 0; }
QTreeWidget::item, QListWidget::item { padding: 7px 5px; border-radius: 6px; }
QTreeWidget::item:selected, QListWidget::item:selected { background: #dcd7cd; color: #242321; }
QLineEdit, QComboBox { background: #ffffff; border: 1px solid #d5d3ce; border-radius: 6px; padding: 6px 8px; }
QPushButton { background: #fff; border: 1px solid #d5d3ce; border-radius: 6px; padding: 6px 12px; }
QPushButton:hover { background: #f2f1ee; }
QPushButton:disabled { color: #aaa8a3; }
QPushButton#primary { background: #3679d5; color: white; border-color: #3679d5; }
QPushButton#primary:disabled { background: #aabed8; border-color: #aabed8; }
QPushButton#segment { border-radius: 0; padding: 5px 17px; }
QPushButton#segment:checked { background: #ecdcd0; color: #a04524; }
QFrame#mainSegments { background: #ede9e0; border-radius: 8px; }
QPushButton#mainSegment { background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 4px 17px; }
QPushButton#mainSegment:hover { background: #f2f1ee; }
QPushButton#mainSegment:checked { background: #fff; border-color: #dedcd8; font-weight: 600; }
QPushButton#setupNav { background: transparent; border: 1px solid transparent; text-align: left; padding: 8px 12px; }
QPushButton#setupNav:hover { background: #f2f1ee; }
QPushButton#setupNav:checked { background: #ecdcd0; color: #a04524; font-weight: 600; }
QFrame#setupRule { background: #dedcd8; }
QDialog#setup QLabel#heading { font-family: 'Georgia', 'Microsoft YaHei UI', serif; font-size: 28px; }
QLabel#heading { font-size: 20px; font-weight: 600; }
QLabel#section { font-size: 17px; font-weight: 600; }
QLabel#muted { color: #85817a; }
QFrame#card { background: #fff; border: 1px solid #e6e3dc; border-radius: 12px; }
QFrame#recognitionCard { background: #fff; border: 1px solid #e6e3dc; border-radius: 14px; }
QProgressBar { border: 0; border-radius: 3px; background: #e8e7e3; height: 6px; text-align: center; }
QProgressBar::chunk { background: #4285de; border-radius: 3px; }
QScrollBar:vertical { width: 9px; margin: 4px 2px; border: 0; background: transparent; }
QScrollBar::handle:vertical { background: #cbc3b8; min-height: 30px; border-radius: 2px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; border: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
"""

DARK_STYLE = STYLE
for light, dark in {
    '#302f2c': '#e6e1d6', '#fbf9f4': '#1b1a18', '#f5f1e9': '#25221e', '#f3efe7': '#22201c',
    '#dedcd8': '#3a342e', '#ded9ce': '#3a342e', '#dcd7cd': '#41382f', '#242321': '#f3e5d8',
    '#ffffff': '#26241f', '#fff;': '#26241f;', '#d5d3ce': '#4b443a', '#f2f1ee': '#34302b',
    '#e6e3dc': '#3c352f', '#e8e7e3': '#3a342e', '#85817a': '#a8a194', '#ecdcd0': '#483529',
    '#a04524': '#e8935f', '#ede9e0': '#2b2722', '#cbc3b8': '#534a40',
}.items():
    DARK_STYLE = DARK_STYLE.replace(light, dark)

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

def _button(text, slot, primary=False):
    button = QPushButton(text)
    if primary:
        button.setObjectName('primary')
    button.clicked.connect(slot)
    return button

def _card():
    frame = QFrame()
    frame.setObjectName('card')
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(18, 16, 18, 16)
    layout.setSpacing(10)
    return frame, layout

class MainWindow(QMainWindow):
    def __init__(self, controller, web_root=None):
        super().__init__()
        self.controller = controller
        self.web_root = Path(web_root or controller.web_root)
        self.pool = QThreadPool.globalInstance()
        self._tasks = set()
        self._notes = []
        self._lectures = []
        self._selected_note = None
        self._note_payload = None
        self._reader_ready = False
        self._search_generation = 0
        self._search_matches = None
        self._reader_positions = QSettings('iCourseNotes', 'WindowsReader')
        self._position_prefix = str(controller.workspace)
        self._batch = None
        self._status_pending = False
        self._was_running = False
        self._queue_lines = None
        self._hardware_job = None
        self._hardware_pending = False
        self._closing_when_paused = False
        self._settings_prompted = False
        self._settings_data = {}
        self.setWindowTitle('iCourseNotes')
        self.resize(1180, 760)
        self.setMinimumSize(1040, 680)
        QApplication.styleHints().colorSchemeChanged.connect(self._apply_appearance)
        self._apply_appearance(QApplication.styleHints().colorScheme())
        self._build()
        self._call(self.controller.settings, self._show_settings)
        self.refresh_notes()
        self.refresh_status()
        self.message_timer = QTimer(self); self.message_timer.timeout.connect(self._poll_reader); self.message_timer.start(250)
        self.search_timer = QTimer(self); self.search_timer.setSingleShot(True); self.search_timer.timeout.connect(self._search_notes)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_status)
        if self.attention_button: self.timer.timeout.connect(self.attention_button.refresh)
        self.timer.start(4000)
        self.hardware_timer = QTimer(self)
        self.hardware_timer.timeout.connect(self.refresh_hardware)
        self.hardware_timer.start(2000)

    def _apply_appearance(self, scheme):
        self.setStyleSheet(DARK_STYLE if scheme == Qt.ColorScheme.Dark else STYLE)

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
        root = QWidget(); root.setObjectName('body'); self.setCentralWidget(root)
        outer = QVBoxLayout(root); outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)
        toolbar = QWidget(); toolbar.setObjectName('toolbar'); bar = QHBoxLayout(toolbar)
        bar.setContentsMargins(18, 10, 18, 10)
        self.attention_button = None
        if callable(getattr(self.controller, 'attention', None)):
            self.attention_button = AttentionButton(self.controller, self._call, self._open_attention, parent=self); bar.addWidget(self.attention_button)
        bar.addStretch()
        self.stack = QStackedWidget()
        self.tabs = []
        rail = QFrame(); rail.setObjectName('mainSegments')
        segments = QHBoxLayout(rail); segments.setSpacing(2); segments.setContentsMargins(3, 3, 3, 3)
        for i, title in enumerate(('识别', '笔记', '同步')):
            b = QPushButton(title); b.setObjectName('mainSegment'); b.setCheckable(True)
            b.clicked.connect(lambda checked=False, index=i: self._switch(index))
            segments.addWidget(b); self.tabs.append(b)
        bar.addWidget(rail)
        bar.addStretch()
        outer.addWidget(toolbar)
        outer.addWidget(self.stack, 1)
        self.stack.addWidget(self._recognize_page())
        self.stack.addWidget(self._notes_page())
        self.stack.addWidget(self._sync_page())
        self._switch(1)
        self.statusBar().showMessage('就绪')

    def _switch(self, index):
        self.stack.setCurrentIndex(index)
        for i, button in enumerate(self.tabs): button.setChecked(i == index)
        if index == 0:
            self.refresh_hardware()

    def _open_attention(self, item):
        note_id = item.get('note_id')
        if item.get('url'):
            QDesktopServices.openUrl(QUrl(item['url']))
        elif note_id:
            self._switch(1); self._open_note_id(note_id)
        elif item.get('kind') in ('publication', 'sync', 'publish'):
            self._switch(2)
        else:
            self._switch(0)

    def _scroll_page(self, width=880):
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setFrameShape(QFrame.Shape.NoFrame)
        page = QWidget(); page.setObjectName('body'); scroll.setWidget(page)
        outer = QHBoxLayout(page); outer.setContentsMargins(32, 24, 32, 24)
        content = QWidget(); content.setMaximumWidth(width)
        outer.addStretch(); outer.addWidget(content, 1); outer.addStretch()
        layout = QVBoxLayout(content); layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(28)
        return scroll, layout

    def _recognize_page(self):
        page, layout = self._scroll_page()
        self._recognize_layout = layout
        box = QVBoxLayout(); box.setSpacing(12); layout.addLayout(box)
        row = QHBoxLayout(); row.addWidget(_label('新回放', 'section')); row.addStretch()
        row.addWidget(_button('识别设置…', self.open_settings))
        self.scan_button = _button('检查新回放', self.scan); row.addWidget(self.scan_button); box.addLayout(row)
        box.addWidget(_label('检查订阅课程是否有新的课堂回放', 'muted'))
        self.lecture_list = QListWidget(); self.lecture_list.setFixedHeight(160); self.lecture_list.hide(); box.addWidget(self.lecture_list)
        row = QHBoxLayout(); self.select_info = _label('', 'muted'); row.addWidget(self.select_info); row.addStretch()
        row.addWidget(_button('导入音频…', self.import_audio))
        self.start_button = _button('开始识别', self.start, True); row.addWidget(self.start_button); box.addLayout(row)
        self.lecture_list.itemChanged.connect(self._selection_changed)
        self.start_button.hide()
        self.queue_panel = QWidget(); layout.addWidget(self.queue_panel)
        queue_layout = QVBoxLayout(self.queue_panel)
        queue_layout.setContentsMargins(0, 0, 0, 0)
        queue_layout.setSpacing(12)
        row = QHBoxLayout(); self.queue_title = _label('识别状态', 'section'); row.addWidget(self.queue_title); row.addStretch()
        self.pause_button = _button('暂停', self.pause); row.addWidget(self.pause_button)
        self.resume_button = _button('继续', self.resume); row.addWidget(self.resume_button); queue_layout.addLayout(row)
        self.hardware_panel = HardwarePanel()
        self.hardware_panel.hide()
        queue_layout.addWidget(self.hardware_panel)
        self.progress_card = ProgressCard()
        self.progress_card.hide()
        queue_layout.addWidget(self.progress_card)
        self.job_card, box = _card(); queue_layout.addWidget(self.job_card)
        self.job_list = QListWidget(); self.job_list.setFixedHeight(44); box.addWidget(self.job_list)
        layout.addStretch(); return page

    def _notes_page(self):
        split = QSplitter(); split.setChildrenCollapsible(False)
        sidebar = QWidget(); sidebar.setObjectName('sidebar'); panel = QVBoxLayout(sidebar)
        panel.setContentsMargins(12, 16, 12, 12); panel.setSpacing(10)
        self.terms = QComboBox(); self.terms.currentTextChanged.connect(self._fill_notes); panel.addWidget(self.terms)
        self.search = QLineEdit(); self.search.setPlaceholderText('搜索课程或笔记'); self.search.textChanged.connect(self._queue_search); panel.addWidget(self.search)
        self.note_tree = QTreeWidget(); self.note_tree.setHeaderHidden(True); self.note_tree.itemSelectionChanged.connect(self._select_note); panel.addWidget(self.note_tree, 1)
        split.addWidget(sidebar)
        reader_area = QWidget(); body = QVBoxLayout(reader_area); body.setContentsMargins(0, 0, 0, 0); body.setSpacing(0)
        row = QHBoxLayout(); row.setContentsMargins(16, 8, 16, 8)
        row.addStretch()
        self.approve_button = _button('审核通过', self.approve); row.addWidget(self.approve_button)
        self.batch_button = _button('批量导出…', self.batch_export); row.addWidget(self.batch_button)
        self.pdf_button = _button('导出 PDF…', self.export_pdf); row.addWidget(self.pdf_button)
        self.export_button = _button('导出 Markdown…', self.export_note); row.addWidget(self.export_button)
        body.addLayout(row)
        self.reader = QWebEngineView(); self.reader.loadFinished.connect(self._reader_loaded)
        bridge = QWebEngineScript(); bridge.setName('windows-reader-bridge')
        bridge.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        bridge.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        bridge.setRunsOnSubFrames(False)
        bridge.setSourceCode('window._icsMessages=[]; window.webkit={messageHandlers:{ics:{postMessage:function(m){window._icsMessages.push(m)}}}};')
        self.reader.page().scripts().insert(bridge)
        self.reader.setUrl(QUrl.fromLocalFile(str((self.web_root / 'note.html').resolve())))
        body.addWidget(self.reader, 1); split.addWidget(reader_area); split.setSizes([230, 950])
        self.approve_button.setEnabled(False); self.export_button.setEnabled(False); self.pdf_button.setEnabled(False)
        return split

    def _sync_page(self):
        self.sync_panel = SyncPanel(self.controller, self._call, self.refresh_notes, parent=self)
        return self.sync_panel

    def _reader_loaded(self, ok):
        self._reader_ready = ok
        if not ok: self.statusBar().showMessage('无法加载笔记阅读器')
        self._render_note()

    def _render_note(self):
        if self._reader_ready:
            if self._note_payload is None:
                self.reader.page().runJavaScript('ICSApp.clear()')
            else:
                payload = json.dumps(self._note_payload, ensure_ascii=True)
                position = self._reader_positions.value(self._position_prefix + '/' + str(self._selected_note), '')
                try: position = json.loads(position) if position else None
                except (TypeError, ValueError): position = None
                request = {'query': self.search.text().strip()} if self.search.text().strip() else None
                options = json.dumps({'readerID': self._selected_note, 'position': position, 'request': request}, ensure_ascii=True)
                ids = self._neighbors()
                neighbors = json.dumps({direction: next((str(n.get('title') or n.get('date') or '') for n in self._notes if n.get('id') == ident), None) for direction, ident in ids.items()}, ensure_ascii=True)
                self.reader.page().runJavaScript(f'ICSApp.load({payload}, {options}); ICSApp.setNeighbors({neighbors})')

    def refresh_notes(self):
        self._call(self.controller.list_notes, self._notes_loaded)

    def _notes_loaded(self, notes):
        self._notes = notes or []
        previous = self.terms.currentText()
        terms = list(dict.fromkeys(note.get('term_label') for note in self._notes
                                  if note.get('term_label') and note.get('source') != 'local'))
        self.terms.blockSignals(True)
        self.terms.clear()
        self.terms.addItems(terms or ['全部学期'])
        if previous in terms: self.terms.setCurrentText(previous)
        self.terms.blockSignals(False)
        self._fill_notes(); self.sync_panel.set_notes(self._notes)
        if self.search.text().strip(): self._queue_search()
        if self._selected_note is None:
            last = self._reader_positions.value(self._position_prefix + '/last_note', '')
            if last and any(n.get('id') == last for n in self._notes): self._open_note_id(last)

    def _fill_notes(self):
        query = self.search.text().strip().casefold()
        selected = self._selected_note
        self.note_tree.blockSignals(True); self.note_tree.clear(); groups = {}
        for note in self._notes:
            course = str(note.get('course_title') or '其他课程')
            title = str(note.get('title') or note.get('date') or '未命名笔记')
            if query and (self._search_matches is None or note.get('id') not in self._search_matches): continue
            local = note.get('source') == 'local' or bool(note.get('control'))
            if not query and not local and note.get('term_label') and note['term_label'] != self.terms.currentText(): continue
            group = '本机新结果' if local else course
            if group not in groups:
                groups[group] = QTreeWidgetItem(self.note_tree, [group]); groups[group].setExpanded(True)
            excerpt = self._search_matches.get(note.get('id'), '') if query and self._search_matches is not None else ''
            item = QTreeWidgetItem(groups[group], [title + ('  ·  ' + excerpt if excerpt else '')]); item.setData(0, Qt.ItemDataRole.UserRole, note.get('id'))
            if note.get('id') == selected: self.note_tree.setCurrentItem(item)
        self.note_tree.blockSignals(False)

    def _queue_search(self):
        self._search_generation += 1
        self._search_matches = None
        self._fill_notes()
        if self.search.text().strip():
            self.statusBar().showMessage('正在搜索笔记正文与转录…')
            self.search_timer.start(220)
        else:
            self.search_timer.stop(); self.statusBar().clearMessage()

    def _search_notes(self):
        generation, query, rows = self._search_generation, self.search.text().strip(), list(self._notes)
        def done(result):
            if generation != self._search_generation: return
            matches, omitted = result; self._search_matches = dict(matches); self._fill_notes()
            self.statusBar().showMessage(f'找到 {len(matches)} 条' + (f' · {omitted} 条无法读取' if omitted else ''), 8000)
        self._call(lambda: search_notes(self.controller, rows, query), done)

    def _neighbors(self):
        note = next((n for n in self._notes if n.get('id') == self._selected_note), None)
        if not note: return {'previous': None, 'next': None}
        # Match by course ID when available, retaining term boundaries.
        rows = [n for n in self._notes if (n.get('course_id') or n.get('course_title')) == (note.get('course_id') or note.get('course_title')) and n.get('term_label') == note.get('term_label')]
        rows.sort(key=lambda n: (n.get('date') or '', n.get('title') or '', n.get('id') or ''))
        index = next((i for i, n in enumerate(rows) if n.get('id') == self._selected_note), -1)
        return {'previous': rows[index-1]['id'] if index > 0 else None, 'next': rows[index+1]['id'] if 0 <= index < len(rows)-1 else None}

    def _poll_reader(self):
        if not self._reader_ready: return
        def received(raw):
            try:
                messages = json.loads(raw or '[]')
            except (ValueError, TypeError):
                return
            for message in messages:
                if not isinstance(message, dict): continue
                if message.get('type') == 'position':
                    ident, pos = message.get('readerID'), message.get('position')
                    if isinstance(ident, str) and isinstance(pos, dict):
                        self._reader_positions.setValue(self._position_prefix + '/' + ident, json.dumps(pos, ensure_ascii=True))
                elif message.get('type') == 'navigate':
                    ident = self._neighbors().get(message.get('direction'))
                    if ident: self._open_note_id(ident)
        self.reader.page().runJavaScript('JSON.stringify(window._icsMessages ? window._icsMessages.splice(0) : [])', received)

    def _open_note_id(self, note_id):
        for adjust_filters in (True, False):
            iterator = QTreeWidgetItemIterator(self.note_tree)
            while iterator.value():
                item = iterator.value()
                if item.data(0, Qt.ItemDataRole.UserRole) == note_id:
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

    def _select_note(self):
        items = self.note_tree.selectedItems()
        note_id = items[0].data(0, Qt.ItemDataRole.UserRole) if items else None
        if not note_id: return
        self._selected_note = note_id; self._reader_positions.setValue(self._position_prefix + '/last_note', note_id)
        self._note_payload = None; self._render_note()
        note = next((n for n in self._notes if n.get('id') == note_id), {})
        self.export_button.setEnabled(False); self.pdf_button.setEnabled(False)
        self.approve_button.setEnabled(False)
        def loaded(payload):
            if self._selected_note == note_id:
                self._note_payload = payload; self._render_note(); self.export_button.setEnabled(True); self.pdf_button.setEnabled(True)
                self.approve_button.setEnabled(note.get('status') == 'awaiting_content_review'
                                               and bool(note.get('publishable')))
        self._call(lambda: self.controller.read_note(note_id), loaded)

    def scan(self):
        self.scan_button.setEnabled(False); self.statusBar().showMessage('正在检查新回放…')
        def done(items):
            self.scan_button.setEnabled(True); self._lectures = items or []; self.lecture_list.clear()
            for lecture in self._lectures:
                item = QListWidgetItem(f"{lecture.get('course_title', '')}  ·  {lecture.get('date', '')}  {lecture.get('title', '')}")
                item.setData(Qt.ItemDataRole.UserRole, lecture.get('id')); item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable); item.setCheckState(Qt.CheckState.Unchecked); self.lecture_list.addItem(item)
            self.lecture_list.setVisible(bool(self._lectures)); self.start_button.setVisible(bool(self._lectures))
            self._selection_changed(); self.statusBar().showMessage(f'找到 {len(self._lectures)} 堂新回放', 5000)
        self._call(self.controller.scan, done, on_error=lambda: self.scan_button.setEnabled(True))

    def _selection_changed(self, *_):
        n = sum(self.lecture_list.item(i).checkState() == Qt.CheckState.Checked for i in range(self.lecture_list.count()))
        self.select_info.setText(f'已选择 {n} 堂' if self.lecture_list.count() else ''); self.start_button.setEnabled(n > 0)

    def start(self):
        ids = [self.lecture_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.lecture_list.count()) if self.lecture_list.item(i).checkState() == Qt.CheckState.Checked]
        if ids and QMessageBox.question(self, '开始识别', f'开始识别选中的 {len(ids)} 堂课？完成后需审核。') == QMessageBox.StandardButton.Yes:
            self._call(lambda: self.controller.enqueue(ids), self._status_loaded)

    def import_audio(self):
        path, _ = QFileDialog.getOpenFileName(self, '选择音频或视频', '', '音视频文件 (*.wav *.mp3 *.m4a *.aac *.flac *.mp4 *.mkv);;所有文件 (*)')
        if path: self._call(lambda: self.controller.enqueue_file(path, title=Path(path).stem), self._status_loaded)

    def pause(self): self._call(self.controller.pause, self._status_loaded)
    def resume(self): self._call(self.controller.resume, self._status_loaded)

    def refresh_status(self):
        if self._status_pending: return
        self._status_pending = True
        def done(status): self._status_pending = False; self._status_loaded(status)
        def call():
            try: return self.controller.status()
            except Exception: return None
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
        if not status: return
        jobs = status.get('jobs', [])
        running = bool(status.get('running'))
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
            lines = ['暂无识别任务']
        self.job_card.setVisible(bool(lines))
        if lines != self._queue_lines:
            self._queue_lines = lines
            self.job_list.clear()
            self.job_list.addItems(lines)
            self.job_list.setFixedHeight(max(34, min(218, len(lines)*33+6)))
        if running != self._was_running:
            self.timer.setInterval(1000 if running else 4000)
            self._recognize_layout.removeWidget(self.queue_panel)
            self._recognize_layout.insertWidget(0 if running else 1, self.queue_panel)
            self.hardware_panel.setVisible(running)
            self.queue_title.setText('正在识别' if running else '最近一次识别')
        if active_job != self._hardware_job:
            self._hardware_job = active_job
            self.hardware_panel.reset()
            self.refresh_hardware()
        if self._was_running and not running: self.refresh_notes()
        self._was_running = running
        if self._closing_when_paused and not running and not status.get('busy') and not self._tasks:
            self._closing_when_paused = False; self.close(); return
        self.pause_button.setEnabled(running)
        self.resume_button.setEnabled(not running and any(j.get('status') in ('queued','paused','failed','blocked') for j in status.get('jobs', [])))

    def approve(self):
        note_id = self._selected_note
        if note_id and QMessageBox.question(self, '审核通过', '确认已阅读并审核这份笔记？') == QMessageBox.StandardButton.Yes:
            self.approve_button.setEnabled(False)
            self._call(lambda: self.controller.approve(note_id), lambda _: self.refresh_notes(),
                       on_error=lambda: self.approve_button.setEnabled(self._selected_note == note_id))

    def export_note(self):
        note_id = self._selected_note
        if not note_id: return
        path, _ = QFileDialog.getSaveFileName(self, '导出 Markdown', '笔记.md', 'Markdown (*.md)')
        if path: self._call(lambda: self.controller.export_markdown(note_id, path), lambda _: self.statusBar().showMessage('已导出 Markdown', 5000))

    def batch_export(self):
        from PySide6.QtWidgets import QDialog, QDialogButtonBox, QAbstractItemView
        dialog = QDialog(self); dialog.setWindowTitle('批量导出'); dialog.resize(620, 520)
        layout = QVBoxLayout(dialog); layout.addWidget(_label('批量导出', 'heading'))
        filters = QHBoxLayout(); term = QComboBox(); course = QComboBox(); kind = QComboBox()
        term.addItems(['全部学期'] + sorted({str(n.get('term_label')) for n in self._notes if n.get('term_label')}, reverse=True))
        course.addItems(['全部课程'] + sorted({str(n.get('course_title')) for n in self._notes if n.get('course_title')}))
        kind.addItems(['Markdown', 'PDF']); filters.addWidget(term); filters.addWidget(course); filters.addWidget(kind); layout.addLayout(filters)
        listing = QListWidget(); listing.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection); layout.addWidget(listing, 1)
        def fill():
            listing.clear()
            for note in self._notes:
                if term.currentIndex() and note.get('term_label') != term.currentText(): continue
                if course.currentIndex() and note.get('course_title') != course.currentText(): continue
                item = QListWidgetItem(' · '.join(str(note.get(k) or '') for k in ('date', 'course_title', 'title')))
                item.setData(Qt.ItemDataRole.UserRole, note); item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked); listing.addItem(item)
        term.currentIndexChanged.connect(fill); course.currentIndexChanged.connect(fill); fill()
        row = QHBoxLayout(); row.addWidget(_button('全选', lambda: [listing.item(i).setCheckState(Qt.CheckState.Checked) for i in range(listing.count())])); row.addWidget(_button('取消全选', lambda: [listing.item(i).setCheckState(Qt.CheckState.Unchecked) for i in range(listing.count())])); row.addStretch(); layout.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept); buttons.rejected.connect(dialog.reject); layout.addWidget(buttons)
        if not dialog.exec(): return
        rows = [listing.item(i).data(Qt.ItemDataRole.UserRole) for i in range(listing.count()) if listing.item(i).checkState() == Qt.CheckState.Checked]
        if not rows: return
        directory = QFileDialog.getExistingDirectory(self, '选择导出目录')
        if not directory: return
        if self._batch is not None:
            QMessageBox.information(self, '批量导出', '已有导出正在进行。'); return
        used = set(); suffix = '.md' if kind.currentIndex() == 0 else '.pdf'
        entries = [(n, str(unique_path(directory, n, suffix, used))) for n in rows]
        self._start_export(entries, kind.currentText())

    def _start_export(self, entries, kind):
        self._batch = {'entries': entries, 'index': 0, 'errors': [], 'kind': kind, 'view': None}
        if kind == 'PDF':
            self.pdf_button.setEnabled(False)
            view = QWebEngineView(self); view.page().pdfPrintingFinished.connect(self._batch_pdf_done)
            bridge = QWebEngineScript(); bridge.setName('windows-print-bridge'); bridge.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
            bridge.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld); bridge.setSourceCode('window._printReady=false; window.webkit={messageHandlers:{ics:{postMessage:function(m){if(m.type==="printReady") window._printReady=true}}}};')
            view.page().scripts().insert(bridge)
            self._batch['view'] = view
            view.loadFinished.connect(self._batch_pdf_ready)
            view.setUrl(QUrl.fromLocalFile(str((self.web_root / 'note.html').resolve())))
        else: self._batch_next()

    def _batch_pdf_ready(self, ok):
        if not self._batch: return
        if not ok:
            self._batch['errors'].extend(path for _, path in self._batch['entries'])
            self._batch_finish()
            return
        self._batch_next()

    def _batch_next(self):
        batch = self._batch
        if not batch: return
        if batch['index'] >= len(batch['entries']): self._batch_finish(); return
        note, path = batch['entries'][batch['index']]
        self.statusBar().showMessage(f"正在导出 {batch['index']+1}/{len(batch['entries'])}…")
        if batch['kind'] == 'Markdown':
            def done(_): batch['index'] += 1; self._batch_next()
            def failed(): batch['errors'].append(path); batch['index'] += 1; self._batch_next()
            self._call(lambda: self.controller.export_markdown(note['id'], path), done, error=False, on_error=failed)
        else:
            def loaded(payload):
                if self._batch is not batch: return
                data = json.dumps(payload, ensure_ascii=True)
                batch['view'].page().runJavaScript(f'window._printReady=false; ICSApp.load({data}, {{print:true}})')
                self._wait_batch_print(batch, path, 0)
            def failed(): batch['errors'].append(path); batch['index'] += 1; self._batch_next()
            self._call(lambda: self.controller.read_note(note['id']), loaded, error=False, on_error=failed)

    def _wait_batch_print(self, batch, path, attempt):
        if self._batch is not batch: return
        def ready(value):
            if self._batch is not batch: return
            if value:
                layout = QPageLayout(QPageSize(QPageSize.PageSizeId.A4), QPageLayout.Orientation.Portrait,
                                     QMarginsF(14, 16, 14, 16), QPageLayout.Unit.Millimeter)
                batch['view'].page().printToPdf(path, layout)
            elif attempt >= 100:
                batch['errors'].append(path + '（排版超时）'); batch['index'] += 1; self._batch_next()
            else: QTimer.singleShot(100, lambda: self._wait_batch_print(batch, path, attempt + 1))
        batch['view'].page().runJavaScript('window._printReady === true', ready)

    def _batch_pdf_done(self, path, ok):
        if not self._batch: return
        if not ok: self._batch['errors'].append(path)
        self._batch['index'] += 1; self._batch_next()

    def _batch_finish(self):
        batch = self._batch; self._batch = None
        if batch['view']: batch['view'].deleteLater()
        self.pdf_button.setEnabled(self._note_payload is not None)
        count = len(batch['entries']); errors = batch['errors']
        QMessageBox.information(self, '批量导出', f'已导出 {count-len(errors)}/{count} 份。' + ('\n未完成：\n' + '\n'.join(errors) if errors else ''))

    def export_pdf(self):
        if not self._note_payload or self._batch: return
        path, _ = QFileDialog.getSaveFileName(self, '导出 PDF', '笔记.pdf', 'PDF (*.pdf)')
        if path:
            self._start_export([({'id': self._selected_note}, path)], 'PDF')

    def closeEvent(self, event):
        if self._closing_when_paused:
            event.ignore(); return
        if self._was_running:
            answer = QMessageBox.question(self, '暂停识别并退出', '识别正在进行。暂停后等待当前识别块完成，再关闭窗口？')
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore(); return
            event.ignore(); self._closing_when_paused = True
            self.statusBar().showMessage('正在等待识别安全暂停…')
            def paused(status):
                self._status_loaded(status)
                if self._closing_when_paused: self.refresh_status()
            def failed():
                self._closing_when_paused = False
            self._call(self.controller.pause, paused, on_error=failed)
            return
        if self._tasks or self._batch:
            self.statusBar().showMessage('等待当前操作完成后退出。', 5000)
            event.ignore(); return
        event.accept()

    def _show_settings(self, settings):
        self._settings_data = settings or {}
        if not self._settings_prompted:
            self._settings_prompted = True
            first_run_key = self._position_prefix + '/setup_seen'
            if ('DB_ENCRYPTION_KEY' not in self._settings_data.get('configured', [])
                    and not self._reader_positions.value(first_run_key, False, type=bool)):
                QTimer.singleShot(0, lambda: self.open_settings(first_launch=True))

    def open_settings(self, *, first_launch=False):
        dialog = SetupDialog(self.controller, self._call, self._settings_data, first_launch=first_launch, parent=self)
        dialog.exec()
        self._settings_data = dialog.status
        if first_launch:
            self._reader_positions.setValue(self._position_prefix + '/setup_seen', True)
        dialog.deleteLater()


def run(controller):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(controller)
    window.show()
    return app.exec()

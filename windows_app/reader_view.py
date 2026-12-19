"""Reader view, annotation bridge, related lookup, review actions, and exports."""
from __future__ import annotations

import json
from tempfile import TemporaryDirectory
from pathlib import Path

from PySide6.QtCore import QMarginsF, Qt, QTimer, QUrl
from PySide6.QtGui import QPageLayout, QPageSize
from PySide6.QtWebEngineCore import QWebEngineScript
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from windows_app.note_features import export_payload, merge_pdf, unique_path
from windows_app.theme import apply_window_chrome, reader_theme_script
from windows_app.ui_widgets import _button, _label


class ReaderPane:
    def __init__(
        self,
        *,
        controller,
        web_root: Path,
        parent,
        call_async,
        status_message,
        reader_positions,
        position_prefix,
        get_theme_params,
        get_scale,
        set_scale,
        get_include_annotations_export,
        set_include_annotations_export,
        get_notes,
        get_neighbors,
        get_search_query,
        get_lookup_generation,
        on_toggle_sidebar,
        on_open_note_id,
        on_refresh_notes,
        on_clear_pending_open_note=None,
    ):
        self.controller = controller
        self.web_root = Path(web_root)
        self._parent = parent
        self._call = call_async
        self._status_message = status_message
        self._get_reader_positions = reader_positions if callable(reader_positions) else (lambda: reader_positions)
        self._get_position_prefix = position_prefix if callable(position_prefix) else (lambda: position_prefix)
        self._get_theme_params = get_theme_params
        self._get_scale = get_scale
        self._set_scale = set_scale
        self._get_include_annotations_export = get_include_annotations_export
        self._set_include_annotations_export = set_include_annotations_export
        self._get_notes = get_notes
        self._get_neighbors = get_neighbors
        self._get_search_query = get_search_query
        self._get_lookup_generation = get_lookup_generation
        self._on_toggle_sidebar = on_toggle_sidebar
        self._on_open_note_id = on_open_note_id
        self._on_refresh_notes = on_refresh_notes
        self._on_clear_pending_open_note = on_clear_pending_open_note

        self.selected_note = None
        self.note_payload = None
        self.reader_ready = False
        self.indexed_generation = None
        self.related_return = None
        self.annotations = []
        self.pending_annotation_request = None
        self.batch = None
        self._reprocessing = False

        self.area = None
        self.sidebar_button = None
        self.return_button = None
        self.toc_button = None
        self.summary_button = None
        self.ann_vis_button = None
        self.scale_down_button = None
        self.scale_reset_button = None
        self.scale_up_button = None
        self.reprocess_button = None
        self.approve_button = None
        self.export_ann_check = None
        self.batch_button = None
        self.pdf_button = None
        self.export_button = None
        self.reader = None

    def build_area(self):
        reader_area = QWidget()
        body = QVBoxLayout(reader_area)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        reader_bar = QWidget()
        reader_bar.setObjectName('readerBar')
        row = QHBoxLayout(reader_bar)
        row.setContentsMargins(14, 8, 16, 8)
        row.setSpacing(6)
        self.sidebar_button = _button(
            '收起列表',
            self._on_toggle_sidebar,
            object_name='ghostButton',
            tooltip='显示或隐藏左侧课程列表 (Ctrl+\\)',
        )
        row.addWidget(self.sidebar_button)
        self.return_button = _button('返回阅读', self.return_from_related, object_name='ghostButton')
        self.return_button.hide()
        row.addWidget(self.return_button)
        self.toc_button = _button('目录', self.toggle_toc, object_name='ghostButton', tooltip='展开或收起当前笔记目录')
        self.toc_button.setEnabled(False)
        row.addWidget(self.toc_button)
        self.summary_button = _button(
            '标记汇总', self.toggle_annotations_summary, object_name='ghostButton', tooltip='按课程汇总所有重点标记与疑点'
        )
        row.addWidget(self.summary_button)
        self.ann_vis_button = _button(
            '隐去批注', self.toggle_annotations_visible, object_name='ghostButton', tooltip='暂时隐藏或恢复显示个人批注 (M)'
        )
        row.addWidget(self.ann_vis_button)
        self.scale_down_button = _button('A-', lambda: self.adjust_scale(-0.08), object_name='ghostButton', tooltip='缩小阅读字号')
        self.scale_reset_button = _button(
            f'{round(self._get_scale() * 100)}%', self.reset_scale, object_name='ghostButton', tooltip='重置默认字号'
        )
        self.scale_up_button = _button('A+', lambda: self.adjust_scale(0.08), object_name='ghostButton', tooltip='放大阅读字号')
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
                lambda checked=False, key=stage, name=label, info=detail: self.reprocess_note(key, name, info)
            )
        self.reprocess_button.setMenu(menu)
        self.reprocess_button.hide()
        row.addWidget(self.reprocess_button)
        self.approve_button = _button('审核通过', self.approve)
        row.addWidget(self.approve_button)
        self.batch_button = QPushButton('导出')
        export_menu = QMenu(self.batch_button)
        self.pdf_button = export_menu.addAction('本讲 PDF…', self.export_pdf)
        self.export_button = export_menu.addAction('本讲 Markdown…', self.export_note)
        export_menu.addAction('选择课次与导出内容…', self.batch_export)
        export_menu.addSeparator()
        self.export_ann_check = export_menu.addAction('含批注')
        self.export_ann_check.setCheckable(True)
        self.export_ann_check.setChecked(self._get_include_annotations_export())
        self.export_ann_check.toggled.connect(self._set_include_annotations_export)
        self.batch_button.setMenu(export_menu)
        row.addWidget(self.batch_button)
        body.addWidget(reader_bar)

        self.reader = QWebEngineView()
        self.reader.loadFinished.connect(self.reader_loaded)
        bridge = QWebEngineScript()
        bridge.setName('windows-reader-bridge')
        bridge.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        bridge.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        bridge.setRunsOnSubFrames(False)
        bridge.setSourceCode(
            'window._icsMessages=[]; window.webkit={messageHandlers:{ics:{postMessage:function(m){window._icsMessages.push(m)}}}};'
        )
        self.reader.page().scripts().insert(bridge)
        self.reader.setUrl(QUrl.fromLocalFile(str((self.web_root / 'reader.html').resolve())))
        body.addWidget(self.reader, 1)

        self.approve_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self.pdf_button.setEnabled(False)
        self.area = reader_area
        return reader_area

    def eval_js(self, script: str, callback=None):
        page = self.reader.page()
        if callback is None:
            page.runJavaScript(script)
        else:
            page.runJavaScript(script, callback)

    def sync_preferences(self):
        if not self.reader_ready:
            return
        dark, accent, surface, scale = self._get_theme_params()
        self.reader.page().runJavaScript(
            reader_theme_script(dark=dark, accent=accent, surface=surface, scale=scale)
        )

    def toggle_toc(self):
        if self.reader_ready and self.note_payload is not None:
            self.reader.page().runJavaScript('ICSApp.toggleToc()')

    def toggle_annotations_summary(self):
        if self.reader_ready:
            anns = json.dumps(self.annotations, ensure_ascii=True)
            self.reader.page().runJavaScript(f'ICSApp.toggleAnnotationsSummary({anns}, {{course:"ALL"}})')

    def toggle_annotations_visible(self):
        if self.reader_ready and self.note_payload is not None:
            self.reader.page().runJavaScript('ICSApp.toggleAnnotationsVisible()')

    def adjust_scale(self, delta):
        scale = max(0.8, min(1.4, round(self._get_scale() + delta, 2)))
        self._set_scale(scale)
        self.scale_reset_button.setText(f'{round(scale * 100)}%')
        if self.reader_ready:
            self.reader.page().runJavaScript(f'ICSApp.setScale({scale:.2f})')

    def reset_scale(self):
        self._set_scale(1.0)
        self.scale_reset_button.setText('100%')
        if self.reader_ready:
            self.reader.page().runJavaScript('ICSApp.setScale(1.0)')

    def set_annotations(self, annotations: list):
        self.annotations = list(annotations or [])
        if self.reader_ready:
            self.reader.page().runJavaScript(f'ICSApp.setAnnotations({json.dumps(self.annotations, ensure_ascii=True)})')

    def reconcile_notes(self, notes: list):
        if self.note_payload and self.selected_note and self.selected_note.startswith('local:'):
            current = next((n for n in notes if n['id'] == self.selected_note), {})
            if current.get('review_version') != self.note_payload.get('review_version'):
                if current:
                    self.load_selected_note(self.selected_note)
            elif current.get('status') != 'awaiting_content_review':
                self.set_approve_state(False)
                self.reprocess_button.hide()

    def reader_loaded(self, ok):
        self.reader_ready = ok
        self.indexed_generation = None
        if not ok:
            self._status_message('无法加载笔记阅读器', 0)
            return
        self.sync_preferences()
        self.render_note()

    def render_note(self):
        if not self.reader_ready:
            return
        if self.note_payload is None:
            self.toc_button.setEnabled(False)
            self.reader.page().runJavaScript('ICSApp.clear()')
            return
        self.toc_button.setEnabled(True)
        payload = json.dumps(self.note_payload, ensure_ascii=True)
        position = self._get_reader_positions().value(self._get_position_prefix() + '/' + str(self.selected_note), '')
        try:
            position = json.loads(position) if position else None
        except (TypeError, ValueError):
            position = None
        if self.pending_annotation_request is not None:
            request = self.pending_annotation_request
            self.pending_annotation_request = None
        else:
            q = self._get_search_query()
            request = {'query': q} if q else None
        options = json.dumps({
            'readerID': self.selected_note,
            'relatedLookup': True,
            'position': position,
            'request': request,
            'allAnnotations': self.annotations,
        }, ensure_ascii=True)
        ids = self._get_neighbors(self.selected_note)
        notes = self._get_notes()
        neighbors = json.dumps(
            {
                direction: next((str(n.get('title') or n.get('date') or '') for n in notes if n.get('id') == ident), None)
                for direction, ident in ids.items()
            },
            ensure_ascii=True,
        )
        dark, accent, surface, scale = self._get_theme_params()
        self.reader.page().runJavaScript(
            reader_theme_script(dark=dark, accent=accent, surface=surface, scale=scale)
            + f'ICSApp.load({payload}, {options}); ICSApp.setNeighbors({neighbors})'
        )

    def poll_reader(self):
        if not self.reader_ready:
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
                        self._get_reader_positions().setValue(self._get_position_prefix() + '/' + ident, json.dumps(pos, ensure_ascii=True))
                elif message.get('type') == 'navigate':
                    ident = self._get_neighbors(self.selected_note).get(message.get('direction'))
                    if ident:
                        self._on_open_note_id(ident)
                elif message.get('type') == 'annotationUpsert':
                    item = message.get('item')
                    if isinstance(item, dict):
                        self.on_annotation_upsert(item)
                elif message.get('type') == 'annotationDelete':
                    aid = message.get('id')
                    if isinstance(aid, str) and aid:
                        self.on_annotation_delete(aid)
                elif message.get('type') == 'lookupRelated':
                    self.lookup_related(message)
                elif message.get('type') == 'openRelatedTarget':
                    self.open_related(message)
                elif message.get('type') == 'openAnnotationTarget':
                    self.on_open_annotation_target(message)
                elif message.get('type') == 'summaryViewChanged':
                    self.summary_button.setText('返回正文' if message.get('open') else '标记汇总')
                elif message.get('type') == 'annotationsVisibility':
                    self.ann_vis_button.setText('显示批注' if message.get('hidden') else '隐去批注')
                elif message.get('type') == 'exportAnnotationSummary':
                    self.on_export_annotation_summary(message)

        self.reader.page().runJavaScript('JSON.stringify(window._icsMessages ? window._icsMessages.splice(0) : [])', received)

    def lookup_related(self, message):
        source = self.selected_note
        if not source or message.get('sourceNoteId') != source:
            return
        generation = self._get_lookup_generation()
        request = json.dumps(message, ensure_ascii=True)

        def submit(rows):
            if source != self.selected_note or generation != self._get_lookup_generation():
                return
            payload = json.dumps(rows, ensure_ascii=True)
            self.reader.page().runJavaScript(f'void ICS.retrieval.respond({request}, {payload})')
            if isinstance(rows, list):
                self.indexed_generation = generation

        if message.get('annotationsOnly') or generation == self.indexed_generation:
            submit(None)
            return
        catalog = list(self._get_notes())
        self._call(
            lambda: self.controller.related_corpus(catalog),
            submit,
            error=False,
            on_error=lambda: submit(False),
        )

    def show_location(self, target, request):
        if target == self.selected_note:
            self.reader.page().runJavaScript(f'ICSApp.openLocation({json.dumps(request, ensure_ascii=True)})')
        else:
            self.pending_annotation_request = request
            self._on_open_note_id(target)

    def open_related(self, message):
        ident = str(message.get('noteId') or '')
        if ident.startswith('mac-local:'):
            ident = 'data:' + ident.split(':', 1)[1]
        if not any(row['id'] == ident for row in self._get_notes()):
            self._status_message('该段落的原笔记不在本机，仍可查看引用摘录', 5000)
            return
        if self.related_return is None:
            self.related_return = (self.selected_note, message.get('returnPosition'))
            self.return_button.show()
        self.reader.page().runJavaScript('ICSApp.closeAnnotationsSummary()')
        self.show_location(ident, {'query': message.get('anchor'), 'heading': message.get('heading')})

    def return_from_related(self):
        if self.related_return:
            ident, pos = self.related_return
            self.related_return = None
            self.return_button.hide()
            if any(row['id'] == ident for row in self._get_notes()):
                self.show_location(ident, {'position': pos})

    def on_annotation_upsert(self, item: dict):
        aid = item.get('id')
        if aid:
            self.annotations = [a for a in self.annotations if a.get('id') != aid] + [item]
        fn = getattr(self.controller, 'upsert_annotation', None)
        if callable(fn):
            def synced(saved):
                if isinstance(saved, dict) and saved.get('id'):
                    self.annotations = [a for a in self.annotations if a.get('id') != saved['id']] + [saved]

            def rollback():
                list_anns = getattr(self.controller, 'list_annotations', None)
                if callable(list_anns):
                    self.annotations = list(list_anns() or [])
                    if self.reader_ready:
                        self.reader.page().runJavaScript(f'ICSApp.setAnnotations({json.dumps(self.annotations, ensure_ascii=True)})')

            self._call(lambda payload=dict(item): fn(payload), synced, error=True, on_error=rollback)

    def on_annotation_delete(self, ann_id: str):
        self.annotations = [a for a in self.annotations if a.get('id') != ann_id]
        fn = getattr(self.controller, 'delete_annotation', None)
        if callable(fn):
            self._call(lambda ident=ann_id: fn(ident), error=False)

    def on_open_annotation_target(self, message: dict):
        lkey = str(message.get('lectureKey') or '')
        nid = str(message.get('noteId') or '')
        notes = self._get_notes()
        target = None
        if nid:
            target = next((n for n in notes if n.get('id') == nid), None)
        if target is None and lkey:
            target = next((n for n in notes if n.get('id') == f'data:{lkey}' or str(n.get('sub_id') or '') == lkey), None)
        if not target:
            self._status_message('未在本机笔记库中找到对应课次', 5000)
            return
        req = {
            'annotationId': message.get('annotationId') or '',
            'heading': message.get('heading') or '',
            'query': message.get('quote') or '',
        }
        if self.selected_note == target['id'] and self.reader_ready:
            self.reader.page().runJavaScript(
                f'ICSApp.closeAnnotationsSummary(); ICSApp.openLocation({json.dumps(req, ensure_ascii=True)})'
            )
        else:
            self.pending_annotation_request = req
            self._on_open_note_id(target['id'])

    def on_export_annotation_summary(self, message: dict):
        fmt = message.get('format') or 'markdown'
        title = str(message.get('title') or '课程标记与疑点汇总')
        items = message.get('items') if isinstance(message.get('items'), list) else list(self.annotations)
        if not items:
            return
        if fmt == 'pdf':
            if self.batch:
                QMessageBox.information(self._parent, '导出清单', '已有导出正在进行。')
                return
            path, _ = QFileDialog.getSaveFileName(self._parent, '导出标记汇总 PDF', f'{title}.pdf', 'PDF (*.pdf)')
            if path:
                self.start_export([({'id': '__summary__'}, path)], 'SummaryPDF', summary_print=(items, title))
        else:
            path, _ = QFileDialog.getSaveFileName(self._parent, '导出标记汇总 Markdown', f'{title}.md', 'Markdown (*.md)')
            if path:
                from scripts.local_history.annotations import render_summary_markdown
                Path(path).write_text(render_summary_markdown(items, title=title), encoding='utf-8')
                self._status_message('已导出标记汇总 Markdown', 5000)

    def set_approve_state(self, can_approve: bool):
        can_approve = can_approve and not self._reprocessing
        self.approve_button.setEnabled(can_approve)
        self.approve_button.setObjectName('primary' if can_approve else '')
        self.approve_button.style().unpolish(self.approve_button)
        self.approve_button.style().polish(self.approve_button)

    def load_selected_note(self, note_id):
        if callable(self._on_clear_pending_open_note):
            self._on_clear_pending_open_note()
        self.selected_note = note_id
        self._get_reader_positions().setValue(self._get_position_prefix() + '/last_note', note_id)
        self.note_payload = None
        self.render_note()
        self.export_button.setEnabled(False)
        self.pdf_button.setEnabled(False)
        self.set_approve_state(False)
        self.reprocess_button.hide()

        def loaded(payload):
            if self.selected_note == note_id:
                self.note_payload = payload
                self.render_note()
                self.export_button.setEnabled(True)
                self.pdf_button.setEnabled(True)
                self.update_review_actions()

        self._call(lambda: getattr(self.controller, 'display_note', self.controller.read_note)(note_id), loaded)

    def update_review_actions(self):
        payload = self.note_payload or {}
        self.approve_button.setText('审核原文' if payload.get('handout_edition') else '审核通过')
        self.set_approve_state(payload.get('status') == 'awaiting_content_review' and bool(payload.get('publishable')))
        self.reprocess_button.setVisible(bool(payload.get('can_reprocess')))
        self.reprocess_button.setEnabled(not self._reprocessing)
        self.reprocess_button.setText('处理中…' if self._reprocessing else '重新处理')

    def reprocess_note(self, stage, label, detail):
        note_id = self.selected_note
        version = (self.note_payload or {}).get('review_version')
        if not version or self._reprocessing:
            return
        if QMessageBox.question(
            self._parent,
            label,
            detail + '\n使用设置中的 AI 服务，可能产生费用。成功后替换本机笔记，仍需人工审核。',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        self._reprocessing = True
        self.update_review_actions()
        self._status_message('正在' + label + '…', 0)

        def finished(success):
            self._reprocessing = False
            self.update_review_actions()
            self._status_message('本机笔记已更新，请重新审核' if success else '处理未完成', 5000)
            if self.selected_note == note_id:
                self.load_selected_note(note_id)
            self._on_refresh_notes()

        self._call(
            lambda: self.controller.reprocess(note_id, stage, version),
            lambda _: finished(True),
            on_error=lambda: finished(False),
        )

    def approve(self):
        if (self.note_payload or {}).get('handout_edition'):
            def original(note):
                self.note_payload = note
                self.render_note()
                self.update_review_actions()
            note_id = self.selected_note
            self._call(lambda: self.controller.read_note(note_id),
                       lambda note: original(note) if self.selected_note == note_id else None)
            return
        note_id = self.selected_note
        version = (self.note_payload or {}).get('review_version')
        if note_id and QMessageBox.question(self._parent, '审核通过', '确认已阅读并审核这份笔记？') == QMessageBox.StandardButton.Yes:
            self.set_approve_state(False)
            self._call(
                lambda: self.controller.approve(note_id, version),
                lambda _: self._on_refresh_notes(),
                on_error=self.update_review_actions,
            )

    def export_note(self):
        note_id = self.selected_note
        if not note_id:
            return
        path, _ = QFileDialog.getSaveFileName(self._parent, '导出 Markdown', '笔记.md', 'Markdown (*.md)')
        if path:
            inc = self._get_include_annotations_export()

            def do_export():
                try:
                    return self.controller.export_markdown(note_id, path, include_annotations=inc)
                except TypeError:
                    return self.controller.export_markdown(note_id, path)

            self._call(do_export, lambda _: self._status_message('已导出 Markdown', 5000))

    def batch_export(self):
        notes = self._get_notes()
        dark, accent, surface, _scale = self._get_theme_params()
        dialog = QDialog(self._parent)
        dialog.setWindowTitle('批量导出')
        dialog.resize(660, 540)
        apply_window_chrome(dialog, dark=dark, accent=accent, surface=surface)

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
        term.addItems(['全部学期'] + sorted({str(n.get('term_label')) for n in notes if n.get('term_label')}, reverse=True))
        def update_courses():
            selected_term = term.currentText() if term.currentIndex() else ''
            titles = {n['course_title'] for n in notes if n.get('course_title')
                      and (not selected_term or selected_term == n.get('term_label'))}
            course.clear()
            course.addItems(['全部课程'] + sorted(titles, key=lambda t: (self._parent.course_rank(selected_term, t), t)))
        update_courses()
        kind.addItems(['Markdown', 'PDF', '合并 PDF'])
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
            ordered = sorted(notes, key=lambda n: self._parent.course_rank(
                term.currentText(), n.get('course_title'))) if term.currentIndex() else notes
            for note in ordered:
                if term.currentIndex() and note.get('term_label') != term.currentText():
                    continue
                if course.currentIndex() and note.get('course_title') != course.currentText():
                    continue
                item = QListWidgetItem(' · '.join(str(note.get(k) or '') for k in ('date', 'course_title', 'title')))
                item.setData(Qt.ItemDataRole.UserRole, note)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked)
                listing.addItem(item)

        term.currentIndexChanged.connect(update_courses)
        term.currentIndexChanged.connect(fill)
        course.currentIndexChanged.connect(fill)
        fill()

        select_row = QHBoxLayout()
        select_row.setSpacing(8)
        select_row.addWidget(_button('全选', lambda: [listing.item(i).setCheckState(Qt.CheckState.Checked) for i in range(listing.count())]))
        select_row.addWidget(_button('取消全选', lambda: [listing.item(i).setCheckState(Qt.CheckState.Unchecked) for i in range(listing.count())]))
        include_ann = QCheckBox('批注')
        handouts = QCheckBox('讲义补充')
        images = QCheckBox('配图')
        transcript = QCheckBox('课堂转录')
        handouts.setChecked(True)
        images.setChecked(True)
        for option in (handouts, images, transcript):
            select_row.addWidget(option)
        include_ann.setChecked(self._get_include_annotations_export())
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
        save_btn = _button('导出…', dialog.accept, primary=True)
        actions.addWidget(cancel_btn)
        actions.addWidget(save_btn)
        outer.addWidget(footer)

        if not dialog.exec():
            return
        rows = [
            listing.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(listing.count())
            if listing.item(i).checkState() == Qt.CheckState.Checked
        ]
        if not rows:
            return
        if self.batch is not None:
            QMessageBox.information(self._parent, '批量导出', '已有导出正在进行。')
            return
        merge = None
        if kind.currentIndex() == 2:
            path, _ = QFileDialog.getSaveFileName(self._parent, '合并 PDF', '课程笔记.pdf', 'PDF (*.pdf)')
            if not path:
                return
            temp = TemporaryDirectory(prefix='icn-pdf-')
            merge = (temp, path)
            directory = temp.name
        else:
            directory = QFileDialog.getExistingDirectory(self._parent, '选择导出目录')
            if not directory:
                return
        used = set()
        suffix = '.md' if kind.currentIndex() == 0 else '.pdf'
        entries = [(n, str(unique_path(directory, n, suffix, used))) for n in rows]
        options = dict(handouts=handouts.isChecked(), images=images.isChecked(), transcript=transcript.isChecked())
        self.start_export(entries, 'PDF' if merge else kind.currentText(), include_annotations=include_ann.isChecked(),
                          options=options, merge=merge)

    def start_export(self, entries, kind, *, include_annotations=None, summary_print=None, options=None, merge=None):
        if self.batch is not None:
            return
        inc = self._get_include_annotations_export() if include_annotations is None else bool(include_annotations)
        self.batch = {
            'entries': entries,
            'index': 0,
            'errors': [],
            'kind': kind,
            'view': None,
            'include_annotations': inc,
            'summary_print': summary_print,
            'options': options or {},
            'merge': merge,
        }
        if kind in ('PDF', 'SummaryPDF'):
            self.pdf_button.setEnabled(False)
            view = QWebEngineView(self._parent)
            view.page().pdfPrintingFinished.connect(self._batch_pdf_done)
            bridge = QWebEngineScript()
            bridge.setName('windows-print-bridge')
            bridge.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
            bridge.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
            bridge.setRunsOnSubFrames(False)
            bridge.setSourceCode(
                'window._printReady=false; window.webkit={messageHandlers:{ics:{postMessage:function(m){if(m.type==="printReady") window._printReady=true}}}};'
            )
            view.page().scripts().insert(bridge)
            self.batch['view'] = view
            view.loadFinished.connect(self._batch_pdf_ready)
            view.setUrl(QUrl.fromLocalFile(str((self.web_root / 'reader.html').resolve())))
        else:
            self._batch_next()

    def _batch_pdf_ready(self, ok):
        if not self.batch:
            return
        if not ok:
            self.batch['errors'].extend(path for _, path in self.batch['entries'])
            self._batch_finish()
            return
        self._batch_next()

    def _batch_next(self):
        batch = self.batch
        if not batch:
            return
        if batch['index'] >= len(batch['entries']):
            self._batch_finish()
            return
        note, path = batch['entries'][batch['index']]
        self._status_message(f"正在导出 {batch['index'] + 1}/{len(batch['entries'])}…", 0)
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
                return self.controller.export_markdown(note['id'], path, include_annotations=inc, **batch['options'])

            self._call(run_md, done, error=False, on_error=failed)
        elif batch['kind'] == 'SummaryPDF':
            items, title = batch['summary_print']
            items_js = json.dumps(items, ensure_ascii=True)
            title_js = json.dumps(title, ensure_ascii=True)
            batch['view'].page().runJavaScript(
                f'window._printReady=false; ICSApp.loadAnnotationsSummaryForPrint({items_js}, {title_js})'
            )
            self.wait_batch_print(batch, path, 0)
        else:
            def loaded(payload):
                if self.batch is not batch:
                    return
                from scripts.local_history.annotations import canonical_lecture_key
                inc = batch['include_annotations']
                lkey = canonical_lecture_key(sub_id=(payload or {}).get('sub_id'), note_id=note['id'])
                anns = [a for a in self.annotations if a.get('lecture_key') == lkey] if inc else []
                data = json.dumps(payload, ensure_ascii=True)
                opts = json.dumps({'print': True, 'transcript': batch['options'].get('transcript', False), 'includeAnnotations': inc, 'annotations': anns}, ensure_ascii=True)
                batch['view'].page().runJavaScript(f'window._printReady=false; ICSApp.load({data}, {opts})')
                self.wait_batch_print(batch, path, 0)

            def failed():
                batch['errors'].append(path)
                batch['index'] += 1
                self._batch_next()

            self._call(lambda: export_payload(self.controller, note['id'], **batch['options']), loaded, error=False, on_error=failed)

    def wait_batch_print(self, batch, path, attempt):
        if self.batch is not batch:
            return

        def ready(value):
            if self.batch is not batch:
                return
            if value:
                layout = QPageLayout(
                    QPageSize(QPageSize.PageSizeId.A4),
                    QPageLayout.Orientation.Portrait,
                    QMarginsF(14, 16, 14, 16),
                    QPageLayout.Unit.Millimeter,
                )
                batch['view'].page().printToPdf(path, layout)
            elif attempt >= 100:
                batch['errors'].append(path + '（排版超时）')
                batch['index'] += 1
                self._batch_next()
            else:
                QTimer.singleShot(100, lambda: self.wait_batch_print(batch, path, attempt + 1))

        batch['view'].page().runJavaScript('window._printReady === true', ready)

    def _batch_pdf_done(self, path, ok):
        if not self.batch:
            return
        if not ok:
            self.batch['errors'].append(path)
        self.batch['index'] += 1
        self._batch_next()

    def _batch_finish(self):
        batch = self.batch
        self.batch = None
        if batch['view']:
            batch['view'].deleteLater()
        self.pdf_button.setEnabled(self.note_payload is not None)
        count = len(batch['entries'])
        errors = batch['errors']
        if batch['merge']:
            temp, path = batch['merge']
            if errors:
                temp.cleanup()
                QMessageBox.warning(self._parent, '合并失败', '部分课次导出失败，未生成合并文件。')
                return

            def merge():
                try:
                    merge_pdf(batch['entries'], path)
                finally:
                    temp.cleanup()
            self._call(merge, lambda _: self._status_message(f'已合并 {count} 讲。', 5000))
            return
        QMessageBox.information(
            self._parent,
            '批量导出',
            f'已导出 {count - len(errors)}/{count} 份。' + ('\n未完成：\n' + '\n'.join(errors) if errors else ''),
        )

    def export_pdf(self):
        if not self.note_payload or self.batch:
            return
        path, _ = QFileDialog.getSaveFileName(self._parent, '导出 PDF', '笔记.pdf', 'PDF (*.pdf)')
        if path:
            self.start_export([({'id': self.selected_note}, path)], 'PDF')

"""Notes library sidebar, course tree ordering, and search controller."""
from __future__ import annotations

import json
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QComboBox, QLineEdit, QStyleFactory, QTreeWidgetItem, QTreeWidgetItemIterator, QVBoxLayout, QWidget

from windows_app.note_features import lecture_label, search_notes
from windows_app.sidebar import AccountFooter, CourseTree
from windows_app.ui_widgets import _label, _swatch_icon


class NotesSidebar:
    def __init__(
        self,
        *,
        controller,
        parent,
        call_async,
        status_message,
        reader_positions,
        position_prefix,
        open_settings,
        get_selected_note,
        is_reader_ready,
        eval_reader_js,
        on_annotations_loaded,
        on_notes_synced,
        on_note_selected,
        on_focus_notes_tab,
    ):
        self.controller = controller
        self._parent = parent
        self._call = call_async
        self._status_message = status_message
        self._get_reader_positions = reader_positions if callable(reader_positions) else (lambda: reader_positions)
        self._get_position_prefix = position_prefix if callable(position_prefix) else (lambda: position_prefix)
        self._open_settings = open_settings
        self._get_selected_note = get_selected_note
        self._is_reader_ready = is_reader_ready
        self._eval_reader_js = eval_reader_js
        self._on_annotations_loaded = on_annotations_loaded
        self._on_notes_synced = on_notes_synced
        self._on_note_selected = on_note_selected
        self._on_focus_notes_tab = on_focus_notes_tab

        self.notes = []
        self.lookup_generation = 0
        self.search_generation = 0
        self.search_matches = None
        self.notes_generation = 0
        self.notes_in_flight = False
        self.notes_refresh_queued = False
        self.last_filled_term = None
        self.pending_open_note = None

        self.widget = None
        self.terms = None
        self.search = None
        self.note_tree = None
        self.account = None

        self.search_timer = QTimer(parent)
        self.search_timer.setSingleShot(True)
        self.search_timer.timeout.connect(self.search_notes)

    def build_widget(self):
        self.widget = QWidget()
        self.widget.setObjectName('sidebar')
        panel = QVBoxLayout(self.widget)
        panel.setContentsMargins(14, 14, 14, 14)
        panel.setSpacing(10)
        panel.addWidget(_label('iCourseNotes', 'section'))
        self.terms = QComboBox()
        self.terms.currentTextChanged.connect(self.fill_notes)
        panel.addWidget(self.terms)
        self.search = QLineEdit()
        self.search.setPlaceholderText('搜索笔记、课程或日期')
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.queue_search)
        panel.addWidget(self.search)
        self.note_tree = CourseTree()
        self.note_tree.reordered.connect(self.save_course_order)
        # Windows 11 draws an accent stripe on every selected branch level.
        if sys.platform == 'win32':
            tree_style = QStyleFactory.create('Fusion')
            tree_style.setParent(self.note_tree)
            self.note_tree.setStyle(tree_style)
        self.note_tree.setHeaderHidden(True)
        self.note_tree.setIndentation(14)
        self.note_tree.setAnimated(True)
        self.note_tree.setExpandsOnDoubleClick(False)
        self.note_tree.itemClicked.connect(self.toggle_course)
        self.note_tree.itemSelectionChanged.connect(self.select_note)
        panel.addWidget(self.note_tree, 1)
        self.account = AccountFooter(self._open_settings)
        panel.addWidget(self.account)
        return self.widget

    def toggle_course(self, item, column):
        if item.childCount():
            item.setExpanded(not item.isExpanded())

    def focus_search(self):
        self._on_focus_notes_tab()
        self.search.setFocus()
        self.search.selectAll()

    def refresh_notes(self):
        self.notes_generation += 1
        if self.notes_in_flight:
            self.notes_refresh_queued = True
            return
        self._start_notes_refresh()

    def _start_notes_refresh(self):
        self.notes_in_flight = True
        self.notes_refresh_queued = False
        generation = self.notes_generation

        def fetch_all():
            notes = self.controller.list_notes()
            list_anns = getattr(self.controller, 'list_annotations', None)
            anns = list_anns() if callable(list_anns) else []
            return notes, anns

        def done(bundle):
            notes, anns = bundle
            self.notes_in_flight = False
            stale = generation != self.notes_generation
            queued = self.notes_refresh_queued
            if not stale:
                self._on_annotations_loaded(list(anns or []))
                self.notes_loaded(notes, generation=generation)
            if queued or stale:
                self._start_notes_refresh()

        def failed():
            self.notes_in_flight = False
            stale = generation != self.notes_generation
            queued = self.notes_refresh_queued
            if queued or stale:
                self._start_notes_refresh()

        self._call(fetch_all, done, on_error=failed)

    def notes_loaded(self, notes, *, generation=None):
        if generation is not None and generation != self.notes_generation:
            return
        self.notes = notes or []
        self.lookup_generation += 1
        previous = self.terms.currentText()
        terms = list(dict.fromkeys(
            note.get('term_label') for note in self.notes
            if note.get('term_label') and note.get('source') != 'local'
        ))
        self.terms.blockSignals(True)
        self.terms.clear()
        self.terms.addItems(terms or ['全部学期'])
        if previous in terms:
            self.terms.setCurrentText(previous)
        self.terms.blockSignals(False)
        self.fill_notes()
        self._on_notes_synced(self.notes)
        if self.search.text().strip():
            self.queue_search()
        if self.pending_open_note and any(n.get('id') == self.pending_open_note for n in self.notes):
            target_id = self.pending_open_note
            self.pending_open_note = None
            self.open_note_id(target_id)
        else:
            if self.pending_open_note and not self.notes_refresh_queued:
                self.pending_open_note = None
            if self._get_selected_note() is None:
                last = self._get_reader_positions().value(self._get_position_prefix() + '/last_note', '')
                if last and any(n.get('id') == last for n in self.notes):
                    self.open_note_id(last)

    def _course_order_key(self):
        return self._get_position_prefix() + '/course_order/' + self.terms.currentText()

    def save_course_order(self, order):
        self._get_reader_positions().setValue(self._course_order_key(), order)
        self.fill_notes()

    def fill_notes(self):
        query = self.search.text().strip().casefold()
        current_term = self.terms.currentText()
        same_term = current_term == self.last_filled_term
        self.last_filled_term = current_term
        selected = self._get_selected_note()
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
        saved = self._get_reader_positions().value(self._course_order_key(), [], type=list) if not query else []
        ranks = {key: i for i, key in enumerate(saved)}

        def rank(note):
            if note.get('source') == 'local' or note.get('control'):
                return -1
            return ranks.get(str(note.get('course_title') or '其他课程'), len(ranks))

        for note in sorted(self.notes, key=rank) if ranks else self.notes:
            course = str(note.get('course_title') or '其他课程')
            title = lecture_label(note)
            if query and (self.search_matches is None or note.get('id') not in self.search_matches):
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
            excerpt = self.search_matches.get(note.get('id'), '') if query and self.search_matches is not None else ''
            badge = ''
            if local:
                status = note.get('status')
                badge = {'awaiting_content_review': '待审核', 'awaiting_publication': '待推送', 'complete': '已完成'}.get(status, '')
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

    def queue_search(self):
        self.search_generation += 1
        self.search_matches = None
        self.fill_notes()
        if self.search.text().strip():
            self._status_message('正在搜索笔记正文与转录…', 0)
            self.search_timer.start(220)
        else:
            self.search_timer.stop()
            self._status_message(None, 0)

    def search_notes(self):
        generation, query, rows = self.search_generation, self.search.text().strip(), list(self.notes)

        def done(result):
            if generation != self.search_generation:
                return
            matches, omitted = result
            self.search_matches = dict(matches)
            self.fill_notes()
            if self._is_reader_ready():
                def accept(raw):
                    if generation != self.search_generation:
                        return
                    suggestions = json.loads(raw or '[]')
                    combined = dict(matches)
                    for hit in suggestions:
                        combined.setdefault(hit['id'], '相关概念 · ' + hit['excerpt'])
                    if len(combined) > len(matches):
                        self.search_matches = combined
                        self.fill_notes()
                    self._status_message(
                        f'找到 {len(combined)} 条' + (f' · {omitted} 条无法读取' if omitted else ''), 8000
                    )

                def suggest(corpus):
                    if generation == self.search_generation:
                        self._eval_reader_js(
                            f'JSON.stringify(ICS.retrieval.conceptMatches({json.dumps(query)}, {json.dumps(corpus)}))',
                            accept,
                        )

                def expand(enabled):
                    if generation != self.search_generation:
                        return
                    if not enabled:
                        accept('[]')
                        return
                    self._call(
                        lambda: self.controller.related_corpus(rows),
                        suggest,
                        error=False,
                        on_error=lambda: accept('[]'),
                    )

                self._eval_reader_js(f'ICS.retrieval.mayExpand({json.dumps(query)})', expand)
                return
            self._status_message(f'找到 {len(matches)} 条' + (f' · {omitted} 条无法读取' if omitted else ''), 8000)

        self._call(lambda: search_notes(self.controller, rows, query), done)

    def neighbors(self, selected_note: str | None):
        note = next((n for n in self.notes if n.get('id') == selected_note), None)
        if not note:
            return {'previous': None, 'next': None}
        # Match by course ID when available, retaining term boundaries.
        rows = [
            n for n in self.notes
            if (n.get('course_id') or n.get('course_title')) == (note.get('course_id') or note.get('course_title'))
            and n.get('term_label') == note.get('term_label')
        ]
        rows.sort(key=lambda n: (n.get('date') or '', n.get('title') or '', n.get('id') or ''))
        index = next((i for i, n in enumerate(rows) if n.get('id') == selected_note), -1)
        return {
            'previous': rows[index - 1]['id'] if index > 0 else None,
            'next': rows[index + 1]['id'] if 0 <= index < len(rows) - 1 else None,
        }

    def open_note_id(self, note_id):
        self.pending_open_note = None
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
            note = next((n for n in self.notes if n.get('id') == note_id), None)
            if not note or not adjust_filters:
                return
            self.search.clear()
            term = self.terms.findText(note.get('term_label') or '')
            if term >= 0:
                self.terms.setCurrentIndex(term)
            self.fill_notes()

    def select_note(self):
        items = self.note_tree.selectedItems()
        note_id = items[0].data(0, Qt.ItemDataRole.UserRole) if items else None
        if not note_id:
            return
        self._on_note_selected(note_id)

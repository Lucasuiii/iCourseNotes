"""Editable three-layer summary prompt preferences for the Windows setup window."""
from __future__ import annotations

from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QFrame, QInputDialog, QMenu, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)

from src.ai.summary_prompts import MAX_USER_PROMPT_CHARS


ALL_TERMS = '全部学期'


def _norm(text: str) -> str:
    return (text or '').replace('\r\n', '\n').strip()


def _label(text: str, obj_name: str | None = None) -> QLabel:
    w = QLabel(text)
    w.setTextFormat(Qt.TextFormat.PlainText)
    w.setWordWrap(True)
    if obj_name:
        w.setObjectName(obj_name)
    return w


class SummaryPromptsPanel(QWidget):
    """Manage named note styles and per-course instructions."""

    def __init__(self, parent=None, *, notes=None):
        super().__init__(parent)
        self._notes = list(notes or [])
        self._snapshot: dict = {}
        self._profiles: list[dict] = []
        self._saved_courses: dict[str, dict] = {}
        self._draft_courses: dict[str, dict] = {}
        self._updating = False
        self._course_options: list[dict] = []
        self._filtered_courses: list[dict] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)

        # Colored system-contract assurance banner (never exposes internal contract text)
        banner = QFrame()
        banner.setObjectName('promptBanner')
        banner_layout = QVBoxLayout(banner)
        banner_layout.setContentsMargins(16, 13, 16, 13)
        banner_layout.setSpacing(4)
        banner_layout.addWidget(_label(
            '笔记风格在这台电脑的各个工作区共用',
            'promptBannerTitle',
        ))
        banner_layout.addWidget(_label(
            '单课要求优先。保存后用于新摘要，不改变已有笔记。',
            'muted',
        ))
        root.addWidget(banner)

        # Card 1: Personal Profile
        profile_card = QFrame()
        profile_card.setObjectName('card')
        p_layout = QVBoxLayout(profile_card)
        p_layout.setContentsMargins(18, 16, 18, 16)
        p_layout.setSpacing(10)

        p_head = QHBoxLayout()
        p_head.setSpacing(8)
        p_head.addWidget(_label('全局笔记风格', 'cardTitle'))
        self.style_combo = QComboBox()
        self.style_combo.setMinimumWidth(140)
        self.style_combo.currentIndexChanged.connect(self._show_style)
        p_head.addWidget(self.style_combo, 1)
        new = QPushButton('新建…')
        new.clicked.connect(lambda: self._name_style('new'))
        p_head.addWidget(new)
        more = QPushButton('管理')
        menu = QMenu(more)
        menu.addAction('复制当前风格…').triggered.connect(lambda: self._name_style('copy'))
        self.rename_action = menu.addAction('重命名…')
        self.rename_action.triggered.connect(lambda: self._name_style('rename'))
        self.delete_action = menu.addAction('删除风格…')
        self.delete_action.triggered.connect(self._delete_style)
        more.setMenu(menu)
        p_head.addWidget(more)
        p_layout.addLayout(p_head)

        self.profile_edit = QPlainTextEdit()
        self.profile_edit.setPlaceholderText(
            '写下你的个人偏好，例如：每节先给 3 条核心结论、用通俗语言拆解推导、保留英文专业术语…'
        )
        self.profile_edit.setMinimumHeight(130)
        self.profile_edit.textChanged.connect(self._on_profile_changed)
        p_layout.addWidget(self.profile_edit)

        p_foot = QHBoxLayout()
        self.style_hint = _label('', 'faint')
        p_foot.addWidget(self.style_hint, 1)
        self.profile_counter = _label(f'0 / {MAX_USER_PROMPT_CHARS}', 'faint')
        self.profile_counter.setWordWrap(False)
        p_foot.addWidget(self.profile_counter)
        p_layout.addLayout(p_foot)
        root.addWidget(profile_card)

        # Card 2: Per-course Instructions
        course_card = QFrame()
        course_card.setObjectName('card')
        c_layout = QVBoxLayout(course_card)
        c_layout.setContentsMargins(18, 16, 18, 16)
        c_layout.setSpacing(10)

        c_head = QHBoxLayout()
        c_head.addWidget(_label('单门课程要求', 'cardTitle'))
        c_head.addStretch()
        self.configured_label = _label('已配置 0 门', 'faint')
        self.configured_label.setWordWrap(False)
        c_head.addWidget(self.configured_label)
        c_layout.addLayout(c_head)

        c_layout.addWidget(_label('当某门课的专属要求与全局风格冲突时，优先按本栏要求整理。', 'muted'))

        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        self.term_combo = QComboBox()
        self.term_combo.currentIndexChanged.connect(self._apply_course_filters)
        filter_row.addWidget(self.term_combo)

        self.course_search = QLineEdit()
        self.course_search.setPlaceholderText('按课程名或 ID 查找')
        self.course_search.setClearButtonEnabled(True)
        self.course_search.textChanged.connect(self._apply_course_filters)
        filter_row.addWidget(self.course_search, 1)
        c_layout.addLayout(filter_row)

        pick_row = QHBoxLayout()
        pick_row.setSpacing(8)
        self.course_combo = QComboBox()
        self.course_combo.currentIndexChanged.connect(self._on_course_selected)
        pick_row.addWidget(self.course_combo, 1)
        self.clear_course_button = QPushButton('清空本课要求')
        self.clear_course_button.clicked.connect(self._clear_current_course)
        pick_row.addWidget(self.clear_course_button)
        c_layout.addLayout(pick_row)

        self.empty_course_hint = _label('', 'muted')
        self.empty_course_hint.hide()
        c_layout.addWidget(self.empty_course_hint)

        self.course_edit = QPlainTextEdit()
        self.course_edit.setPlaceholderText(
            '留空则完全沿用上方全局风格。例如：所有定理附反例、保留英文术语…'
        )
        self.course_edit.setMinimumHeight(92)
        self.course_edit.textChanged.connect(self._on_course_changed)
        c_layout.addWidget(self.course_edit)

        c_foot = QHBoxLayout()
        c_foot.addWidget(_label('保存后，可在笔记页点击「重新处理 → 重新生成摘要…」按新要求重跑。', 'faint'), 1)
        self.course_counter = _label(f'0 / {MAX_USER_PROMPT_CHARS}', 'faint')
        self.course_counter.setWordWrap(False)
        c_foot.addWidget(self.course_counter)
        c_layout.addLayout(c_foot)
        root.addWidget(course_card)

    def set_notes(self, notes):
        self._notes = list(notes or [])
        self._rebuild_courses(preserve_term=True)

    def load(self, snapshot: dict):
        self._snapshot = dict(snapshot or {})
        self._profiles = [dict(item) for item in self._snapshot.get('profiles', [])]
        raw_courses = self._snapshot.get('course_instructions') or {}
        self._saved_courses = {
            str(cid): {
                'course_title': str(entry.get('course_title') or ''),
                'term_label': str(entry.get('term_label') or ''),
                'instructions': _norm(str(entry.get('instructions') or '')),
            }
            for cid, entry in raw_courses.items()
            if isinstance(entry, dict) and _norm(str(entry.get('instructions') or ''))
        }
        self._draft_courses = {cid: dict(val) for cid, val in self._saved_courses.items()}

        self._refresh_styles(self._snapshot.get('active_profile', 'default'))
        self._rebuild_courses(preserve_term=False)

    def _current_style(self):
        key = self.style_combo.currentData()
        return next((item for item in self._profiles if item['id'] == key), None)

    def _refresh_styles(self, active):
        self.style_combo.blockSignals(True)
        self.style_combo.clear()
        self.style_combo.addItem('默认笔记', 'default')
        for item in self._profiles:
            self.style_combo.addItem(item['name'], item['id'])
        self.style_combo.setCurrentIndex(max(0, self.style_combo.findData(active)))
        self.style_combo.blockSignals(False)
        self._show_style()

    def _show_style(self):
        item = self._current_style()
        self.rename_action.setEnabled(item is not None)
        self.delete_action.setEnabled(item is not None)
        self.profile_edit.setReadOnly(item is None)
        text = item['content'] if item else self._snapshot.get('default_profile', '')
        self.profile_edit.blockSignals(True)
        self.profile_edit.setPlainText(text)
        self.profile_edit.blockSignals(False)
        self.style_hint.setText('切换风格会保留草稿。' if item else '默认笔记为只读，可在「管理」中复制后编辑。')
        self.profile_counter.setVisible(item is not None)
        self._on_profile_changed()

    def _name_style(self, action):
        current = self._current_style()
        rename = action == 'rename'
        title = '重命名风格' if rename else '新建风格'
        name = current['name'] if rename else ''
        while True:
            name, ok = QInputDialog.getText(self, title, '风格名称', text=name)
            if not ok:
                return
            name = name.strip()
            if not name.isprintable() or not 1 <= len(name) <= 32:
                QMessageBox.warning(self, title, '请填写 1–32 个可见字符。')
            elif name == '默认笔记' or any(item['name'].casefold() == name.casefold()
                                         and not (rename and item is current) for item in self._profiles):
                QMessageBox.warning(self, title, '这个名称已被使用。')
            else:
                break
        if rename:
            current['name'] = name
        else:
            text = self.profile_edit.toPlainText() if action == 'copy' else ''
            current = {'id': uuid4().hex, 'name': name, 'content': text}
            self._profiles.append(current)
        self._refresh_styles(current['id'])
        self.profile_edit.setFocus()

    def _delete_style(self):
        item = self._current_style()
        if item and QMessageBox.question(self, '删除风格', f"删除「{item['name']}」并切回默认笔记？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel) == QMessageBox.StandardButton.Yes:
            self._profiles.remove(item)
            self._refresh_styles('default')

    def _on_profile_changed(self):
        item = self._current_style()
        if item is not None:
            item['content'] = self.profile_edit.toPlainText()
            count = len(_norm(item['content']))
            self.profile_counter.setText(f'{count} / {MAX_USER_PROMPT_CHARS}')

    def _rebuild_courses(self, *, preserve_term: bool):
        course_map: dict[str, dict] = {}
        ordered_terms: list[str] = []

        def record_term(term_label: str):
            if term_label and term_label != '其他' and term_label not in ordered_terms:
                ordered_terms.append(term_label)

        for row in self._notes:
            cid = str(row.get('course_id') or '').strip()
            if not cid:
                continue
            title = str(row.get('course_title') or '').strip()
            term = str(row.get('term_label') or '').strip()
            if term == '其他':
                term = ''
            record_term(term)
            existing = course_map.get(cid)
            if existing is None:
                course_map[cid] = {'id': cid, 'title': title or f'课程 {cid}', 'term': term}
            else:
                if title:
                    existing['title'] = title
                if not existing['term'] and term:
                    existing['term'] = term

        for cid, entry in self._draft_courses.items():
            title = str(entry.get('course_title') or '').strip()
            term = str(entry.get('term_label') or '').strip()
            record_term(term)
            existing = course_map.get(cid)
            if existing is None:
                course_map[cid] = {'id': cid, 'title': title or f'课程 {cid}', 'term': term}
            elif not existing['term'] and term:
                existing['term'] = term

        ordered_terms.sort(reverse=True)
        self._course_options = sorted(
            course_map.values(),
            key=lambda item: (item['title'], item['term'], item['id']),
        )

        previous_term = self.term_combo.currentText() if preserve_term else ''
        self.term_combo.blockSignals(True)
        self.term_combo.clear()
        terms = [ALL_TERMS] + ordered_terms
        self.term_combo.addItems(terms)
        if preserve_term and previous_term in terms:
            self.term_combo.setCurrentText(previous_term)
        elif ordered_terms:
            self.term_combo.setCurrentText(ordered_terms[0])
        else:
            self.term_combo.setCurrentIndex(0)
        self.term_combo.blockSignals(False)
        self.term_combo.setVisible(len(terms) > 1)
        self._apply_course_filters()

    def _apply_course_filters(self, *_):
        selected_term = self.term_combo.currentText() or ALL_TERMS
        query = self.course_search.text().strip().casefold()
        previous_id = self.course_combo.currentData()

        self._filtered_courses = [
            opt for opt in self._course_options
            if (selected_term == ALL_TERMS or opt['term'] == selected_term or not opt['term'])
            and (not query or query in opt['title'].casefold() or query in opt['id'].casefold())
        ]

        self.course_combo.blockSignals(True)
        self.course_combo.clear()
        for opt in self._filtered_courses:
            has_custom = bool(_norm((self._draft_courses.get(opt['id']) or {}).get('instructions', '')))
            parts = [opt['title']]
            if selected_term == ALL_TERMS and opt['term']:
                parts.append(opt['term'])
            if has_custom:
                parts.append('已设')
            self.course_combo.addItem(' · '.join(parts), opt['id'])
        if previous_id is not None:
            idx = self.course_combo.findData(previous_id)
            if idx >= 0:
                self.course_combo.setCurrentIndex(idx)
        self.course_combo.blockSignals(False)
        self._on_course_selected()

    def _on_course_selected(self, *_):
        cid = self.course_combo.currentData()
        has_courses = bool(self._course_options)
        has_match = cid is not None

        self.course_combo.setVisible(has_match)
        self.course_edit.setVisible(has_match)
        self.clear_course_button.setVisible(has_match)
        self.course_counter.setVisible(has_match)
        self.course_search.setVisible(has_courses)

        if not has_courses:
            self.empty_course_hint.setText('暂无可选课程。同步或识别课程笔记后，可在这里按学期和课程单独设置。')
            self.empty_course_hint.show()
            self.configured_label.setText(f'已配置 {len(self._configured_ids())} 门')
            return
        if not has_match:
            self.empty_course_hint.setText('当前学期或搜索条件下没有匹配的课程。')
            self.empty_course_hint.show()
            self.configured_label.setText(f'已配置 {len(self._configured_ids())} 门')
            return

        self.empty_course_hint.hide()
        text = (self._draft_courses.get(cid) or {}).get('instructions', '')
        self._updating = True
        try:
            self.course_edit.setPlainText(text)
        finally:
            self._updating = False
        self._refresh_course_chrome(cid)

    def _on_course_changed(self):
        if self._updating:
            return
        cid = self.course_combo.currentData()
        if not cid:
            return
        opt = next((o for o in self._filtered_courses if o['id'] == cid), None)
        raw = self.course_edit.toPlainText()
        trimmed = _norm(raw)
        if not trimmed:
            self._draft_courses.pop(cid, None)
        else:
            entry = {
                'course_title': opt['title'] if opt else '',
                'instructions': raw,
            }
            if opt and opt['term']:
                entry['term_label'] = opt['term']
            self._draft_courses[cid] = entry
        self._refresh_course_chrome(cid)
        self._refresh_current_course_label(cid)

    def _clear_current_course(self):
        cid = self.course_combo.currentData()
        if not cid:
            return
        if _norm((self._draft_courses.get(cid) or {}).get('instructions', '')):
            opt = next((o for o in self._filtered_courses if o['id'] == cid), None)
            name = opt['title'] if opt else cid
            if QMessageBox.question(
                self,
                f'清空《{name}》的专属要求？',
                '清空后将沿用上方的全局笔记风格，点击底部「保存设置」后生效。',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            ) != QMessageBox.StandardButton.Yes:
                return
        self._draft_courses.pop(cid, None)
        self._updating = True
        try:
            self.course_edit.setPlainText('')
        finally:
            self._updating = False
        self._refresh_course_chrome(cid)
        self._refresh_current_course_label(cid)

    def _refresh_current_course_label(self, cid: str):
        idx = self.course_combo.findData(cid)
        if idx < 0:
            return
        opt = next((o for o in self._filtered_courses if o['id'] == cid), None)
        if not opt:
            return
        selected_term = self.term_combo.currentText() or ALL_TERMS
        has_custom = bool(_norm((self._draft_courses.get(cid) or {}).get('instructions', '')))
        parts = [opt['title']]
        if selected_term == ALL_TERMS and opt['term']:
            parts.append(opt['term'])
        if has_custom:
            parts.append('已设')
        self.course_combo.setItemText(idx, ' · '.join(parts))

    def _refresh_course_chrome(self, cid: str):
        text = _norm((self._draft_courses.get(cid) or {}).get('instructions', ''))
        self.clear_course_button.setEnabled(bool(text))
        self.course_counter.setText(f'{len(text)} / {MAX_USER_PROMPT_CHARS}')
        self.configured_label.setText(f'已配置 {len(self._configured_ids())} 门')

    def _configured_ids(self) -> list[str]:
        return [
            cid for cid, entry in self._draft_courses.items()
            if _norm(str(entry.get('instructions') or ''))
        ]

    @property
    def dirty(self) -> bool:
        if (self._profiles != self._snapshot.get('profiles', []) or
                (self.style_combo.currentData() or 'default') != self._snapshot.get('active_profile', 'default')):
            return True
        current_courses = {
            cid: {
                'course_title': str(entry.get('course_title') or ''),
                'term_label': str(entry.get('term_label') or ''),
                'instructions': _norm(str(entry.get('instructions') or '')),
            }
            for cid, entry in self._draft_courses.items()
            if _norm(str(entry.get('instructions') or ''))
        }
        return current_courses != self._saved_courses

    def payload(self) -> dict:
        courses = {}
        for cid, entry in self._draft_courses.items():
            text = _norm(str(entry.get('instructions') or ''))
            if not text:
                continue
            item = {
                'course_title': str(entry.get('course_title') or ''),
                'instructions': text,
            }
            if entry.get('term_label'):
                item['term_label'] = str(entry['term_label'])
            courses[cid] = item
        return {
            'profiles': [dict(item) for item in self._profiles],
            'active_profile': self.style_combo.currentData(),
            'course_instructions': courses,
        }

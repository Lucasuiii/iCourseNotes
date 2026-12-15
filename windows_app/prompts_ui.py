"""Editable three-layer summary prompt preferences for the Windows setup window."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit,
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
    """Manage global Personal Profile presets/custom text and per-course instructions."""

    def __init__(self, parent=None, *, notes=None):
        super().__init__(parent)
        self._notes = list(notes or [])
        self._snapshot: dict = {}
        self._saved_profile: str = ''
        self._saved_courses: dict[str, dict] = {}
        self._draft_courses: dict[str, dict] = {}
        self._custom_mode = False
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
            '系统提示词已约束内容准确性与输出格式，你只需要填写个人偏好即可',
            'promptBannerTitle',
        ))
        banner_layout.addWidget(_label(
            '跨工作区共用以下偏好设置，不影响防编造、公式排版与目录结构。',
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
        self.profile_badge = QLabel('内置默认')
        self.profile_badge.setObjectName('statusPill')
        p_head.addWidget(self.profile_badge)
        p_head.addStretch()
        self.reset_button = QPushButton('恢复默认')
        self.reset_button.clicked.connect(self.reset_default)
        p_head.addWidget(self.reset_button)
        p_layout.addLayout(p_head)

        p_layout.addWidget(_label('作用于所有课程的组织结构、叙述详略、语言习惯与重点标记方式。', 'muted'))

        self.preset_row = QHBoxLayout()
        self.preset_row.setSpacing(8)
        self.preset_buttons: list[tuple[str | None, str, QPushButton]] = []
        p_layout.addLayout(self.preset_row)

        self.profile_selection_label = _label('', 'promptBannerTitle')
        p_layout.addWidget(self.profile_selection_label)

        self.profile_edit = QPlainTextEdit()
        self.profile_edit.setPlaceholderText(
            '写下你的个人偏好，例如：每节先给 3 条核心结论、用通俗语言拆解推导、保留英文专业术语…'
        )
        self.profile_edit.setMinimumHeight(130)
        self.profile_edit.textChanged.connect(self._on_profile_changed)
        p_layout.addWidget(self.profile_edit)

        p_foot = QHBoxLayout()
        p_foot.addWidget(_label('不必重复写“不编造”或“用 KaTeX”，系统会自动保障。', 'faint'), 1)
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
        self._saved_profile = str(self._snapshot.get('effective_profile') or '')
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

        self._build_preset_buttons()
        self._updating = True
        try:
            self.profile_edit.setPlainText(self._saved_profile)
            self._custom_mode = self._matched_preset_id(self._saved_profile) is None
        finally:
            self._updating = False
        self._refresh_profile_chrome()
        self._rebuild_courses(preserve_term=False)

    def _build_preset_buttons(self):
        while self.preset_row.count():
            item = self.preset_row.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.preset_buttons = []
        for preset in self._snapshot.get('presets') or []:
            pid = preset['id']
            title = preset['title']
            btn = QPushButton(title)
            btn.setObjectName('presetButton')
            btn.setCheckable(True)
            btn.setToolTip(preset.get('description', ''))
            btn.clicked.connect(lambda checked=False, key=pid: self._select_preset(key))
            self.preset_row.addWidget(btn)
            self.preset_buttons.append((pid, title, btn))
        custom_btn = QPushButton('自定义')
        custom_btn.setObjectName('presetButton')
        custom_btn.setCheckable(True)
        custom_btn.setToolTip('清空预设，自由编写你自己的个人偏好')
        custom_btn.clicked.connect(self._select_custom)
        self.preset_row.addWidget(custom_btn)
        self.preset_buttons.append((None, '自定义', custom_btn))
        self.preset_row.addStretch()

    def _matched_preset_id(self, text: str) -> str | None:
        target = _norm(text)
        for preset in self._snapshot.get('presets') or []:
            if _norm(preset.get('content', '')) == target:
                return preset['id']
        return None

    def _has_custom_content(self) -> bool:
        text = _norm(self.profile_edit.toPlainText())
        return bool(text) and self._matched_preset_id(text) is None

    def _confirm_replace(self, title: str) -> bool:
        if not self._has_custom_content():
            return True
        return QMessageBox.question(
            self,
            title,
            '将替换当前填写的自定义偏好内容，点击底部「保存设置」后正式生效。',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        ) == QMessageBox.StandardButton.Yes

    def _select_preset(self, preset_id: str):
        preset = next((p for p in (self._snapshot.get('presets') or []) if p['id'] == preset_id), None)
        if not preset:
            return
        if not self._confirm_replace(f'切换为「{preset["title"]}」？'):
            self._refresh_profile_chrome()
            return
        self._custom_mode = False
        self._updating = True
        try:
            self.profile_edit.setPlainText(preset['content'])
        finally:
            self._updating = False
        self._refresh_profile_chrome()

    def _select_custom(self):
        if self._matched_preset_id(self.profile_edit.toPlainText()) is not None:
            self._updating = True
            try:
                self.profile_edit.setPlainText('')
            finally:
                self._updating = False
        self._custom_mode = True
        self._refresh_profile_chrome()
        self.profile_edit.setFocus()

    def reset_default(self):
        if not self._confirm_replace('恢复为内置默认风格？'):
            return
        default_text = str(self._snapshot.get('default_profile') or '')
        self._custom_mode = False
        self._updating = True
        try:
            self.profile_edit.setPlainText(default_text)
        finally:
            self._updating = False
        self._refresh_profile_chrome()

    def _on_profile_changed(self):
        if self._updating:
            return
        self._custom_mode = self._matched_preset_id(self.profile_edit.toPlainText()) is None
        self._refresh_profile_chrome()

    def _refresh_profile_chrome(self):
        text = self.profile_edit.toPlainText()
        trimmed = _norm(text)
        default_text = _norm(str(self._snapshot.get('default_profile') or ''))
        is_default = bool(default_text) and trimmed == default_text

        self.profile_badge.setText('内置默认' if is_default else '已自定义')
        self.profile_badge.setProperty('tone', 'muted' if is_default else 'accent')
        self.profile_badge.style().unpolish(self.profile_badge)
        self.profile_badge.style().polish(self.profile_badge)
        self.reset_button.setEnabled(not is_default)
        self.profile_counter.setText(f'{len(trimmed)} / {MAX_USER_PROMPT_CHARS}')

        matched = None if self._custom_mode else self._matched_preset_id(text)
        for pid, title, btn in self.preset_buttons:
            active = pid == matched
            btn.setChecked(active)
            btn.setText(f'✓ {title}' if active else title)
        if matched is not None:
            preset = next((p for p in (self._snapshot.get('presets') or []) if p['id'] == matched), None)
            name = preset['title'] if preset else ''
            self.profile_selection_label.setText(f'当前选择：预设「{name}」（点击底部「保存设置」后生效）')
        elif not trimmed:
            self.profile_selection_label.setText('当前选择：自定义（空白，可在下方填写个人偏好后点击「保存设置」）')
        else:
            self.profile_selection_label.setText('当前选择：自定义偏好（点击底部「保存设置」后生效）')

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
        if _norm(self.profile_edit.toPlainText()) != _norm(self._saved_profile):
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
        trimmed_profile = _norm(self.profile_edit.toPlainText())
        default_text = _norm(str(self._snapshot.get('default_profile') or ''))
        profile_value = None if (default_text and trimmed_profile == default_text) else trimmed_profile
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
            'personal_profile': profile_value,
            'course_instructions': courses,
        }

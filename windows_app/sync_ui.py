"""Reviewable Windows publication and attention controls."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSplitter, QTabWidget, QVBoxLayout, QWidget)

from windows_app.theme import apply_window_chrome


def _name(note):
    return ' · '.join(str(x) for x in (note.get('course_title'), note.get('date'), note.get('title')) if x) or '未命名笔记'


def _side(side):
    if not side:
        return '无笔记'
    summary = side.get('summary') or ''
    transcript = side.get('transcript') or ''
    figures = side.get('figures') or []
    count = len(figures.get('figures', [])) if isinstance(figures, dict) else len(figures) if isinstance(figures, list) else figures
    return f'摘要 {len(summary)} 字 · 转录 {len(transcript)} 字 · 配图 {count} 张'


def _label(text, obj_name=None):
    w = QLabel(text)
    if obj_name:
        w.setObjectName(obj_name)
    w.setWordWrap(True)
    return w


def _pill(text, tone='muted'):
    w = QLabel(text)
    w.setObjectName('statusPill')
    w.setProperty('tone', tone)
    w.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return w


def _set_pill(widget, text, tone):
    widget.setText(text)
    widget.setProperty('tone', tone)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def _sync_chrome(dialog, parent):
    if parent is not None:
        dark = bool(getattr(parent, '_is_dark', False))
        accent = getattr(parent, '_accent', 'things')
        surface = getattr(parent, '_surface', 'clean')
        apply_window_chrome(dialog, dark=dark, accent=accent, surface=surface)


class PublishDialog(QDialog):
    """Compare each selected item before accepting any publication request."""
    def __init__(self, controller, call, notes, refresh, parent=None):
        super().__init__(parent)
        self.controller, self.call, self.notes, self.refresh = controller, call, notes, refresh
        self.rows = {}
        self.pending = len(notes)
        self.busy = False
        self.setWindowTitle('核对并推送')
        self.resize(700, 560)
        self.setMinimumSize(580, 440)
        _sync_chrome(self, parent)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        body = QWidget()
        body.setObjectName('body')
        layout = QVBoxLayout(body)
        layout.setContentsMargins(24, 22, 24, 16)
        layout.setSpacing(14)
        layout.addWidget(_label('核对并推送', 'heading'))
        layout.addWidget(_label('推送前逐堂核对云端版本；冲突课次需要单独勾选确认覆盖。', 'muted'))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        content.setObjectName('body')
        self.row_layout = QVBoxLayout(content)
        self.row_layout.setContentsMargins(0, 0, 4, 0)
        self.row_layout.setSpacing(10)
        self.row_layout.addStretch()
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)

        options_row = QHBoxLayout()
        self.email = QCheckBox('推送成功后同时发送邮件')
        self.email.setChecked(False)
        options_row.addWidget(self.email)
        options_row.addStretch()
        layout.addLayout(options_row)
        outer.addWidget(body, 1)

        footer_panel = QWidget()
        footer_panel.setObjectName('footerPanel')
        footer = QHBoxLayout(footer_panel)
        footer.setContentsMargins(24, 13, 24, 13)
        footer.setSpacing(10)
        self.result_label = _label('正在核对云端…', 'muted')
        footer.addWidget(self.result_label, 1)
        self.close_button = QPushButton('关闭')
        self.close_button.clicked.connect(self.reject)
        self.preview_button = QPushButton('检查（不推送）')
        self.preview_button.clicked.connect(lambda: self._submit(True))
        self.push_button = QPushButton('推送')
        self.push_button.setObjectName('primary')
        self.push_button.clicked.connect(lambda: self._submit(False))
        footer.addWidget(self.close_button)
        footer.addWidget(self.preview_button)
        footer.addWidget(self.push_button)
        outer.addWidget(footer_panel)

        for note in notes:
            self._add_row(note)
        self._update_buttons()
        for note in notes:
            note_id = note['id']
            self.call(lambda n=note_id: controller.compare_remote(n),
                      lambda result, n=note_id: self._compared(n, result), error=False,
                      on_error=lambda n=note_id: self._compare_failed(n))

    def _add_row(self, note):
        box = QFrame()
        box.setObjectName('subCard')
        layout = QVBoxLayout(box)
        layout.setContentsMargins(16, 13, 16, 13)
        layout.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(10)
        title = _label(_name(note), 'cardTitle')
        top.addWidget(title, 1)
        badge = _pill('核对中', 'muted')
        top.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top)
        detail = _label('正在核对云端…', 'muted')
        layout.addWidget(detail)
        overwrite = QCheckBox('确认用本机版本覆盖所显示的云端版本')
        overwrite.hide()
        overwrite.toggled.connect(self._update_buttons)
        layout.addWidget(overwrite)
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        compare = QPushButton('查看并排对照…')
        compare.hide()
        compare.clicked.connect(lambda: self._show_comparison(note['id']))
        keep = QPushButton('保留云端')
        keep.hide()
        keep.clicked.connect(lambda: self._keep(note['id']))
        btn_row.addWidget(compare)
        btn_row.addWidget(keep)
        btn_row.addStretch()
        layout.addLayout(btn_row)
        self.row_layout.insertWidget(self.row_layout.count() - 1, box)
        self.rows[note['id']] = {'note': note, 'detail': detail, 'badge': badge,
                                 'overwrite': overwrite, 'keep': keep, 'compare': compare,
                                 'comparison': None}

    def _compared(self, note_id, result):
        row = self.rows[note_id]
        row['comparison'] = result
        local = result.get('local') or {}
        remote = result.get('remote')
        if remote:
            row['compare'].show()
        detail = '本机：' + _side(local) + '\n云端：' + _side(remote)
        if result.get('blocked'):
            detail += '\n云端已删除或不允许覆盖，跳过此课。'
            _set_pill(row['badge'], '已跳过', 'danger')
        elif not result.get('local_sha256'):
            detail += '\n无法确认本机版本，请重新核对。'
            _set_pill(row['badge'], '核对异常', 'danger')
        elif result.get('conflict'):
            detail += '\n云端已有笔记，请选择保留云端或确认覆盖。'
            _set_pill(row['badge'], '版本冲突', 'warning')
            row['overwrite'].show()
            row['keep'].show()
            if not result.get('remote_sha256'):
                row['overwrite'].setEnabled(False)
                detail += '\n无法确认云端版本，请重新核对。'
        else:
            detail += '\n可推送'
            _set_pill(row['badge'], '可推送', 'success')
        row['detail'].setText(detail)
        self.pending -= 1
        self._update_buttons()

    def _show_comparison(self, note_id):
        data = self.rows[note_id]['comparison']
        dialog = QDialog(self)
        dialog.setWindowTitle('核对本机与云端笔记')
        dialog.resize(1020, 650)
        _sync_chrome(dialog, self.parent())
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)
        layout.addWidget(_label('核对本机与云端笔记', 'heading'))
        tabs = QTabWidget()
        layout.addWidget(tabs, 1)
        for key, label in (('summary', '摘要'), ('transcript', '转录')):
            sides = QSplitter(Qt.Orientation.Horizontal)
            sides.setChildrenCollapsible(False)
            for source, title in (('local', '本机版本'), ('remote', '云端版本')):
                column = QWidget()
                content = QVBoxLayout(column)
                content.setContentsMargins(8, 8, 8, 8)
                content.setSpacing(6)
                content.addWidget(_label(title, 'cardTitle'))
                text = QPlainTextEdit()
                text.setReadOnly(True)
                text.setPlainText((data.get(source) or {}).get(key) or '无内容')
                content.addWidget(text)
                sides.addWidget(column)
            tabs.addTab(sides, label)
        done = QPushButton('完成核对')
        done.setObjectName('primary')
        done.clicked.connect(dialog.accept)
        layout.addWidget(done, alignment=Qt.AlignmentFlag.AlignRight)
        dialog.exec()

    def _compare_failed(self, note_id):
        row = self.rows[note_id]
        row['detail'].setText('云端核对失败，请关闭后重试。')
        _set_pill(row['badge'], '核对失败', 'danger')
        self.pending -= 1
        self._update_buttons()

    def _requests(self):
        requests = []
        for note_id, row in self.rows.items():
            comparison = row['comparison']
            if not comparison or comparison.get('blocked') or not comparison.get('local_sha256') or row.get('finished'):
                continue
            if comparison.get('conflict') and (not row['overwrite'].isChecked() or not comparison.get('remote_sha256')):
                continue
            request = {'note_id': note_id, 'overwrite_sha256': comparison.get('remote_sha256') if comparison.get('conflict') else None}
            if comparison.get('local_sha256'):
                request['expected_sha256'] = comparison['local_sha256']
            requests.append(request)
        return requests

    def _update_buttons(self, *_):
        count = len(self._requests())
        enabled = not self.pending and not self.busy and count > 0
        self.preview_button.setEnabled(enabled)
        self.push_button.setEnabled(enabled)
        self.push_button.setText(f'推送 {count} 堂')
        if not self.pending and not self.busy:
            self.result_label.setText(f'可操作 {count} 堂；未确认覆盖或核对失败的课次会跳过。')

    def _keep(self, note_id):
        row = self.rows[note_id]
        comparison = row['comparison'] or {}
        sha = comparison.get('remote_sha256')
        if self.busy or not sha:
            return
        self.busy = True
        self._update_buttons()

        def done(result):
            self.busy = False
            row['finished'] = True
            row['overwrite'].hide()
            row['keep'].hide()
            _set_pill(row['badge'], '已保留云端', 'muted')
            row['detail'].setText(str(result.get('message') or '已保留云端版本。'))
            self.refresh()
            self._update_buttons()

        def failed():
            self.busy = False
            row['detail'].setText('操作未完成，请重新核对云端。')
            self._update_buttons()

        self.call(lambda: self.controller.keep_remote(note_id, remote_sha256=sha), done, error=False, on_error=failed)

    def _submit(self, dry_run):
        requests = self._requests()
        if not requests or self.busy or self.pending:
            return
        self.busy = True
        self._update_buttons()
        self.close_button.setEnabled(False)
        self.result_label.setText('正在检查…' if dry_run else '正在推送…')

        def done(result):
            self.busy = False
            self.close_button.setEnabled(True)
            for item in result.get('results', []):
                row = self.rows.get(item.get('note_id'))
                if row:
                    status = str(item.get('status') or '未知')
                    ok = status in ('passed', 'published', 'ok', 'completed')
                    _set_pill(row['badge'], ('检查通过' if ok else '检查未过') if dry_run else status,
                              'success' if ok else 'danger')
                    row['detail'].setText(('检查：' if dry_run else '推送：') + status + ' · ' + str(item.get('message') or ''))
                    if not dry_run:
                        row['finished'] = True
                        row['overwrite'].hide()
                        row['keep'].hide()
            self._update_buttons()
            self.result_label.setText('检查完成，未推送或发送邮件。' if dry_run else '批次已结束；请查看各课次结果。')
            if not dry_run:
                self.refresh()

        def failed():
            self.busy = False
            self.close_button.setEnabled(True)
            # A failed request may have reached the server: never retry automatically.
            if not dry_run:
                for request in requests:
                    self.rows[request['note_id']]['finished'] = True
            self._update_buttons()
            self.result_label.setText('操作结果未确认，请刷新状态后再决定是否重试。')
            self.refresh()

        email = self.email.isChecked() if not dry_run else False
        self.call(lambda: self.controller.publish_many(requests, email=email, dry_run=dry_run), done, error=False, on_error=failed)


class BatchReviewDialog(QDialog):
    def __init__(self, notes, parent):
        super().__init__(parent)
        self.setWindowTitle('批量审核')
        self.resize(540, 410)
        layout = QVBoxLayout(self)
        layout.addWidget(_label('只勾选已读完的笔记。审核通过后仍需单独推送，不会发送邮件。', 'muted'))
        self.rows = QListWidget()
        for note in notes:
            item = QListWidgetItem(_name(note))
            item.setData(Qt.ItemDataRole.UserRole, (note['id'], note['review_version']))
            item.setCheckState(Qt.CheckState.Unchecked)
            self.rows.addItem(item)
        layout.addWidget(self.rows)
        buttons = QHBoxLayout()
        self.toggle = QPushButton()
        self.toggle.clicked.connect(self.toggle_all)
        buttons.addWidget(self.toggle)
        buttons.addStretch()
        cancel = QPushButton('取消')
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.submit = QPushButton()
        self.submit.setObjectName('primary')
        self.submit.clicked.connect(self.confirm)
        buttons.addWidget(self.submit)
        layout.addLayout(buttons)
        self.rows.itemChanged.connect(self.changed)
        self.changed()
        _sync_chrome(self, parent)

    def selection(self):
        return dict(self.rows.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.rows.count())
                    if self.rows.item(i).checkState() == Qt.CheckState.Checked)

    def changed(self):
        count = len(self.selection())
        self.toggle.setText('取消全选' if count == self.rows.count() else '全选待审核')
        self.submit.setText(f'通过所选（{count}）…')
        self.submit.setEnabled(count > 0)

    def toggle_all(self):
        clear = len(self.selection()) == self.rows.count()
        self.rows.blockSignals(True)
        for i in range(self.rows.count()):
            self.rows.item(i).setCheckState(Qt.CheckState.Unchecked if clear else Qt.CheckState.Checked)
        self.rows.blockSignals(False)
        self.changed()

    def confirm(self):
        if QMessageBox.question(self, '批量审核', f'确认已阅读并通过这 {len(self.selection())} 堂笔记？内容或状态变化的课次将跳过。',
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self.accept()


def _format_windows_sync_summary(result):
    if not isinstance(result, dict):
        return '同步完成'
    if result.get('message'):
        return str(result['message'])
    parts = []
    for key, label in (('notes', '笔记'), ('annotations', '批注'), ('titles', '共享标题')):
        part = result.get(key)
        if isinstance(part, dict) and part.get('status') != 'skipped':
            parts.append(part.get('message') or (f'{label}成功' if part.get('ok') else f'{label}失败'))
    return ' · '.join(parts) if parts else f"已拉取 {result.get('lectures', 0)} 堂"


class LocalTitlesDialog(QDialog):
    """Edit local display titles stored in `notes-cache/titles.enc` for published lectures."""
    def __init__(self, controller, rows, refresh_notes, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.rows = rows or []
        self.refresh_notes = refresh_notes
        self.setWindowTitle('编辑本机课次标题')
        self.resize(520, 260)
        _sync_chrome(self, parent)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(12)
        layout.addWidget(_label('为已发布课次设置本机标题（2–20 字，留空则移除本机覆盖）。保存后可通过「…」菜单共享或更新到云端。', 'muted'))

        self.picker = QComboBox()
        for row in self.rows:
            label = ' · '.join(x for x in (row.get('course_title'), row.get('date'), row.get('title')) if x)
            self.picker.addItem(label, row)
        layout.addWidget(self.picker)

        self.status_label = _label('', 'muted')
        layout.addWidget(self.status_label)

        self.topic_input = QLineEdit()
        self.topic_input.setMaxLength(20)
        self.topic_input.setPlaceholderText('输入 2 至 20 字课次主题，例如：中心极限定理')
        layout.addWidget(self.topic_input)

        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton('取消')
        cancel.clicked.connect(self.reject)
        self.save_button = QPushButton('保存本机标题')
        self.save_button.setObjectName('primary')
        self.save_button.clicked.connect(self._save)
        buttons.addWidget(cancel)
        buttons.addWidget(self.save_button)
        layout.addLayout(buttons)

        self.picker.currentIndexChanged.connect(self._load_current)
        self._load_current()

    def _load_current(self, *_):
        row = self.picker.currentData()
        if not isinstance(row, dict):
            self.topic_input.setEnabled(False)
            self.save_button.setEnabled(False)
            self.status_label.setText('暂无已发布课次，请先同步笔记。')
            return
        self.topic_input.setEnabled(True)
        self.save_button.setEnabled(True)
        shared = row.get('shared_topic') or '无'
        local = row.get('local_topic') or '未设置'
        self.status_label.setText(f'当前云端共享标题：{shared} · 本机标题：{local}')
        self.topic_input.setText(row.get('local_topic') or row.get('shared_topic') or '')

    def _save(self):
        row = self.picker.currentData()
        if not isinstance(row, dict):
            return
        try:
            saved = self.controller.save_local_title(row['sub_id'], self.topic_input.text())
        except Exception as exc:
            QMessageBox.warning(self, '保存未完成', str(exc))
            return
        row['local_topic'] = saved['topic'] if isinstance(saved, dict) else ''
        self.refresh_notes()
        self.accept()


class SyncPanel(QWidget):
    def __init__(self, controller, call, refresh_notes, parent=None):
        super().__init__(parent)
        self.controller, self.call, self.refresh_notes = controller, call, refresh_notes
        self.notes = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        page = QWidget()
        page.setObjectName('body')
        scroll.setWidget(page)
        root.addWidget(scroll)

        outer = QHBoxLayout(page)
        outer.setContentsMargins(32, 26, 32, 28)
        content = QWidget()
        content.setMaximumWidth(780)
        outer.addStretch()
        outer.addWidget(content, 1)
        outer.addStretch()

        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(22)

        header = QVBoxLayout()
        header.setSpacing(4)
        header.addWidget(_label('同步', 'pageTitle'))
        header.addWidget(_label('拉取云端加密笔记库到本机，或核对并推送本机已审核课次。', 'muted'))
        layout.addLayout(header)

        # Pull card
        pull_card = QFrame()
        pull_card.setObjectName('card')
        pull_layout = QVBoxLayout(pull_card)
        pull_layout.setContentsMargins(20, 18, 20, 18)
        pull_layout.setSpacing(10)
        pull_row = QHBoxLayout()
        pull_row.setSpacing(12)
        pull_text = QVBoxLayout()
        pull_text.setSpacing(4)
        pull_text.addWidget(_label('GitHub data', 'section'))
        self.sync_info = _label('拉取云端笔记，同时加密合并本机与云端批注', 'muted')
        pull_text.addWidget(self.sync_info)
        pull_row.addLayout(pull_text, 1)
        self.sync_button = QPushButton('同步笔记与批注')
        self.sync_button.setObjectName('primary')
        self.sync_button.clicked.connect(lambda _=False: self._sync())
        pull_row.addWidget(self.sync_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.sync_more_button = QPushButton('…')
        self.sync_more_button.setToolTip('默认仅补充缺失标题；更新已有标题仅在云端与本机上次同步一致时生效，避免覆盖其他设备的修改。')
        sync_menu = QMenu(self.sync_more_button)
        self.edit_titles_action = sync_menu.addAction('编辑本机课次标题…')
        self.edit_titles_action.triggered.connect(self._edit_local_titles)
        sync_menu.addSeparator()
        self.share_titles_action = sync_menu.addAction('加密共享已发布课次的历史标题并同步')
        self.share_titles_action.triggered.connect(lambda _=False: self._sync(share_titles=True))
        self.update_titles_action = sync_menu.addAction('更新已有共享标题并同步')
        self.update_titles_action.triggered.connect(lambda _=False: self._sync(share_titles=True, update_shared_titles=True))
        self.sync_more_button.setMenu(sync_menu)
        pull_row.addWidget(self.sync_more_button, 0, Qt.AlignmentFlag.AlignVCenter)
        pull_layout.addLayout(pull_row)
        layout.addWidget(pull_card)

        # Push card
        push_card = QFrame()
        push_card.setObjectName('card')
        push_layout = QVBoxLayout(push_card)
        push_layout.setContentsMargins(20, 18, 20, 18)
        push_layout.setSpacing(12)
        push_top = QHBoxLayout()
        push_top.setSpacing(10)
        push_titles = QVBoxLayout()
        push_titles.setSpacing(3)
        push_titles.addWidget(_label('推送', 'section'))
        push_titles.addWidget(_label('选择已审核的本机结果，推送前可检查并对照云端版本。', 'muted'))
        push_top.addLayout(push_titles, 1)
        self.select_all_button = QPushButton('全选')
        self.select_all_button.clicked.connect(self._select_all)
        self.publish_button = QPushButton('核对并推送…')
        self.publish_button.setObjectName('primary')
        self.publish_button.clicked.connect(self._publish)
        self.review_button = QPushButton('批量审核…')
        self.review_button.clicked.connect(self.review_many)
        self.review_button.hide()
        push_top.addWidget(self.review_button)
        push_top.addWidget(self.select_all_button)
        push_top.addWidget(self.publish_button)
        push_layout.addLayout(push_top)

        self.empty_push_hint = _label('暂无可推送的本机结果。识别完成后请先在「笔记」页阅读并点击审核通过。', 'muted')
        push_layout.addWidget(self.empty_push_hint)

        self.list_frame = QFrame()
        self.list_frame.setObjectName('subCard')
        list_wrap = QVBoxLayout(self.list_frame)
        list_wrap.setContentsMargins(6, 6, 6, 6)
        self.list = QListWidget()
        self.list.setObjectName('cardList')
        self.list.setMinimumHeight(200)
        self.list.itemChanged.connect(self._selection_changed)
        list_wrap.addWidget(self.list)
        push_layout.addWidget(self.list_frame, 1)
        layout.addWidget(push_card, 1)
        layout.addStretch()
        self._selection_changed()

    def set_notes(self, notes):
        selected = {self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())
                    if self.list.item(i).checkState() == Qt.CheckState.Checked}
        self.notes = notes or []
        self.pending_review = [n for n in self.notes if n.get('publishable') and not n.get('approved')
                               and n.get('status') == 'awaiting_content_review' and n.get('review_version')]
        self.review_button.setVisible(bool(self.pending_review))
        self.list.blockSignals(True)
        self.list.clear()
        for note in self.notes:
            if not note.get('publishable'):
                continue
            eligible = note.get('approved') and note.get('status') == 'awaiting_publication'
            state = {'published': '已推送', 'superseded': '已保留云端'}.get(
                note.get('status'), '已审核' if eligible else '等待审核')
            item = QListWidgetItem(_name(note) + '  ·  ' + state)
            item.setData(Qt.ItemDataRole.UserRole, note['id'])
            if not eligible:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
            if eligible:
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if note['id'] in selected else Qt.CheckState.Unchecked)
            self.list.addItem(item)
        self.list.blockSignals(False)
        has_rows = self.list.count() > 0
        self.list_frame.setVisible(has_rows)
        self.empty_push_hint.setVisible(not has_rows)
        self._selection_changed()

    def review_many(self):
        notes = self.pending_review
        dialog = BatchReviewDialog(notes, self.window())
        if not dialog.exec():
            return
        versions = dialog.selection()
        self.review_button.setEnabled(False)
        def finished(skipped):
            self.review_button.setEnabled(True)
            self.refresh_notes()
            text = f'已通过 {len(versions) - len(skipped)} 堂。'
            if skipped:
                text += '\n以下课次未通过，请重新核对：\n' + '\n'.join(_name(n) for n in notes if n['id'] in skipped)
            QMessageBox.information(self, '批量审核', text)
        self.call(lambda: self.controller.approve_many(versions), finished,
                  on_error=lambda: self.review_button.setEnabled(True))

    def _selection_changed(self, *_):
        checked = sum(self.list.item(i).checkState() == Qt.CheckState.Checked for i in range(self.list.count()))
        eligible = sum(bool(self.list.item(i).flags() & Qt.ItemFlag.ItemIsUserCheckable) for i in range(self.list.count()))
        self.select_all_button.setEnabled(eligible > 0)
        self.publish_button.setEnabled(checked > 0)
        self.publish_button.setText(f'核对并推送 ({checked})…' if checked else '核对并推送…')

    def _select_all(self):
        for i in range(self.list.count()):
            item = self.list.item(i)
            if item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                item.setCheckState(Qt.CheckState.Checked)

    def _publish(self):
        selected = {self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())
                    if self.list.item(i).checkState() == Qt.CheckState.Checked}
        notes = [note for note in self.notes if note.get('id') in selected]
        if notes:
            PublishDialog(self.controller, self.call, notes, self.refresh_notes, self.window()).exec()

    def _edit_local_titles(self):
        rows = self.controller.local_title_candidates()
        if not rows:
            QMessageBox.information(self, '编辑本机课次标题', '暂无已发布课次，请先同步笔记。')
            return
        LocalTitlesDialog(self.controller, rows, self.refresh_notes, self.window()).exec()

    def _sync(self, *, share_titles=False, update_shared_titles=False):
        self.sync_button.setEnabled(False)
        self.sync_more_button.setEnabled(False)
        self.sync_info.setStyleSheet('')
        self.sync_info.setText('正在同步共享标题与笔记…' if (share_titles or update_shared_titles) else '正在拉取笔记并合并加密批注…')

        def done(result):
            self.sync_button.setEnabled(True)
            self.sync_more_button.setEnabled(True)
            titles_conflict = isinstance(result, dict) and ((result.get('titles') or {}).get('status') == 'conflict')
            partial = isinstance(result, dict) and (bool(result.get('partial_failure')) or titles_conflict)
            self.sync_info.setStyleSheet('color: #c07a1c;' if partial else '')
            self.sync_info.setText(_format_windows_sync_summary(result))
            self.refresh_notes()

        def failed():
            self.sync_button.setEnabled(True)
            self.sync_more_button.setEnabled(True)
            self.sync_info.setStyleSheet('color: #b54446;')
            self.sync_info.setText('同步失败（笔记、批注、共享标题），请检查网络连接、仓库写入权限或密钥后重试。')

        self.call(
            lambda: self.controller.sync_notes(share_titles=share_titles, update_shared_titles=update_shared_titles),
            done,
            error=False,
            on_error=failed,
        )


class AttentionButton(QPushButton):
    """Toolbar entry for actionable local and cloud status."""
    def __init__(self, controller, call, navigate, parent=None):
        super().__init__('待处理', parent)
        self.setObjectName('attentionButton')
        self.setProperty('hasItems', 'false')
        self.controller, self.call, self.navigate = controller, call, navigate
        self.items = []
        self.clicked.connect(self._show_items)
        self.refresh()

    def _set_has_items(self, active: bool):
        self.setProperty('hasItems', 'true' if active else 'false')
        self.style().unpolish(self)
        self.style().polish(self)

    def refresh(self):
        def done(items):
            self.items = items or []
            self.setText(f'待处理 {len(self.items)}' if self.items else '待处理')
            self._set_has_items(bool(self.items))

        def failed():
            self.setText('待处理 · 状态未知')
            self._set_has_items(False)

        self.call(self.controller.attention, done, error=False, on_error=failed)

    def _show_items(self):
        dialog = QDialog(self.window())
        dialog.setWindowTitle('待处理')
        dialog.resize(560, 440)
        _sync_chrome(dialog, self.window())

        outer = QVBoxLayout(dialog)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        body = QWidget()
        body.setObjectName('body')
        layout = QVBoxLayout(body)
        layout.setContentsMargins(22, 20, 22, 16)
        layout.setSpacing(12)
        layout.addWidget(_label('待处理事项', 'heading'))
        layout.addWidget(_label('以下事项需要你确认或处理，双击可直接跳转。' if self.items else '当前没有需要处理的事项，一切正常。', 'muted'))

        card = QFrame()
        card.setObjectName('subCard')
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(6, 6, 6, 6)
        listing = QListWidget()
        listing.setObjectName('cardList')
        for item in self.items:
            row = QListWidgetItem(str(item.get('title') or '') + '\n' + str(item.get('detail') or ''))
            row.setData(Qt.ItemDataRole.UserRole, item)
            listing.addItem(row)
        card_layout.addWidget(listing)
        card.setVisible(bool(self.items))
        layout.addWidget(card, 1)
        outer.addWidget(body, 1)

        footer = QWidget()
        footer.setObjectName('footerPanel')
        buttons = QHBoxLayout(footer)
        buttons.setContentsMargins(22, 12, 22, 12)
        buttons.setSpacing(8)
        open_button = QPushButton('查看')
        open_button.setObjectName('primary')
        open_button.setEnabled(bool(self.items))
        acknowledge = QPushButton('标为已知悉')
        acknowledge.setEnabled(bool(self.items))
        buttons.addWidget(open_button)
        buttons.addWidget(acknowledge)
        buttons.addStretch()
        close = QPushButton('关闭')
        close.clicked.connect(dialog.accept)
        buttons.addWidget(close)
        outer.addWidget(footer)

        def selected():
            row = listing.currentItem()
            return row.data(Qt.ItemDataRole.UserRole) if row else None

        def open_item():
            item = selected()
            if item:
                dialog.accept()
                self.navigate(item)

        def ack():
            item = selected()
            if not item:
                return
            acknowledge.setEnabled(False)

            def done(_):
                dialog.accept()
                self.refresh()

            def failed():
                acknowledge.setEnabled(True)
                dialog.setWindowTitle('标记未完成，请重试')

            self.call(lambda: self.controller.acknowledge_attention([item['id']]), done, error=False, on_error=failed)

        if listing.count():
            listing.setCurrentRow(0)
        open_button.clicked.connect(open_item)
        listing.itemDoubleClicked.connect(lambda _: open_item())
        acknowledge.clicked.connect(ack)
        dialog.exec()

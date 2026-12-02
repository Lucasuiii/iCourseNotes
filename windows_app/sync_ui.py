"""Reviewable Windows publication and attention controls."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QPlainTextEdit, QPushButton, QScrollArea, QSplitter, QTabWidget, QVBoxLayout, QWidget)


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


class PublishDialog(QDialog):
    """Compare each selected item before accepting any publication request."""
    def __init__(self, controller, call, notes, refresh, parent=None):
        super().__init__(parent)
        self.controller, self.call, self.notes, self.refresh = controller, call, notes, refresh
        self.rows = {}
        self.pending = len(notes)
        self.busy = False
        self.setWindowTitle('核对并推送')
        self.resize(650, 500)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('推送前逐堂核对云端；冲突课次需要单独确认覆盖。'))
        scroll = QScrollArea(); scroll.setWidgetResizable(True)
        content = QWidget(); self.row_layout = QVBoxLayout(content)
        self.row_layout.addStretch(); scroll.setWidget(content); layout.addWidget(scroll, 1)
        self.email = QCheckBox('同时发送邮件'); self.email.setChecked(False)
        layout.addWidget(self.email)
        self.result_label = QLabel('正在核对云端…'); self.result_label.setWordWrap(True); layout.addWidget(self.result_label)
        actions = QHBoxLayout()
        self.close_button = QPushButton('关闭'); self.close_button.clicked.connect(self.reject); actions.addWidget(self.close_button)
        actions.addStretch()
        self.preview_button = QPushButton('检查（不推送）'); self.preview_button.clicked.connect(lambda: self._submit(True)); actions.addWidget(self.preview_button)
        self.push_button = QPushButton('推送'); self.push_button.setObjectName('primary'); self.push_button.clicked.connect(lambda: self._submit(False)); actions.addWidget(self.push_button)
        layout.addLayout(actions)
        for note in notes:
            self._add_row(note)
        self._update_buttons()
        for note in notes:
            note_id = note['id']
            self.call(lambda n=note_id: controller.compare_remote(n),
                      lambda result, n=note_id: self._compared(n, result), error=False,
                      on_error=lambda n=note_id: self._compare_failed(n))

    def _add_row(self, note):
        box = QWidget(); layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 8, 0, 8)
        title = QLabel(_name(note)); title.setWordWrap(True); layout.addWidget(title)
        detail = QLabel('正在核对云端…'); detail.setWordWrap(True); layout.addWidget(detail)
        overwrite = QCheckBox('确认用本机版本覆盖所显示的云端版本'); overwrite.hide(); layout.addWidget(overwrite)
        overwrite.toggled.connect(self._update_buttons)
        keep = QPushButton('保留云端'); keep.hide(); layout.addWidget(keep)
        keep.clicked.connect(lambda: self._keep(note['id']))
        compare = QPushButton('查看并排对照…'); compare.hide(); layout.addWidget(compare)
        compare.clicked.connect(lambda: self._show_comparison(note['id']))
        self.row_layout.insertWidget(self.row_layout.count()-1, box)
        self.rows[note['id']] = {'note': note, 'detail': detail, 'overwrite': overwrite,
                                 'keep': keep, 'compare': compare, 'comparison': None}

    def _compared(self, note_id, result):
        row = self.rows[note_id]; row['comparison'] = result
        local = result.get('local') or {}; remote = result.get('remote')
        if remote:
            row['compare'].show()
        detail = '本机：' + _side(local) + '\n云端：' + _side(remote)
        if result.get('blocked'):
            detail += '\n云端已删除或不允许覆盖，跳过此课。'
        elif not result.get('local_sha256'):
            detail += '\n无法确认本机版本，请重新核对。'
        elif result.get('conflict'):
            detail += '\n云端已有笔记，请选择保留云端或确认覆盖。'
            row['overwrite'].show(); row['keep'].show()
            if not result.get('remote_sha256'):
                row['overwrite'].setEnabled(False)
                detail += '\n无法确认云端版本，请重新核对。'
        else:
            detail += '\n可推送'
        row['detail'].setText(detail)
        self.pending -= 1; self._update_buttons()

    def _show_comparison(self, note_id):
        data = self.rows[note_id]['comparison']
        dialog = QDialog(self)
        dialog.setWindowTitle('核对本机与云端笔记')
        dialog.resize(1000, 630)
        layout = QVBoxLayout(dialog)
        tabs = QTabWidget()
        layout.addWidget(tabs, 1)
        for key, label in (('summary', '摘要'), ('transcript', '转录')):
            sides = QSplitter(Qt.Orientation.Horizontal)
            for source, title in (('local', '本机版本'), ('remote', '云端版本')):
                column = QWidget()
                content = QVBoxLayout(column)
                content.addWidget(QLabel(title))
                text = QPlainTextEdit()
                text.setReadOnly(True)
                text.setPlainText((data.get(source) or {}).get(key) or '无内容')
                content.addWidget(text)
                sides.addWidget(column)
            tabs.addTab(sides, label)
        done = QPushButton('完成核对')
        done.clicked.connect(dialog.accept)
        layout.addWidget(done, alignment=Qt.AlignmentFlag.AlignRight)
        dialog.exec()

    def _compare_failed(self, note_id):
        self.rows[note_id]['detail'].setText('云端核对失败，请关闭后重试。')
        self.pending -= 1; self._update_buttons()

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
        self.preview_button.setEnabled(enabled); self.push_button.setEnabled(enabled)
        self.push_button.setText(f'推送 {count} 堂')
        if not self.pending and not self.busy:
            self.result_label.setText(f'可操作 {count} 堂；未确认覆盖或核对失败的课次会跳过。')

    def _keep(self, note_id):
        row = self.rows[note_id]; comparison = row['comparison'] or {}; sha = comparison.get('remote_sha256')
        if self.busy or not sha:
            return
        self.busy = True; self._update_buttons()
        def done(result):
            self.busy = False; row['finished'] = True; row['overwrite'].hide(); row['keep'].hide()
            row['detail'].setText(str(result.get('message') or '已保留云端版本。'))
            self.refresh(); self._update_buttons()
        def failed():
            self.busy = False; row['detail'].setText('操作未完成，请重新核对云端。'); self._update_buttons()
        self.call(lambda: self.controller.keep_remote(note_id, remote_sha256=sha), done, error=False, on_error=failed)

    def _submit(self, dry_run):
        requests = self._requests()
        if not requests or self.busy or self.pending:
            return
        self.busy = True; self._update_buttons(); self.close_button.setEnabled(False)
        self.result_label.setText('正在检查…' if dry_run else '正在推送…')
        def done(result):
            self.busy = False; self.close_button.setEnabled(True)
            for item in result.get('results', []):
                row = self.rows.get(item.get('note_id'))
                if row:
                    status = str(item.get('status') or '未知')
                    row['detail'].setText(('检查：' if dry_run else '推送：') + status + ' · ' + str(item.get('message') or ''))
                    if not dry_run:
                        row['finished'] = True
                        row['overwrite'].hide(); row['keep'].hide()
            self._update_buttons()
            self.result_label.setText('检查完成，未推送或发送邮件。' if dry_run else '批次已结束；请查看各课次结果。')
            if not dry_run: self.refresh()
        def failed():
            self.busy = False; self.close_button.setEnabled(True)
            # A failed request may have reached the server: never retry automatically.
            if not dry_run:
                for request in requests: self.rows[request['note_id']]['finished'] = True
            self._update_buttons(); self.result_label.setText('操作结果未确认，请刷新状态后再决定是否重试。')
            self.refresh()
        email = self.email.isChecked() if not dry_run else False
        self.call(lambda: self.controller.publish_many(requests, email=email, dry_run=dry_run), done, error=False, on_error=failed)


class SyncPanel(QWidget):
    def __init__(self, controller, call, refresh_notes, parent=None):
        super().__init__(parent)
        self.controller, self.call, self.refresh_notes = controller, call, refresh_notes
        self.notes = []
        outer = QHBoxLayout(self); outer.setContentsMargins(32, 24, 32, 24)
        content = QWidget(); content.setMaximumWidth(880); outer.addStretch(); outer.addWidget(content, 1); outer.addStretch()
        layout = QVBoxLayout(content); layout.setSpacing(12)
        heading = QLabel('同步'); heading.setObjectName('heading'); layout.addWidget(heading)
        row = QHBoxLayout(); row.addWidget(QLabel('GitHub data')); row.addStretch()
        self.sync_button = QPushButton('拉取笔记'); self.sync_button.clicked.connect(self._sync); row.addWidget(self.sync_button); layout.addLayout(row)
        self.sync_info = QLabel('将云端笔记同步到本机'); layout.addWidget(self.sync_info)
        row = QHBoxLayout(); row.addWidget(QLabel('推送')); row.addStretch()
        select_all = QPushButton('全选'); select_all.clicked.connect(self._select_all); row.addWidget(select_all)
        self.publish_button = QPushButton('核对并推送…'); self.publish_button.clicked.connect(self._publish); row.addWidget(self.publish_button); layout.addLayout(row)
        layout.addWidget(QLabel('选择已审核的本机结果，推送前可检查和比较云端版本。'))
        self.list = QListWidget(); self.list.itemChanged.connect(self._selection_changed); layout.addWidget(self.list, 1)
        self._selection_changed()

    def set_notes(self, notes):
        selected = {self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count()) if self.list.item(i).checkState() == Qt.CheckState.Checked}
        self.notes = notes or []; self.list.blockSignals(True); self.list.clear()
        for note in self.notes:
            if not note.get('publishable'): continue
            eligible = note.get('approved') and note.get('status') == 'awaiting_publication'
            state = {'published': '已推送', 'superseded': '已保留云端'}.get(
                note.get('status'), '已审核' if eligible else '等待审核')
            item = QListWidgetItem(_name(note) + ' · ' + state); item.setData(Qt.ItemDataRole.UserRole, note['id'])
            if eligible:
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if note['id'] in selected else Qt.CheckState.Unchecked)
            self.list.addItem(item)
        self.list.blockSignals(False); self._selection_changed()

    def _selection_changed(self, *_):
        self.publish_button.setEnabled(any(self.list.item(i).checkState() == Qt.CheckState.Checked for i in range(self.list.count())))

    def _select_all(self):
        for i in range(self.list.count()):
            item = self.list.item(i)
            if item.flags() & Qt.ItemFlag.ItemIsUserCheckable: item.setCheckState(Qt.CheckState.Checked)

    def _publish(self):
        selected = {self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count()) if self.list.item(i).checkState() == Qt.CheckState.Checked}
        notes = [note for note in self.notes if note.get('id') in selected]
        if notes: PublishDialog(self.controller, self.call, notes, self.refresh_notes, self).exec()

    def _sync(self):
        self.sync_button.setEnabled(False); self.sync_info.setText('正在拉取笔记…')
        def done(result):
            self.sync_button.setEnabled(True); self.sync_info.setText(f"已拉取 {result.get('lectures', 0)} 堂 · {result.get('revision') or '—'}"); self.refresh_notes()
        def failed():
            self.sync_button.setEnabled(True); self.sync_info.setText('拉取失败，请重试。')
        self.call(self.controller.sync_notes, done, error=False, on_error=failed)

class AttentionButton(QPushButton):
    """Toolbar entry for actionable local and cloud status."""
    def __init__(self, controller, call, navigate, parent=None):
        super().__init__('待处理', parent)
        self.controller, self.call, self.navigate = controller, call, navigate
        self.items = []
        self.clicked.connect(self._show_items)
        self.refresh()

    def refresh(self):
        def done(items):
            self.items = items or []
            self.setText(f'待处理 {len(self.items)}' if self.items else '待处理')
        def failed():
            self.setText('待处理 · 状态未知')
        self.call(self.controller.attention, done, error=False, on_error=failed)

    def _show_items(self):
        dialog = QDialog(self); dialog.setWindowTitle('待处理'); dialog.resize(520, 400)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel('需要处理' if self.items else '没有需要处理的事项'))
        listing = QListWidget(); layout.addWidget(listing)
        for item in self.items:
            row = QListWidgetItem(str(item.get('title') or '') + '\n' + str(item.get('detail') or ''))
            row.setData(Qt.ItemDataRole.UserRole, item); listing.addItem(row)
        buttons = QHBoxLayout()
        open_button = QPushButton('查看'); buttons.addWidget(open_button)
        acknowledge = QPushButton('标为已知悉'); buttons.addWidget(acknowledge)
        buttons.addStretch(); close = QPushButton('关闭'); close.clicked.connect(dialog.accept); buttons.addWidget(close)
        layout.addLayout(buttons)
        def selected():
            row = listing.currentItem()
            return row.data(Qt.ItemDataRole.UserRole) if row else None
        def open_item():
            item = selected()
            if item:
                dialog.accept(); self.navigate(item)
        def ack():
            item = selected()
            if not item: return
            acknowledge.setEnabled(False)
            def done(_):
                dialog.accept(); self.refresh()
            def failed():
                acknowledge.setEnabled(True)
                dialog.setWindowTitle('标记未完成，请重试')
            self.call(lambda: self.controller.acknowledge_attention([item['id']]), done, error=False, on_error=failed)
        open_button.clicked.connect(open_item); listing.itemDoubleClicked.connect(lambda _: open_item())
        acknowledge.clicked.connect(ack); dialog.exec()

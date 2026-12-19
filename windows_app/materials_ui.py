"""Per-course file references, lecture selection and explicit model consent."""
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QHBoxLayout,
                               QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QVBoxLayout, QWidget)

from windows_app.ai_services import task_service
from windows_app.materials import destination, page_numbers, reference
from windows_app.settings import ClientError
from windows_app.ui_widgets import _button, _label


class MaterialsPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.controller = window.controller
        self.rows = []
        self.setAcceptDrops(True)
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 18, 24, 18)
        box.addWidget(_label('课程资料', 'section'))
        filters = QHBoxLayout()
        self.term = QComboBox()
        self.course = QComboBox()
        filters.addWidget(self.term)
        filters.addWidget(self.course, 1)
        box.addLayout(filters)
        box.addWidget(_label('拖入 PDF 或选择文件。仅在本机加密保存引用，移动文件后需重新添加。', 'muted'))
        files = QHBoxLayout()
        self.file = QComboBox()
        files.addWidget(self.file, 1)
        files.addWidget(_button('添加 PDF…', self.choose))
        files.addWidget(_button('打开', self.open_file))
        files.addWidget(_button('移除引用', self.remove))
        box.addLayout(files)
        self.lectures = QListWidget()
        self.lectures.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        box.addWidget(self.lectures, 1)
        line = QHBoxLayout()
        self.pages = QLineEdit()
        self.pages.setPlaceholderText('页码如 2-5, 8，留空让模型按文字索引找页')
        self.pages.setMaxLength(160)
        self.text_only = QCheckBox('只发送文字')
        self.text_only.setChecked(True)
        line.addWidget(self.pages, 1)
        line.addWidget(self.text_only)
        box.addLayout(line)
        self.instructions = QLineEdit()
        self.instructions.setMaxLength(2000)
        self.instructions.setPlaceholderText('补充要求（可选）')
        box.addWidget(self.instructions)
        actions = QHBoxLayout()
        self.notice = _label('按 Ctrl 或 Shift 多选课次。补充仅用于本机阅读与导出。', 'muted')
        actions.addWidget(self.notice, 1)
        actions.addWidget(_button('恢复原文', self.restore))
        actions.addWidget(_button('润色所选课次…', self.polish, True))
        box.addLayout(actions)
        self.term.currentTextChanged.connect(self.courses)
        self.course.currentIndexChanged.connect(self.refresh)
        self.lectures.itemDoubleClicked.connect(lambda item: window._open_attention(
            {'note_id': item.data(Qt.ItemDataRole.UserRole)}))

    def load(self, rows):
        self.rows = [r for r in rows if r.get('course_id')]
        previous = self.term.currentText() or self.window.terms.currentText()
        self.term.blockSignals(True)
        self.term.clear()
        self.term.addItems(list(dict.fromkeys(r.get('term_label') or '其他' for r in self.rows)))
        self.term.setCurrentText(previous)
        self.term.blockSignals(False)
        self.courses()

    def courses(self):
        previous = self.course.currentData()
        term = self.term.currentText()
        self.course.blockSignals(True)
        self.course.clear()
        courses = {str(r['course_id']): r.get('course_title') or str(r['course_id']) for r in self.rows
                   if (r.get('term_label') or '其他') == term}
        for cid in sorted(courses, key=lambda cid: self.window.course_rank(term, courses[cid])):
            self.course.addItem(courses[cid], cid)
        self.course.setCurrentIndex(max(0, self.course.findData(previous)))
        self.course.blockSignals(False)
        self.refresh()

    def refresh(self):
        self.file.clear()
        self.lectures.clear()
        cid = self.course.currentData()
        if not cid:
            return
        self.pages.clear()
        self.instructions.clear()
        for ref in self.controller.materials.references().get(cid, []):
            self.file.addItem(Path(ref['path']).name, ref)
            self.file.setItemData(self.file.count()-1, ref['path'], Qt.ItemDataRole.ToolTipRole)
        for row in self.rows:
            if str(row['course_id']) == cid and row['id'].startswith(('data:', 'local:')):
                prefix = '本机' if row['id'].startswith('local:') else '同步'
                item = QListWidgetItem(f"{prefix}   {row.get('date', '')}    {row.get('title', '')}")
                item.setData(Qt.ItemDataRole.UserRole, row['id'])
                self.lectures.addItem(item)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and self.course.currentData():
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.add_files([u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()])

    def choose(self):
        self.add_files(QFileDialog.getOpenFileNames(self, '引用课程资料', '', 'PDF (*.pdf)')[0])

    def add_files(self, paths):
        cid = self.course.currentData()
        if not cid or not paths:
            self.notice.setText('请先选择课程和 PDF。')
            return

        def done(refs):
            library = self.controller.materials
            files = {r['path']: r for r in library.references().get(cid, [])}
            files.update({r['path']: r for r in refs})
            library.save(cid, list(files.values()))
            self.refresh()
            self.file.setCurrentIndex(self.file.count()-1)
        self.window._call(lambda: [reference(p) for p in paths], done)

    def remove(self):
        if self.file.currentData():
            self.controller.materials.save(self.course.currentData(), [
                self.file.itemData(i) for i in range(self.file.count()) if i != self.file.currentIndex()])
            self.refresh()

    def open_file(self):
        if self.file.currentData():
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.file.currentData()['path']))

    def selected(self):
        return [i.data(Qt.ItemDataRole.UserRole) for i in self.lectures.selectedItems()]

    def restore(self):
        ids = self.selected()
        if ids and QMessageBox.question(self, '恢复原文', f'删除所选 {len(ids)} 讲的本机补充？') == QMessageBox.StandardButton.Yes:
            for nid in ids:
                self.controller.materials.restore(nid)
            self.changed(ids)

    def changed(self, ids):
        if self.window._selected_note in ids:
            self.window.reader_pane.load_selected_note(self.window._selected_note)

    def plan(self, count):
        if not self.file.currentData():
            raise ClientError('请先添加课程资料。')
        service = task_service(self.window._settings_data.get('ai', {}), 'handout')
        numbers = page_numbers(self.pages.text()) if self.pages.text().strip() else []
        plan = dict(file=self.file.currentData(), course=self.course.currentData(), api=destination(service),
                    instructions=self.instructions.text(), numbers=numbers, textOnly=self.text_only.isChecked())
        target = service['base'] or service['kind']
        scope = str(numbers) if numbers else '全书文字索引和自动匹配页'
        mode = '文字' if plan['textOnly'] else '图片'
        message = (f"将 {count} 讲摘要、要求和《{self.file.currentText()}》的{scope}（{mode}）发送至 "
                   f"{target} · {service['model']}。可能产生费用，成功后覆盖已有本机补充。继续？")
        if QMessageBox.question(self, '确认润色', message, defaultButton=QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            return plan

    def polish(self):
        ids = self.selected()
        if not ids:
            self.notice.setText('请先选择课次。')
            return
        try:
            plan = self.plan(len(ids))
        except ClientError as exc:
            self.notice.setText(str(exc))
            return
        if not plan:
            return
        self.setEnabled(False)
        self.notice.setText('正在对照资料…')

        def run():
            errors = []
            for nid in ids:
                try:
                    self.controller.materials.generate(self.controller, nid, plan)
                except (ClientError, ValueError) as exc:
                    errors.append(f'{nid} · {exc}')
                except Exception:
                    errors.append(f'{nid} · 请检查资料和原文')
            return errors

        def done(errors):
            self.setEnabled(True)
            self.changed(ids)
            self.notice.setText(f'已保存 {len(ids)-len(errors)} 讲，失败 {len(errors)} 讲。')
            if errors:
                QMessageBox.warning(self, '部分课次未润色', '\n'.join(errors))
        self.window._call(run, done, on_error=lambda: self.setEnabled(True))

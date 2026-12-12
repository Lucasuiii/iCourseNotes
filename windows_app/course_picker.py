"""Current-semester selection shared by replay checks and settings."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QWidget, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPushButton, QVBoxLayout)


class CoursePicker(QDialog):
    def __init__(self, parent, courses, *, saved=None, cloud=()):
        super().__init__(parent)
        self.setWindowTitle('本学期选课')
        self.resize(580, 430)
        self.cloud = {}
        self.local = {}
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('只检查这次勾选的课程，不修改订阅。' if saved is None
                                else '本地与云端可同时勾选。应用后，请分别保存本地或更新云端。'))
        self.search = QLineEdit()
        self.search.setPlaceholderText('搜索课程、教师或课程 ID')
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)
        self.list = QListWidget()
        layout.addWidget(self.list)
        listed = {course['id'] for course in courses}
        self.other = [c for c in saved or [] if c not in listed]
        self.other_cloud = [c for c in cloud if c not in listed]
        for course in courses:
            label = '  ·  '.join(filter(None, (course['title'], course.get('teacher'), course['id'])))
            row = QListWidgetItem(label if saved is None else '', self.list)
            row.setData(Qt.ItemDataRole.UserRole, course['id'])
            if saved is None:
                row.setCheckState(Qt.CheckState.Unchecked)
            else:
                widget = QWidget()
                box = QHBoxLayout(widget)
                box.setContentsMargins(6, 4, 6, 4)
                title = QLabel(label)
                title.setTextFormat(Qt.TextFormat.PlainText)
                box.addWidget(title, 1)
                remote = QCheckBox('云端')
                remote.setChecked(course['id'] in cloud)
                self.cloud[course['id']] = remote
                box.addWidget(remote)
                local = QCheckBox('本地')
                local.setChecked(course['id'] in saved)
                self.local[course['id']] = local
                local.toggled.connect(self._update)
                remote.toggled.connect(self._update)
                box.addWidget(local)
                row.setData(Qt.ItemDataRole.UserRole + 1, label)
                row.setFlags(Qt.ItemFlag.ItemIsEnabled)
                row.setSizeHint(widget.sizeHint())
                self.list.setItemWidget(row, widget)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        for text, state in [('全选', Qt.CheckState.Checked), ('取消全选', Qt.CheckState.Unchecked)]:
            button = QPushButton(('本地' if saved is not None else '') + text)
            button.clicked.connect(lambda _, value=state: self._mark(value))
            actions.addWidget(button)
        actions.addStretch()
        cancel = QPushButton('取消')
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        self.confirm = QPushButton()
        self.confirm.setObjectName('primary')
        self.confirm.clicked.connect(self.accept)
        actions.addWidget(self.confirm)
        self.action = '检查回放' if saved is None else '应用'
        self.list.itemChanged.connect(self._update)
        self.search.textChanged.connect(self._filter)
        self._update()

    def _items(self):
        return (self.list.item(i) for i in range(self.list.count()))

    def _filter(self, query):
        for row in self._items():
            row.setHidden(query.strip().casefold() not in (row.text() or row.data(Qt.ItemDataRole.UserRole + 1)).casefold())

    def _mark(self, value):
        for row in self._items():
            if not row.isHidden():
                if self.local:
                    self.local[row.data(Qt.ItemDataRole.UserRole)].setChecked(value == Qt.CheckState.Checked)
                else:
                    row.setCheckState(value)

    def selected_cloud(self):
        return self.other_cloud + [cid for cid, check in self.cloud.items() if check.isChecked()]

    def selected(self):
        if self.local:
            return self.other + [cid for cid, check in self.local.items() if check.isChecked()]
        return self.other + [r.data(Qt.ItemDataRole.UserRole) for r in self._items()
                             if r.checkState() == Qt.CheckState.Checked]

    def _update(self):
        n = len(self.selected())
        if self.local:
            self.confirm.setText(f'应用（云端 {len(self.selected_cloud())} · 本地 {n}）')
            return
        self.confirm.setEnabled(n > 0)
        self.confirm.setText(f'{self.action}（{n} 门）')

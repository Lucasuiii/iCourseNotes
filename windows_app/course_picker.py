"""Current-semester selection shared by replay checks and settings."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPushButton, QVBoxLayout)


class CoursePicker(QDialog):
    def __init__(self, parent, courses, *, saved=None):
        super().__init__(parent)
        self.setWindowTitle('本学期选课')
        self.resize(480, 430)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('只检查这次勾选的课程，不修改订阅。' if saved is None
                                else '更新本学期的勾选，保留清单以外的课程。保存设置后生效。'))
        self.search = QLineEdit()
        self.search.setPlaceholderText('搜索课程、教师或课程 ID')
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)
        self.list = QListWidget()
        layout.addWidget(self.list)
        listed = {course['id'] for course in courses}
        self.other = [c for c in saved or [] if c not in listed]
        for course in courses:
            label = '  ·  '.join(filter(None, (course['title'], course.get('teacher'), course['id'])))
            row = QListWidgetItem(label, self.list)
            row.setData(Qt.ItemDataRole.UserRole, course['id'])
            row.setCheckState(Qt.CheckState.Checked if course['id'] in (saved or []) else Qt.CheckState.Unchecked)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        for text, state in [('全选', Qt.CheckState.Checked), ('取消全选', Qt.CheckState.Unchecked)]:
            button = QPushButton(text)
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
            row.setHidden(query.strip().casefold() not in row.text().casefold())

    def _mark(self, value):
        for row in self._items():
            if not row.isHidden():
                row.setCheckState(value)

    def selected(self):
        return self.other + [r.data(Qt.ItemDataRole.UserRole) for r in self._items()
                             if r.checkState() == Qt.CheckState.Checked]

    def _update(self):
        n = len(self.selected())
        self.confirm.setEnabled(n > 0)
        self.confirm.setText(f'{self.action}（{n} 门）')

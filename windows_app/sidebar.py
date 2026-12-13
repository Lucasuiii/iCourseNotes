"""Course navigation and account footer for the Windows notes sidebar."""
import json
import shutil
import subprocess
import sys
import urllib.request

from PySide6.QtCore import QMimeData, Qt, Signal
from PySide6.QtGui import QDrag, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QPushButton, QTreeWidget, QWidget


class CourseTree(QTreeWidget):
    """Drop on a heading to reorder groups without reparenting any notes."""
    reordered = Signal(list)
    role = Qt.ItemDataRole.UserRole + 2
    mime = 'application/x-icoursenotes-course'

    def __init__(self):
        super().__init__()
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)

    def contextMenuEvent(self, event):
        item = self.itemAt(event.pos())
        source = item.data(0, self.role) if item else None
        if not source:
            return super().contextMenuEvent(event)
        order = self.course_keys()
        index = order.index(source)
        menu = QMenu(self)
        up = menu.addAction('上移')
        down = menu.addAction('下移')
        up.setEnabled(index > 0)
        down.setEnabled(index + 1 < len(order))
        menu.addSeparator()
        reset = menu.addAction('恢复本学期默认顺序')
        action = menu.exec(event.globalPos())
        if action == reset:
            self.reordered.emit([])
        elif action in (up, down):
            self.move_course(source, order[index + (-1 if action == up else 1)])
        menu.deleteLater()

    def startDrag(self, actions):
        item = self.currentItem()
        key = item.data(0, self.role) if item else None
        if not key:
            return
        drag = QDrag(self)
        data = QMimeData()
        data.setData(self.mime, key.encode())
        drag.setMimeData(data)
        drag.setPixmap(self.viewport().grab(self.visualItemRect(item)))
        drag.exec(Qt.DropAction.MoveAction)
        drag.deleteLater()

    def dragEnterEvent(self, event):
        if event.source() is self and event.mimeData().hasFormat(self.mime):
            event.acceptProposedAction()
        else:
            event.ignore()

    def _target(self, event):
        item = self.itemAt(event.position().toPoint())
        return item.data(0, self.role) if item and event.source() is self else None

    def dragMoveEvent(self, event):
        if self._target(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        source = bytes(event.mimeData().data(self.mime)).decode(errors='replace')
        if self.move_course(source, self._target(event)):
            event.acceptProposedAction()
        else:
            event.ignore()

    def course_keys(self):
        keys = [self.topLevelItem(i).data(0, self.role) for i in range(self.topLevelItemCount())]
        return [key for key in keys if key]

    def move_course(self, source, target):
        order = self.course_keys()
        if source == target or source not in order or target not in order:
            return False
        index = order.index(target)
        order.remove(source)
        order.insert(index, source)
        self.reordered.emit(order)
        return True


def github_profile():
    gh = shutil.which('gh')
    if not gh:
        return None
    result = subprocess.run(
        [gh, 'api', '--hostname', 'github.com', 'user', '--jq', '{login, name, id}'],
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=6,
    )
    if result.returncode:
        return None
    user = json.loads(result.stdout)
    name = (user.get('name') or '').strip() or user['login']
    avatar = b''
    try:
        url = f"https://avatars.githubusercontent.com/u/{int(user['id'])}?s=64"
        with urllib.request.urlopen(url, timeout=5) as response:
            avatar = response.read(256 * 1024)
    except OSError:
        pass
    return name, user['login'], avatar


class AccountFooter(QWidget):
    def __init__(self, open_settings):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 6, 0, 0)
        self.avatar = QLabel()
        self.avatar.setTextFormat(Qt.TextFormat.PlainText)
        self.avatar.setFixedSize(28, 28)
        self.avatar.setStyleSheet('background: rgba(165, 126, 90, 0.18); border-radius: 14px;')
        self.avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self.avatar)
        self.name = QLabel()
        self.name.setTextFormat(Qt.TextFormat.PlainText)
        self.name.setMinimumWidth(0)
        row.addWidget(self.name, 1)
        self.settings = QPushButton('⚙')
        if sys.platform == 'win32':
            self.settings.setText('\ue713')
            self.settings.setStyleSheet('font-family: "Segoe MDL2 Assets"; font-size: 16px; padding: 0;')
        else:
            self.settings.setStyleSheet('font-size: 18px; padding: 0;')
        self.settings.setObjectName('ghostButton')
        self.settings.setAccessibleName('设置')
        self.settings.setToolTip('设置')
        self.settings.setFixedSize(32, 32)
        self.settings.clicked.connect(lambda: open_settings())
        row.addWidget(self.settings)
        self.show_profile(None)

    def show_profile(self, profile):
        name, login, data = profile or ('项目工作区', '', b'')
        self._name = name
        self.name.setToolTip(f'{name} · @{login}' if login else name)
        self._elide()
        source = QPixmap()
        if not data or not source.loadFromData(data):
            self.avatar.setText(name[:1].upper() if login else '◎')
            return
        pix = QPixmap(56, 56)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addEllipse(0, 0, 56, 56)
        painter.setClipPath(path)
        painter.drawPixmap(pix.rect(), source)
        painter.end()
        pix.setDevicePixelRatio(2)
        self.avatar.setPixmap(pix)

    def _elide(self):
        self.name.setText(self.name.fontMetrics().elidedText(
            self._name, Qt.TextElideMode.ElideRight, self.name.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()

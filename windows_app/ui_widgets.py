"""Shared Qt UI helpers, styles, worker task primitives, and stage labels."""
from __future__ import annotations

import ctypes
from pathlib import Path
import sys

from PySide6.QtCore import QObject, QRunnable, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from windows_app.theme import build_stylesheet

STYLE = build_stylesheet(dark=False, accent='things', surface='clean')
DARK_STYLE = build_stylesheet(dark=True, accent='things', surface='clean')

STAGES = {
    'queued': '等待识别',
    'starting': '正在准备',
    'running': '识别中',
    'authentication': '登录校园',
    'source_selection': '核对回放',
    'acquisition': '获取音频',
    'vad': '切分音频',
    'ppt': '读取课件',
    'gpu_wait': '等待 GPU',
    'asr': '本机识别',
    'asr_fallback': '检查识别缺口',
    'summary': '生成笔记',
    'candidate_validation': '验证结果',
    'awaiting_content_review': '待审核',
    'awaiting_publication': '待推送',
    'paused': '已暂停',
    'blocked': '等待云端任务',
    'failed': '未完成',
    'complete': '已完成',
    'no_content': '没有可整理的内容',
    'published': '已推送',
    'superseded': '已保留云端',
}


class _Signals(QObject):
    done = Signal(object)
    failed = Signal(str)


class _Task(QRunnable):
    def __init__(self, call):
        super().__init__()
        self.call = call
        self.signals = _Signals()

    def run(self):
        try:
            self.signals.done.emit(self.call())
        except Exception as exc:
            self.signals.failed.emit(str(exc))


def _label(text, name=None):
    label = QLabel(text)
    if name:
        label.setObjectName(name)
    label.setWordWrap(True)
    return label


def _button(text, slot, primary=False, *, object_name=None, tooltip=None):
    button = QPushButton(text)
    if primary:
        button.setObjectName('primary')
    elif object_name:
        button.setObjectName(object_name)
    if tooltip:
        button.setToolTip(tooltip)
    button.clicked.connect(slot)
    return button


def _card():
    frame = QFrame()
    frame.setObjectName('card')
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(20, 18, 20, 18)
    layout.setSpacing(12)
    return frame, layout


def _load_app_icon(workspace: Path | str | None = None) -> QIcon | None:
    candidates = []
    if workspace:
        ws = Path(workspace)
        candidates.extend((ws / 'app_icon.ico', ws / 'app_icon.png'))
    root = Path(__file__).resolve().parents[1]
    candidates.extend((root / 'windows_app' / 'app_icon.ico', root / 'assets' / 'app_icon.ico'))
    for path in candidates:
        if path.is_file():
            icon = QIcon(str(path))
            if not icon.isNull():
                return icon
    return None


def _set_windows_app_id():
    if sys.platform != 'win32':
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('iCourseNotes.Windows.Client')
    except Exception:
        pass


def _swatch_icon(hex_color: str) -> QIcon:
    pix = QPixmap(12, 12)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(hex_color))
    painter.drawEllipse(1, 1, 10, 10)
    painter.end()
    return QIcon(pix)


def scroll_page(width=880):
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    page = QWidget()
    page.setObjectName('body')
    scroll.setWidget(page)
    outer = QHBoxLayout(page)
    outer.setContentsMargins(32, 26, 32, 28)
    content = QWidget()
    content.setMaximumWidth(width)
    outer.addStretch()
    outer.addWidget(content, 1)
    outer.addStretch()
    layout = QVBoxLayout(content)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(24)
    return scroll, layout

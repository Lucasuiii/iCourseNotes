"""Lecture progress card styled after the native Mac queue card."""
import math
import time

from PySide6.QtCore import QEasingCurve, QPointF, QPropertyAnimation, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QStyle, QVBoxLayout, QWidget

_CAMPUS_STEPS = (('acquisition', '获取'), ('vad', '切分'), ('ppt', '课件'), ('asr', '识别'),
                 ('summary', '摘要'), ('candidate_validation', '校验'), ('review', '审核'))
_FILE_STEPS = (('acquisition', '导入'), ('vad', '切分'), ('asr', '识别'), ('candidate_validation', '校验'))
_ALIASES = {'starting': 'acquisition', 'authentication': 'acquisition', 'source_selection': 'acquisition',
            'gpu_wait': 'asr', 'asr_fallback': 'asr'}
_STATUS_LABELS = {'running': '识别中', 'paused': '已暂停', 'failed': '未完成', 'blocked': '等待云端任务'}
_ACCENTS = {'running': '#4285de', 'paused': '#bd8636', 'failed': '#c25e57', 'blocked': '#bd8636'}
_ACQUISITION_LABELS = {'waiting_slot': '等待音频下载', 'aac_decode': '正在解码 AAC 音频',
                       'mp4_fallback': '正在解码回放音频', 'mp4_decode': '正在解码回放音频',
                       'audio_decode': '正在解码音频', 'audio_validation': '正在校验音频完整性'}


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _seconds(value):
    if isinstance(value, (float, int)) and value >= 0 and math.isfinite(value):
        return value
    return None


def _duration(seconds):
    total = max(0, int(seconds))
    hours, minutes = divmod(total // 60, 60)
    if hours:
        return f'{hours} 小时 {minutes:02d} 分'
    if minutes:
        return f'{minutes} 分 {total % 60:02d} 秒'
    return f'{total} 秒'


class StageStepper(QWidget):
    def __init__(self):
        super().__init__()
        self.steps = _CAMPUS_STEPS
        self.index = 0
        self.state = 'running'
        self.setFixedHeight(45)

    def present(self, stage, state, *, local_file):
        self.steps = _FILE_STEPS if local_file else _CAMPUS_STEPS
        key = _ALIASES.get(stage, stage)
        self.index = next((i for i, (name, _) in enumerate(self.steps) if name == key), 0)
        self.state = state
        self.setAccessibleName('当前阶段 ' + self.steps[self.index][1])
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        base_text = self.palette().text().color()
        subdued = QColor(base_text)
        subdued.setAlpha(150)
        rail = QColor(base_text)
        rail.setAlpha(34)
        cell = self.width() / len(self.steps)
        centers = [(index + .5) * cell for index in range(len(self.steps))]
        painter.setPen(QPen(rail, 2))
        painter.drawLine(QPointF(centers[0], 13), QPointF(centers[-1], 13))
        if self.index:
            painter.setPen(QPen(subdued, 2))
            painter.drawLine(QPointF(centers[0], 13), QPointF(centers[self.index], 13))
        for index, (_, label) in enumerate(self.steps):
            x = centers[index]
            done = index < self.index
            active = index == self.index
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(_ACCENTS.get(self.state, '#4285de')) if active else subdued if done else rail)
            painter.drawEllipse(QPointF(x, 13), 9, 9)
            painter.setPen(QPen(QColor('white'), 1.5))
            if done:
                painter.drawLine(QPointF(x-3.5, 13), QPointF(x-1, 15.5))
                painter.drawLine(QPointF(x-1, 15.5), QPointF(x+3.5, 10.5))
            elif active:
                painter.setBrush(QColor('white'))
                painter.drawEllipse(QPointF(x, 13), 2.2, 2.2)
            painter.setPen(base_text if active else subdued)
            font = painter.font()
            font.setBold(active)
            painter.setFont(font)
            painter.drawText(QRectF(index*cell, 25, cell, 17), Qt.AlignmentFlag.AlignHCenter, label)


class ProgressCard(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName('recognitionCard')
        self._job_id = None
        self._target = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(8)
        top = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(3)
        self.title = QLabel()
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setObjectName('section')
        titles.addWidget(self.title)
        self.subtitle = QLabel()
        self.subtitle.setTextFormat(Qt.TextFormat.PlainText)
        self.subtitle.setObjectName('muted')
        titles.addWidget(self.subtitle)
        top.addLayout(titles, 1)
        self.badge = QLabel()
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top)
        self.steps = StageStepper()
        layout.addWidget(self.steps)
        statistics = QHBoxLayout()
        self.stage_label = QLabel()
        statistics.addWidget(self.stage_label)
        statistics.addStretch()
        self.count = QLabel()
        self.count.setObjectName('muted')
        statistics.addWidget(self.count)
        layout.addLayout(statistics)
        self.bar = QProgressBar()
        self.bar.setObjectName('recognitionProgress')
        self.bar.setAccessibleName('识别块进度')
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(7)
        layout.addWidget(self.bar)
        self.animation = QPropertyAnimation(self.bar, b'value', self)
        self.animation.setDuration(220)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.facts = QLabel()
        self.facts.setObjectName('muted')
        self.facts.setTextFormat(Qt.TextFormat.PlainText)
        self.facts.setWordWrap(True)
        layout.addWidget(self.facts)

    def present(self, job, label):
        status = job.get('status', '')
        stage = job.get('stage') or 'starting'
        previous = self._job_id
        self._job_id = job.get('id')
        self.title.setText(job.get('course_title') or '本机识别')
        self.subtitle.setText(' · '.join(filter(None, (job.get('date'), job.get('title')))))
        self.badge.setText(_STATUS_LABELS.get(status, label))
        accent = _ACCENTS.get(status, '#4285de')
        red, green, blue, _ = QColor(accent).getRgb()
        self.badge.setStyleSheet(f'color: {accent}; background: rgba({red}, {green}, {blue}, 32); '
                                 'border-radius: 9px; font-weight: 600; padding: 3px 9px;')
        self.steps.present(stage, status, local_file=job.get('kind') == 'file')
        self.stage_label.setText(_ACQUISITION_LABELS.get(job.get('acquisition_step'), label))
        saved, planned = _count(job.get('saved_blocks')), _count(job.get('planned_blocks'))
        known = (stage == 'asr' and planned and saved is not None and saved <= planned)
        self.bar.setVisible(bool(known))
        if known:
            self.count.setText(f'{saved} / {planned} 块 · {saved / planned:.0%}')
            self.bar.setAccessibleDescription(self.count.text())
            self._update_value(round(1000 * saved / planned), animate=previous == self._job_id)
        else:
            self.count.clear()
            self.animation.stop()
            self._target = None
        facts = []
        elapsed = _seconds(job.get('elapsed_seconds'))
        if elapsed is not None:
            facts.append('本次运行 ' + _duration(elapsed))
        decoded = _count(job.get('decoded_bytes'))
        if stage == 'acquisition' and decoded:
            facts.append('已解码音频约 ' + _duration(decoded / 64000))
        eta = _seconds(job.get('eta_seconds'))
        if known and status == 'running' and eta is not None and saved < planned:
            facts.append('识别剩余约 ' + _duration(eta))
        checkpoint = _seconds(job.get('checkpoint_at'))
        if checkpoint is not None and known:
            facts.append('检查点 ' + _duration(time.time() - checkpoint) + '前')
        if job.get('error'):
            facts.append(job['error'])
        self.facts.setText('   ·   '.join(facts))
        self.facts.setVisible(bool(facts))

    def _update_value(self, value, *, animate):
        if self._target == value and animate:
            return
        self._target = value
        self.animation.stop()
        if animate and self.style().styleHint(QStyle.StyleHint.SH_Widget_Animate):
            self.animation.setStartValue(max(0, self.bar.value()))
            self.animation.setEndValue(value)
            self.animation.start()
        else:
            self.bar.setValue(value)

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
_STATUS_ACCENTS = {'paused': '#b36b18', 'failed': '#be4842', 'blocked': '#b36b18'}
_ACQUISITION_LABELS = {'waiting_slot': '等待音频下载', 'aac_decode': '正在解码 AAC 音频',
                       'mp4_fallback': '正在解码回放音频', 'mp4_decode': '正在解码回放音频',
                       'audio_decode': '正在解码音频', 'audio_validation': '正在校验音频完整性'}
_RESUMING_LABELS = {
    'starting': '正在读取本地检查点并定位断点（已保留进度，不会从头重跑）',
    'authentication': '正在核对登录状态以恢复断点（已识别进度均保留）',
    'source_selection': '正在核对课程信息以恢复断点（不会重新下载）',
    'acquisition': '正在校验本地缓存音频并跳过已下载内容（断点已保留）',
    'vad': '正在读取已有语音切分计划以恢复断点…',
    'ppt': '正在跳过已完成的课件处理，即将接续识别…',
}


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
    def __init__(self, accent='#b5532a'):
        super().__init__()
        self.steps = _CAMPUS_STEPS
        self.index = 0
        self.state = 'running'
        self._accent = accent
        self.setFixedHeight(50)

    def set_accent(self, color):
        self._accent = color
        self.update()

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
        subdued.setAlpha(142)
        done_fill = QColor(base_text)
        done_fill.setAlpha(178)
        rail = QColor(base_text)
        rail.setAlpha(34)
        active_color = QColor(_STATUS_ACCENTS.get(self.state, self._accent))
        cell = self.width() / len(self.steps)
        centers = [(index + .5) * cell for index in range(len(self.steps))]
        cy = 15.0
        painter.setPen(QPen(rail, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(centers[0], cy), QPointF(centers[-1], cy))
        if self.index:
            painter.setPen(QPen(active_color, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(centers[0], cy), QPointF(centers[self.index], cy))
        for index, (_, label) in enumerate(self.steps):
            x = centers[index]
            done = index < self.index
            active = index == self.index
            painter.setPen(Qt.PenStyle.NoPen)
            if active:
                halo = QColor(active_color)
                halo.setAlpha(46)
                painter.setBrush(halo)
                painter.drawEllipse(QPointF(x, cy), 13.0, 13.0)
                painter.setBrush(active_color)
                painter.drawEllipse(QPointF(x, cy), 8.5, 8.5)
                painter.setBrush(QColor('white'))
                painter.drawEllipse(QPointF(x, cy), 2.5, 2.5)
            elif done:
                painter.setBrush(done_fill)
                painter.drawEllipse(QPointF(x, cy), 8.5, 8.5)
                painter.setPen(QPen(QColor('white'), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                painter.drawLine(QPointF(x - 3.2, cy), QPointF(x - 0.8, cy + 2.4))
                painter.drawLine(QPointF(x - 0.8, cy + 2.4), QPointF(x + 3.4, cy - 2.3))
            else:
                painter.setBrush(rail)
                painter.drawEllipse(QPointF(x, cy), 7.5, 7.5)
            painter.setPen(base_text if active else subdued)
            font = painter.font()
            font.setPointSizeF(max(8.5, font.pointSizeF() - 0.5))
            font.setBold(active)
            painter.setFont(font)
            painter.drawText(QRectF(index * cell, 29, cell, 18), Qt.AlignmentFlag.AlignHCenter, label)


class ProgressCard(QFrame):
    def __init__(self, accent='#b5532a'):
        super().__init__()
        self.setObjectName('recognitionCard')
        self._job_id = None
        self._target = None
        self._accent = accent
        self._last_status = 'running'
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        top = QHBoxLayout()
        top.setSpacing(12)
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
        self.steps = StageStepper(accent=accent)
        layout.addWidget(self.steps)
        statistics = QHBoxLayout()
        self.stage_label = QLabel()
        self.stage_label.setObjectName('cardTitle')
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

    def set_accent(self, color):
        self._accent = color
        self.steps.set_accent(color)
        self._style_badge(self._last_status)

    def _style_badge(self, status):
        accent = _STATUS_ACCENTS.get(status, self._accent)
        red, green, blue, _ = QColor(accent).getRgb()
        self.badge.setStyleSheet(
            f'color: {accent}; background: rgba({red}, {green}, {blue}, 30); '
            'border-radius: 10px; font-weight: 600; font-size: 12px; padding: 4px 10px;'
        )

    def present(self, job, label):
        status = job.get('status', '')
        stage = job.get('stage') or 'starting'
        resuming = bool(job.get('resuming')) and status == 'running' and stage in _RESUMING_LABELS
        previous = self._job_id
        self._job_id = job.get('id')
        self._last_status = status
        self.title.setText(job.get('course_title') or '本机识别')
        self.subtitle.setText(' · '.join(filter(None, (job.get('date'), job.get('title')))))
        self.badge.setText('断点恢复中' if resuming else _STATUS_LABELS.get(status, label))
        self._style_badge(status)
        self.steps.present(stage, status, local_file=job.get('kind') == 'file')
        if resuming:
            stage_text = _RESUMING_LABELS.get(stage, label)
        else:
            stage_text = _ACQUISITION_LABELS.get(job.get('acquisition_step'), label)
        self.stage_label.setText(stage_text)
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
        if resuming:
            facts.append('检测到已有断点，正在快速校验并定位到上次位置')
        decoded = _count(job.get('decoded_bytes'))
        if stage == 'acquisition' and decoded and not resuming:
            facts.append('已解码音频约 ' + _duration(decoded / 64000))
        eta = _seconds(job.get('eta_seconds'))
        if known and status == 'running' and eta is not None and saved < planned:
            facts.append('识别剩余约 ' + _duration(eta))
        checkpoint = _seconds(job.get('checkpoint_at'))
        if checkpoint is not None and known:
            age = max(0.0, time.time() - checkpoint)
            note = '检查点 ' + _duration(age) + '前'
            if status == 'running' and age >= 15:
                note += '（当前块推理中，完成后刷新剩余时间）'
            facts.append(note)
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

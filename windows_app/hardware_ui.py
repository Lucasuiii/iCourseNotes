"""Hardware strip and live time ranges on the recognition page."""
from collections import deque
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget,
)


def _caption(text):
    label = QLabel(text)
    label.setObjectName('muted')
    return label


def _card():
    card = QFrame()
    card.setObjectName('card')
    return card


class Series(QWidget):
    def __init__(self, color, *, maximum=None, axes=False):
        super().__init__()
        self.color = QColor(color)
        self.maximum = maximum
        self.axes = axes
        self.points = []
        self.start, self.end = 0, 1
        self.setFixedHeight(132 if axes else 26)

    def set_color(self, color):
        self.color = QColor(color)
        self.update()

    def set_points(self, points, *, start=None, end=None):
        self.points = points
        self.start = start if start is not None else (points[0][0] if points else 0)
        self.end = end if end is not None else (points[-1][0] if points else self.start + 1)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        plot = QRectF(34 if self.axes else 1, 8 if self.axes else 2,
                      self.width() - (40 if self.axes else 2), self.height() - (30 if self.axes else 4))
        if plot.width() <= 0 or plot.height() <= 0:
            return
        peak = max((value for _, value in self.points if value is not None), default=0)
        scale = self.maximum or max(10, math.ceil(peak * 1.1 / 10) * 10)
        if self.axes:
            subtle = self.palette().text().color()
            subtle.setAlpha(115)
            font = painter.font()
            font.setPointSizeF(max(8.0, font.pointSizeF() - 1.0))
            painter.setFont(font)
            for fraction in (0, .5, 1):
                y = plot.bottom() - plot.height() * fraction
                painter.setPen(subtle)
                painter.drawText(QRectF(0, y - 6, 28, 12), Qt.AlignmentFlag.AlignRight, f'{scale * fraction:.0f}')
                grid = QColor(subtle)
                grid.setAlpha(36)
                painter.setPen(QPen(grid, 1, Qt.PenStyle.DotLine if fraction == 0.5 else Qt.PenStyle.SolidLine))
                painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(subtle)
            painter.drawText(QRectF(plot.left(), plot.bottom() + 4, plot.width(), 16),
                             Qt.AlignmentFlag.AlignLeft, f'{round((self.end - self.start) / 60):d} 分钟前')
            painter.drawText(QRectF(plot.left(), plot.bottom() + 4, plot.width(), 16),
                             Qt.AlignmentFlag.AlignRight, '现在')
        if not self.points:
            return
        segments = []
        current = []
        for stamp, value in self.points:
            if value is None:
                if current:
                    segments.append(current)
                    current = []
                continue
            x = plot.left() + plot.width() * (stamp - self.start) / max(.001, self.end - self.start)
            y = plot.bottom() - plot.height() * min(1, value / scale)
            current.append(QPointF(x, y))
        if current:
            segments.append(current)
        if not segments:
            return
        painter.save()
        painter.setClipRect(plot.adjusted(-2, -2, 2, 2))
        gradient = QLinearGradient(plot.left(), plot.top(), plot.left(), plot.bottom())
        top_fill = QColor(self.color)
        top_fill.setAlpha(52 if self.axes else 42)
        bottom_fill = QColor(self.color)
        bottom_fill.setAlpha(0)
        gradient.setColorAt(0.0, top_fill)
        gradient.setColorAt(1.0, bottom_fill)
        last = None
        for seg in segments:
            line = QPainterPath()
            line.moveTo(seg[0])
            for pt in seg[1:]:
                line.lineTo(pt)
            if len(seg) >= 2:
                area = QPainterPath(line)
                area.lineTo(QPointF(seg[-1].x(), plot.bottom()))
                area.lineTo(QPointF(seg[0].x(), plot.bottom()))
                area.closeSubpath()
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(gradient)
                painter.drawPath(area)
            painter.setPen(QPen(self.color, 1.8 if self.axes else 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(line)
            last = seg[-1]
        if last is not None:
            halo = QColor(self.color)
            halo.setAlpha(60)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(halo)
            painter.drawEllipse(last, 4.2 if self.axes else 3.0, 4.2 if self.axes else 3.0)
            painter.setBrush(self.color)
            painter.drawEllipse(last, 2.2 if self.axes else 1.8, 2.2 if self.axes else 1.8)
        painter.restore()


class MetricTile(QFrame):
    def __init__(self, name, key, unit, color, *, maximum=None, total_key=None, precision=0):
        super().__init__()
        self.setObjectName('metricTile')
        self.key, self.unit, self.precision, self.total_key = key, unit, precision, total_key
        self.setAccessibleName(name)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(6)
        layout.addWidget(_caption(name))
        self.value = QLabel()
        self.value.setObjectName('metricValue')
        layout.addWidget(self.value)
        if total_key:
            self.chart = QProgressBar()
            self.chart.setFixedHeight(7)
            self.chart.setTextVisible(False)
            self.chart.setObjectName('memoryGauge')
            self.chart.setStyleSheet(f'QProgressBar#memoryGauge::chunk {{ background: {color}; border-radius: 3px; }}')
        else:
            self.chart = Series(color, maximum=maximum)
        layout.addWidget(self.chart)
        self.detail = _caption('\u00a0')
        layout.addWidget(self.detail)

    def set_color(self, color):
        if isinstance(self.chart, Series):
            self.chart.set_color(color)
        else:
            self.chart.setStyleSheet(f'QProgressBar#memoryGauge::chunk {{ background: {color}; border-radius: 3px; }}')

    def present(self, sample, history):
        value = sample.get(self.key)
        total = sample.get(self.total_key) if self.total_key else None
        if value is None:
            self.value.setText('—')
        elif total:
            self.value.setText(f'{value:.1f} / {total:.0f} GB')
        else:
            self.value.setText(f'{value:.{self.precision}f} {self.unit}')
        if self.total_key:
            self.chart.setValue(round(min(100, max(0, 100 * value / total))) if value is not None and total else 0)
        else:
            self.chart.set_points([(row['time'], row.get(self.key)) for row in history])
        cpu = sample.get('cpu_percent')
        self.detail.setText(f'CPU 占用 {cpu:.0f}%' if self.key == 'ram_used' and cpu is not None else '\u00a0')


class HardwarePanel(QWidget):
    def __init__(self, accent='#b5532a'):
        super().__init__()
        self.samples = deque(maxlen=1801)
        self.minutes = 15
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        strip = QHBoxLayout()
        strip.setSpacing(10)
        self.tiles = [
            MetricTile('GPU 活跃', 'gpu_percent', '%', accent, maximum=100),
            MetricTile('GPU 功耗', 'gpu_watts', 'W', '#d47434', precision=1),
            MetricTile('显存', 'vram_used', 'GB', '#7d6bc0', total_key='vram_total', precision=1),
            MetricTile('内存', 'ram_used', 'GB', '#7d6bc0', total_key='ram_total', precision=1),
            MetricTile('GPU 温度', 'gpu_temp', '°C', '#2c8f88'),
        ]
        for tile in self.tiles:
            strip.addWidget(tile, 1)
        layout.addLayout(strip)
        trends = _card()
        box = QVBoxLayout(trends)
        box.setContentsMargins(18, 15, 18, 15)
        box.setSpacing(10)
        header = QHBoxLayout()
        header.setSpacing(10)
        heading = QLabel('趋势')
        heading.setObjectName('section')
        header.addWidget(heading)
        header.addWidget(_caption('设备总量，含其他应用'))
        header.addStretch()
        rail = QFrame()
        rail.setObjectName('mainSegments')
        seg_row = QHBoxLayout(rail)
        seg_row.setContentsMargins(3, 3, 3, 3)
        seg_row.setSpacing(2)
        buttons = QButtonGroup(self)
        for minutes, title in ((5, '5 分钟'), (15, '15 分钟'), (60, '1 小时')):
            button = QPushButton(title)
            button.setObjectName('segment')
            button.setCheckable(True)
            buttons.addButton(button, minutes)
            button.setChecked(minutes == self.minutes)
            seg_row.addWidget(button)
        header.addWidget(rail)
        buttons.idClicked.connect(self._select_range)
        box.addLayout(header)
        body = QHBoxLayout()
        body.setSpacing(16)
        self.charts = {'gpu_percent': Series(accent, maximum=100, axes=True),
                       'gpu_watts': Series('#d47434', axes=True)}
        for key, title in (('gpu_percent', 'GPU 活跃 · %'), ('gpu_watts', 'GPU 功耗 · W')):
            column = QVBoxLayout()
            column.setSpacing(4)
            column.addWidget(_caption(title))
            column.addWidget(self.charts[key])
            body.addLayout(column, 1)
        box.addLayout(body)
        self.device = _caption('')
        box.addWidget(self.device)
        layout.addWidget(trends)
        self.reset()

    def set_accent(self, color):
        self.tiles[0].set_color(color)
        self.charts['gpu_percent'].set_color(color)

    def reset(self):
        self.samples.clear()
        self._show_sample({'gpu_state': 'waiting'})

    def feed(self, sample):
        self.samples.append(sample)
        cutoff = sample['time'] - 3600
        while self.samples[0]['time'] < cutoff:
            self.samples.popleft()
        self._show_sample(sample)

    def _select_range(self, minutes):
        self.minutes = minutes
        self._show_trends()

    def _show_sample(self, sample):
        recent = list(self.samples)[-90:]
        for tile in self.tiles:
            tile.present(sample, recent)
        messages = {'waiting': '等待 CUDA 显卡初始化…', 'missing': '未找到 NVIDIA 驱动采样工具。',
                    'unavailable': '暂时读不到 NVIDIA 遥测。', 'unmatched': '暂时无法确认本次识别所用的显卡。'}
        self.device.setText(messages.get(sample.get('gpu_state'), sample.get('gpu_name') or ''))
        self._show_trends()

    def _show_trends(self):
        end = self.samples[-1]['time'] if self.samples else self.minutes * 60
        start = end - self.minutes * 60
        for key, chart in self.charts.items():
            chart.set_points([(sample['time'], sample.get(key)) for sample in self.samples if sample['time'] >= start],
                             start=start, end=end)

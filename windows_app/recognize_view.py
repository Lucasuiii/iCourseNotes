"""Recognition tab and queue status controller for the Windows client."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QCheckBox, QFileDialog, QFrame, QHBoxLayout, QListWidget, QListWidgetItem, QMessageBox, QVBoxLayout, QWidget

from windows_app.controller import blocked_reviews
from windows_app.course_picker import CoursePicker
from windows_app.hardware_ui import HardwarePanel
from windows_app.progress_ui import ProgressCard
from windows_app.ui_widgets import STAGES, _button, _card, _label, scroll_page


class RecognizePane:
    def __init__(
        self,
        *,
        controller,
        parent,
        call_async,
        accent_hex,
        status_message,
        is_active_tab,
        can_finish_paused_close,
        on_finish_paused_close,
        on_notes_changed,
    ):
        self.controller = controller
        self._parent = parent
        self._call = call_async
        self._accent_hex = accent_hex
        self._status_message = status_message
        self._is_active_tab = is_active_tab
        self._can_finish_paused_close = can_finish_paused_close
        self._on_finish_paused_close = on_finish_paused_close
        self._on_notes_changed = on_notes_changed

        self.lectures = []
        self.status_pending = False
        self.status_epoch = 0
        self.was_running = False
        self.ready_note_jobs = None
        self.queue_lines = None
        self.hardware_job = None
        self.hardware_pending = False

        self.page = None
        self._recognize_layout = None
        self.course_button = None
        self.scan_button = None
        self.lecture_frame = None
        self.lecture_list = None
        self.select_all_lectures_button = None
        self.select_info = None
        self.start_button = None
        self.queue_panel = None
        self.queue_title = None
        self.pause_button = None
        self.resume_button = None
        self.hardware_panel = None
        self.progress_card = None
        self.job_card = None
        self.job_list = None

        self.timer = QTimer(parent)
        self.timer.timeout.connect(self.refresh_status)
        self.hardware_timer = QTimer(parent)
        self.hardware_timer.timeout.connect(self.refresh_hardware)

    def build_page(self):
        page, layout = scroll_page()
        self._recognize_layout = layout

        scan_card, box = _card()
        layout.addWidget(scan_card)
        row = QHBoxLayout()
        row.setSpacing(10)
        titles = QVBoxLayout()
        titles.setSpacing(3)
        titles.addWidget(_label('新回放', 'section'))
        titles.addWidget(_label('按默认订阅检查，或从本学期课表临时选课。', 'muted'))
        row.addLayout(titles, 1)
        self.course_button = _button('本学期选课', self.choose_courses)
        row.addWidget(self.course_button)
        self.scan_button = _button('检查新回放', self.scan, primary=True)
        row.addWidget(self.scan_button)
        box.addLayout(row)

        self.lecture_frame = QFrame()
        self.lecture_frame.setObjectName('subCard')
        lecture_wrap = QVBoxLayout(self.lecture_frame)
        lecture_wrap.setContentsMargins(6, 6, 6, 6)
        self.lecture_list = QListWidget()
        self.lecture_list.setObjectName('cardList')
        self.lecture_list.setFixedHeight(176)
        lecture_wrap.addWidget(self.lecture_list)
        self.lecture_frame.hide()
        self.lecture_list.hide()
        box.addWidget(self.lecture_frame)

        action_row = QHBoxLayout()
        action_row.setSpacing(8)
        self.select_all_lectures_button = _button('全选', self.toggle_select_all_lectures)
        self.select_all_lectures_button.hide()
        action_row.addWidget(self.select_all_lectures_button)
        self.select_info = _label('', 'muted')
        action_row.addWidget(self.select_info)
        action_row.addStretch()
        self.polish = QCheckBox('识别后润色')
        self.polish.setToolTip('使用课程资料页当前选择的文件和页码，仅适用于同一课程。')
        action_row.addWidget(self.polish)
        action_row.addWidget(_button('导入音频…', self.import_audio))
        self.start_button = _button('开始识别', self.start, True)
        action_row.addWidget(self.start_button)
        box.addLayout(action_row)
        self.lecture_list.itemChanged.connect(self.selection_changed)
        self.start_button.hide()

        self.queue_panel = QWidget()
        layout.addWidget(self.queue_panel)
        queue_layout = QVBoxLayout(self.queue_panel)
        queue_layout.setContentsMargins(0, 0, 0, 0)
        queue_layout.setSpacing(14)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.queue_title = _label('识别状态', 'section')
        row.addWidget(self.queue_title)
        row.addStretch()
        self.pause_button = _button('暂停', self.pause)
        row.addWidget(self.pause_button)
        self.resume_button = _button('继续', self.resume)
        row.addWidget(self.resume_button)
        queue_layout.addLayout(row)

        accent_hex = self._accent_hex()
        self.hardware_panel = HardwarePanel(accent=accent_hex)
        self.hardware_panel.hide()
        queue_layout.addWidget(self.hardware_panel)
        self.progress_card = ProgressCard(accent=accent_hex)
        self.progress_card.hide()
        queue_layout.addWidget(self.progress_card)

        self.job_card, job_box = _card()
        queue_layout.addWidget(self.job_card)
        self.job_list = QListWidget()
        self.job_list.setObjectName('cardList')
        self.job_list.setFixedHeight(44)
        job_box.addWidget(self.job_list)
        layout.addStretch()
        self.page = page
        return page

    def start_timers(self, attention_button=None):
        if attention_button is not None:
            self.timer.timeout.connect(attention_button.refresh)
        self.timer.start(4000)
        self.hardware_timer.start(2000)

    def apply_accent(self, accent_hex: str):
        if self.progress_card is not None:
            self.progress_card.set_accent(accent_hex)
        if self.hardware_panel is not None:
            self.hardware_panel.set_accent(accent_hex)

    def _scan_busy(self, busy):
        self.scan_button.setEnabled(not busy)
        self.course_button.setEnabled(not busy)

    def choose_courses(self):
        self._scan_busy(True)
        self._status_message('正在读取本学期个人课表…', 0)

        def done(rows):
            self._scan_busy(False)
            self._status_message(None, 0)
            if not rows:
                self._status_message('本学期暂无课程，可使用默认订阅检查。', 6000)
                return
            picker = CoursePicker(self._parent, rows)
            if picker.exec():
                self.scan(course_ids=picker.selected())
            picker.deleteLater()

        def failed():
            self._scan_busy(False)
            self._status_message(None, 0)

        self._call(self.controller.courses, done, on_error=failed)

    def scan(self, *, course_ids=None):
        self._scan_busy(True)
        self._status_message('正在检查新回放…', 0)

        def done(items):
            self._scan_busy(False)
            self.lectures = items or []
            self.lecture_list.clear()
            for lecture in self.lectures:
                item = QListWidgetItem(
                    f"{lecture.get('course_title', '')}  ·  {lecture.get('date', '')}  {lecture.get('title', '')}"
                )
                item.setData(Qt.ItemDataRole.UserRole, lecture.get('id'))
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Unchecked)
                self.lecture_list.addItem(item)
            has_items = bool(self.lectures)
            self.lecture_frame.setVisible(has_items)
            self.lecture_list.setVisible(has_items)
            self.select_all_lectures_button.setVisible(has_items)
            self.start_button.setVisible(has_items)
            self.selection_changed()
            self._status_message(f'找到 {len(self.lectures)} 堂新回放', 5000)

        scan_call = self.controller.scan if course_ids is None else lambda: self.controller.scan(course_ids)
        self._call(scan_call, done, on_error=lambda: self._scan_busy(False))

    def toggle_select_all_lectures(self):
        total = self.lecture_list.count()
        if not total:
            return
        checked = sum(self.lecture_list.item(i).checkState() == Qt.CheckState.Checked for i in range(total))
        target_state = Qt.CheckState.Unchecked if checked == total else Qt.CheckState.Checked
        self.lecture_list.blockSignals(True)
        for i in range(total):
            self.lecture_list.item(i).setCheckState(target_state)
        self.lecture_list.blockSignals(False)
        self.selection_changed()

    def selection_changed(self, *_):
        total = self.lecture_list.count()
        n = sum(self.lecture_list.item(i).checkState() == Qt.CheckState.Checked for i in range(total))
        self.select_info.setText(f'已选择 {n} / {total} 堂课次' if total else '')
        self.select_all_lectures_button.setText('取消全选' if total and n == total else '全选')
        self.start_button.setEnabled(n > 0)
        self.start_button.setText(f'开始识别 {n} 堂' if n > 0 else '开始识别')

    def call_status_change(self, action, callback=None, **kwargs):
        self.status_epoch += 1
        self._call(action, callback or self.status_loaded, **kwargs)

    def start(self):
        ids = [
            self.lecture_list.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self.lecture_list.count())
            if self.lecture_list.item(i).checkState() == Qt.CheckState.Checked
        ]
        plans = {}
        if ids and self.polish.isChecked():
            from windows_app.settings import ClientError
            page = self._parent.materials_page
            courses = {str(r['course_id']) for r in self.lectures if r['id'] in ids}
            if courses != {page.course.currentData()}:
                QMessageBox.warning(self._parent, '课程资料', '请在课程资料页选定同一门课程及 PDF，再启动识别。')
                return
            try:
                plan = page.plan(len(ids))
            except ClientError as exc:
                QMessageBox.warning(self._parent, '课程资料', str(exc))
                return
            if not plan:
                return
            plans[plan['course']] = plan
        if ids and QMessageBox.question(
            self._parent, '开始识别', f'开始识别选中的 {len(ids)} 堂课？完成后需审核。'
        ) == QMessageBox.StandardButton.Yes:
            self.call_status_change(lambda: self.controller.enqueue(ids, plans=plans) if plans else self.controller.enqueue(ids))

    def import_audio(self):
        path, _ = QFileDialog.getOpenFileName(
            self._parent, '选择音频或视频', '', '音视频文件 (*.wav *.mp3 *.m4a *.aac *.flac *.mp4 *.mkv);;所有文件 (*)'
        )
        if path:
            self.call_status_change(lambda: self.controller.enqueue_file(path, title=Path(path).stem))

    def pause(self):
        self.pause_button.setEnabled(False)
        self.pause_button.setText('正在暂停…')
        self.queue_title.setText('正在保存检查点并暂停…')
        self._status_message('已请求暂停，正在等待当前语音块完成并保存检查点…', 0)
        self.call_status_change(self.controller.pause)

    def resume(self):
        blocked = blocked_reviews(getattr(self, '_last_jobs', ()))
        if blocked:
            names = '、'.join(str(j.get('title') or j.get('course_title') or j.get('id')) for j in blocked)
            answer = QMessageBox.question(
                self._parent,
                '确认重新执行摘要审查',
                f'{names} 上次因摘要审查或修订状态未明确（SummaryReviewBlocked）而停止。\n'
                '重试将保留已有转录和初稿，重新调用 AI 审查/配图。请确认上一次请求无需保留且网络与额度正常后继续。',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        ids = tuple(job['id'] for job in blocked)
        self.call_status_change(lambda: self.controller.resume(confirmed_review_ids=ids))

    def refresh_status(self):
        if self.status_pending:
            return
        self.status_pending = True
        epoch = self.status_epoch

        def done(status):
            self.status_pending = False
            if epoch != self.status_epoch:
                return
            self.status_loaded(status)

        def call():
            try:
                return self.controller.status()
            except Exception:
                return None

        self._call(call, done, error=False)

    def refresh_hardware(self):
        reader = getattr(self.controller, 'hardware_sample', None)
        if (
            self.hardware_pending
            or self.hardware_job is None
            or not self._is_active_tab()
            or self._can_finish_paused_close()
            or not callable(reader)
        ):
            return
        self.hardware_pending = True

        def received(sample):
            self.hardware_pending = False
            if sample is not None and sample['job_id'] == self.hardware_job:
                self.hardware_panel.feed(sample)

        self._call(reader, received, error=False, on_error=lambda: received(None))

    def status_loaded(self, status):
        if not status:
            return
        self.status_epoch += 1
        jobs = status.get('jobs', [])
        self._last_jobs = list(jobs)
        running = bool(status.get('running'))
        pausing = running and bool(status.get('paused'))
        active_job = status.get('active_job') if running else None
        current = next((job for job in jobs if active_job is not None and job.get('id') == active_job), None)
        if current is None and not running:
            current = next((job for job in reversed(jobs) if job.get('status') in ('paused', 'failed', 'blocked')), None)
        self.progress_card.setVisible(current is not None)
        if current is not None:
            phase = current.get('stage') or current.get('status')
            self.progress_card.present(current, STAGES.get(phase, '准备课次'))
        lines = []
        for job in jobs:
            if job is current:
                continue
            state = (job.get('stage') or 'starting') if job.get('status') == 'running' else job.get('status')
            lines.append(
                ' · '.join(str(x) for x in (job.get('course_title'), job.get('title'), STAGES.get(state, state), job.get('error')) if x)
            )
        if not jobs:
            lines = ['暂无识别任务 · 点击上方「检查新回放」或「导入音频」开始']
        self.job_card.setVisible(bool(lines))
        if lines != self.queue_lines:
            self.queue_lines = lines
            self.job_list.clear()
            self.job_list.addItems(lines)
            self.job_list.setFixedHeight(max(38, min(226, len(lines) * 38 + 6)))
        if running != self.was_running:
            self.timer.setInterval(1000 if running else 4000)
            self._recognize_layout.removeWidget(self.queue_panel)
            self._recognize_layout.insertWidget(0 if running else 1, self.queue_panel)
            self.hardware_panel.setVisible(running)
        self.queue_title.setText('正在保存检查点并暂停…' if pausing else ('正在识别' if running else '最近一次识别'))
        if active_job != self.hardware_job:
            self.hardware_job = active_job
            self.hardware_panel.reset()
            self.refresh_hardware()
        ready_note_jobs = tuple(sorted(
            (str(j.get('id')), str(j.get('status')))
            for j in jobs
            if j.get('status') in ('awaiting_content_review', 'awaiting_publication', 'complete')
        ))
        notes_changed = self.ready_note_jobs is not None and ready_note_jobs != self.ready_note_jobs
        self.ready_note_jobs = ready_note_jobs
        if (self.was_running and not running) or notes_changed:
            self._on_notes_changed()
            if self.was_running and not running and status.get('paused'):
                self._status_message('已安全暂停，检查点已保存', 5000)
        self.was_running = running
        if self._can_finish_paused_close() and not running and not status.get('busy'):
            self._on_finish_paused_close()
            return
        self.pause_button.setText('正在暂停…' if pausing else '暂停')
        self.pause_button.setEnabled(running and not pausing)
        self.resume_button.setEnabled(
            not running and any(j.get('status') in ('queued', 'paused', 'failed', 'blocked') for j in status.get('jobs', []))
        )

"""Windows port of the Mac desktop setup layout."""
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QMessageBox, QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from src.ai.agy_provider import AGY_MODEL_PATTERN, AGY_MODELS, DEFAULT_AGY_MODEL, normalize_agy_model
from windows_app.course_picker import CoursePicker
from windows_app.prompts_ui import SummaryPromptsPanel
from windows_app.settings import ClientError
from windows_app.theme import apply_window_chrome

SECTIONS = (
    ('工作区', '连接已有项目、读取笔记和配置同步。'),
    ('校园账号', '登录复旦 UIS，查找订阅课程和回放。'),
    ('模型服务', '配置笔记摘要、配图、检索和语音补救服务。'),
    ('摘要风格', '在保留事实核对与输出规范的前提下，调整笔记风格与单门课程要求。'),
    ('本机环境', '检查运行依赖，下载或选择本机模型。'),
)
REQUIREMENTS = {'git': 'Git', 'gh': 'GitHub CLI（gh）', 'database_key': '原笔记库的数据库密钥',
                'campus_credentials': '复旦 UIS 学号和密码', 'summary_provider': '至少一个摘要服务 API 密钥或本机 Antigravity',
                'cuda': '可用的 NVIDIA 显卡及 CUDA 驱动', 'qwen_asr': 'Qwen 识别依赖',
                'qwen_weights': 'Qwen3-ASR-1.7B 权重', 'vad_model': 'Silero VAD 模型', 'ffmpeg': 'FFmpeg'}
WINDOWS_GUIDE = 'https://github.com/Lucasuiii/iCourseNotes/blob/main/windows_app/README.md'
UIS_GUIDE = 'https://id.fudan.edu.cn'


def label(text, style=None):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    if style:
        widget.setObjectName(style)
    return widget


def button(text, action):
    control = QPushButton(text)
    control.clicked.connect(action)
    return control


def open_url(url):
    QDesktopServices.openUrl(QUrl(url))


def _set_pill_tone(widget, tone):
    widget.setProperty('tone', tone)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


class SetupDialog(QDialog):
    def __init__(self, controller, call, status, *, first_launch=False, notes=None, parent=None):
        super().__init__(parent)
        self.controller, self.call = controller, call
        self.status = status or {}
        self.first_launch = first_launch
        self._notes = list(notes or [])
        self.busy = False
        self.edits = {}
        self.setObjectName('setup')
        self.setWindowTitle('iCourseNotes 设置' if first_launch else '识别设置')
        self.resize(860, 670)
        self.setMinimumSize(740, 540)
        if parent is not None:
            apply_window_chrome(self, dark=bool(getattr(parent, '_is_dark', False)),
                                accent=getattr(parent, '_accent', 'things'),
                                surface=getattr(parent, '_surface', 'clean'))

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        content = QHBoxLayout()
        content.setSpacing(0)
        outer.addLayout(content, 1)

        self.sidebar = sidebar = QWidget()
        sidebar.setObjectName('sidebar')
        sidebar.setFixedWidth(196)
        navigation = QVBoxLayout(sidebar)
        navigation.setContentsMargins(14, 24, 14, 18)
        navigation.setSpacing(6)
        navigation.addWidget(label('iCourseNotes' if first_launch else '识别设置', 'section'))
        navigation.addWidget(label('首次引导配置' if first_launch else '本机与校园偏好', 'faint'))
        navigation.addSpacing(12)
        self.nav = QButtonGroup(self)
        self.pages = QStackedWidget()
        content.addWidget(sidebar)
        content.addWidget(self.pages, 1)
        builders = (self._workspace, self._campus, self._services, self._prompts, self._environment)
        for index, (title, description) in enumerate(SECTIONS):
            entry = QPushButton(title)
            entry.setObjectName('setupNav')
            entry.setCheckable(True)
            self.nav.addButton(entry, index)
            navigation.addWidget(entry)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            page = QWidget()
            page.setObjectName('body')
            wrap = QHBoxLayout(page)
            wrap.setContentsMargins(28, 24, 28, 24)
            box = QWidget()
            box.setMaximumWidth(580)
            wrap.addStretch()
            wrap.addWidget(box, 1)
            wrap.addStretch()
            body = QVBoxLayout(box)
            body.setContentsMargins(0, 0, 0, 0)
            body.setSpacing(14)
            head = QVBoxLayout()
            head.setSpacing(4)
            head.addWidget(label(title, 'heading'))
            head.addWidget(label(description, 'muted'))
            body.addLayout(head)
            builders[index](body)
            body.addStretch()
            scroll.setWidget(page)
            self.pages.addWidget(scroll)
        self.nav.idClicked.connect(self._show_page)
        navigation.addStretch()
        guide = button('环境安装说明', lambda: open_url(WINDOWS_GUIDE))
        guide.setObjectName('ghostButton')
        navigation.addWidget(guide)

        footer_panel = QWidget()
        footer_panel.setObjectName('footerPanel')
        footer = QHBoxLayout(footer_panel)
        footer.setContentsMargins(24, 13, 24, 13)
        footer.setSpacing(10)
        self.feedback = label('留空保留已保存的账号和密钥。', 'muted')
        footer.addWidget(self.feedback, 1)
        self.close_button = button('稍后设置' if first_launch else '关闭', self.reject)
        self.check_button = button('重新检查', self._recheck)
        self.save_button = button('保存并继续' if first_launch else '保存设置', self._save)
        self.save_button.setObjectName('primary')
        for control in (self.close_button, self.check_button, self.save_button):
            footer.addWidget(control)
        outer.addWidget(footer_panel)
        self._show_page(0 if first_launch else 1)
        self._apply_status(self.status)

    def _show_page(self, index):
        self.pages.setCurrentIndex(index)
        self.nav.button(index).setChecked(True)
        self.nav.button(index).setFocus()

    @staticmethod
    def _line():
        line = QFrame()
        line.setObjectName('setupRule')
        line.setFixedHeight(1)
        return line

    @staticmethod
    def _form(box, title):
        card = QFrame()
        card.setObjectName('card')
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(18, 16, 18, 16)
        card_layout.setSpacing(10)
        card_layout.addWidget(label(title, 'cardTitle'))
        form = QFormLayout()
        form.setContentsMargins(0, 2, 0, 0)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        card_layout.addLayout(form)
        box.addWidget(card)
        return form

    def _field(self, form, name, title, *, secret=False, folder=None):
        edit = QLineEdit()
        edit.setAccessibleName(title)
        caption = label(title)
        caption.setFixedWidth(144)
        caption.setBuddy(edit)
        if secret:
            edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.edits[name] = edit
        if folder is None:
            form.addRow(caption, edit)
        else:
            edit.setObjectName('monoField')
            row = QWidget()
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(8)
            layout.addWidget(edit, 1)
            layout.addWidget(button('浏览…', lambda: self._browse_path(edit, folder)))
            form.addRow(caption, row)
        return edit

    def _workspace(self, box):
        form = self._form(box, '项目目录')
        from windows_app.accounts import choose
        form.addRow('本机账号', button('新建或打开独立账号…', lambda: choose(self)))
        form.addRow('本机工作区', label(str(self.controller.workspace), 'muted'))
        self.import_hint = label('', 'muted')
        form.addRow(self.import_hint)
        row = QWidget()
        actions = QHBoxLayout(row)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        self.suggested = button('导入检测到的项目', self._import_suggested)
        actions.addWidget(self.suggested)
        actions.addWidget(button('关联已有项目…', self._choose_project))
        actions.addStretch()
        form.addRow(row)

        note = self._form(box, '笔记与同步')
        self._field(note, 'DB_ENCRYPTION_KEY', '数据库密钥', secret=True)
        note.addRow(label('已有笔记库需要原数据库密钥。', 'muted'))
        self._field(note, 'GITHUB_REPOSITORY', 'GitHub 仓库')
        self._field(note, 'GH_TOKEN', 'GitHub 访问令牌', secret=True)
        note.addRow(label('可选。也可沿用 GitHub CLI 登录。', 'muted'))
        self.reader = label('', 'statusPill')
        self.reader.setWordWrap(False)
        self.reader.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        note.addRow(self.reader)

        email_card = QFrame()
        email_card.setObjectName('card')
        email_layout = QVBoxLayout(email_card)
        email_layout.setContentsMargins(18, 14, 18, 14)
        email_layout.setSpacing(10)
        self.email_toggle = QCheckBox('发布邮件（可选）')
        email_layout.addWidget(self.email_toggle)
        self.email_panel = QWidget()
        fields = QFormLayout(self.email_panel)
        fields.setContentsMargins(0, 4, 0, 0)
        fields.setHorizontalSpacing(14)
        fields.setVerticalSpacing(10)
        self._field(fields, 'SMTP_EMAIL', 'QQ 发件邮箱')
        self._field(fields, 'SMTP_PASSWORD', 'SMTP 授权码', secret=True)
        self._field(fields, 'RECEIVER_EMAILS', '收件邮箱')
        fields.addRow(label('发布时勾选发送才会使用。多个收件邮箱用逗号分隔。', 'muted'))
        self.email_panel.hide()
        self.email_toggle.toggled.connect(self.email_panel.setVisible)
        email_layout.addWidget(self.email_panel)
        box.addWidget(email_card)

    def _campus(self, box):
        form = self._form(box, '复旦 UIS')
        self._field(form, 'STUID', '学号')
        self._field(form, 'UISPSW', 'UIS 密码', secret=True)
        self._field(form, 'UIS_OTP_SECRET', '二次验证密钥（TOTP）', secret=True)
        form.addRow(label('UIS 要求验证器时，填写绑定时的 Base32 密钥。手机上不断变化的六位验证码只用于当次验证。', 'muted'))
        form.addRow('', button('绑定校园动态口令…', self._enroll))
        form.addRow('', button('打开复旦 UIS', lambda: open_url(UIS_GUIDE)))
        course = self._form(box, '订阅课程')
        self.follow = QCheckBox('本地沿用云端笔记库订阅')
        course.addRow('', self.follow)
        self._field(course, 'COURSE_IDS', '本地课程 ID')
        self.edits['COURSE_IDS'].textEdited.connect(lambda _: self.follow.setChecked(False))
        self.cloud = QLineEdit()
        course.addRow('云端课程 ID', self.cloud)
        course.addRow('', button('从本学期课表选择…', self._choose_courses))
        course.addRow('', button('更新云端订阅…', self._update_cloud))
        course.addRow(label('本地关闭沿用并留空可暂停默认检查。云端显示本机上次提交的清单，清空后需单独更新并确认。', 'muted'))

    def _enroll(self):
        if not self.edits['STUID'].text().strip() or not self.edits['UISPSW'].text():
            self.feedback.setText('绑定前请重新填写学号与 UIS 密码。')
            return
        from windows_app.enrollment import EnrollmentDialog
        dialog = EnrollmentDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def _services(self, box):
        agy_card = self._form(box, '本机 Antigravity（免 API 密钥）')
        self.agy = QCheckBox('使用本机 Antigravity（agy）成稿与看图配图')
        agy_card.addRow(self.agy)
        self.agy_model = QComboBox()
        for model_id, title in AGY_MODELS:
            self.agy_model.addItem(title, model_id)
        model_label = label('Antigravity 模型')
        model_label.setFixedWidth(144)
        model_label.setBuddy(self.agy_model)
        agy_card.addRow(model_label, self.agy_model)
        self.agy_hint = label('', 'muted')
        agy_card.addRow(self.agy_hint)
        self.agy.toggled.connect(self.agy_model.setEnabled)

        from windows_app.ai_ui import RoutingPanel
        compatible = self._form(box, 'AI 服务 · API 与本机命令行')
        compatible.addRow(label('添加服务后可分别选择模型。上方全局 Antigravity 开关优先用于识别。润色使用下方指定服务。', 'muted'))
        self.routing = RoutingPanel(self)
        compatible.addRow(self.routing)
        form = self._form(box, '内置服务')
        form.addRow(label('选用内置服务时填写至少一个密钥。已配置 DeepSeek 时优先用它读图和复核。', 'muted'))
        for key, title in (('DEEPSEEK_API_KEY', 'DeepSeek API 密钥'), ('GEMINI_API_KEY', 'Gemini API 密钥'),
                           ('DASHSCOPE_API_KEY', 'DashScope API 密钥')):
            self._field(form, key, title, secret=True)
        optional = self._form(box, '可选服务')
        self._field(optional, 'TAVILY_API_KEY', 'Tavily API 密钥', secret=True)
        self.doubao = QCheckBox('遇到识别缺口时使用豆包')
        optional.addRow(self.doubao)
        self.doubao_field = self._field(optional, 'DOUBAO_ASR_API_KEY', '豆包 ASR API 密钥', secret=True)
        self.doubao.toggled.connect(self.doubao_field.setEnabled)

    def _prompts(self, box):
        self.prompts_error = label('')
        box.addWidget(self.prompts_error)
        self.prompts_panel = SummaryPromptsPanel(self, notes=self._notes)
        box.addWidget(self.prompts_panel)

    def _environment(self, box):
        checks = self._form(box, '依赖检查')
        self.gpu = label('', 'statusPill')
        self.gpu.setWordWrap(False)
        self.gpu.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        self.environment = label('', 'statusPill')
        self.environment.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        checks.addRow('显卡', self.gpu)
        checks.addRow('状态', self.environment)
        paths = self._form(box, '模型文件')
        self._field(paths, 'model', 'Qwen3-ASR 权重', folder=True)
        self._field(paths, 'vad_model', 'Silero VAD', folder=False)
        self.download = button('下载固定版本的识别模型…', self._download)
        paths.addRow(self.download)
        paths.addRow(label('已开始的任务继续使用原模型。清空自选模型路径并保存可改用自动缓存。', 'muted'))

    @staticmethod
    def _requirements(codes, ready):
        if not codes:
            return ready
        return '待配置 · ' + '、'.join(REQUIREMENTS.get(item, item) for item in codes)

    def _apply_status(self, status, *, initial=True):
        self.status = status
        names = set(status.get('configured', []))
        for key, edit in self.edits.items():
            if key not in ('model', 'vad_model', 'COURSE_IDS'):
                edit.setPlaceholderText('已配置' if key in names else '')
        course_edit = self.edits['COURSE_IDS']
        saved_courses = status.get('course_ids') or ''
        if initial or not course_edit.isModified():
            course_edit.setText(saved_courses)
        if initial:
            self.routing.load(status.get("ai", {}))
            self.follow.setChecked(status.get('local_course_mode', 'follow') == 'follow')
            self.cloud.setText(status.get('cloud_courses', ''))
        course_edit.setPlaceholderText('例如 39081,37260,40103（多门用英文逗号分隔）')
        self.edits['DB_ENCRYPTION_KEY'].setReadOnly('DB_ENCRYPTION_KEY' in names)
        self.edits['GITHUB_REPOSITORY'].setReadOnly('DB_ENCRYPTION_KEY' in names)
        self.edits['GITHUB_REPOSITORY'].setPlaceholderText(status.get('repository', ''))
        for key, fallback in (('model', 'model_path'), ('vad_model', 'vad_path')):
            edit = self.edits[key]
            path = status.get(fallback) or ''
            if initial or not edit.isModified():
                edit.setText(path if key in names else '')
            edit.setPlaceholderText(path if key not in names else '')
        if initial:
            self.agy.setChecked(bool(status.get('agy_enabled')))
            chosen_agy = normalize_agy_model(status.get('agy_model'))
            if self.agy_model.findData(chosen_agy) == -1 and AGY_MODEL_PATTERN.fullmatch(chosen_agy):
                self.agy_model.addItem(chosen_agy, chosen_agy)
            index = self.agy_model.findData(chosen_agy)
            if index >= 0:
                self.agy_model.setCurrentIndex(index)
            self.doubao.setChecked(bool(status.get('doubao_enabled')))
        self.agy_model.setEnabled(self.agy.isChecked())
        self.agy_hint.setText(
            '已检测到本机 agy CLI。Gemini 写初稿，流程包含作业读图、配图和理论复核。'
            if status.get('agy_available')
            else '尚未检测到本机 agy CLI；请先安装并登录 Antigravity 后点“重新检查”。'
        )
        self.doubao_field.setEnabled(self.doubao.isChecked())
        self.import_hint.setText(status.get('suggested_project') or '可从旧项目导入，已保存的配置会保留。')
        self.suggested.setVisible(bool(status.get('suggested_project')))

        reader_missing = status.get('reader_missing')
        self.reader.setText(self._requirements(reader_missing, '笔记读取配置齐备'))
        _set_pill_tone(self.reader, 'warning' if reader_missing else 'success')

        rec_missing = status.get('recognition_missing')
        self.environment.setText(self._requirements(rec_missing, '课堂识别配置齐备'))
        _set_pill_tone(self.environment, 'warning' if rec_missing else 'success')

        gpu_name = status.get('gpu')
        self.gpu.setText(gpu_name or '尚未检测到 CUDA 显卡')
        _set_pill_tone(self.gpu, 'success' if gpu_name else 'warning')

        self.download.setEnabled('model' not in names and 'qwen_weights' in status.get('missing', []))
        if not self.prompts_panel.dirty:
            self._load_prompts(status.get('summary_prompts'))

    def _load_prompts(self, snapshot):
        from src.ai.summary_prompts import prompt_snapshot
        try:
            if not isinstance(snapshot, dict):
                loader = getattr(self.controller, 'summary_prompts', None)
                snapshot = loader() if callable(loader) else prompt_snapshot()
            if not isinstance(snapshot, dict):
                raise ValueError('摘要风格配置格式无效')
            self.prompts_panel.load(snapshot)
        except (ClientError, ValueError, OSError) as error:
            self.prompts_panel.setEnabled(False)
            self.prompts_error.setText(f'摘要风格加载失败：{error}。修复后请重新检查设置。')
            self.prompts_error.show()
            return
        self.prompts_error.hide()
        self.prompts_panel.setEnabled(True)

    def _browse_path(self, field, folder):
        if folder:
            chosen = QFileDialog.getExistingDirectory(self, '选择 Qwen 模型目录')
        else:
            chosen, _ = QFileDialog.getOpenFileName(self, '选择 Silero VAD', '', 'ONNX 模型 (*.onnx)')
        if chosen:
            field.setText(chosen)
            field.setModified(True)

    def _choose_project(self):
        chosen = QFileDialog.getExistingDirectory(self, '关联已有 iCourseNotes 项目')
        if chosen:
            self._import(chosen)

    def _import_suggested(self):
        if chosen := self.status.get('suggested_project'):
            self._import(chosen)

    def _import(self, path):
        self._perform(lambda: self.controller.import_project(path), '正在读取旧项目配置…', '旧项目配置已导入。')

    def _download(self):
        self._perform(self._download_and_check, '正在下载权重，完成后会重新检查…', '模型下载完成。')

    def _download_and_check(self):
        self.controller.prepare_model()
        return self.controller.settings()

    def _update_cloud(self):
        repo = self.status.get('repository', '')
        if not repo or self.edits['GITHUB_REPOSITORY'].text().strip() not in ('', repo):
            self.feedback.setText('请先保存同步仓库。')
            return
        ids = ','.join(dict.fromkeys(i.strip() for i in self.cloud.text().split(',') if i.strip()))
        if not ids and self.cloud.text().strip():
            self.feedback.setText('请检查云端课程 ID。')
            return
        title = '替换云端全部课程？' if ids else '暂停云端自动识别？'
        message = (f'{repo} 的 COURSE_IDS 将替换为 {ids}。未列出的课程将停止自动识别，包括其他学期。'
                   if ids else f'将清空 {repo} 所有学期的云端订阅。已有笔记不会删除。')
        if QMessageBox.question(self, title, message,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel) == QMessageBox.StandardButton.Yes:
            self._perform(lambda: self.controller.update_cloud(repo, ids), '正在更新云端…', '',
                          handle=lambda _: self.feedback.setText('已更新云端，下次运行生效。'))

    def _choose_courses(self):
        login = {k: self.edits[k].text() for k in ('STUID', 'UISPSW', 'UIS_OTP_SECRET') if self.edits[k].text()}

        def choose(rows):
            if not rows:
                self.feedback.setText('本学期暂无课程，原有选择已保留。')
                return
            field = self.edits['COURSE_IDS']
            saved = [i.strip() for i in field.text().split(',') if i.strip()]
            cloud = [i.strip() for i in self.cloud.text().split(',') if i.strip()]
            picker = CoursePicker(self, rows, saved=saved, cloud=cloud)
            if picker.exec():
                field.setText(','.join(picker.selected()))
                field.setModified(True)
                self.follow.setChecked(False)
                self.cloud.setText(','.join(picker.selected_cloud()))
                self.feedback.setText('请保存本地设置。云端清单需单独更新。')
            picker.deleteLater()


        self._perform(lambda: self.controller.courses(login), '正在读取本学期课表…', '', handle=choose)

    def _recheck(self):
        self._perform(self.controller.settings, '正在检查本机设置…', '本机设置检查完成。', initialize=False)

    def _save(self):
        data = {key: edit.text() for key, edit in self.edits.items()
                if edit.text().strip() and not edit.isReadOnly()
                and (key != 'COURSE_IDS' or edit.text().strip() != (self.status.get('course_ids') or '').strip())}
        if self.routing.dirty:
            data['ai_profiles'] = self.routing.value()
        mode = 'follow' if self.follow.isChecked() else 'custom'
        if mode != self.status.get('local_course_mode', 'follow') or 'COURSE_IDS' in data or (
                mode == 'custom' and self.edits['COURSE_IDS'].isModified()):
            data['local_course_mode'] = mode
            if mode == 'custom':
                data['COURSE_IDS'] = self.edits['COURSE_IDS'].text().strip()
        names = set(self.status.get('configured', []))
        if 'model' in names and not self.edits['model'].text().strip():
            data['model'] = ''
        if bool(self.status.get('agy_enabled')) != self.agy.isChecked():
            data['AGY_ENABLED'] = self.agy.isChecked()
        selected_agy_model = self.agy_model.currentData() or DEFAULT_AGY_MODEL
        if selected_agy_model != normalize_agy_model(self.status.get('agy_model')) or (
            self.agy.isChecked() and 'AGY_MODEL' not in names
        ):
            data['AGY_MODEL'] = selected_agy_model
        if bool(self.status.get('doubao_enabled')) != self.doubao.isChecked():
            data['DOUBAO_ASR_ENABLED'] = self.doubao.isChecked()
        prompts_dirty = self.prompts_panel.isEnabled() and self.prompts_panel.dirty
        prompts_payload = self.prompts_panel.payload() if prompts_dirty else None

        def save_all():
            if prompts_payload is not None:
                if data:
                    return self.controller.save_settings(data, prompts=prompts_payload)
                self.controller.save_summary_prompts(prompts_payload)
                return self.status
            return self.controller.save_settings(data)

        self._perform(save_all, '正在保存设置…', '设置已保存。', close=True)

    def _perform(self, action, pending, success, *, close=False, initialize=True, handle=None):
        self.busy = True
        for part in (self.pages, self.close_button, self.check_button, self.save_button):
            part.setEnabled(False)
        self.feedback.setText(pending)

        def run():
            try:
                return action(), None
            except ClientError as error:
                return None, str(error)

        def done(result):
            self.busy = False
            for part in (self.pages, self.close_button, self.check_button, self.save_button):
                part.setEnabled(True)
            status, error = result
            if error:
                self.feedback.setText(error)
                return
            if handle:
                handle(status)
                return
            self._apply_status(status, initial=initialize)
            self.feedback.setText(success)
            if close:
                self.accept()

        self.call(run, done, error=False, on_error=lambda: done((None, '操作未完成，请检查本机文件和运行环境。')))

    def reject(self):
        if not self.busy:
            super().reject()

"""Windows port of the Mac desktop setup layout."""
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QDialog, QFileDialog, QFormLayout, QFrame, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

from windows_app.settings import ClientError

SECTIONS = (
    ('工作区', '连接已有项目、读取笔记和配置同步。'),
    ('校园账号', '登录复旦 UIS，查找订阅课程和回放。'),
    ('模型服务', '配置笔记摘要、配图、检索和语音补救服务。'),
    ('本机环境', '检查运行依赖，下载或选择本机模型。'),
)
REQUIREMENTS = {'git': 'Git', 'gh': 'GitHub CLI（gh）', 'database_key': '原笔记库的数据库密钥',
                'campus_credentials': '复旦 UIS 学号和密码', 'summary_provider': '至少一个摘要服务 API 密钥',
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


class SetupDialog(QDialog):
    def __init__(self, controller, call, status, *, first_launch=False, parent=None):
        super().__init__(parent)
        self.controller, self.call = controller, call
        self.status = status or {}
        self.first_launch = first_launch
        self.busy = False
        self.edits = {}
        self.setObjectName('setup')
        self.setWindowTitle('iCourseNotes 设置' if first_launch else '识别设置')
        self.resize(830, 655)
        self.setMinimumSize(720, 525)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        content = QHBoxLayout()
        content.setSpacing(0)
        outer.addLayout(content, 1)

        sidebar = QWidget()
        sidebar.setObjectName('sidebar')
        sidebar.setFixedWidth(184)
        navigation = QVBoxLayout(sidebar)
        navigation.setContentsMargins(13, 27, 13, 20)
        navigation.setSpacing(5)
        navigation.addWidget(label('iCourseNotes 设置' if first_launch else '识别设置', 'section'))
        navigation.addSpacing(12)
        self.nav = QButtonGroup(self)
        self.pages = QStackedWidget()
        content.addWidget(sidebar)
        content.addWidget(self.pages, 1)
        builders = (self._workspace, self._campus, self._services, self._environment)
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
            wrap.setContentsMargins(25, 25, 25, 25)
            box = QWidget()
            box.setMaximumWidth(570)
            wrap.addStretch()
            wrap.addWidget(box, 1)
            wrap.addStretch()
            body = QVBoxLayout(box)
            body.setSpacing(12)
            body.addWidget(label(title, 'heading'))
            body.addWidget(label(description, 'muted'))
            body.addWidget(self._line())
            builders[index](body)
            body.addStretch()
            scroll.setWidget(page)
            self.pages.addWidget(scroll)
        self.nav.idClicked.connect(self._show_page)
        navigation.addStretch()
        navigation.addWidget(button('环境安装说明', lambda: open_url(WINDOWS_GUIDE)))
        outer.addWidget(self._line())

        footer_panel = QWidget()
        footer_panel.setObjectName('body')
        footer = QHBoxLayout(footer_panel)
        footer.setContentsMargins(22, 13, 22, 13)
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
        box.addSpacing(5)
        box.addWidget(label(title, 'section'))
        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(9)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        box.addLayout(form)
        return form

    def _field(self, form, name, title, *, secret=False, folder=None):
        edit = QLineEdit()
        edit.setAccessibleName(title)
        caption = label(title)
        caption.setFixedWidth(132)
        caption.setBuddy(edit)
        if secret:
            edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.edits[name] = edit
        if folder is None:
            form.addRow(caption, edit)
        else:
            row = QWidget()
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.addWidget(edit, 1)
            layout.addWidget(button('浏览…', lambda: self._browse_path(edit, folder)))
            form.addRow(caption, row)
        return edit

    def _workspace(self, box):
        form = self._form(box, '项目目录')
        form.addRow('本机工作区', label(str(self.controller.workspace), 'muted'))
        self.import_hint = label('', 'muted')
        form.addRow(self.import_hint)
        row = QWidget()
        actions = QHBoxLayout(row)
        actions.setContentsMargins(0, 0, 0, 0)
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
        self.reader = label('', 'muted')
        note.addRow(self.reader)

        self.email_toggle = QCheckBox('发布邮件（可选）')
        box.addWidget(self.email_toggle)
        self.email_panel = QWidget()
        fields = QFormLayout(self.email_panel)
        fields.setContentsMargins(0, 0, 0, 0)
        self._field(fields, 'SMTP_EMAIL', 'QQ 发件邮箱')
        self._field(fields, 'SMTP_PASSWORD', 'SMTP 授权码', secret=True)
        self._field(fields, 'RECEIVER_EMAILS', '收件邮箱')
        fields.addRow(label('发布时勾选发送才会使用。多个收件邮箱用逗号分隔。', 'muted'))
        self.email_panel.hide()
        self.email_toggle.toggled.connect(self.email_panel.setVisible)
        box.addWidget(self.email_panel)

    def _campus(self, box):
        form = self._form(box, '复旦 UIS')
        self._field(form, 'STUID', '学号')
        self._field(form, 'UISPSW', 'UIS 密码', secret=True)
        self._field(form, 'UIS_OTP_SECRET', '二次验证密钥（TOTP）', secret=True)
        form.addRow(label('UIS 要求验证器时，填写绑定时的 Base32 密钥。手机上不断变化的六位验证码只用于当次验证。', 'muted'))
        form.addRow('', button('打开复旦 UIS', lambda: open_url(UIS_GUIDE)))
        course = self._form(box, '订阅课程')
        self._field(course, 'COURSE_IDS', '课程 ID')
        course.addRow(label('云端笔记库暂无订阅记录时使用。多门课程用英文逗号分隔。', 'muted'))

    def _services(self, box):
        form = self._form(box, '摘要和配图')
        form.addRow(label('摘要至少需要一个服务密钥。理论摘要复核和作业配图使用 DeepSeek。', 'muted'))
        for key, title in (('DEEPSEEK_API_KEY', 'DeepSeek API 密钥'), ('GEMINI_API_KEY', 'Gemini API 密钥'),
                           ('DASHSCOPE_API_KEY', 'DashScope API 密钥')):
            self._field(form, key, title, secret=True)
        optional = self._form(box, '可选服务')
        self._field(optional, 'TAVILY_API_KEY', 'Tavily API 密钥', secret=True)
        self.doubao = QCheckBox('遇到识别缺口时使用豆包')
        optional.addRow(self.doubao)
        self.doubao_field = self._field(optional, 'DOUBAO_ASR_API_KEY', '豆包 ASR API 密钥', secret=True)
        self.doubao.toggled.connect(self.doubao_field.setEnabled)

    def _environment(self, box):
        checks = self._form(box, '依赖检查')
        self.gpu = label('', 'muted')
        self.environment = label('', 'muted')
        checks.addRow('显卡', self.gpu)
        checks.addRow(self.environment)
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
            if key not in ('model', 'vad_model'):
                edit.setPlaceholderText('已配置' if key in names else '')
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
            self.doubao.setChecked(bool(status.get('doubao_enabled')))
        self.doubao_field.setEnabled(self.doubao.isChecked())
        self.import_hint.setText(status.get('suggested_project') or '可从旧项目导入，已保存的配置会保留。')
        self.suggested.setVisible(bool(status.get('suggested_project')))
        self.reader.setText(self._requirements(status.get('reader_missing'), '笔记读取配置齐备'))
        self.environment.setText(self._requirements(status.get('recognition_missing'), '课堂识别配置齐备'))
        self.gpu.setText(status.get('gpu') or '尚未检测到 CUDA 显卡')
        self.download.setEnabled('model' not in names and 'qwen_weights' in status.get('missing', []))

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

    def _recheck(self):
        self._perform(self.controller.settings, '正在检查本机设置…', '本机设置检查完成。', initialize=False)

    def _save(self):
        data = {key: edit.text() for key, edit in self.edits.items()
                if edit.text().strip() and not edit.isReadOnly()}
        names = set(self.status.get('configured', []))
        if 'model' in names and not self.edits['model'].text().strip():
            data['model'] = ''
        if bool(self.status.get('doubao_enabled')) != self.doubao.isChecked():
            data['DOUBAO_ASR_ENABLED'] = self.doubao.isChecked()
        self._perform(lambda: self.controller.save_settings(data), '正在保存设置…', '设置已保存。', close=True)

    def _perform(self, action, pending, success, *, close=False, initialize=True):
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
            self._apply_status(status, initial=initialize)
            self.feedback.setText(success)
            if close:
                self.accept()

        self.call(run, done, error=False, on_error=lambda: done((None, '操作未完成，请检查本机文件和运行环境。')))

    def reject(self):
        if not self.busy:
            super().reject()

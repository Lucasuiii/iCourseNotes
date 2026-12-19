"""Editable API profiles and per-task routing for the Windows setup window."""
from uuid import uuid4

from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QSpinBox, QWidget)

from src.ai.cli_provider import EFFORTS
from src.ai.desktop_api import LOCAL_KINDS
from windows_app.ai_services import TASK_NAMES
from windows_app.settings import ClientError


class ServiceEditor(QDialog):
    def __init__(self, parent, service):
        super().__init__(parent)
        self.setup = parent
        self.uid = service.get('id') or uuid4().hex
        self.setWindowTitle('AI 服务')
        self.setMinimumWidth(480)
        layout = QFormLayout(self)
        self.name = QLineEdit(service.get('name', ''))
        self.kind = QComboBox()
        for text, kind in [('OpenAI 兼容', 'openai'), ('Anthropic 兼容', 'anthropic'), ('DeepSeek 官方', 'deepseek'),
                           ('Antigravity', 'antigravity'), ('Claude Code', 'claude'), ('Codex', 'codex')]:
            self.kind.addItem(text, kind)
        self.kind.setCurrentIndex(self.kind.findData(service.get('kind', 'openai')))
        self.base = QLineEdit(service.get('base', ''))
        self.key = QLineEdit(service.get('key', ''))
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        if service:
            self.key.setPlaceholderText('留空沿用原密钥，更换地址或协议需重填')
        self.model = QComboBox()
        self.model.setEditable(True)
        self.model.setEditText(service.get('model', ''))
        self.model.lineEdit().setPlaceholderText('输入模型 ID 或获取列表')
        self.effort = QComboBox()
        self.limit = QSpinBox()
        self.limit.setRange(256, 131072)
        self.limit.setValue(service.get('maxTokens', 8192))
        self.fetch = QPushButton('获取模型列表')
        self.fetch.clicked.connect(self.refresh)
        self.notice = QLabel('请使用可信的服务地址，课堂内容会发送给所选服务。')
        self.notice.setWordWrap(True)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        for title, field in [('名称', self.name), ('协议', self.kind), ('Base URL', self.base),
                             ('API Key', self.key), ('默认模型', self.model), ('', self.fetch),
                             ('推理强度', self.effort), ('最大输出 Token', self.limit)]:
            layout.addRow(title, field)
        layout.addRow(self.notice)
        layout.addRow(self.buttons)
        self.kind.currentIndexChanged.connect(self.protocol_changed)
        self.protocol_changed()
        self.effort.setCurrentIndex(max(0, self.effort.findData(service.get('effort'))))
        self.kind.currentIndexChanged.connect(self.key.clear)

    def protocol_changed(self):
        kind = self.kind.currentData()
        local = kind in LOCAL_KINDS
        for field in (self.base, self.key, self.limit):
            self.layout().setRowVisible(field, not local)
        if local:
            self.base.clear()
            self.key.clear()
        self.effort.clear()
        self.effort.addItem('沿用任务默认', None)
        levels = EFFORTS.get(kind, ('off', 'low', 'high', 'max') if kind == 'deepseek' else ())
        for level in levels:
            self.effort.addItem(level, level)
        self.layout().setRowVisible(self.effort, bool(levels))
        official = kind == 'deepseek'
        self.base.setReadOnly(official)
        self.base.setPlaceholderText('https://api.example.com/v1')
        if official:
            self.base.setText('https://api.deepseek.com/v1')
        elif self.base.text() == 'https://api.deepseek.com/v1':
            self.base.clear()

    def value(self):
        return dict(id=self.uid, name=self.name.text().strip(), kind=self.kind.currentData(),
                    base=self.base.text().strip().rstrip('/'), key=self.key.text().strip(),
                    effort=self.effort.currentData(), model=self.model.currentText().strip(), maxTokens=self.limit.value())

    def accept(self):
        if not self.value()['name'] or not self.value()['model'] or (self.base.isVisible() and not self.value()['base']):
            self.notice.setText('请填写名称、基础地址和模型 ID。')
            return
        super().accept()

    def reject(self):
        if self.fetch.isEnabled():
            super().reject()

    def refresh(self):
        service = self.value()
        self.fetch.setEnabled(False)
        self.buttons.setEnabled(False)
        self.notice.setText('正在读取模型列表…')

        def request():
            try:
                return self.setup.controller.list_models(service), ''
            except ClientError as error:
                return [], str(error)

        def done(result):
            self.fetch.setEnabled(True)
            self.buttons.setEnabled(True)
            if service != self.value():
                self.notice.setText('配置已变化，请重新获取。')
                return
            models, error = result
            self.notice.setText(error or f'已获取 {len(models)} 个模型')
            if models:
                self.model.clear()
                self.model.addItems(list(models))
                if isinstance(models, dict):
                    from PySide6.QtCore import Qt
                    for index, title in enumerate(models.values()):
                        self.model.setItemData(index, title, Qt.ItemDataRole.ToolTipRole)
                self.model.setCurrentText(service['model'] or self.model.itemText(0))

        self.setup.call(request, done, error=False, on_error=lambda: done(([], '获取失败，请手动填写。')))


class RoutingPanel(QWidget):
    def __init__(self, setup):
        super().__init__(setup)
        self.setup = setup
        self.services = []
        self.dirty = False
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.primary = QComboBox()
        self.primary.currentIndexChanged.connect(self.changed)
        form.addRow('默认服务', self.primary)
        row = QHBoxLayout()
        self.profile = QComboBox()
        row.addWidget(self.profile, 1)
        for text, action in [('添加', lambda: self.edit(None)), ('编辑', lambda: self.profile.count() and self.edit(self.profile.currentData())),
                             ('移除', self.remove)]:
            button = QPushButton(text)
            button.clicked.connect(action)
            row.addWidget(button)
        form.addRow('服务管理', row)
        self.tasks = {}
        for task, title in dict(TASK_NAMES, handout='讲义润色').items():
            select = QComboBox()
            select.currentIndexChanged.connect(self.changed)
            model = QLineEdit()
            model.setPlaceholderText('沿用服务模型')
            model.textEdited.connect(self.changed)
            row = QHBoxLayout()
            row.addWidget(select, 1)
            row.addWidget(model, 1)
            form.addRow(title, row)
            self.tasks[task] = (select, model)
        self.load({})

    def changed(self):
        self.dirty = True
        for box, model in self.tasks.values():
            box.setEnabled(bool(self.primary.currentData()))
            model.setEnabled(bool(self.primary.currentData()))

    def value(self):
        return dict(services=list(self.services), primary=self.primary.currentData(),
                    tasks={k: dict(service=box.currentData(), model=model.text().strip())
                           for k, (box, model) in self.tasks.items()})

    def load(self, data, dirty=False):
        self.services = list(data.get('services', []))
        self.profile.clear()
        for s in self.services:
            self.profile.addItem(s['name'], s['id'])
        for task, (box, model) in self.tasks.items():
            item = data.get('tasks', {}).get(task, {})
            self.populate(box, '跟随默认', item.get('service'))
            model.setText(item.get('model', ''))
        self.populate(self.primary, '内置服务', data.get('primary'))
        self.changed()
        self.dirty = dirty

    def populate(self, box, title, selected):
        box.clear()
        box.addItem(title, None)
        for s in self.services:
            box.addItem(s['name'], s['id'])
        box.setCurrentIndex(max(0, box.findData(selected)))

    def edit(self, uid):
        old = next((s for s in self.services if s['id'] == uid), {})
        dialog = ServiceEditor(self.setup, old)
        if dialog.exec():
            item = dialog.value()
            config = self.value()
            if old:
                config['services'][self.services.index(old)] = item
            else:
                config['services'].append(item)
                if not config['primary']:
                    config['primary'] = item['id']
            self.load(config, True)
            self.profile.setCurrentIndex(self.profile.findData(item['id']))
        dialog.deleteLater()

    def remove(self):
        uid = self.profile.currentData()
        if uid:
            config = self.value()
            config['services'] = [s for s in self.services if s['id'] != uid]
            self.load(config, True)

"""Interactive UIS enrollment using the shared account-center state machine."""
import base64

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QDialog, QLabel, QLineEdit, QMessageBox, QPushButton, QSlider, QVBoxLayout

from scripts.mac_otp_enrollment import Enrollment, EnrollmentError


class EnrollmentDialog(QDialog):
    def __init__(self, setup):
        super().__init__(setup)
        self.setup = setup
        self.setWindowTitle('绑定校园动态口令')
        self.flow = Enrollment()
        self.busy = False
        box = QVBoxLayout(self)
        self.info = QLabel('将使用填写的学号和密码登录复旦账号中心。已有验证器时建议导入原密钥。')
        self.info.setTextFormat(Qt.TextFormat.PlainText)
        self.info.setWordWrap(True)
        self.image = QLabel()
        self.piece = QLabel(self.image)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.valueChanged.connect(lambda x: self.piece.move(x, 0))
        self.code = QLineEdit()
        self.action = QPushButton('登录账号中心')
        self.action.clicked.connect(self.advance)
        self.retry = QPushButton()
        self.retry.clicked.connect(lambda: self.send('refresh' if self.flow.stage == 'puzzle' else 'send'))
        for widget in (self.info, self.image, self.slider, self.code, self.action, self.retry):
            box.addWidget(widget)
        self.resize(410, 180)
        self.update_stage({})

    def reject(self):
        if self.flow.stage == 'confirmed' and not self.busy:
            if QMessageBox.question(self, '尚未保存', '关闭将丢失新密钥，可能需要重新绑定。仍要关闭？',
                                    defaultButton=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
        if not self.busy:
            super().reject()

    def advance(self):
        stage = self.flow.stage
        if stage == 'start':
            self.send('login', dict(student=self.setup.edits['STUID'].text().strip(),
                                    password=self.setup.edits['UISPSW'].text()))
        elif stage == 'sms':
            if QMessageBox.question(self, '确认绑定', '学校可能替换原验证器。确认绑定并立即保存学号、密码及新密钥？',
                                    defaultButton=QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
                self.send('bind', self.code.text().strip())
        elif stage == 'captcha':
            self.send('captcha', self.code.text().strip())
        elif stage == 'puzzle':
            self.send('solve', self.slider.value())
        elif stage == 'mobile':
            self.send('send')
        elif stage == 'confirmed':
            self.persist()

    def send(self, action, value=''):
        def run():
            try:
                return self.flow.step(action, value)
            except EnrollmentError as exc:
                return dict(message=str(exc), failed=self.flow.stage != 'sms')
            except Exception:
                return dict(message='账号中心未返回有效结果，请检查绑定状态。', failed=True)
        self.busy = True
        self.setEnabled(False)
        self.setup.call(run, self.update_stage)

    def update_stage(self, data):
        self.busy = False
        self.setEnabled(True)
        if data.get('failed'):
            self.flow = Enrollment()
        stage = self.flow.stage
        self.code.clear()
        self.code.setVisible(stage in ('sms', 'captcha'))
        self.code.setEchoMode(QLineEdit.EchoMode.Password if stage == 'sms' else QLineEdit.EchoMode.Normal)
        self.image.setVisible('image' in data)
        self.slider.setVisible(stage == 'puzzle')
        self.piece.setVisible(stage == 'puzzle')
        self.retry.setVisible(stage in ('sms', 'puzzle'))
        self.retry.setText('更换拼图' if stage == 'puzzle' else '重新发送短信')
        if 'image' in data:
            for key, label in [('image', self.image), ('piece', self.piece)]:
                if key in data:
                    pix = QPixmap()
                    pix.loadFromData(base64.b64decode(data[key]))
                    label.setPixmap(pix)
                    label.setFixedSize(pix.size())
            self.slider.setRange(0, max(0, self.image.width()-self.piece.width()))
            self.slider.setValue(0)
        self.action.setText(dict(start='登录账号中心', captcha='提交图片验证码', puzzle='确认拼图位置',
                                 mobile='发送短信验证码', sms='验证并绑定…', confirmed='重试保存')[stage])
        self.info.setText(data.get('message') or dict(mobile=f"手机尾号 {data.get('phone', '')}",
                          captcha='请输入图片验证码', puzzle='拖动滑块完成拼图', sms='请输入短信验证码',
                          confirmed='学校已确认绑定，请保存。').get(stage, self.info.text()))
        if stage == 'confirmed':
            self.secret = data['secret']
            self.persist()

    def persist(self):
        payload = {key: self.setup.edits[key].text() for key in ('STUID', 'UISPSW')}
        payload['UIS_OTP_SECRET'] = self.secret
        self.setEnabled(False)
        self.busy = True

        def finish(status=None):
            self.busy = False
            self.setEnabled(True)
            if status is None:
                self.info.setText('学校已绑定，本机保存失败，请重试保存。')
                return
            self.setup.status = status
            for key in payload:
                self.setup.edits[key].clear()
            self.setup.feedback.setText('已绑定并保存校园账号。')
            self.accept()
        self.setup.call(lambda: self.setup.controller.save_settings(payload), finish, on_error=finish)

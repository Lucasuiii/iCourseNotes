"""One client process per workspace, preserving the original installation paths."""
from pathlib import Path
import sys
from uuid import uuid4
from PySide6.QtCore import QProcess, QSettings
from PySide6.QtWidgets import QInputDialog, QMessageBox

from windows_app.settings import ROOT, default_workspace


def accounts():
    settings = QSettings('iCourseNotes', 'LocalAccounts')
    root = default_workspace()
    choices = {'默认账号': root}
    for uid in settings.childKeys():
        if len(uid) == 32 and all(c in '0123456789abcdef' for c in uid):
            choices[f'{settings.value(uid)} · {uid[:6]}'] = root/'Accounts'/uid
    return choices


def choose(parent):
    choices = accounts()
    name, ok = QInputDialog.getItem(parent, '本机账号', '在独立窗口打开，GitHub 和 CLI 登录仍由系统共享。',
                                    [*choices, '新建账号…'], 0, False)
    if not ok:
        return
    uid = None
    if name not in choices:
        name, ok = QInputDialog.getText(parent, '新建账号', '本机显示名称')
        if not ok or not name.strip():
            return
        uid = uuid4().hex
        path = default_workspace()/'Accounts'/uid
    else:
        path = choices[name]
    if path.resolve() == Path(parent.controller.workspace).resolve():
        return
    started, _ = QProcess.startDetached(sys.executable, ['-m', 'windows_app', '--workspace', str(path)], str(ROOT))
    if not started:
        QMessageBox.warning(parent, '本机账号', '未能启动新窗口。')
    elif uid:
        QSettings('iCourseNotes', 'LocalAccounts').setValue(uid, name.strip()[:60])

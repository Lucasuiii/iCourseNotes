"""Exercise the installed shortcut module in an empty workspace, without credentials."""
import runpy
import sys
import time
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from windows_app.setup_ui import SetupDialog
from windows_app.ui import MainWindow

app = QApplication([])
deadline = time.monotonic() + 90
workspace = Path(sys.argv[1])
if workspace.exists():
    raise SystemExit('Use a fresh workspace')
sys.argv = ['windows_app', '--workspace', str(workspace)]
seen = False


def verify():
    global seen
    if time.monotonic() > deadline:
        app.exit(2)
        return
    for widget in app.topLevelWidgets():
        if isinstance(widget, SetupDialog) and widget.isVisible() and widget.first_launch:
            seen = True
            widget.reject()
            return
        if isinstance(widget, MainWindow) and seen and widget._reader_ready and not widget._tasks:
            widget.tabs[1].click()
            widget.work_buttons[3].click()
            if not widget.materials_page.isVisible():
                app.exit(3)
                return
            widget.work_buttons[6].click()
            if widget.settings_page is None or widget.settings_page.pages.currentIndex() != 2:
                app.exit(4)
                return
            widget.settings_page.reject()
            widget._reader_positions.remove(widget._position_prefix)
            widget.close()
            return


timer = QTimer()
timer.timeout.connect(verify)
timer.start(100)
runpy.run_module('windows_app', run_name='__main__')

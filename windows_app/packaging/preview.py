"""Interactive offline acceptance fixture for the actual Qt shell and reader."""
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QPushButton, QLineEdit

from windows_app.note_features import export_payload, write_markdown
from windows_app.setup_ui import SetupDialog
from windows_app.ui import MainWindow


class SampleLibrary:
    web_root = Path(__file__).resolve().parents[2] / 'frontend/reader'

    def __init__(self, workspace):
        from windows_app.materials import Materials
        self.materials = Materials(Path(workspace), 'preview'*8)
        self.workspace = workspace
        self.rows = []
        for i, (course, title, summary) in enumerate([
            ('概率论基础', '母函数与特征函数', r"""### 课程事项提醒

复习二项分布，试用母函数求独立随机变量之和的分布。

### 概率母函数

设 $X$ 为非负整数值随机变量，定义 $G_X(s)=E[s^X]$。展开后，**每一项的系数都是相应取值的概率**。

若 $X$ 服从参数为 $p$ 的伯努利分布，则 $G_X(s)=1-p+ps$。把 $n$ 次独立试验相加，就得到二项分布的母函数。

$$G_{X_1+\cdots+X_n}(s)=(1-p+ps)^n$$

### 特征函数

对任意实值随机变量，$\varphi_X(t)=E[e^{itX}]$ 都存在，因为复指数的模恒为 1。
"""),
            ('概率论基础', '条件期望与全方差公式', '### 条件期望\n\n先固定条件计算期望，再对条件取平均。'),
            ('概率论基础', '大数定律', '### 样本均值\n\n独立同分布且绝对可积时，样本均值几乎必然收敛到期望。'),
            ('算法与数据结构', '最短路径', '### 松弛操作\n\n通过已知路径更新到相邻顶点的距离。'),
            ('数值线性代数', '正交投影', '### 最小二乘\n\n残差与矩阵的列空间正交。'),
            ('高等代数', '线性变换', '### 基与坐标\n\n固定一组基后，线性变换可以用矩阵表示。'),
        ]):
            self.rows.append(dict(id=f'data:{i+1}', course_id=str(i+1), course_title=course, title=title, summary=summary,
                                  date=f'2026-12-{11-i:02}', term_label='2026–2027 秋季学期', source='data'))

    def status(self):
        return dict(running=False, jobs=[], busy=False)

    def settings(self):
        return dict(configured=['DB_ENCRYPTION_KEY'], course_ids='1,2', cloud_courses='2,3', local_course_mode='custom')

    def courses(self, campus=None):
        return [dict(id=str(i), title=title, teacher='示例教师')
                for i, title in enumerate(dict.fromkeys(r['course_title'] for r in self.rows), 1)]

    def scan(self, ids):
        titles = {c['title'] for c in self.courses() if c['id'] in ids}
        return [r for r in self.rows if r['course_title'] in titles]

    def list_notes(self):
        return self.rows

    def read_note(self, key):
        return next(row for row in self.rows if row['id'] == key)

    def list_annotations(self, **_):
        return list(getattr(self, '_annotations', []))

    def upsert_annotation(self, payload):
        from scripts.local_history.annotations import sanitize_record
        items = list(getattr(self, '_annotations', []))
        existing = next((x for x in items if x['id'] == payload.get('id')), None)
        rec = sanitize_record(payload, existing=existing)
        self._annotations = [x for x in items if x['id'] != rec['id']] + [rec]
        return rec

    def delete_annotation(self, ann_id):
        items = list(getattr(self, '_annotations', []))
        self._annotations = [x for x in items if x['id'] != ann_id]
        return True

    def export_markdown(self, key, path, *, include_annotations=True, **options):
        from scripts.local_history.annotations import canonical_lecture_key
        note = export_payload(self, key, **options)
        lkey = canonical_lecture_key(sub_id=note.get('sub_id'), note_id=key)
        anns = [x for x in self.list_annotations() if x.get('lecture_key') == lkey] if include_annotations else []
        write_markdown(note, path, annotations=anns, include_annotations=include_annotations,
                       include_transcript=options.get('transcript', False))


class Preview(MainWindow):
    def __init__(self, library):
        super().__init__(library)
        self.setWindowTitle('iCourseNotes · 离线界面预览')
        self._pending_open_note = 'data:1'
        self.sync_panel.sync_button.setEnabled(False)
        self.scan_button.setEnabled(False)
        for button in self.findChildren(QPushButton):
            if button.text() == '导入音频…':
                button.setEnabled(False)

    def _switch(self, index):
        if index >= 4:
            self.open_settings()
        else:
            super()._switch(index)

    def _scan_busy(self, busy):
        super()._scan_busy(busy)
        self.scan_button.setEnabled(False)

    def _selection_changed(self, *_):
        super()._selection_changed()
        self.start_button.setEnabled(False)

    def _refresh_account(self):
        self.account.show_profile(('林秋', 'demo', b''))

    def open_settings(self, *, first_launch=False):
        dialog = SetupDialog(self.controller, self._call, self.controller.settings(), parent=self)
        dialog.setWindowTitle('预览设置 · 仅供查看')
        dialog.save_button.hide()
        dialog.check_button.hide()
        for edit in dialog.findChildren(QLineEdit):
            edit.setReadOnly(True)
        for button in dialog.findChildren(QPushButton):
            if button not in dialog.nav.buttons() and button != dialog.close_button:
                button.setEnabled(False)
        for button in dialog.findChildren(QPushButton):
            if button.text() == '从本学期课表选择…':
                button.setEnabled(True)
        dialog.exec()
        dialog.deleteLater()


def main():
    app = QApplication([])
    with TemporaryDirectory(prefix='icn-preview-') as root:
        window = Preview(SampleLibrary(root))
        window.show()
        if '--check' in sys.argv:
            def verify():
                window.reader.page().runJavaScript(
                    '!!document.querySelector(".prose .katex")', lambda ok: app.exit(0 if ok else 1))
            QTimer.singleShot(5000, verify)
            QTimer.singleShot(15000, lambda: app.exit(2))
        code = app.exec()
        window.pool.waitForDone(3000)
        window._reader_positions.remove(window._position_prefix)
        return code


if __name__ == '__main__':
    sys.exit(main())

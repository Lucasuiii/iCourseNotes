"""Offline checks for the Windows publication confirmation flow."""
import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtWidgets import QApplication
    from windows_app.sync_ui import BatchReviewDialog, PublishDialog
except ImportError:
    QApplication = None


@unittest.skipIf(QApplication is None, 'PySide6 is not installed')
class PublicationDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_review_starts_empty_and_selects_displayed_versions(self):
        dialog = BatchReviewDialog([dict(id='local:1', review_version='v1', title='数学'),
                                    dict(id='local:2', review_version='v2', title='历史')], None)
        self.addCleanup(dialog.close)
        self.assertFalse(dialog.submit.isEnabled())
        dialog.toggle.click()
        self.assertEqual(dialog.selection(), {'local:1': 'v1', 'local:2': 'v2'})
        self.assertTrue(dialog.submit.isEnabled())
        dialog.toggle.click()
        self.assertEqual(dialog.selection(), {})

    def dialog(self, comparison):
        class Controller:
            def compare_remote(self, note_id): return comparison
        def call(work, done, **kwargs): done(work())
        return PublishDialog(Controller(), call, [{'id': 'local:1', 'title': '课次'}], lambda: None)

    def test_conflict_requires_confirmation_and_both_hashes(self):
        d = self.dialog({'local': {'summary': '本机'}, 'remote': {'summary': '云端'},
                         'local_sha256': 'a'*64, 'remote_sha256': 'b'*64, 'conflict': True})
        self.assertFalse(d.email.isChecked())
        self.assertEqual(d._requests(), [])
        d.rows['local:1']['overwrite'].setChecked(True)
        self.assertEqual(d._requests(), [{'note_id': 'local:1', 'expected_sha256': 'a'*64, 'overwrite_sha256': 'b'*64}])

    def test_deleted_and_unverified_versions_cannot_publish(self):
        for comparison in ({'blocked': True, 'local_sha256': 'a'*64},
                           {'conflict': False, 'local_sha256': None},
                           {'conflict': True, 'local_sha256': 'a'*64, 'remote_sha256': None}):
            d = self.dialog(comparison)
            d.rows['local:1']['overwrite'].setChecked(True)
            self.assertEqual(d._requests(), [])

    def test_dry_run_never_sends_email(self):
        d = self.dialog({'local_sha256': 'a'*64, 'conflict': False})
        calls = []
        d.email.setChecked(True)
        d.controller.publish_many = lambda requests, **kw: calls.append((requests, kw)) or {'results': []}
        d._submit(True)
        self.assertEqual(calls[0][1], {'email': False, 'dry_run': True})

    def test_sync_summary_formats_partial_failure_clearly(self):
        from windows_app.sync_ui import _format_windows_sync_summary
        text = _format_windows_sync_summary({
            'ok': True,
            'partial_failure': True,
            'failed_items': ['titles'],
            'notes': {'ok': True, 'status': 'synced', 'message': '已同步 2 堂笔记（更新 1 堂）'},
            'annotations': {'ok': True, 'status': 'current', 'message': '批注已同步'},
            'titles': {'ok': False, 'status': 'failed', 'message': '标题同步未完成，本机标题已保留'},
            'message': '部分同步失败（失败项：共享标题） · 已同步 2 堂笔记（更新 1 堂） · 批注已同步 · 标题同步未完成，本机标题已保留',
        })
        self.assertIn('部分同步失败', text)
        self.assertIn('共享标题', text)

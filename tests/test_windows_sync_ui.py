"""Offline checks for the Windows publication confirmation flow."""
import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtWidgets import QApplication
    from windows_app.sync_ui import BatchReviewDialog, LocalTitlesDialog, PublishDialog, SyncPanel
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

    def test_sync_panel_exposes_title_edit_share_and_explicit_update_entries(self):
        calls = []

        class Controller:
            def sync_notes(self, **kw):
                calls.append(kw)
                return {
                    'ok': True,
                    'partial_failure': False,
                    'failed_items': [],
                    'notes': {'ok': True, 'status': 'synced', 'message': '已同步 1 堂笔记（更新 0 堂）'},
                    'annotations': {'ok': True, 'status': 'current', 'message': '批注已同步'},
                    'titles': {'ok': True, 'status': 'updated', 'count': 1, 'updated': 1, 'message': '共享标题 1 条（更新 1 条）'},
                    'message': '共享标题 1 条（更新 1 条）',
                }

            def local_title_candidates(self):
                return [{'sub_id': '2', 'course_id': '1', 'course_title': '概率论', 'date': '2026-12-11',
                         'title': '第2节', 'shared_topic': '旧标题', 'local_topic': ''}]

            def save_local_title(self, sub_id, topic):
                calls.append(('save_local_title', sub_id, topic))
                return {'course_id': '1', 'date': '2026-12-11', 'title': '第2节', 'topic': topic}

        def call(work, done=None, **kwargs):
            res = work()
            if done:
                done(res)

        panel = SyncPanel(Controller(), call, lambda: None)
        self.addCleanup(panel.close)
        panel.share_titles_action.trigger()
        panel.update_titles_action.trigger()
        self.assertEqual(calls[0], {'share_titles': True, 'update_shared_titles': False})
        self.assertEqual(calls[1], {'share_titles': True, 'update_shared_titles': True})

        dlg = LocalTitlesDialog(Controller(), Controller().local_title_candidates(), lambda: None)
        self.addCleanup(dlg.close)
        dlg.topic_input.setText('中心极限定理')
        dlg._save()
        self.assertIn(('save_local_title', '2', '中心极限定理'), calls)

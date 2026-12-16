"""Unit tests for Mac bridge structured sync status and shared title update flags."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

import bridge_notes
from scripts.local_history import note_cache


class BridgeSyncTests(unittest.TestCase):
    def test_cmd_notes_sync_reports_partial_failure_and_forwards_title_update_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            notes_store = MagicMock()
            ann_store = MagicMock()
            outputs = []

            ann_sync = SimpleNamespace(
                sync_result=lambda _s: {
                    'ok': False,
                    'status': 'failed',
                    'error_type': 'RuntimeError',
                    'message': '批注同步未完成，本机修改已保留',
                }
            )
            title_calls = []

            def fake_title_sync(store, *, publish=False, update_existing=False, sub_ids=None):
                title_calls.append((publish, update_existing))
                return {
                    'ok': True,
                    'status': 'updated',
                    'count': 2,
                    'added': 0,
                    'updated': 1,
                    'conflicts': [],
                    'message': '共享标题 2 条（更新 1 条）',
                }

            title_sync = SimpleNamespace(sync_result=fake_title_sync)
            fake_cache = SimpleNamespace(
                sync_notes_status=lambda _s: {
                    'ok': True,
                    'status': 'unchanged',
                    'lectures': 5,
                    'revision': 'abc1234',
                    'written': 0,
                    'reused': 5,
                    'removed': 0,
                    'skipped_decrypt': True,
                    'message': '笔记已是最新（5 堂）',
                },
                summarize_sync=note_cache.summarize_sync,
            )

            b = SimpleNamespace(
                provider_env=lambda: None,
                note_cache_module=lambda: fake_cache,
                notes_store=lambda: notes_store,
                annotations_store=lambda: ann_store,
                annotations_module=lambda name=None: ann_sync if name == 'annotation_sync' else (title_sync if name == 'title_sync' else None),
                out=lambda payload: outputs.append(payload),
            )
            args = SimpleNamespace(annotations=True, share_titles=True, update_shared_titles=True)
            bridge_notes.cmd_notes_sync(b, args)

            self.assertEqual(title_calls, [(True, True)])
            payload = outputs[0]
            self.assertTrue(payload['ok'])
            self.assertTrue(payload['partial_failure'])
            self.assertEqual(payload['failed_items'], ['annotations'])
            self.assertTrue(payload['notes']['ok'])
            self.assertFalse(payload['annotations']['ok'])
            self.assertTrue(payload['titles']['ok'])
            self.assertIn('部分同步失败（失败项：批注）', payload['message'])


if __name__ == '__main__':
    unittest.main()

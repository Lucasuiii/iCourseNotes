"""Boundary tests for macOS bridge modules: locking, retryability, and source loading."""
import fcntl
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from bridge_runtime import Refused, Workspace  # noqa: E402
import bridge_notes  # noqa: E402
import bridge_publish  # noqa: E402
import bridge_review  # noqa: E402


class BridgeBoundaryTests(unittest.TestCase):
    def _make_workspace(self, tmp):
        root = Path(tmp)
        (root / 'work' / 'local-app').mkdir(parents=True)
        (root / 'outputs').mkdir(parents=True)
        return Workspace(root)

    def test_editing_and_push_share_lecture_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            b = self._make_workspace(tmp)
            control = b.WORK / 'local-latest-10-1-20261216'
            control.mkdir()
            (control / 'selection.json').write_text(json.dumps({
                'course_id': '10', 'sub_id': '1', 'course_title': '概率论', 'date': '2026-12-16',
            }))
            with (control / 'app-push.lock').open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                try:
                    with self.assertRaises(Refused):
                        bridge_publish.cmd_push(b, SimpleNamespace(control=str(control)))
                    with self.assertRaises(Refused):
                        bridge_review.cmd_reprocess(b, SimpleNamespace(control=str(control), version='v', stage='review'))
                finally:
                    fcntl.flock(lock, fcntl.LOCK_UN)

    def test_publication_retryable_predicate_is_consistent(self):
        with tempfile.TemporaryDirectory() as tmp:
            b = self._make_workspace(tmp)
            control = b.WORK / 'local-latest-10-2-20261216'
            control.mkdir()
            (control / 'app-publication-status.json').write_text(json.dumps({'status': 'failed'}))
            pub = bridge_notes.publication_status(b, control)
            self.assertEqual(pub.get('status'), 'failed')
            # Without notes-publication.json or mail_reserved, reset_failed_attempt succeeds
            (control / 'execution-status.json').write_text(json.dumps({'status': 'publication_failed'}))
            bridge_publish.reset_failed_attempt(b, control)
            self.assertTrue((control / 'app-attempt-1').is_dir())

    def test_bridge_publish_has_no_dependency_on_bridge_review(self):
        src = (BRIDGE_DIR / 'bridge_publish.py').read_text(encoding='utf-8')
        self.assertNotIn('bridge_review', src)


if __name__ == '__main__':
    unittest.main()

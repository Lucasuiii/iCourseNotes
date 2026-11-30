import unittest
from datetime import datetime, timezone

from scripts.cleanup_cloud_branches import children_are_expired, finished_before, group_refs


class CloudBranchRetentionTests(unittest.TestCase):
    cutoff = datetime(2026, 11, 16, tzinfo=timezone.utc)

    def setUp(self):
        self.state = {'run_id': '123', 'sha': 'a' * 40, 'tickets': [{'nonce': 'abc', 'run': '456'}]}
        self.child = {'display_title': 'icourse-stage-123-abc', 'id': 456, 'head_sha': self.state['sha'],
                      'status': 'completed', 'conclusion': 'failure', 'updated_at': '2026-11-10T00:00:00Z'}

    def test_only_run_specific_refs_are_grouped(self):
        owned = ('codex/runner-pool-123', 'codex/runner-source-123', 'codex/asr-queue-123-0')
        protected = ('codex/runner-pool-owner', 'codex/asr-queue-123-experiment', 'main', 'data')
        refs = [f'{"a" * 40}\trefs/heads/{ref}' for ref in owned + protected]
        self.assertEqual(group_refs('\n'.join(refs)), {'123': {f'refs/heads/{ref}': 'a' * 40 for ref in owned}})

    def test_active_or_recent_attempt_extends_retention(self):
        self.assertTrue(finished_before(self.child, self.cutoff))
        for status, stamp in [('in_progress', '2026-11-10'), ('completed', '2026-11-17')]:
            with self.subTest(status=status, stamp=stamp):
                child = dict(self.child, status=status, updated_at=f'{stamp}T00:00:00Z')
                self.assertFalse(children_are_expired(self.state, [child], self.cutoff))

    def test_registered_child_must_match_live_listing(self):
        self.assertTrue(children_are_expired(self.state, [self.child], self.cutoff))
        self.assertFalse(children_are_expired(self.state, [], self.cutoff))
        self.assertFalse(children_are_expired(self.state, [self.child, self.child], self.cutoff))
        self.assertFalse(children_are_expired(self.state, [dict(self.child, id=789)], self.cutoff))

    def test_unacknowledged_dispatch_is_checked_for_live_children(self):
        self.state['tickets'][0]['run'] = None
        self.assertTrue(children_are_expired(self.state, [], self.cutoff))
        self.assertFalse(children_are_expired(self.state, [dict(self.child, status='queued')], self.cutoff))
        self.state['tickets'][0]['dispatch_rejected_http'] = 422
        self.assertFalse(children_are_expired(self.state, [self.child], self.cutoff))


if __name__ == '__main__':
    unittest.main()

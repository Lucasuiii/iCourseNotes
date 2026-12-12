from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bridge_runtime import Workspace
from bridge_queue import matches_subscription, cmd_scan


class CourseSelectionTests(unittest.TestCase):
    def test_temporary_scan_and_changed_subscription(self):
        inv = {'courses': [{'course_id': 42}]}
        for personal, key in [(True, 'COURSE_IDS'), (False, 'ICOURSE_LOCAL_COURSES')]:
            b = SimpleNamespace(PERSONAL=personal, ENV={key: '10'})
            source = {'saved_courses': '10', 'scan_courses': '42'}
            self.assertTrue(matches_subscription(b, inv, source))
            self.assertFalse(matches_subscription(b, inv, dict(source, scan_courses='10')))
            b.ENV[key] = '11'
            self.assertFalse(matches_subscription(b, inv, source))

    def test_no_fallback_for_empty_or_malformed_selection(self):
        b = SimpleNamespace(PERSONAL=False, ENV={}, ID=Workspace.ID, Refused=ValueError)
        for value in ['', '1,', 'a', '1,2a']:
            with self.assertRaises(ValueError):
                cmd_scan(b, SimpleNamespace(course_ids=value))
        self.assertTrue(matches_subscription(b, {'courses': []}))

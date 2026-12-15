"""Exercise the approval boundary with a temporary candidate, never a real workspace."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridge_publish
import bridge_review
from bridge_runtime import Workspace, Refused
from templates import publication_support


class LocalReviewTests(unittest.TestCase):
    def test_review_is_local_and_rejects_replaced_figures(self):
        with tempfile.TemporaryDirectory() as root, patch.object(publication_support, 'require_disclosed_coverage'):
            b = Workspace(root)
            b.out = Mock()
            b.store = Mock(return_value=Mock(exists=lambda name: name in ("10-1.enc", "manifest.enc"), read=Mock(return_value={'spec': {'plan': {}}, 'final_rows': []})))
            b.known_terms = lambda: {}
            control = b.WORK / 'local-latest-10-1-test'
            db = control / 'lecture-1/10-1/candidate.db'
            db.parent.mkdir(parents=True)
            (control / 'app_publish.py').touch()
            b.write_json(control / 'selection.json', dict(course_id='10', sub_id='1', date='2026-12-01',
                                                           course_title='数学', title='第一课'))
            b.write_json(control / 'execution-status.json', {'status': 'awaiting_content_review'})
            with closing(sqlite3.connect(db)) as conn:
                conn.executescript("""
                    create table lectures(sub_id text, summary text, transcript text, summary_model text);
                    create table meta(key text, value text);
                    insert into lectures values ('1','摘要','原文','模型');
                """)
                bridge_review.cmd_review_list(b, None)
                item, = b.out.call_args.args[0]['items']
                args = SimpleNamespace(control=item['control'], summary_sha256=item['summary_sha256'],
                                       version=item['review_version'], checks=None, notes=None, confirm=True)
                conn.execute('insert into meta values (?,?)', ('summary_figures:1', '{"status":"complete"}'))
                conn.commit()
            with self.assertRaises(Refused):
                bridge_publish.cmd_approve(b, args)
            with self.assertRaises(Refused):
                bridge_review.cmd_reprocess(b, args)
            self.assertFalse((control / 'app-approval.json').exists())
            bridge_review.cmd_review_list(b, None)
            args.version = b.out.call_args.args[0]['items'][0]['review_version']
            with bridge_review.editing(control), self.assertRaises(Refused):
                bridge_publish.cmd_approve(b, args)
            bridge_publish.cmd_approve(b, args)
            self.assertTrue((control / 'app-approval.json').exists())
            self.assertFalse((control / 'app-publication-request.json').exists())
            bridge_review.cmd_review_list(b, None)
            self.assertEqual(b.out.call_args.args[0]['items'], [])

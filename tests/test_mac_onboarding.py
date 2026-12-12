"""Offline fixtures for enrollment, resumable model downloads and model integrity."""
from datetime import date
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch, MagicMock

from scripts import mac_model
from src.api.personal_courses import my_courses, terms


class EnrollmentTests(unittest.TestCase):
    def test_calendar_boundaries(self):
        self.assertEqual(terms(date(2027,1,1))[:2], [(2026,'fall'),(2026,'spring')])
        self.assertEqual(terms(date(2027,2,1))[:2], [(2027,'spring'),(2026,'fall')])

    def test_only_enrolled_courses_grouped_by_id(self):
        vpn = Mock()
        lesson = dict(id='42',title='数学',realname='教师',sub_id='10',private='hidden')
        vpn.get.return_value.json.return_value = {'code':0, 'list':[{'course':[
            lesson,dict(lesson,sub_id='11'),dict(lesson,id='43')]}]}
        with patch('src.api.personal_courses.terms',return_value=[(2026,'fall')]):
            rows = my_courses(vpn)
        self.assertEqual(rows[0], dict(id='42',title='数学',teacher='教师',count=2))
        self.assertEqual(len(rows),2)
        self.assertEqual([c.kwargs['params']['month'] for c in vpn.get.call_args_list],
                         ['2026-8','2026-9','2026-10','2026-11','2026-12','2027-1'])
        self.assertTrue(all(c.args[0].endswith('/get-my-course-month') for c in vpn.get.call_args_list))

    def test_calendar_error_never_becomes_empty_selection(self):
        vpn = Mock()
        vpn.get.return_value.json.return_value = {'code':403}
        with self.assertRaises(ValueError): my_courses(vpn)
        with self.assertRaises(ValueError): my_courses(vpn,-1)


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.file = self.root/'weights'
        self.partial = self.root/'weights.part'
        self.response = MagicMock()
        self.response.__enter__.return_value = self.response
        self.response.status_code = 206
        self.response.headers = {'Content-Range':'bytes 3-5/6'}
        self.response.iter_content.return_value = [b'def']
        for mocked in (patch.object(mac_model,'FILES',{'weights':(6, hashlib.sha256(b'abcdef').hexdigest())}),
                       patch.object(mac_model,'TOTAL',6)):
            mocked.start()
            self.addCleanup(mocked.stop)

    def test_resume_and_reuse(self):
        self.partial.write_bytes(b'abc')
        self.assertEqual(mac_model.check(self.root), ('missing', 3))
        with patch('requests.get',return_value=self.response) as get, patch.object(mac_model,'emit') as progress:
            self.assertEqual(mac_model.install(self.root), 'ready')
            self.assertEqual(self.file.read_bytes(),b'abcdef')
            self.assertEqual(get.call_args.kwargs['headers']['Range'],'bytes=3-')
            progress.assert_any_call('connecting',3)
            progress.assert_any_call('downloading',6)
            self.assertEqual(mac_model.check(self.root), ('ready', 6))
            self.assertFalse(self.partial.exists())
            self.assertEqual(mac_model.install(self.root), 'ready')
            self.assertEqual(get.call_count,1)

    def test_ignored_range_restarts(self):
        self.partial.write_bytes(b'abc')
        self.response.status_code = 200
        self.response.iter_content.return_value = [b'abcdef']
        with patch('requests.get',return_value=self.response), patch.object(mac_model,'emit'):
            self.assertEqual(mac_model.install(self.root),'ready')

    def test_bad_digest_preserves_old_file(self):
        self.partial.write_bytes(b'xxx')
        self.file.write_bytes(b'old')
        with patch('requests.get',return_value=self.response), patch.object(mac_model,'emit'):
            with self.assertRaises(ValueError): mac_model.install(self.root)
            self.assertEqual(self.file.read_bytes(),b'old')
            self.assertFalse(self.partial.exists())

    def test_interrupted_response_can_resume(self):
        self.response.status_code = 200
        self.response.iter_content.return_value = [b'abc']
        with patch('requests.get',return_value=self.response), patch.object(mac_model,'emit'):
            with self.assertRaises(ValueError): mac_model.install(self.root)
            self.assertFalse(self.file.exists())
            self.assertEqual(self.partial.read_bytes(),b'abc')

    def test_no_space_before_network(self):
        with patch('shutil.disk_usage',return_value=Mock(free=10)), patch('requests.get') as get:
            self.assertEqual(mac_model.install(self.root),'space')
            get.assert_not_called()

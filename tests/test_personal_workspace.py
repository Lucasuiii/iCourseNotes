"""No network, user credentials or installed model required."""
import json
import os
from pathlib import Path
import subprocess
import runpy
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock

from src.runtime.desktop_checks import check_campus, check_deepseek
from src.api.webvpn import AuthenticationError
from src.runtime import config
from scripts.local_history.storage import Store
from scripts import local_history_refresh as entry


class PersonalTests(unittest.TestCase):
    def test_api_has_no_generation_or_redirect(self):
        with patch('requests.get') as get:
            get.return_value = Mock(status_code=200)
            get.return_value.json.return_value = {'data': [{'id': 'test'}]}
            self.assertEqual(check_deepseek('test'), 'connected')
            self.assertFalse(get.call_args.kwargs['allow_redirects'])
            self.assertTrue(get.call_args.args[0].endswith('/models'))
            for status, expected in [(401, 'rejected'), (302, 'unavailable'), (429, 'limited')]:
                get.return_value.status_code = status
                self.assertEqual(check_deepseek('test'), expected)

    def test_invalid_otp_stops_before_login(self):
        for check in ('courses', 'campus'):
            payload = {'values': {'STUID': 'test', 'UISPSW': 'fake', 'UIS_OTP_SECRET': '123456'},
                       'import': False, 'check': check}
            reply = subprocess.run([sys.executable, '-I', '-B', 'scripts/mac_credentials.py'],
                                   text=True, input=json.dumps(payload), capture_output=True, check=True)
            self.assertEqual(json.loads(reply.stdout), {'status': 'otp_invalid'})

    def test_single_login_and_close(self):
        with patch('src.runtime.campus_access.choose_access_mode', return_value='direct'), \
             patch('src.api.auth_recovery.authenticated_session') as login:
            original = config.UIS_OTP_SECRET
            values = {'STUID':'test', 'UISPSW':'fake'}
            self.assertEqual(check_campus(values), 'direct')
            self.assertEqual(login.call_args.kwargs['max_attempts'], 1)
            login.return_value.session.close.assert_called_once()
            for error, expected in (
                (AuthenticationError('second_factor_required', otp_offered=True), 'otp_required'),
                (AuthenticationError('second_factor_required', otp_offered=False), 'otp_unavailable'),
                (AuthenticationError('otp_secret_invalid'), 'otp_invalid'),
                (AuthenticationError('second_factor_rejected'), 'otp_rejected'),
            ):
                login.side_effect = error
                self.assertEqual(check_campus(values), expected)
            self.assertEqual(config.UIS_OTP_SECRET, original)

    def test_personal_plan_without_github_or_project_files(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, ICOURSE_PERSONAL='1',
                DB_ENCRYPTION_KEY='k'*48), patch.object(config, 'COURSE_IDS', ['10']), \
                patch.object(entry, 'backend_identity', return_value={}), \
                patch('scripts.production_db.load_remote') as remote:
            root = Path(tmp)
            entry.main(['--run-dir', str(root/'task'), 'plan', '--course-id', '10', '--new-lecture', '123',
                        '--date', '2025-01-01'])
            store = Store(root/'task', 'k'*48)
            plan = store.read('manifest.enc')
            self.assertEqual(plan['repository'], 'personal')
            self.assertEqual(plan['targets'][0]['sub_id'], '123')
            self.assertTrue(store.read_bytes('baseline.db.enc').startswith(b'SQLite'))
            remote.assert_not_called()
            with self.assertRaises(ValueError):
                entry.main(['--run-dir', str(root/'task'), 'apply', '--approval', 'no'])

    def test_inventory_uses_personal_index_and_skips_remote(self):
        repo = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, ICOURSE_PERSONAL='1',
                DB_ENCRYPTION_KEY='k'*48, COURSE_IDS='10'), patch.object(sys, 'path', sys.path.copy()), \
                patch('scripts.local_history.scan_baseline.load_scan_catalog') as remote, \
                patch('src.runtime.campus_access.choose_access_mode', return_value='direct'), \
                patch('src.api.auth_recovery.initial_authenticated_session'), \
                patch('src.api.icourse.ICourseClient') as client:
            control = Path(tmp)/'scan'
            control.mkdir()
            (control/'repo').symlink_to(repo)
            (control/'source.json').write_text('{"sha":"test"}')
            (control/'local-pending.json').write_text('[]')
            shutil.copy(repo/'macos-app/bridge/templates/inventory.py', control)
            library = Store(Path(tmp)/'local-app/personal-notes', 'k'*48)
            library.save('index.enc', {'lectures':[{'course_id':'10','sub_id':'1'}]})
            client.return_value.get_course_detail.return_value = {
                'title':'测试', 'lectures':[dict(sub_id=s, sub_title='课程', date='2025-01-01',
                                             has_playback=True) for s in ('1', '2')]}
            cwd, mask = Path.cwd(), os.umask(0o077)
            try:
                with self.assertRaises(SystemExit) as result:
                    runpy.run_path(str(control/'inventory.py'))
                self.assertEqual(result.exception.code, 0)
            finally:
                os.chdir(cwd)
                os.umask(mask)
            remote.assert_not_called()
            client.return_value.get_video_url.assert_called_once_with('10', '2')
            ready = json.loads((control/'inventory.json').read_text())['unrecognized_available']
            self.assertEqual([r['sub_id'] for r in ready], ['2'])

    def test_personal_bridge_isolation(self):
        repo = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root/'work'
            work.mkdir(mode=0o700)
            runtime = root/'engine/work/local-runtime'
            runtime.mkdir(parents=True)
            source = runtime/'source'
            source.mkdir()
            (source/'.git').mkdir()
            for name in ('src','scripts'):
                (source/name).symlink_to(repo/name)
            (runtime/'active-source.json').write_text(json.dumps({'path':str(source)}))
            env = dict(os.environ, ICOURSE_PERSONAL='1', ICOURSE_ENGINE_ROOT=str(root/'engine'),
                       ICOURSE_PROJECT_ROOT=tmp, DB_ENCRYPTION_KEY='k'*48, COURSE_IDS='')
            def call(*args):
                data = subprocess.check_output([sys.executable, str(repo/'macos-app/bridge/app_bridge.py'), *args],
                                               env=env, cwd=root, timeout=15)
                self.assertNotIn(b'kkkkkkkk', data)
                return json.loads(data)
            for command in ('remote', 'cloud', 'notes-sync', 'publish-claims', 'push'):
                args = ['--control', tmp] if command in ('publish-claims', 'push') else []
                self.assertFalse(call(command, *args)['ok'])
            self.assertIn('ID', call('scan')['message'])
            self.assertEqual(call('notes-list')['lectures'], [])
            item = work/'local-latest-10-123-test'
            item.mkdir()
            (item/'selection.json').write_text(json.dumps(dict(course_id='10',sub_id='123',course_title='A',date='2025-01-01')))
            (item/'execution-status.json').write_text(json.dumps({'status':'awaiting_content_review'}))
            output = root/'outputs'/item.name
            output.mkdir(parents=True)
            (output/'summary.md').write_text('offline note')
            self.assertEqual(call('notes-list')['local'][0]['sub_id'], '123')
            self.assertIn('offline note', call('note','--control',str(item))['note']['summary'])

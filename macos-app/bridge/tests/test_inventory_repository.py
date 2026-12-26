"""Run the scan template against a synthetic calendar, without campus or GitHub access."""
import contextlib
import io
import os
from pathlib import Path
import runpy
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridge_queue
from bridge_runtime import Workspace


class InventoryRepositoryTests(unittest.TestCase):
    def test_legacy_and_damaged_controls_are_scoped_before_reading_status(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, ICOURSE_PERSONAL='0'):
            b = Workspace(Path(tmp))
            legacy = b.WORK / 'local-latest-10-1-a'
            legacy.mkdir(parents=True)
            b.write_json(legacy / 'execution-status.json', {'status': 'published'})
            damaged = b.WORK / 'local-latest-10-2-b'
            damaged.mkdir()
            b.write_json(damaged / 'source.json', {'repository': 'demo/other'})
            (damaged / 'execution-status.json').write_text('{')
            self.assertEqual(bridge_queue.pending_lectures(b), ['10/1'])
            b.PERSONAL = True
            self.assertEqual(bridge_queue.pending_lectures(b), ['10/1', '10/2'])

    def test_scan_and_queue_agree_on_repository(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, ICOURSE_PERSONAL='0'):
            root = Path(tmp)
            state = root / 'work/local-app'
            state.mkdir(parents=True)
            (state / 'github-repository').write_text('demo/current')
            b = Workspace(root)
            project = root / 'project'
            settings = project / '.local-history-refresh'
            settings.mkdir(parents=True)
            key = settings / 'synthetic'
            key.write_text('fixture' * 8)
            b.write_json(settings / 'settings.json', {'env_files': [], 'key_file': str(key)})

            def task(sid, repository, status, suffix='a'):
                folder = b.WORK / f'local-latest-10-{sid}-{suffix}'
                folder.mkdir()
                if repository:
                    b.write_json(folder / 'source.json', {'repository': repository})
                b.write_json(folder / 'execution-status.json', {'status': status})

            task('1', 'demo/other', 'running')
            task('2', 'DEMO/Current', 'awaiting_content_review')
            task('2', 'demo/other', 'failed', 'b')
            task('3', None, 'published')  # Legacy controls belong to upstream.
            task('4', 'demo/current', 'failed')
            self.assertFalse(bridge_queue.local_controls(b, '10', '1'))
            self.assertEqual(len(bridge_queue.local_controls(b, '10', '2')), 1)

            def run_template(cmd, *, env, **kwargs):
                cwd, mask = Path.cwd(), os.umask(0o077)
                try:
                    with patch.dict(os.environ, env, clear=True), patch.object(sys, 'path', sys.path.copy()), \
                            contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as exit_status:
                        runpy.run_path(cmd[1])
                    self.assertEqual(exit_status.exception.code, 0)
                finally:
                    os.chdir(cwd)
                    os.umask(mask)
                return SimpleNamespace(returncode=0)

            catalog = SimpleNamespace(subscriptions={}, lectures={})
            with patch.object(bridge_queue, 'source_identity', return_value=(project, 'abc')), \
                    patch('scripts.local_history.scan_baseline.load_scan_catalog', return_value=('rev', catalog)), \
                    patch('src.runtime.campus_access.choose_access_mode', return_value='direct'), \
                    patch('src.api.auth_recovery.initial_authenticated_session'), \
                    patch('src.api.icourse.ICourseClient') as client, \
                    patch.object(bridge_queue.subprocess, 'run', side_effect=run_template), patch.object(b, 'out') as out:
                client.return_value.get_course_detail.return_value = {
                    'title': 'Fixture', 'lectures': [dict(sub_id=s, sub_title='Demo', date='2025-01-01',
                                                       has_playback=True) for s in ('1', '2', '3', '4')]}
                bridge_queue.cmd_scan(b, SimpleNamespace(course_ids='10', timeout=30))
            self.assertEqual({call.args for call in client.return_value.get_video_url.call_args_list},
                             {('10', '1'), ('10', '3'), ('10', '4')})
            result = out.call_args.args[0]
            rows = result['courses'][0]['lectures']
            self.assertEqual({row['sub_id'] for row in rows if row['local_pending']}, {'2'})
            self.assertEqual({row['sub_id'] for row in result['ready']}, {'1', '3', '4'})

import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from windows_app import env_tasks
from windows_app.settings import ClientError


class EnvTasksTests(unittest.TestCase):
    def test_task_lock_mkdir_failure_releases_process_lock_for_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / 'not-a-dir'
            blocker.write_text('x', encoding='utf-8')
            root = Path(tmp) / 'app'
            with patch.object(env_tasks, 'app_data_root', return_value=blocker):
                with self.assertRaises(OSError):
                    with env_tasks.task_lock('cuda'):
                        self.fail('should not acquire lock when root is a file')
            with patch.object(env_tasks, 'app_data_root', return_value=root):
                with env_tasks.task_lock('cuda'):
                    self.assertTrue((root / 'cuda-setup.lock').is_file())
                self.assertFalse((root / 'cuda-setup.lock').exists())

    def test_task_lock_allows_different_tasks_and_rejects_same_task(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(env_tasks, 'app_data_root', return_value=Path(tmp)):
            with env_tasks.task_lock('cuda'), env_tasks.task_lock('ffmpeg'):
                for task in ('cuda', 'ffmpeg'):
                    with self.subTest(task=task), self.assertRaises(ClientError):
                        with env_tasks.task_lock(task):
                            self.fail(f'duplicate {task} lock should fail')
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_legacy_single_task_progress_json_migrates_on_read_and_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'app'
            root.mkdir()
            progress_file = root / 'env-progress.json'
            started = time.time() - 12.0
            legacy = {
                'task': 'cuda', 'active': True, 'stage': 'downloading',
                'stage_label': 'CUDA 下载中', 'percent': 37.5, 'detail': 'torch.whl',
                'started_at': started, 'updated_at': started + 1.0,
            }
            progress_file.write_text(json.dumps(legacy), encoding='utf-8')
            with patch.object(env_tasks, 'app_data_root', return_value=root):
                read_snap = env_tasks.read_env_progress()
                self.assertEqual(read_snap['task'], 'cuda')
                self.assertEqual(read_snap['percent'], 37.5)
                self.assertGreaterEqual(read_snap['elapsed_s'], 10.0)
                self.assertEqual(read_snap['tasks']['cuda']['detail'], 'torch.whl')
                env_tasks.write_env_progress(
                    'ffmpeg', active=True, stage='downloading',
                    stage_label='FFmpeg 下载中', percent=20.0, detail='imageio-ffmpeg',
                )
                merged = env_tasks.read_env_progress()
                self.assertEqual(set(merged['tasks']), {'cuda', 'ffmpeg'})
                self.assertEqual(merged['tasks']['cuda']['percent'], 37.5)
                self.assertEqual(merged['tasks']['ffmpeg']['percent'], 20.0)
                self.assertEqual(merged['task'], 'ffmpeg')
                persisted = json.loads(progress_file.read_text(encoding='utf-8'))
                self.assertEqual(set(persisted['tasks']), {'cuda', 'ffmpeg'})


if __name__ == '__main__':
    unittest.main()

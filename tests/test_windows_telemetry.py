import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from windows_app.telemetry import HardwareSampler, _find_gpu


class NvidiaTelemetryTests(unittest.TestCase):
    def test_reports_only_selected_gpu_and_preserves_missing_power(self):
        rows = 'GPU-a, RTX, 96, 142.5, 8192, 12288, 74\nGPU-b, RTX, 0, N/A, 1024, 12288, 58\n'
        self.assertIsNone(_find_gpu(rows, 'RTX', None))
        self.assertIsNone(_find_gpu(rows, 'RTX', 'GPU-c'))
        sample = _find_gpu(rows, 'RTX', 'b')
        self.assertEqual(sample['gpu_percent'], 0)
        self.assertIsNone(sample['gpu_watts'])
        self.assertEqual(sample['vram_used'], 1)
        self.assertEqual(sample['vram_total'], 12)
        self.assertEqual(sample['gpu_temp'], 58)
        single = _find_gpu(rows.splitlines()[0], 'rtx', None)
        self.assertEqual(single['gpu_watts'], 142.5)

    @patch('windows_app.telemetry._nvidia_smi', return_value='nvidia-smi')
    @patch('windows_app.telemetry.subprocess.run')
    def test_driver_poll_is_bounded_and_reports_unavailable(self, run, find):
        monitor = HardwareSampler()
        monitor._system = None
        self.assertEqual(monitor.sample(None)['gpu_state'], 'waiting')
        run.assert_not_called()
        run.return_value = SimpleNamespace(stdout='GPU-a, RTX, 95, N/A, 1024, 12288, 68\n')
        sample = monitor.sample({'name': 'RTX', 'uuid': 'a'})
        self.assertEqual(sample['gpu_state'], 'ok')
        self.assertIsNone(sample['gpu_watts'])
        self.assertLess(run.call_args.kwargs['timeout'], 2)
        self.assertIn('--format=csv,noheader,nounits', run.call_args.args[0])
        run.side_effect = subprocess.TimeoutExpired('nvidia-smi', 1.5)
        self.assertEqual(monitor.sample({'name': 'RTX', 'uuid': 'a'})['gpu_state'], 'unavailable')

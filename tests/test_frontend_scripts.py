import subprocess
import sys
import os
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class FrontendScriptTests(unittest.TestCase):
    def test_frontend_scripts(self):
        for name in ('annotations', 'annotations_regression', 'app_regression', 'related_lookup', 'reader_mount', 'retrieval', 'auth', 'cipher_cache', 'course_delete', 'delete_transport', 'sql_wasm', 'pwa', 'security'):
            script = f'scripts/test_frontend_{name}.cjs'
            with self.subTest(script=script):
                result = subprocess.run(
                    ['node', script], cwd=ROOT, env=dict(os.environ, PYTHON=sys.executable), capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

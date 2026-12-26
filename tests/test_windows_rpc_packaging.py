import json
from pathlib import Path
import tempfile
import unittest


class PackagingAndBoundaryTests(unittest.TestCase):
    def test_tauri_nsis_default_install_dir_isolated_from_user_data_and_pyside6(self):
        repo_root = Path(__file__).resolve().parents[1]
        conf = json.loads((repo_root / 'windows-tauri' / 'src-tauri' / 'tauri.conf.json').read_text(encoding='utf-8'))
        product_name = conf['productName']
        nsis = conf['bundle']['windows']['nsis']
        self.assertEqual(nsis['installMode'], 'currentUser')

        # 1.x used Inno Setup under Programs. Neither location may become the NSIS target.
        self.assertEqual(product_name, 'iCourseNotes Desktop')
        tauri_default = f'%LOCALAPPDATA%\\{product_name}'.casefold()
        user_data = r'%LOCALAPPDATA%\iCourseNotes'.casefold()
        pyside6_default = r'%LOCALAPPDATA%\Programs\iCourseNotes'.casefold()
        self.assertNotEqual(tauri_default, user_data)
        self.assertNotEqual(tauri_default, pyside6_default)

    def test_tauri_backend_imports_without_pyside6(self):
        import importlib.util
        import subprocess
        import sys

        repo_root = Path(__file__).resolve().parents[1]
        modules = [
            'windows_app.rpc',
            'windows_app.materials',
            'windows_app.note_features',
            'windows_app.ai_services',
            'windows_app.cuda_setup',
            'windows_app.telemetry',
        ]
        if importlib.util.find_spec('Crypto') is not None:
            modules.extend(['windows_app.controller', 'windows_app.library', 'windows_app.worker'])
        code = (
            "import importlib, sys\n"
            "sys.modules['PySide6'] = None\n"
            "sys.modules['shiboken6'] = None\n"
            f"for mod in {modules!r}:\n"
            "    importlib.import_module(mod)\n"
        )
        proc = subprocess.run(
            [sys.executable, '-c', code],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)

    def test_stage_tauri_omits_frontend_pyside6_ui_and_script_tests(self):
        import subprocess
        import sys

        repo_root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / 'bundle'
            proc = subprocess.run(
                [sys.executable, str(repo_root / 'windows-tauri' / 'packaging' / 'stage_tauri.py'), '--output', str(out_dir)],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)

            # Required runtime files stay intact.
            for rel in (
                'windows_app/rpc.py',
                'windows_app/rpc_errors.py',
                'windows_app/rpc_materials.py',
                'windows_app/rpc_notes.py',
                'windows_app/rpc_state.py',
                'windows_app/controller.py',
                'windows_app/materials.py',
                'src/ai/handouts.py',
                'scripts/local_history/annotations.py',
                'prompts/lecture_summary_contract.md',
                'install_cuda.ps1',
                'RUNTIME_INFO.txt',
            ):
                self.assertTrue((out_dir / rel).is_file(), f'missing staged file: {rel}')

            # Duplicate frontend assets, legacy PySide6 UI modules, and script tests are excluded.
            self.assertFalse((out_dir / 'frontend').exists())
            for rel in (
                'windows_app/ui.py',
                'windows_app/reader_view.py',
                'windows_app/recognize_view.py',
                'windows_app/setup_ui.py',
                'scripts/test_frontend_annotations.cjs',
                'scripts/retrieval_eval_main.swift',
                'scripts/ci_local.sh',
            ):
                self.assertFalse((out_dir / rel).exists(), f'unexpected staged artifact: {rel}')

    def test_ci_workflows_cover_bridge_tests_and_tauri_contract_paths(self):
        repo_root = Path(__file__).resolve().parents[1]
        ci_text = (repo_root / '.github' / 'workflows' / 'ci.yml').read_text(encoding='utf-8')
        tauri_text = (repo_root / '.github' / 'workflows' / 'windows-tauri.yml').read_text(encoding='utf-8')

        self.assertIn('macos-app/bridge/tests', ci_text)
        self.assertIn('ruff==', ci_text)

        for entry in (
            'windows_app/*.py',
            'frontend/reader/**',
            'scripts/local_history/**',
            'requirements/constraints.txt',
            'PROD_BUNDLE_DEMO_FREE_OK',
        ):
            self.assertIn(entry, tauri_text)
        self.assertNotIn('feat/windows-tauri', tauri_text)


if __name__ == '__main__':
    unittest.main()

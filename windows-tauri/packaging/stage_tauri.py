"""Stage a relocatable Windows Python runtime and iCourseNotes core for Tauri 2.

Reuses the isolated ``python312._pth`` runtime layout from ``windows_app/packaging/stage.py``
while omitting PySide6 and CUDA PyTorch (installed on demand into
``%LOCALAPPDATA%\\iCourseNotes\\cuda-site`` via ``install_cuda.ps1``).

Usage:
  python windows-tauri/packaging/stage_tauri.py --output windows-tauri/src-tauri/runtime-bundle --embed-runtime
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import sys
import sysconfig

ROOT = Path(__file__).resolve().parents[2]
INCLUDED_DIRS = ('windows_app', 'src', 'scripts', 'prompts', 'requirements')
IGNORE_PATTERNS = (
    '__pycache__', '*.pyc', '*.pyo', 'packaging', '.env*', '*.enc', '*.db', '*.log',
    'test_*', '*.cjs', '*.swift', '*.sh',
)
# Legacy PySide6 UI modules & scripts are excluded from the lean Tauri runtime bundle.
WINDOWS_APP_EXCLUDED_FILES = frozenset({
    '__main__.py',
    'accounts.py',
    'ai_ui.py',
    'course_picker.py',
    'enrollment.py',
    'hardware_ui.py',
    'install.ps1',
    'launch.ps1',
    'materials_ui.py',
    'notes_sidebar.py',
    'progress_ui.py',
    'prompts_ui.py',
    'reader_view.py',
    'recognize_view.py',
    'README.md',
    'setup_ui.py',
    'sidebar.py',
    'sync_ui.py',
    'theme.py',
    'ui.py',
    'ui_widgets.py',
})

SITECUSTOMIZE_CODE = '''"""Load optional user-installed CUDA/PyTorch/Qwen packages and managed FFmpeg from %LOCALAPPDATA%."""
import os
from pathlib import Path
import sys

_local_app_data = os.environ.get('LOCALAPPDATA')
if _local_app_data:
    _root = Path(_local_app_data) / 'iCourseNotes'
    _cuda_site = _root / 'cuda-site'
    if _cuda_site.is_dir():
        _entry = str(_cuda_site)
        if _entry not in sys.path:
            sys.path.append(_entry)
    _bin = _root / 'bin'
    if _bin.is_dir():
        _cur = os.environ.get('PATH', '')
        _bin_str = str(_bin)
        if _bin_str.casefold() not in _cur.casefold():
            os.environ['PATH'] = _bin_str + os.pathsep + _cur
'''


def copy_tree(src: Path, dst: Path, ignore: tuple[str, ...] = IGNORE_PATTERNS) -> None:
    if not src.exists():
        return
    if src.is_dir():
        shutil.copytree(
            src,
            dst,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns(*ignore),
        )
    else:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def embed_windows_runtime(out: Path) -> None:
    if os.name != 'nt' or sys.version_info[:2] != (3, 12):
        raise SystemExit('--embed-runtime requires 64-bit Windows and Python 3.12')
    if sys.maxsize < 2**32:
        raise SystemExit('--embed-runtime requires 64-bit Python')

    runtime = out / 'runtime'
    if runtime.exists():
        shutil.rmtree(runtime)
    runtime.mkdir(parents=True)

    base = Path(sys.base_prefix)
    stdlib_ignore = shutil.ignore_patterns(
        '__pycache__', '*.pyc', '*.pyo', 'test', 'tests', 'idlelib',
        'tkinter', 'turtledemo', 'ensurepip', 'site-packages',
    )
    shutil.copytree(base / 'Lib', runtime / 'Lib', ignore=stdlib_ignore)
    shutil.copytree(base / 'DLLs', runtime / 'DLLs')
    for pattern in ('python.exe', 'pythonw.exe', 'python3.dll', 'python312.dll', 'vcruntime*.dll'):
        for file in base.glob(pattern):
            shutil.copy2(file, runtime / file.name)

    site_src = Path(sysconfig.get_paths()['purelib'])
    site_dst = runtime / 'Lib' / 'site-packages'
    shutil.copytree(site_src, site_dst, ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '*.pyo'))
    # Hook persistent optional CUDA/PyTorch/Qwen accelerator directory across app upgrades.
    (site_dst / 'sitecustomize.py').write_text(SITECUSTOMIZE_CODE, encoding='utf-8')

    # Isolate from host Python/PYTHONPATH and keep all paths relative after relocation.
    (runtime / 'python312._pth').write_text('..\nLib\nDLLs\nLib/site-packages\nimport site\n', encoding='utf-8')

    # pywin32 loads these DLLs from the executable directory in isolated Python.
    pywin = site_dst / 'pywin32_system32'
    if pywin.exists():
        for dll in pywin.glob('*.dll'):
            shutil.copy2(dll, runtime / dll.name)


def main() -> int:
    parser = argparse.ArgumentParser(description='Stage Python backend for Tauri Windows bundle')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--embed-runtime', action='store_true', help='Bundle isolated Python 3.12 runtime (Windows only)')
    args = parser.parse_args()

    out = args.output.resolve()
    if out.exists():
        for entry in list(out.iterdir()):
            if entry.name == '.placeholder':
                entry.unlink()
            elif entry.is_dir():
                shutil.rmtree(entry)
            else:
                entry.unlink()
    else:
        out.mkdir(parents=True, exist_ok=True)

    for rel in INCLUDED_DIRS:
        if rel == 'windows_app':
            def _ignore_windows_app(directory: str, names: list[str]) -> set[str]:
                ignored = set(shutil.ignore_patterns(*IGNORE_PATTERNS)(directory, names))
                if Path(directory).resolve() == (ROOT / 'windows_app').resolve():
                    ignored.update(name for name in names if name in WINDOWS_APP_EXCLUDED_FILES)
                return ignored

            shutil.copytree(ROOT / rel, out / rel, dirs_exist_ok=True, ignore=_ignore_windows_app)
        else:
            copy_tree(ROOT / rel, out / rel)

    glossary = ROOT / 'prompts' / 'course_glossary.enc'
    if glossary.is_file():
        (out / 'prompts').mkdir(parents=True, exist_ok=True)
        shutil.copy2(glossary, out / 'prompts' / glossary.name)

    copy_tree(ROOT / 'assets' / 'models', out / 'assets' / 'models', ignore=('__pycache__', '*.pyc', '*.pyo'))

    for source in [ROOT / 'LICENSE', ROOT / 'main.py', *ROOT.glob('requirements*.txt')]:
        if source.is_file():
            shutil.copy2(source, out / source.name)

    cuda_script = ROOT / 'windows-tauri' / 'packaging' / 'install_cuda.ps1'
    if cuda_script.is_file():
        shutil.copy2(cuda_script, out / 'install_cuda.ps1')

    if args.embed_runtime:
        embed_windows_runtime(out)

    (out / 'RUNTIME_INFO.txt').write_text(
        f'python={sys.version.split()[0]}\nplatform={sys.platform}\nembedded={args.embed_runtime}\n',
        encoding='utf-8',
    )
    print(f'Staged Python core modules into {out} (embedded={args.embed_runtime})')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

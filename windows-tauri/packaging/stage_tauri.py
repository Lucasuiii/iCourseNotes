"""Stage a relocatable Python runtime + iCourseNotes core next to the Tauri app.

Usage:
  python windows-tauri/packaging/stage_tauri.py --output windows-tauri/src-tauri/runtime-bundle
"""
from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
INCLUDED_DIRS = ('windows_app', 'src', 'scripts', 'prompts', 'requirements', 'assets/models')


def copy_tree(src: Path, dst: Path) -> None:
    if not src.exists():
        return
    if src.is_dir():
        shutil.copytree(
            src,
            dst,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '*.pyo'),
        )
    else:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def main() -> int:
    parser = argparse.ArgumentParser(description='Stage Python backend for Tauri Windows bundle')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()

    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)

    for rel in INCLUDED_DIRS:
        copy_tree(ROOT / rel, out / rel)

    # Record the Python version used when staging so CI smoke tests can verify parity.
    (out / 'RUNTIME_INFO.txt').write_text(
        f'python={sys.version.split()[0]}\nplatform={sys.platform}\n',
        encoding='utf-8',
    )
    print(f'Staged Python core modules into {out}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

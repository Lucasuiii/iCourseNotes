"""Authoritative CUDA PyTorch, Qwen3-ASR, and FFmpeg environment setup for Windows Tauri.

Keeps CUDA dependencies isolated in ``%LOCALAPPDATA%\\iCourseNotes\\cuda-site`` and
managed binaries (FFmpeg) in ``%LOCALAPPDATA%\\iCourseNotes\\bin`` so they persist
across client upgrades and never get overwritten by base runtime updates.

Installs/repairs are transactional: packages are staged into a sibling directory,
verified in a fresh subprocess, and swapped into place only on success. Failed or
interrupted installs leave the previous environment intact.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

from windows_app import cuda_probe, env_tasks, pip_runner
from windows_app.cuda_probe import (
    PINNED_CUDA_TAG, PINNED_QWEN_ASR_VERSION as PINNED_QWEN_ASR_VERSION, PINNED_TORCH_VERSION,
)
from windows_app.env_tasks import read_env_progress as read_env_progress, write_env_progress
from windows_app.settings import ClientError, ROOT

PINNED_TORCH_CUDA_SPEC = f'torch=={PINNED_TORCH_VERSION}+{PINNED_CUDA_TAG}'
CUDA_INDEX_URL = 'https://download.pytorch.org/whl/cu128'
CN_PYPI_URL = 'https://pypi.tuna.tsinghua.edu.cn/simple'
CN_HF_ENDPOINT = 'https://hf-mirror.com'
PINNED_IMAGEIO_FFMPEG = 'imageio-ffmpeg==0.6.0'


def cuda_site_dir() -> Path:
    return env_tasks.app_data_root() / 'cuda-site'


def managed_bin_dir() -> Path:
    return env_tasks.app_data_root() / 'bin'


def pip_cache_dir() -> Path:
    return env_tasks.app_data_root() / 'pip-cache'


def ensure_managed_paths() -> None:
    """Expose persisted CUDA site-packages and managed FFmpeg bin directory to this process."""
    site = cuda_site_dir()
    if site.is_dir():
        entry = str(site)
        if entry not in sys.path:
            sys.path.append(entry)
    bin_dir = managed_bin_dir()
    if bin_dir.is_dir():
        current = os.environ.get('PATH', '')
        entry = str(bin_dir)
        if entry.casefold() not in current.casefold():
            os.environ['PATH'] = entry + os.pathsep + current


def cuda_status(*, check_gpu: bool = True, runner=subprocess.run) -> dict:
    """Report distinct status for dependency install, CUDA build, and live GPU availability."""
    ensure_managed_paths()
    site = cuda_site_dir()
    probe = cuda_probe.probe_environment(site, check_gpu=check_gpu, runner=runner)
    return cuda_probe.classify_probe(probe, site)


def _build_cuda_constraint_text() -> str:
    base = ROOT / 'requirements' / 'constraints.txt'
    lines = []
    if base.is_file():
        for raw in base.read_text(encoding='utf-8').splitlines():
            stripped = raw.strip()
            if stripped and stripped.lower().startswith(('torch==', 'torch>=', 'torch<=')):
                continue
            lines.append(raw)
    lines.append(PINNED_TORCH_CUDA_SPEC)
    return '\n'.join(lines) + '\n'


def _pip_index_args(mirror: str) -> list[str]:
    if mirror == 'cn':
        return ['--index-url', CN_PYPI_URL, '--trusted-host', 'pypi.tuna.tsinghua.edu.cn']
    return []


def build_cuda_pip_command(site: Path, cache: Path, constraint_file: Path, *, mirror: str = 'cn') -> list[str]:
    """Single unified pip install so downstream Qwen deps never replace CUDA torch with CPU torch."""
    return [
        sys.executable, '-m', 'pip', 'install',
        '--target', str(site),
        '--no-build-isolation',
        '--upgrade',
        '--upgrade-strategy', 'only-if-needed',
        '--cache-dir', str(cache),
        '--retries', '5',
        '--timeout', '120',
        *_pip_index_args(mirror),
        '--extra-index-url', CUDA_INDEX_URL,
        '-c', str(constraint_file),
        PINNED_TORCH_CUDA_SPEC,
        '-r', str(ROOT / 'requirements' / 'qwen-model.in'),
        '-r', str(ROOT / 'requirements-qwen.txt'),
    ]


def _swap_staged_site(staging: Path, site: Path) -> None:
    """Atomically replace ``site`` with verified ``staging``, rolling back on failure.

    Preserves ``backup`` on disk and reports its exact path if rollback itself fails.
    """
    token = f'{os.getpid()}-{uuid4().hex[:6]}'
    backup = site.with_name(f'{site.name}.backup-{token}')
    moved_old = False
    try:
        if site.exists():
            os.replace(site, backup)
            moved_old = True
        os.replace(staging, site)
    except PermissionError as err:
        if moved_old and backup.exists() and not site.exists():
            try:
                os.replace(backup, site)
            except OSError as rb_err:
                raise ClientError(
                    f'CUDA 依赖目录正被占用且自动回滚失败（{rb_err}），'
                    f'原有环境已保留在备份目录 {backup}，请手动恢复后重试。'
                ) from None
        raise ClientError(
            f'CUDA 依赖目录正被占用，请先暂停识别任务或关闭其他窗口后重试（原有环境已保留）：{err}'
        ) from None
    except OSError as err:
        if moved_old and backup.exists() and not site.exists():
            try:
                os.replace(backup, site)
            except OSError as rb_err:
                raise ClientError(
                    f'切换新 CUDA 环境失败且自动回滚失败（{rb_err}），'
                    f'原有环境已保留在备份目录 {backup}，请手动恢复后重试。'
                ) from None
        raise ClientError(f'切换新 CUDA 环境失败，已回滚保留原有环境：{err}') from None
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)

    # Remove old backup only after the verified new environment is safely in place.
    if moved_old and backup.exists():
        shutil.rmtree(backup, ignore_errors=True)


def install_cuda(*, mirror: str = 'cn', repair: bool = False, runner=subprocess.run) -> dict:
    """Install or repair pinned CUDA deps in an isolated staging dir before atomic swap."""
    if mirror not in ('cn', 'official'):
        raise ClientError('不支持的镜像源选项。')

    with env_tasks.task_lock('cuda'):
        started_at = time.time()
        root = env_tasks.app_data_root()
        site = cuda_site_dir()
        cache = pip_cache_dir()
        root.mkdir(parents=True, exist_ok=True)
        cache.mkdir(parents=True, exist_ok=True)

        write_env_progress(
            'cuda',
            active=True,
            stage='preparing',
            stage_label='准备独立 CUDA 环境与版本约束…',
            percent=2.0,
            detail='正在创建隔离暂存目录',
            started_at=started_at,
        )

        # repair=True always builds cleanly in a fresh sibling dir so the existing env stays
        # untouched until the new install finishes and passes strict isolated validation.
        staging = root / f'cuda-site.staging-{os.getpid()}-{uuid4().hex[:6]}'
        staging.mkdir(parents=True, exist_ok=True)
        constraint_path: Path | None = None
        state = {'stage': 'downloading', 'stage_label': '正在解析并下载 CUDA 依赖…', 'detail': '', 'percent': 5.0, 'bytes': 0, 'items': 0}

        def emit_state() -> None:
            write_env_progress(
                'cuda',
                active=True,
                stage=state['stage'],
                stage_label=state['stage_label'],
                percent=state['percent'],
                downloaded_bytes=state['bytes'] or None,
                detail=state['detail'],
                started_at=started_at,
            )

        def on_line(line: str) -> None:
            kind, info = pip_runner.parse_progress_line(line)
            if not kind:
                return
            if kind == 'collecting':
                state['stage'] = 'downloading'
                state['stage_label'] = '正在解析并下载 CUDA 依赖…'
                state['detail'] = f'解析 {info}'
                state['items'] += 1
                state['percent'] = max(state['percent'], min(28.0, 5.0 + state['items'] * 0.6))
            elif kind == 'downloading':
                state['stage'] = 'downloading'
                state['stage_label'] = '正在下载 PyTorch CUDA 与 Qwen3-ASR…'
                state['detail'] = info
                state['percent'] = max(state['percent'], min(75.0, state['percent'] + 1.5))
            elif kind == 'installing':
                state['stage'] = 'installing'
                state['stage_label'] = '正在安装并写入依赖包…'
                state['detail'] = info
                state['percent'] = max(state['percent'], 78.0)
            elif kind == 'verifying':
                state['stage'] = 'verifying'
                state['stage_label'] = '依赖写入完成，准备隔离校验…'
                state['detail'] = info
                state['percent'] = max(state['percent'], 85.0)
            emit_state()

        def on_bytes(delta: int) -> None:
            state['bytes'] = delta
            if state['stage'] == 'downloading':
                # Soft progress estimate up to 75% based on typical ~2.8-3.2 GB CUDA footprint.
                est = 5.0 + min(70.0, (delta / (3.0 * 1024 ** 3)) * 70.0)
                state['percent'] = max(state['percent'], est)
            emit_state()

        try:
            with tempfile.NamedTemporaryFile('w', suffix='.txt', encoding='utf-8', delete=False) as tmp:
                tmp.write(_build_cuda_constraint_text())
                constraint_path = Path(tmp.name)

            cmd = build_cuda_pip_command(staging, cache, constraint_path, mirror=mirror)
            pip_runner.run_with_retry(
                cmd,
                runner=runner,
                label='CUDA PyTorch / Qwen3-ASR',
                timeout=1800,
                on_line=on_line,
                watch_dirs=(cache, staging),
                on_bytes=on_bytes,
            )
            write_env_progress(
                'cuda',
                active=True,
                stage='verifying',
                stage_label='正在隔离校验 PyTorch CUDA 与 Qwen3-ASR…',
                percent=88.0,
                downloaded_bytes=state['bytes'] or None,
                detail='检查版本、CUDA 构建与模块导入',
                started_at=started_at,
            )
            cuda_probe.verify_staged_cuda(staging, site, runner=runner)
            write_env_progress(
                'cuda',
                active=True,
                stage='swapping',
                stage_label='正在原子切换至用户目录…',
                percent=96.0,
                downloaded_bytes=state['bytes'] or None,
                detail=str(site),
                started_at=started_at,
            )
            _swap_staged_site(staging, site)
        except Exception as err:
            shutil.rmtree(staging, ignore_errors=True)
            write_env_progress(
                'cuda',
                active=False,
                stage='error',
                stage_label='CUDA 安装失败',
                percent=None,
                downloaded_bytes=state['bytes'] or None,
                detail='',
                started_at=started_at,
                error=str(err),
            )
            raise
        finally:
            if constraint_path is not None:
                constraint_path.unlink(missing_ok=True)

        # Return fresh subprocess status after swap so stale in-process imports cannot mislead UI.
        result = cuda_status(check_gpu=True, runner=runner)
        write_env_progress(
            'cuda',
            active=False,
            stage='done',
            stage_label='CUDA 依赖安装与校验已完成',
            percent=100.0,
            downloaded_bytes=state['bytes'] or None,
            detail=result.get('message', ''),
            started_at=started_at,
        )
        return result


def install_ffmpeg(*, mirror: str = 'cn', runner=subprocess.run) -> dict:
    ensure_managed_paths()
    existing = shutil.which('ffmpeg')
    if existing:
        return {'ok': True, 'ffmpeg_path': existing, 'already_installed': True}
    if mirror not in ('cn', 'official'):
        raise ClientError('不支持的镜像源选项。')

    with env_tasks.task_lock('ffmpeg'):
        started_at = time.time()
        bin_dir = managed_bin_dir()
        cache = pip_cache_dir()
        bin_dir.mkdir(parents=True, exist_ok=True)
        cache.mkdir(parents=True, exist_ok=True)

        write_env_progress(
            'ffmpeg',
            active=True,
            stage='preparing',
            stage_label='准备下载 FFmpeg 组件…',
            percent=5.0,
            detail=PINNED_IMAGEIO_FFMPEG,
            started_at=started_at,
        )
        state = {'stage': 'downloading', 'stage_label': '正在下载 FFmpeg…', 'detail': '', 'percent': 15.0, 'bytes': 0}

        def emit_ff() -> None:
            write_env_progress(
                'ffmpeg',
                active=True,
                stage=state['stage'],
                stage_label=state['stage_label'],
                percent=state['percent'],
                downloaded_bytes=state['bytes'] or None,
                detail=state['detail'],
                started_at=started_at,
            )

        def on_ff_line(line: str) -> None:
            kind, info = pip_runner.parse_progress_line(line)
            if not kind:
                return
            if kind == 'downloading':
                state['stage'] = 'downloading'
                state['stage_label'] = '正在下载 FFmpeg…'
                state['detail'] = info
                state['percent'] = max(state['percent'], 40.0)
            elif kind == 'installing':
                state['stage'] = 'verifying'
                state['stage_label'] = '正在解压 FFmpeg…'
                state['detail'] = info
                state['percent'] = max(state['percent'], 72.0)
            emit_ff()

        def on_ff_bytes(delta: int) -> None:
            state['bytes'] = delta
            if state['stage'] == 'downloading':
                est = 15.0 + min(55.0, (delta / (80.0 * 1024 ** 2)) * 55.0)
                state['percent'] = max(state['percent'], est)
            emit_ff()

        try:
            with tempfile.TemporaryDirectory(prefix='icn-ffmpeg-') as temp_site:
                cmd = [
                    sys.executable, '-m', 'pip', 'install',
                    '--target', temp_site,
                    '--cache-dir', str(cache),
                    '--retries', '5',
                    '--timeout', '120',
                    *_pip_index_args(mirror),
                    PINNED_IMAGEIO_FFMPEG,
                ]
                pip_runner.run_with_retry(
                    cmd,
                    runner=runner,
                    label='FFmpeg',
                    timeout=300,
                    on_line=on_ff_line,
                    watch_dirs=(cache, Path(temp_site)),
                    on_bytes=on_ff_bytes,
                )

                write_env_progress(
                    'ffmpeg',
                    active=True,
                    stage='verifying',
                    stage_label='正在校验 FFmpeg 可执行文件…',
                    percent=82.0,
                    downloaded_bytes=state['bytes'] or None,
                    detail='',
                    started_at=started_at,
                )
                probe_code = f'import sys; sys.path.insert(0, {temp_site!r}); import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())'
                flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
                res = runner(
                    [sys.executable, '-c', probe_code],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding='utf-8',
                    errors='replace',
                    timeout=30,
                    creationflags=flags,
                )
                if res.returncode != 0:
                    raise ClientError('FFmpeg 解压校验失败，请重试。')
                src_exe = Path((res.stdout or '').strip().splitlines()[-1])
                if not src_exe.is_file():
                    raise ClientError('未找到下载的 FFmpeg 可执行文件。')
                dst_name = 'ffmpeg.exe' if os.name == 'nt' else 'ffmpeg'
                dst_exe = bin_dir / dst_name
                tmp_exe = bin_dir / f'.{dst_name}.{os.getpid()}.tmp'
                write_env_progress(
                    'ffmpeg',
                    active=True,
                    stage='swapping',
                    stage_label='正在写入用户目录…',
                    percent=95.0,
                    downloaded_bytes=state['bytes'] or None,
                    detail=str(dst_exe),
                    started_at=started_at,
                )
                try:
                    shutil.copy2(src_exe, tmp_exe)
                    if os.name != 'nt':
                        tmp_exe.chmod(0o755)
                    os.replace(tmp_exe, dst_exe)
                finally:
                    tmp_exe.unlink(missing_ok=True)
        except Exception as err:
            write_env_progress(
                'ffmpeg',
                active=False,
                stage='error',
                stage_label='FFmpeg 准备失败',
                percent=None,
                downloaded_bytes=state['bytes'] or None,
                detail='',
                started_at=started_at,
                error=str(err),
            )
            raise

        ensure_managed_paths()
        write_env_progress(
            'ffmpeg',
            active=False,
            stage='done',
            stage_label='FFmpeg 已就绪',
            percent=100.0,
            downloaded_bytes=state['bytes'] or None,
            detail=str(dst_exe),
            started_at=started_at,
        )
        return {'ok': True, 'ffmpeg_path': str(dst_exe), 'already_installed': False}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Manage iCourseNotes CUDA PyTorch, Qwen3-ASR, and FFmpeg')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('status', help='Print JSON status report')

    inst = sub.add_parser('install', help='Install pinned CUDA PyTorch + Qwen3-ASR')
    inst.add_argument('--mirror', choices=('cn', 'official'), default='cn')
    inst.add_argument('--repair', action='store_true')

    ff = sub.add_parser('install-ffmpeg', help='Install managed FFmpeg binary')
    ff.add_argument('--mirror', choices=('cn', 'official'), default='cn')

    args = parser.parse_args(argv)
    if args.command == 'status':
        print(json.dumps(cuda_status(), ensure_ascii=False, indent=2))
    elif args.command == 'install':
        print(json.dumps(install_cuda(mirror=args.mirror, repair=args.repair), ensure_ascii=False, indent=2))
    elif args.command == 'install-ffmpeg':
        print(json.dumps(install_ffmpeg(mirror=args.mirror), ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

"""Authoritative CUDA PyTorch, Qwen3-ASR, and FFmpeg environment setup for Windows Tauri.

Keeps CUDA dependencies isolated in ``%LOCALAPPDATA%\\iCourseNotes\\cuda-site`` and
managed binaries (FFmpeg) in ``%LOCALAPPDATA%\\iCourseNotes\\bin`` so they persist
across client upgrades and never get overwritten by base runtime updates.
"""
from __future__ import annotations

import argparse
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from windows_app.settings import ClientError, ROOT

PINNED_TORCH_VERSION = '2.11.0'
PINNED_CUDA_TAG = 'cu128'
PINNED_TORCH_CUDA_SPEC = f'torch=={PINNED_TORCH_VERSION}+{PINNED_CUDA_TAG}'
CUDA_INDEX_URL = 'https://download.pytorch.org/whl/cu128'
CN_PYPI_URL = 'https://pypi.tuna.tsinghua.edu.cn/simple'
CN_HF_ENDPOINT = 'https://hf-mirror.com'
PINNED_QWEN_ASR_VERSION = '0.0.6'
PINNED_IMAGEIO_FFMPEG = 'imageio-ffmpeg==0.6.0'


def app_data_root() -> Path:
    if os.name == 'nt':
        base = os.environ.get('LOCALAPPDATA') or str(Path.home() / 'AppData' / 'Local')
        return Path(base) / 'iCourseNotes'
    return Path.home() / '.local' / 'share' / 'iCourseNotes'


def cuda_site_dir() -> Path:
    return app_data_root() / 'cuda-site'


def managed_bin_dir() -> Path:
    return app_data_root() / 'bin'


def pip_cache_dir() -> Path:
    return app_data_root() / 'pip-cache'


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


def _probe_installed_torch() -> tuple[str | None, str | None]:
    if importlib.util.find_spec('torch') is None:
        return None, None
    try:
        import torch
        version = str(getattr(torch, '__version__', '') or '')
        cuda_ver = getattr(getattr(torch, 'version', None), 'cuda', None)
        return version or None, str(cuda_ver) if cuda_ver else None
    except Exception:
        return None, None


def _probe_qwen_asr_version() -> str | None:
    try:
        return importlib.metadata.version('qwen-asr')
    except importlib.metadata.PackageNotFoundError:
        return PINNED_QWEN_ASR_VERSION if importlib.util.find_spec('qwen_asr') is not None else None


def cuda_status(*, check_gpu: bool = True) -> dict:
    """Report distinct status for dependency install, CUDA build, and live GPU availability."""
    ensure_managed_paths()
    torch_version, cuda_version = _probe_installed_torch()
    qwen_version = _probe_qwen_asr_version()

    torch_ok = bool(torch_version and torch_version.startswith(PINNED_TORCH_VERSION))
    cuda_build = bool(torch_version and cuda_version)
    deps_installed = bool(torch_ok and qwen_version)

    gpu_available = False
    gpu_name = None
    gpu_error = None
    if check_gpu and cuda_build:
        from windows_app.cuda import CudaUnavailable, cuda_identity
        try:
            gpu_name = cuda_identity()['name']
            gpu_available = True
        except CudaUnavailable as err:
            gpu_error = str(err)

    if deps_installed and cuda_build and gpu_available:
        state = 'ready'
        message = f'CUDA 环境已就绪：{gpu_name}（torch {torch_version} / CUDA {cuda_version}）。'
    elif torch_version and not cuda_version:
        state = 'cpu_torch_mismatch'
        message = f'检测到非 CUDA 版 PyTorch（{torch_version}），请点击「修复重装」安装 CUDA 版本。'
    elif deps_installed and cuda_build and not gpu_available:
        state = 'cuda_build_no_gpu'
        message = gpu_error or '已安装 CUDA 版 PyTorch，但当前未检测到可用 NVIDIA GPU 或驱动。'
    elif torch_version or qwen_version:
        state = 'incomplete'
        message = 'CUDA / Qwen3-ASR 依赖安装不完整或版本不匹配，建议执行「修复重装」。'
    else:
        state = 'not_installed'
        message = '尚未安装 CUDA 版 PyTorch 与 Qwen3-ASR；阅读、同步、批注与 PDF 导出不受影响。'

    return {
        'state': state,
        'deps_installed': deps_installed,
        'cuda_build': cuda_build,
        'gpu_available': gpu_available,
        'torch_version': torch_version,
        'cuda_version': cuda_version,
        'qwen_asr_version': qwen_version,
        'gpu_name': gpu_name,
        'gpu_error': gpu_error,
        'site_dir': str(cuda_site_dir()),
        'pinned_torch': f'{PINNED_TORCH_VERSION}+{PINNED_CUDA_TAG}',
        'pinned_qwen_asr': PINNED_QWEN_ASR_VERSION,
        'message': message,
    }


def _clean_corrupt_site(site: Path) -> None:
    if not site.is_dir():
        return
    prefixes = ('torch', 'functorch', 'qwen_asr', 'qwen-asr')
    for entry in list(site.iterdir()):
        lower = entry.name.lower()
        if any(lower.startswith(p) for p in prefixes):
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                try:
                    entry.unlink()
                except OSError:
                    pass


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


def _run_with_retry(cmd: list[str], *, runner=subprocess.run, max_attempts: int = 3, label: str = 'pip') -> None:
    last_err = ''
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    for attempt in range(1, max_attempts + 1):
        result = runner(
            cmd,
            cwd=str(ROOT),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding='utf-8',
            errors='replace',
            creationflags=flags,
        )
        if result.returncode == 0:
            return
        last_err = (result.stderr or result.stdout or f'exit {result.returncode}').strip()[-400:]
        if attempt < max_attempts:
            import time
            time.sleep(2 * attempt)
    raise ClientError(f'{label} 安装失败（已重试 {max_attempts} 次），可再次点击重试以从缓存恢复：{last_err}')


def _verify_cuda_in_subprocess(site: Path, *, runner=subprocess.run) -> dict:
    """Verify pinned CUDA torch and qwen_asr inside a fresh isolated Python process."""
    code = (
        'import json, sys; '
        f'sys.path.insert(0, {str(site)!r}); '
        'import torch, qwen_asr; '
        'print(json.dumps({"torch": torch.__version__, "cuda": torch.version.cuda}))'
    )
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    res = runner(
        [sys.executable, '-c', code],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding='utf-8',
        errors='replace',
        creationflags=flags,
    )
    if res.returncode != 0:
        detail = (res.stderr or res.stdout or '').strip()[-300:]
        raise ClientError(f'安装后校验失败（无法导入 torch / qwen_asr）：{detail}')
    try:
        info = json.loads((res.stdout or '').strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise ClientError('安装后校验返回格式异常，请尝试「修复重装」。') from None
    torch_ver = str(info.get('torch') or '')
    cuda_ver = info.get('cuda')
    if not torch_ver.startswith(PINNED_TORCH_VERSION):
        raise ClientError(f'检测到错误的 PyTorch 版本（{torch_ver}），需要 {PINNED_TORCH_VERSION}+{PINNED_CUDA_TAG}。')
    if not cuda_ver:
        raise ClientError('安装结果是 CPU 版 PyTorch，未包含 CUDA 支持。请点击「修复重装」。')
    return info


def build_cuda_pip_command(site: Path, cache: Path, constraint_file: Path, *, mirror: str = 'cn') -> list[str]:
    """Single unified pip install so downstream Qwen deps never replace CUDA torch with CPU torch."""
    cmd = [
        sys.executable, '-m', 'pip', 'install',
        '--target', str(site),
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
    return cmd


def install_cuda(*, mirror: str = 'cn', repair: bool = False, runner=subprocess.run) -> dict:
    if mirror not in ('cn', 'official'):
        raise ClientError('不支持的镜像源选项。')
    site = cuda_site_dir()
    cache = pip_cache_dir()
    site.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)

    if repair:
        _clean_corrupt_site(site)

    with tempfile.NamedTemporaryFile('w', suffix='.txt', encoding='utf-8', delete=False) as tmp:
        tmp.write(_build_cuda_constraint_text())
        constraint_path = Path(tmp.name)
    try:
        cmd = build_cuda_pip_command(site, cache, constraint_path, mirror=mirror)
        _run_with_retry(cmd, runner=runner, label='CUDA PyTorch / Qwen3-ASR')
    finally:
        constraint_path.unlink(missing_ok=True)

    _verify_cuda_in_subprocess(site, runner=runner)
    return cuda_status(check_gpu=True)


def install_ffmpeg(*, mirror: str = 'cn', runner=subprocess.run) -> dict:
    ensure_managed_paths()
    existing = shutil.which('ffmpeg')
    if existing:
        return {'ok': True, 'ffmpeg_path': existing, 'already_installed': True}
    if mirror not in ('cn', 'official'):
        raise ClientError('不支持的镜像源选项。')

    bin_dir = managed_bin_dir()
    cache = pip_cache_dir()
    bin_dir.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)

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
        _run_with_retry(cmd, runner=runner, label='FFmpeg')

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
            creationflags=flags,
        )
        if res.returncode != 0:
            raise ClientError('FFmpeg 解压校验失败，请重试。')
        src_exe = Path((res.stdout or '').strip().splitlines()[-1])
        if not src_exe.is_file():
            raise ClientError('未找到下载的 FFmpeg 可执行文件。')
        dst_name = 'ffmpeg.exe' if os.name == 'nt' else 'ffmpeg'
        dst_exe = bin_dir / dst_name
        shutil.copy2(src_exe, dst_exe)
        if os.name != 'nt':
            dst_exe.chmod(0o755)

    ensure_managed_paths()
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

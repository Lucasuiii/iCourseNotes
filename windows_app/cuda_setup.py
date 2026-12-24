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
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from uuid import uuid4

from windows_app.settings import ClientError, ROOT

PINNED_TORCH_VERSION = '2.11.0'
PINNED_CUDA_TAG = 'cu128'
PINNED_CUDA_VERSION = '12.8'
PINNED_TORCH_CUDA_SPEC = f'torch=={PINNED_TORCH_VERSION}+{PINNED_CUDA_TAG}'
CUDA_INDEX_URL = 'https://download.pytorch.org/whl/cu128'
CN_PYPI_URL = 'https://pypi.tuna.tsinghua.edu.cn/simple'
CN_HF_ENDPOINT = 'https://hf-mirror.com'
PINNED_QWEN_ASR_VERSION = '0.0.6'
PINNED_IMAGEIO_FFMPEG = 'imageio-ffmpeg==0.6.0'

_PROCESS_LOCK = threading.Lock()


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


def _lock_file_path() -> Path:
    return app_data_root() / 'cuda-setup.lock'


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == 'nt':
        try:
            out = subprocess.run(
                ['tasklist', '/FI', f'PID eq {pid}', '/NH'],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=5,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            return str(pid) in (out.stdout or '')
        except (OSError, subprocess.SubprocessError):
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


@contextmanager
def _cuda_install_lock():
    """Prevent concurrent CUDA/FFmpeg installs across threads and separate client processes."""
    if not _PROCESS_LOCK.acquire(blocking=False):
        raise ClientError('CUDA 依赖正在安装中，请勿重复启动。')
    lock_path = _lock_file_path()
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    acquired_fd: int | None = None
    try:
        for _ in range(2):
            try:
                acquired_fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(acquired_fd, str(os.getpid()).encode('ascii'))
                break
            except FileExistsError:
                try:
                    raw = lock_path.read_text(encoding='ascii', errors='ignore').strip()
                    other_pid = int(raw) if raw.isdigit() else 0
                except OSError:
                    other_pid = 0
                if other_pid and _pid_alive(other_pid):
                    raise ClientError('另一个窗口正在安装 CUDA 依赖，请等待完成或暂停后重试。') from None
                # Stale lock from a crashed process — remove once and retry.
                try:
                    lock_path.unlink(missing_ok=True)
                except OSError:
                    raise ClientError('无法清理残留的安装锁文件，请稍后重试。') from None
        if acquired_fd is None:
            raise ClientError('CUDA 依赖正在安装中，请勿重复启动。')
        yield
    finally:
        if acquired_fd is not None:
            try:
                os.close(acquired_fd)
            except OSError:
                pass
            try:
                lock_path.unlink(missing_ok=True)
            except OSError:
                pass
        _PROCESS_LOCK.release()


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


def _probe_environment_subprocess(site: Path, *, check_gpu: bool, runner=subprocess.run) -> dict:
    """Probe torch, CUDA build, qwen-asr version, and GPU inside a fresh subprocess.

    Avoids stale in-process ``sys.modules['torch']`` caches after install or repair.
    """
    code = (
        'import importlib.metadata, importlib.util, json, sys\n'
        f'site = {str(site)!r}\n'
        f'check_gpu = {bool(check_gpu)!r}\n'
        f'pinned_cuda = {PINNED_CUDA_VERSION!r}\n'
        f'repo_root = {str(ROOT)!r}\n'
        'if repo_root not in sys.path: sys.path.append(repo_root)\n'
        'if site not in sys.path: sys.path.insert(0, site)\n'
        'torch_ver = None; cuda_ver = None; qwen_ver = None; gpu_name = None; gpu_error = None\n'
        'if importlib.util.find_spec("torch") is not None:\n'
        '    try:\n'
        '        import torch\n'
        '        torch_ver = str(getattr(torch, "__version__", "") or "") or None\n'
        '        cv = getattr(getattr(torch, "version", None), "cuda", None)\n'
        '        cuda_ver = str(cv) if cv else None\n'
        '    except Exception as e:\n'
        '        gpu_error = str(e)\n'
        'try:\n'
        '    qwen_ver = importlib.metadata.version("qwen-asr")\n'
        'except importlib.metadata.PackageNotFoundError:\n'
        '    if importlib.util.find_spec("qwen_asr") is not None:\n'
        '        qwen_ver = "unknown"\n'
        'if check_gpu and cuda_ver and cuda_ver.startswith(pinned_cuda):\n'
        '    try:\n'
        '        from windows_app.cuda import CudaUnavailable, cuda_identity\n'
        '        gpu_name = cuda_identity()["name"]\n'
        '    except Exception as e:\n'
        '        gpu_error = str(e)\n'
        'print(json.dumps({\n'
        '    "torch_version": torch_ver,\n'
        '    "cuda_version": cuda_ver,\n'
        '    "qwen_asr_version": qwen_ver,\n'
        '    "gpu_name": gpu_name,\n'
        '    "gpu_error": gpu_error,\n'
        '}))'
    )
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    try:
        res = runner(
            [sys.executable, '-c', code],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding='utf-8',
            errors='replace',
            timeout=25,
            creationflags=flags,
        )
    except subprocess.TimeoutExpired:
        return {
            'torch_version': None,
            'cuda_version': None,
            'qwen_asr_version': None,
            'gpu_name': None,
            'gpu_error': '环境探测超时（25 秒）。',
        }
    except OSError as err:
        return {
            'torch_version': None,
            'cuda_version': None,
            'qwen_asr_version': None,
            'gpu_name': None,
            'gpu_error': f'无法启动环境探测进程：{err}',
        }

    if res.returncode != 0:
        detail = (res.stderr or res.stdout or '').strip()[-240:]
        return {
            'torch_version': None,
            'cuda_version': None,
            'qwen_asr_version': None,
            'gpu_name': None,
            'gpu_error': f'环境探测失败：{detail}',
        }
    try:
        return json.loads((res.stdout or '').strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {
            'torch_version': None,
            'cuda_version': None,
            'qwen_asr_version': None,
            'gpu_name': None,
            'gpu_error': '环境探测返回格式异常。',
        }


def _classify_probe(probe: dict) -> dict:
    torch_version = probe.get('torch_version')
    cuda_version = probe.get('cuda_version')
    qwen_version = probe.get('qwen_asr_version')
    gpu_name = probe.get('gpu_name')
    gpu_error = probe.get('gpu_error')

    torch_ok = bool(torch_version and str(torch_version).startswith(PINNED_TORCH_VERSION))
    cuda_build = bool(cuda_version and str(cuda_version).startswith(PINNED_CUDA_VERSION))
    qwen_ok = qwen_version == PINNED_QWEN_ASR_VERSION
    deps_installed = bool(torch_ok and qwen_ok)
    gpu_available = bool(deps_installed and cuda_build and gpu_name)

    if deps_installed and cuda_build and gpu_available:
        state = 'ready'
        message = f'CUDA 环境已就绪：{gpu_name}（torch {torch_version} / CUDA {cuda_version} / qwen-asr {qwen_version}）。'
    elif torch_version and not cuda_version:
        state = 'cpu_torch_mismatch'
        message = f'检测到非 CUDA 版 PyTorch（{torch_version}），请点击「修复重装」安装 {PINNED_TORCH_VERSION}+{PINNED_CUDA_TAG}。'
    elif deps_installed and cuda_build and not gpu_available:
        state = 'cuda_build_no_gpu'
        message = gpu_error or '已安装指定 CUDA 版 PyTorch 与 Qwen3-ASR，但当前未检测到可用 NVIDIA GPU 或驱动。'
    elif torch_version or qwen_version:
        state = 'incomplete'
        parts = []
        if torch_version and not torch_ok:
            parts.append(f'torch={torch_version}（需要 {PINNED_TORCH_VERSION}）')
        if cuda_version and not cuda_build:
            parts.append(f'CUDA={cuda_version}（需要 {PINNED_CUDA_VERSION}）')
        if qwen_version and not qwen_ok:
            parts.append(f'qwen-asr={qwen_version}（需要 {PINNED_QWEN_ASR_VERSION}）')
        if not torch_version:
            parts.append('缺少 torch')
        if not qwen_version:
            parts.append('缺少 qwen-asr')
        detail = '、'.join(parts) or '依赖版本不匹配'
        message = f'CUDA / Qwen3-ASR 依赖不兼容或不完整：{detail}，建议执行「修复重装」。'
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


def cuda_status(*, check_gpu: bool = True, runner=subprocess.run) -> dict:
    """Report distinct status for dependency install, CUDA build, and live GPU availability."""
    ensure_managed_paths()
    probe = _probe_environment_subprocess(cuda_site_dir(), check_gpu=check_gpu, runner=runner)
    return _classify_probe(probe)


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


def _run_with_retry(
    cmd: list[str],
    *,
    runner=subprocess.run,
    max_attempts: int = 3,
    label: str = 'pip',
    timeout: int = 1800,
) -> None:
    last_err = ''
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    for attempt in range(1, max_attempts + 1):
        try:
            result = runner(
                cmd,
                cwd=str(ROOT),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding='utf-8',
                errors='replace',
                timeout=timeout,
                creationflags=flags,
            )
        except subprocess.TimeoutExpired:
            last_err = f'超过 {timeout} 秒仍未完成'
            if attempt < max_attempts:
                time.sleep(2 * attempt)
                continue
            raise ClientError(f'{label} 安装超时（{timeout} 秒），原有环境已保留。可稍后重试以利用缓存恢复。') from None
        if result.returncode == 0:
            return
        last_err = (result.stderr or result.stdout or f'exit {result.returncode}').strip()[-400:]
        if attempt < max_attempts:
            time.sleep(2 * attempt)
    raise ClientError(f'{label} 安装失败（已重试 {max_attempts} 次），原有环境已保留。可再次点击重试以从缓存恢复：{last_err}')


def _verify_cuda_in_subprocess(site: Path, *, runner=subprocess.run) -> dict:
    """Verify exact pinned CUDA torch + CUDA build + qwen-asr inside a fresh isolated subprocess."""
    probe = _probe_environment_subprocess(site, check_gpu=False, runner=runner)
    classified = _classify_probe(probe)
    torch_ver = str(probe.get('torch_version') or '')
    cuda_ver = str(probe.get('cuda_version') or '')
    qwen_ver = str(probe.get('qwen_asr_version') or '')

    if not torch_ver:
        raise ClientError(f'安装后校验失败（无法导入 torch）：{probe.get("gpu_error") or "未知错误"}')
    if not cuda_ver:
        raise ClientError('安装结果是 CPU 版 PyTorch，未包含 CUDA 支持。原有环境已保留。')
    if not torch_ver.startswith(PINNED_TORCH_VERSION) or not cuda_ver.startswith(PINNED_CUDA_VERSION):
        raise ClientError(
            f'安装后校验发现版本不兼容（torch={torch_ver}, CUDA={cuda_ver}），'
            f'需要 {PINNED_TORCH_VERSION}+{PINNED_CUDA_TAG}（CUDA {PINNED_CUDA_VERSION}）。原有环境已保留。'
        )
    if qwen_ver != PINNED_QWEN_ASR_VERSION:
        raise ClientError(
            f'安装后校验发现 qwen-asr 版本不匹配（{qwen_ver or "缺失"}），'
            f'需要 {PINNED_QWEN_ASR_VERSION}。原有环境已保留。'
        )
    return classified


def build_cuda_pip_command(site: Path, cache: Path, constraint_file: Path, *, mirror: str = 'cn') -> list[str]:
    """Single unified pip install so downstream Qwen deps never replace CUDA torch with CPU torch."""
    return [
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


def _swap_staged_site(staging: Path, site: Path) -> None:
    """Atomically replace ``site`` with verified ``staging``, rolling back on failure."""
    token = f'{os.getpid()}-{uuid4().hex[:6]}'
    backup = site.with_name(f'{site.name}.backup-{token}')
    moved_old = False
    try:
        if site.exists():
            os.replace(site, backup)
            moved_old = True
        os.replace(staging, site)
    except PermissionError:
        if moved_old and backup.exists() and not site.exists():
            try:
                os.replace(backup, site)
            except OSError:
                pass
        raise ClientError('CUDA 依赖目录正被占用，请先暂停识别任务或关闭其他窗口后重试（原有环境已保留）。') from None
    except OSError as err:
        if moved_old and backup.exists() and not site.exists():
            try:
                os.replace(backup, site)
            except OSError:
                pass
        raise ClientError(f'切换新 CUDA 环境失败，已回滚保留原有环境：{err}') from None
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)

    if moved_old and backup.exists():
        shutil.rmtree(backup, ignore_errors=True)


def install_cuda(*, mirror: str = 'cn', repair: bool = False, runner=subprocess.run) -> dict:
    """Install or repair pinned CUDA deps in an isolated staging dir before atomic swap."""
    if mirror not in ('cn', 'official'):
        raise ClientError('不支持的镜像源选项。')

    with _cuda_install_lock():
        root = app_data_root()
        site = cuda_site_dir()
        cache = pip_cache_dir()
        root.mkdir(parents=True, exist_ok=True)
        cache.mkdir(parents=True, exist_ok=True)

        # repair=True always builds cleanly in a fresh sibling dir so the existing env stays
        # untouched until the new install finishes and passes strict subprocess validation.
        staging = root / f'cuda-site.staging-{os.getpid()}-{uuid4().hex[:6]}'
        staging.mkdir(parents=True, exist_ok=True)
        constraint_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile('w', suffix='.txt', encoding='utf-8', delete=False) as tmp:
                tmp.write(_build_cuda_constraint_text())
                constraint_path = Path(tmp.name)

            cmd = build_cuda_pip_command(staging, cache, constraint_path, mirror=mirror)
            _run_with_retry(cmd, runner=runner, label='CUDA PyTorch / Qwen3-ASR', timeout=1800)
            _verify_cuda_in_subprocess(staging, runner=runner)
            _swap_staged_site(staging, site)
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        finally:
            if constraint_path is not None:
                constraint_path.unlink(missing_ok=True)

        # Return fresh subprocess status after swap so stale in-process imports cannot mislead UI.
        return cuda_status(check_gpu=True, runner=runner)


def install_ffmpeg(*, mirror: str = 'cn', runner=subprocess.run) -> dict:
    ensure_managed_paths()
    existing = shutil.which('ffmpeg')
    if existing:
        return {'ok': True, 'ffmpeg_path': existing, 'already_installed': True}
    if mirror not in ('cn', 'official'):
        raise ClientError('不支持的镜像源选项。')

    with _cuda_install_lock():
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
            _run_with_retry(cmd, runner=runner, label='FFmpeg', timeout=300)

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
            try:
                shutil.copy2(src_exe, tmp_exe)
                if os.name != 'nt':
                    tmp_exe.chmod(0o755)
                os.replace(tmp_exe, dst_exe)
            finally:
                tmp_exe.unlink(missing_ok=True)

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

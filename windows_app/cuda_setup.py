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
import csv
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
_TASK_LOCKS: dict[str, threading.Lock] = {
    'cuda': _PROCESS_LOCK,
    'ffmpeg': threading.Lock(),
}
_PROGRESS_LOCK = threading.Lock()


def app_data_root() -> Path:
    if os.name == 'nt':
        base = os.environ.get('LOCALAPPDATA') or str(Path.home() / 'AppData' / 'Local')
        return Path(base) / 'iCourseNotes'
    return Path.home() / '.local' / 'share' / 'iCourseNotes'


def env_progress_path() -> Path:
    return app_data_root() / 'env-progress.json'


def _idle_env_progress() -> dict:
    return {
        'task': '',
        'active': False,
        'stage': 'idle',
        'stage_label': '',
        'percent': None,
        'downloaded_bytes': None,
        'total_bytes': None,
        'detail': '',
        'elapsed_s': 0.0,
        'started_at': None,
        'updated_at': None,
        'error': None,
    }


def _pick_summary_task(tasks: dict[str, dict]) -> dict:
    active_items = [v for v in tasks.values() if isinstance(v, dict) and v.get('active')]
    if active_items:
        return max(active_items, key=lambda v: float(v.get('updated_at') or 0))
    all_items = [v for v in tasks.values() if isinstance(v, dict) and v.get('task')]
    if all_items:
        return max(all_items, key=lambda v: float(v.get('updated_at') or 0))
    return _idle_env_progress()


def write_env_progress(
    task: str,
    *,
    active: bool,
    stage: str,
    stage_label: str,
    percent: float | None = None,
    downloaded_bytes: int | None = None,
    total_bytes: int | None = None,
    detail: str = '',
    started_at: float | None = None,
    error: str | None = None,
) -> dict:
    now = time.time()
    start_ts = float(started_at) if started_at is not None else now
    clamped_pct: float | None = None
    if percent is not None:
        clamped_pct = round(max(0.0, min(100.0, float(percent))), 1)
    snapshot = {
        'task': task,
        'active': bool(active),
        'stage': stage,
        'stage_label': stage_label,
        'percent': clamped_pct,
        'downloaded_bytes': int(downloaded_bytes) if downloaded_bytes is not None else None,
        'total_bytes': int(total_bytes) if total_bytes is not None else None,
        'detail': str(detail or '')[:240],
        'elapsed_s': round(max(0.0, now - start_ts), 1),
        'started_at': start_ts,
        'updated_at': now,
        'error': str(error)[:400] if error else None,
    }
    path = env_progress_path()
    with _PROGRESS_LOCK:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tasks: dict[str, dict] = {}
            if path.is_file():
                try:
                    existing = json.loads(path.read_text(encoding='utf-8'))
                    if isinstance(existing, dict):
                        if isinstance(existing.get('tasks'), dict):
                            tasks = {str(k): v for k, v in existing['tasks'].items() if isinstance(v, dict)}
                        elif existing.get('task'):
                            tasks[str(existing['task'])] = {k: v for k, v in existing.items() if k != 'tasks'}
                except (OSError, ValueError):
                    tasks = {}
            tasks[task] = snapshot
            summary = dict(_pick_summary_task(tasks))
            summary['tasks'] = tasks
            tmp = path.with_name(f'.{path.name}.{os.getpid()}.{threading.get_ident()}.tmp')
            tmp.write_text(json.dumps(summary, ensure_ascii=False), encoding='utf-8')
            os.replace(tmp, path)
        except OSError:
            pass
    return snapshot


def read_env_progress() -> dict:
    path = env_progress_path()
    if not path.is_file():
        out = _idle_env_progress()
        out['tasks'] = {}
        return out
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(raw, dict):
            out = _idle_env_progress()
            out['tasks'] = {}
            return out
    except (OSError, ValueError):
        out = _idle_env_progress()
        out['tasks'] = {}
        return out
    now = time.time()
    tasks: dict[str, dict] = {}
    if isinstance(raw.get('tasks'), dict):
        for k, v in raw['tasks'].items():
            if not isinstance(v, dict):
                continue
            item = _idle_env_progress()
            item.update(v)
            if item.get('active') and isinstance(item.get('started_at'), (int, float)):
                item['elapsed_s'] = round(max(0.0, now - float(item['started_at'])), 1)
            tasks[str(k)] = item
    elif raw.get('task'):
        item = _idle_env_progress()
        item.update({k: v for k, v in raw.items() if k != 'tasks'})
        if item.get('active') and isinstance(item.get('started_at'), (int, float)):
            item['elapsed_s'] = round(max(0.0, now - float(item['started_at'])), 1)
        tasks[str(item['task'])] = item
    out = dict(_pick_summary_task(tasks)) if tasks else _idle_env_progress()
    if not tasks:
        out.update({k: v for k, v in raw.items() if k != 'tasks'})
    if out.get('active') and isinstance(out.get('started_at'), (int, float)):
        out['elapsed_s'] = round(max(0.0, now - float(out['started_at'])), 1)
    out['tasks'] = tasks
    return out


def _dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    try:
        for root_dir, _dirs, files in os.walk(path):
            for fname in files:
                try:
                    total += os.path.getsize(os.path.join(root_dir, fname))
                except OSError:
                    continue
    except OSError:
        return total
    return total


def _parse_pip_progress_line(line: str) -> tuple[str | None, str]:
    text = line.strip()
    if not text:
        return None, ''
    if text.startswith('Collecting '):
        return 'collecting', text[len('Collecting '):].split('(', 1)[0].strip()
    if text.startswith('Downloading '):
        return 'downloading', text[len('Downloading '):].strip()
    if text.startswith('Using cached '):
        return 'downloading', f'复用缓存：{text[len("Using cached "):].strip()}'
    if text.startswith('Installing collected packages:'):
        return 'installing', '正在解压并写入依赖包…'
    if text.startswith('Successfully installed'):
        return 'verifying', '依赖写入完成，准备校验…'
    return None, ''


def cuda_site_dir() -> Path:
    return app_data_root() / 'cuda-site'


def managed_bin_dir() -> Path:
    return app_data_root() / 'bin'


def pip_cache_dir() -> Path:
    return app_data_root() / 'pip-cache'


def _lock_file_path(task: str = 'cuda') -> Path:
    return app_data_root() / ('cuda-setup.lock' if task == 'cuda' else f'{task}-setup.lock')


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == 'nt':
        try:
            out = subprocess.run(
                ['tasklist', '/FI', f'PID eq {pid}', '/FO', 'CSV', '/NH'],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding='utf-8',
                errors='replace',
                timeout=5,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            for row in csv.reader((out.stdout or '').splitlines()):
                if len(row) >= 2 and row[1].strip() == str(pid):
                    return True
            return False
        except (OSError, subprocess.SubprocessError, UnicodeError):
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
def _env_task_lock(task: str):
    """Prevent duplicate installs of the same task while allowing CUDA & FFmpeg in parallel."""
    proc_lock = _TASK_LOCKS.setdefault(task, threading.Lock())
    label = 'CUDA 依赖' if task == 'cuda' else 'FFmpeg 组件'
    if not proc_lock.acquire(blocking=False):
        raise ClientError(f'{label}正在安装中，请勿重复启动。')
    lock_path = _lock_file_path(task)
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
                    raise ClientError(f'另一个窗口正在安装{label}，请等待完成后重试。') from None
                # Stale lock from a crashed process — remove once and retry.
                try:
                    lock_path.unlink(missing_ok=True)
                except OSError:
                    raise ClientError('无法清理残留的安装锁文件，请稍后重试。') from None
        if acquired_fd is None:
            raise ClientError(f'{label}正在安装中，请勿重复启动。')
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
        proc_lock.release()


@contextmanager
def _cuda_install_lock():
    with _env_task_lock('cuda'):
        yield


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


# Cold imports on Windows can exceed 25 seconds. Stay below the RPC deadline (120 s).
PROBE_TIMEOUT = 75


def _probe_environment_subprocess(site: Path, *, check_gpu: bool, runner=subprocess.run) -> dict:
    """Probe torch, CUDA build, qwen-asr version/import, and GPU inside a fresh subprocess.

    Used for live environment status reporting; avoids stale in-process ``sys.modules`` caches.
    """
    code = (
        'import importlib.metadata, importlib.util, json, sys\n'
        f'site = {str(site)!r}\n'
        f'check_gpu = {bool(check_gpu)!r}\n'
        f'pinned_cuda = {PINNED_CUDA_VERSION!r}\n'
        f'repo_root = {str(ROOT)!r}\n'
        'if repo_root not in sys.path: sys.path.append(repo_root)\n'
        'sys.path[:] = [p for p in sys.path if p != site]\n'
        'sys.path.insert(0, site)\n'
        'torch_ver = None; cuda_ver = None; qwen_ver = None; qwen_import_ok = False\n'
        'gpu_name = None; gpu_error = None\n'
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
        'if importlib.util.find_spec("qwen_asr") is not None:\n'
        '    try:\n'
        '        import qwen_asr  # noqa: F401\n'
        '        qwen_import_ok = True\n'
        '    except Exception as e:\n'
        '        gpu_error = gpu_error or f"qwen_asr 导入失败: {e}"\n'
        'if check_gpu and cuda_ver and cuda_ver.startswith(pinned_cuda):\n'
        '    try:\n'
        '        from windows_app.cuda import cuda_identity\n'
        '        gpu_name = cuda_identity()["name"]\n'
        '    except Exception as e:\n'
        '        gpu_error = str(e)\n'
        'print(json.dumps({\n'
        '    "torch_version": torch_ver,\n'
        '    "cuda_version": cuda_ver,\n'
        '    "qwen_asr_version": qwen_ver,\n'
        '    "qwen_import_ok": qwen_import_ok,\n'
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
            timeout=PROBE_TIMEOUT,
            creationflags=flags,
        )
    except subprocess.TimeoutExpired:
        return {
            'torch_version': None,
            'cuda_version': None,
            'qwen_asr_version': None,
            'gpu_name': None,
            'gpu_error': f'环境探测超时（{PROBE_TIMEOUT} 秒）。',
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
    qwen_import_ok = probe.get('qwen_import_ok', True) is not False
    qwen_ok = bool(qwen_version == PINNED_QWEN_ASR_VERSION and qwen_import_ok)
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
    elif gpu_error:
        state = 'probe_failed'
        message = '未能完成环境检测，请点击「重新检查」。'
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
    on_line=None,
    watch_dirs: tuple[Path, ...] = (),
    on_bytes=None,
) -> None:
    last_err = ''
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    stream_mode = (runner is subprocess.run) and (on_line is not None or (watch_dirs and on_bytes is not None))
    run_cmd = list(cmd)
    if stream_mode and 'pip' in run_cmd and '--progress-bar' not in run_cmd:
        try:
            pip_idx = run_cmd.index('pip')
            if pip_idx + 1 < len(run_cmd) and run_cmd[pip_idx + 1] == 'install':
                run_cmd.insert(pip_idx + 2, '--progress-bar')
                run_cmd.insert(pip_idx + 3, 'off')
        except ValueError:
            pass

    for attempt in range(1, max_attempts + 1):
        if not stream_mode:
            try:
                result = runner(
                    run_cmd,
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
            continue

        # Live streaming mode using Popen + optional 1s directory byte-delta sampler.
        stop_evt = threading.Event()
        tail_lines: list[str] = []
        base_bytes = sum(_dir_size_bytes(d) for d in watch_dirs) if (watch_dirs and on_bytes is not None) else 0

        def sample_bytes() -> None:
            while not stop_evt.wait(1.0):
                try:
                    cur = sum(_dir_size_bytes(d) for d in watch_dirs)
                    on_bytes(max(0, cur - base_bytes))
                except Exception:
                    pass

        sampler: threading.Thread | None = None
        proc = subprocess.Popen(
            run_cmd,
            cwd=str(ROOT),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding='utf-8',
            errors='replace',
            bufsize=1,
            creationflags=flags,
        )
        timed_out = False

        def watchdog() -> None:
            nonlocal timed_out
            if not stop_evt.wait(timeout):
                timed_out = True
                try:
                    proc.kill()
                except OSError:
                    pass

        timer_thread = threading.Thread(target=watchdog, daemon=True)
        timer_thread.start()
        if watch_dirs and on_bytes is not None:
            sampler = threading.Thread(target=sample_bytes, daemon=True)
            sampler.start()
        try:
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.rstrip('\r\n')
                if line:
                    tail_lines.append(line)
                    if len(tail_lines) > 40:
                        tail_lines.pop(0)
                    if on_line is not None:
                        try:
                            on_line(line)
                        except Exception:
                            pass
            rc = proc.wait()
        finally:
            stop_evt.set()
            if sampler is not None:
                sampler.join(timeout=2)
            timer_thread.join(timeout=1)

        if timed_out:
            last_err = f'超过 {timeout} 秒仍未完成'
            if attempt < max_attempts:
                time.sleep(2 * attempt)
                continue
            raise ClientError(f'{label} 安装超时（{timeout} 秒），原有环境已保留。可稍后重试以利用缓存恢复。') from None
        if rc == 0:
            return
        last_err = ('\n'.join(tail_lines) or f'exit {rc}').strip()[-400:]
        if attempt < max_attempts:
            time.sleep(2 * attempt)
    raise ClientError(f'{label} 安装失败（已重试 {max_attempts} 次），原有环境已保留。可再次点击重试以从缓存恢复：{last_err}')


def _verify_staged_cuda_in_subprocess(staging: Path, old_site: Path, *, runner=subprocess.run) -> dict:
    """Strictly verify staged torch and qwen_asr inside a fresh isolated subprocess.

    Excludes ``old_site`` (even when ``sitecustomize.py`` auto-mounts it), imports both
    ``torch`` and ``qwen_asr``, reads ``qwen-asr`` metadata solely from ``staging``,
    and confirms both imported modules physically reside inside ``staging``.
    Does NOT require a live GPU so non-GPU setups or driver updates never block install.
    """
    code = (
        'import importlib.metadata, json, os, re, sys\n'
        'from pathlib import Path\n'
        f'staging = Path({str(staging)!r}).resolve()\n'
        f'old_site = Path({str(old_site)!r}).resolve()\n'
        'def _is_under(raw, root):\n'
        '    if not raw:\n'
        '        return False\n'
        '    try:\n'
        '        return Path(raw).resolve().is_relative_to(root)\n'
        '    except (OSError, ValueError):\n'
        '        return False\n'
        'def _mod_origin(mod):\n'
        '    f = getattr(mod, "__file__", None)\n'
        '    if f:\n'
        '        return f\n'
        '    paths = getattr(mod, "__path__", None)\n'
        '    if paths:\n'
        '        for entry in paths:\n'
        '            if entry:\n'
        '                return entry\n'
        '    return None\n'
        '# Remove old cuda-site (e.g. injected by sitecustomize.py) and drop any preloaded modules.\n'
        'sys.path[:] = [p for p in sys.path if not _is_under(p, old_site)]\n'
        'for name in list(sys.modules):\n'
        '    if name == "torch" or name.startswith("torch.") or name == "qwen_asr" or name.startswith("qwen_asr."):\n'
        '        del sys.modules[name]\n'
        'sys.path.insert(0, str(staging))\n'
        'torch_ver = None; cuda_ver = None; torch_from_staging = False\n'
        'qwen_ver = None; qwen_from_staging = False; qwen_import_ok = False\n'
        'error = None\n'
        'try:\n'
        '    import torch\n'
        '    torch_ver = str(getattr(torch, "__version__", "") or "") or None\n'
        '    cv = getattr(getattr(torch, "version", None), "cuda", None)\n'
        '    cuda_ver = str(cv) if cv else None\n'
        '    torch_from_staging = _is_under(_mod_origin(torch), staging)\n'
        'except Exception as e:\n'
        '    error = f"torch 导入失败: {e}"\n'
        'for dist in importlib.metadata.distributions(path=[str(staging)]):\n'
        '    raw_name = dist.metadata.get("Name") or ""\n'
        '    if re.sub(r"[-_.]+", "-", raw_name).lower() == "qwen-asr":\n'
        '        qwen_ver = dist.version\n'
        '        break\n'
        'if error is None:\n'
        '    try:\n'
        '        import qwen_asr\n'
        '        qwen_import_ok = True\n'
        '        qwen_from_staging = _is_under(_mod_origin(qwen_asr), staging)\n'
        '    except Exception as e:\n'
        '        error = f"qwen_asr 导入失败: {e}"\n'
        'print(json.dumps({\n'
        '    "torch_version": torch_ver,\n'
        '    "cuda_version": cuda_ver,\n'
        '    "torch_from_staging": torch_from_staging,\n'
        '    "qwen_asr_version": qwen_ver,\n'
        '    "qwen_from_staging": qwen_from_staging,\n'
        '    "qwen_import_ok": qwen_import_ok,\n'
        '    "error": error,\n'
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
            timeout=30,
            creationflags=flags,
        )
    except subprocess.TimeoutExpired:
        raise ClientError('安装后暂存环境校验超时（30 秒），原有环境已保留。') from None
    except OSError as err:
        raise ClientError(f'无法启动暂存环境校验进程，原有环境已保留：{err}') from None

    if res.returncode != 0:
        detail = (res.stderr or res.stdout or '').strip()[-280:]
        raise ClientError(f'安装后暂存环境校验失败，原有环境已保留：{detail}')

    try:
        probe = json.loads((res.stdout or '').strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise ClientError('安装后暂存环境校验返回格式异常，原有环境已保留。') from None

    if probe.get('error'):
        raise ClientError(f'安装后暂存环境校验未通过（{probe["error"]}），原有环境已保留。')
    if not probe.get('torch_from_staging'):
        raise ClientError('暂存目录中未找到有效的 torch 安装（禁止回退复用旧环境），原有环境已保留。')
    if not probe.get('qwen_from_staging'):
        raise ClientError('暂存目录中未找到有效的 qwen_asr 安装（禁止回退复用旧环境），原有环境已保留。')

    torch_ver = str(probe.get('torch_version') or '')
    cuda_ver = str(probe.get('cuda_version') or '')
    qwen_ver = str(probe.get('qwen_asr_version') or '')
    if not cuda_ver:
        raise ClientError('安装结果是 CPU 版 PyTorch，未包含 CUDA 支持。原有环境已保留。')
    if not torch_ver.startswith(PINNED_TORCH_VERSION) or not cuda_ver.startswith(PINNED_CUDA_VERSION):
        raise ClientError(
            f'安装后校验发现版本不兼容（torch={torch_ver}, CUDA={cuda_ver}），'
            f'需要 {PINNED_TORCH_VERSION}+{PINNED_CUDA_TAG}（CUDA {PINNED_CUDA_VERSION}）。原有环境已保留。'
        )
    if not probe.get('qwen_import_ok') or qwen_ver != PINNED_QWEN_ASR_VERSION:
        raise ClientError(
            f'安装后校验发现 qwen-asr 不可用或版本不匹配（{qwen_ver or "缺失"}），'
            f'需要 {PINNED_QWEN_ASR_VERSION}。原有环境已保留。'
        )
    return probe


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

    with _cuda_install_lock():
        started_at = time.time()
        root = app_data_root()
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
            kind, info = _parse_pip_progress_line(line)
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
            _run_with_retry(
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
            _verify_staged_cuda_in_subprocess(staging, site, runner=runner)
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

    with _env_task_lock('ffmpeg'):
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
            kind, info = _parse_pip_progress_line(line)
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
                _run_with_retry(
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

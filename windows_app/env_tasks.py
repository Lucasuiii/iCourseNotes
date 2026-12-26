"""Shared progress snapshots and per-installation task locks for the Windows runtime."""
from __future__ import annotations

from contextlib import contextmanager
import csv
import json
import os
from pathlib import Path
import subprocess
import threading
import time

from windows_app.settings import ClientError

_TASK_LOCKS: dict[str, threading.Lock] = {
    'cuda': threading.Lock(),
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


def _load_progress_dict(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def _extract_progress_tasks(raw: dict) -> dict[str, dict]:
    if isinstance(raw.get('tasks'), dict):
        return {str(k): v for k, v in raw['tasks'].items() if isinstance(v, dict)}
    if raw.get('task'):
        return {str(raw['task']): {k: v for k, v in raw.items() if k != 'tasks'}}
    return {}


def _normalize_progress_item(raw: dict, now: float) -> dict:
    item = _idle_env_progress()
    item.update(raw)
    if item.get('active') and isinstance(item.get('started_at'), (int, float)):
        item['elapsed_s'] = round(max(0.0, now - float(item['started_at'])), 1)
    return item


def _pick_summary_task(tasks: dict[str, dict]) -> dict:
    dicts = tasks.values()
    candidates = [v for v in dicts if v.get('active')] or [v for v in dicts if v.get('task')]
    if candidates:
        return max(candidates, key=lambda v: float(v.get('updated_at') or 0))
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
    snapshot = {
        'task': task,
        'active': bool(active),
        'stage': stage,
        'stage_label': stage_label,
        'percent': round(max(0.0, min(100.0, float(percent))), 1) if percent is not None else None,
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
            existing = _load_progress_dict(path)
            tasks = _extract_progress_tasks(existing) if existing is not None else {}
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
    raw = _load_progress_dict(env_progress_path())
    if raw is None:
        return {**_idle_env_progress(), 'tasks': {}}
    now = time.time()
    tasks = {
        k: _normalize_progress_item(v, now)
        for k, v in _extract_progress_tasks(raw).items()
    }
    if tasks:
        out = dict(_pick_summary_task(tasks))
    else:
        out = _normalize_progress_item({k: v for k, v in raw.items() if k != 'tasks'}, now)
    out['tasks'] = tasks
    return out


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
def task_lock(task: str):
    """Prevent duplicate installs of the same task while allowing CUDA & FFmpeg in parallel."""
    lock_path = _lock_file_path(task)
    proc_lock = _TASK_LOCKS[task]
    label = 'CUDA 依赖' if task == 'cuda' else 'FFmpeg 组件'
    if not proc_lock.acquire(blocking=False):
        raise ClientError(f'{label}正在安装中，请勿重复启动。')
    acquired_fd: int | None = None
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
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

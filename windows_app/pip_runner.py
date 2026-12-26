"""Run pip with bounded retries, streaming progress and a watchdog."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import threading
import time

from windows_app.settings import ClientError, ROOT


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


def parse_progress_line(line: str) -> tuple[str | None, str]:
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


def run_with_retry(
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

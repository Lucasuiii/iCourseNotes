"""Workspace-scoped side-question RPC service with isolated worker processes."""

from __future__ import annotations

import hmac
import json
import math
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import tempfile
import threading
import time
from typing import Any, Callable

from windows_app.rpc_errors import APP_ERROR, INVALID_PARAMS, RpcError
from windows_app.settings import ROOT, worker_executable

QUESTION_TIMEOUT_SECONDS = 420.0
MAX_REQUEST_ID_LEN = 128
MAX_MODEL_ID_LEN = 256
MAX_EFFORT_LEN = 64
MAX_PAYLOAD_BYTES = 2 * 1024 * 1024
MAX_ACTIVE_RUNS = 8
MAX_BUFFERED_EVENTS = 2000
MAX_FINISHED_RUNS = 64
FINISHED_RUN_TTL_SECONDS = 300.0
_REQUEST_ID_RE = re.compile(r'^[A-Za-z0-9._:-]+$')


class _WindowsJob:
    """Win32 Job Object (pywin32) with KILL_ON_JOB_CLOSE so closing kills the tree."""

    def __init__(self) -> None:
        import win32job

        self._job = win32job
        self._lock = threading.Lock()
        # pywin32 expects a string for the job name, including for an unnamed job.
        self._handle: Any | None = win32job.CreateJobObject(None, '')
        try:
            info = win32job.QueryInformationJobObject(
                self._handle,
                win32job.JobObjectExtendedLimitInformation,
            )
            info['BasicLimitInformation']['LimitFlags'] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(
                self._handle,
                win32job.JobObjectExtendedLimitInformation,
                info,
            )
        except Exception:
            self.close()
            raise

    def assign(self, proc: Any) -> None:
        with self._lock:
            proc_handle = getattr(proc, '_handle', None)
            if self._handle is None or proc_handle is None:
                raise OSError('Job or process handle unavailable')
            self._job.AssignProcessToJobObject(self._handle, int(proc_handle))

    def _release(self, *, terminate: bool) -> None:
        with self._lock:
            handle, self._handle = self._handle, None
        if handle is None:
            return
        try:
            if terminate:
                self._job.TerminateJobObject(handle, 1)
        finally:
            handle.Close()

    def terminate(self) -> None:
        self._release(terminate=True)

    def close(self) -> None:
        self._release(terminate=False)


def _json_clone(value: Any, *, max_bytes: int | None = None) -> Any:
    try:
        raw = json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    except (TypeError, ValueError):
        raise RpcError(INVALID_PARAMS, '请求数据无法序列化为有效 JSON。') from None
    if max_bytes is not None and len(raw.encode('utf-8')) > max_bytes:
        raise RpcError(INVALID_PARAMS, '请求数据超过大小限制。')
    return json.loads(raw)


def _validate_threads(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise RpcError(INVALID_PARAMS, 'threads 必须为列表。')
    cloned = _json_clone(raw)  # History size limits belong uniformly to QuestionVault.
    for item in cloned:
        if not isinstance(item, dict):
            raise RpcError(INVALID_PARAMS, 'threads 中的每一项必须为对象。')
        tid, note_id, updated = item.get('id'), item.get('noteID'), item.get('updated')
        if not isinstance(tid, str) or not tid or not isinstance(note_id, str):
            raise RpcError(INVALID_PARAMS, '对话 id 或 noteID 无效。')
        if isinstance(updated, bool) or not isinstance(updated, (int, float)) or not math.isfinite(updated):
            raise RpcError(INVALID_PARAMS, '对话 updated 必须为 Unix 毫秒时间戳。')
    return cloned


def _require_request_id(params: dict[str, Any]) -> str:
    request_id = params.get('requestId')
    if (
        not isinstance(request_id, str)
        or not (1 <= len(request_id) <= MAX_REQUEST_ID_LEN)
        or not _REQUEST_ID_RE.fullmatch(request_id)
    ):
        raise RpcError(INVALID_PARAMS, 'requestId 无效。')
    return request_id


def _validate_start_params(params: dict[str, Any], workspace: Path) -> tuple[str, bytes]:
    request_id = _require_request_id(params)
    thread = params.get('thread')
    if not isinstance(thread, dict):
        raise RpcError(INVALID_PARAMS, 'thread 必须为对象。')
    model_id = params.get('modelId')
    if not isinstance(model_id, str) or not model_id.strip() or len(model_id) > MAX_MODEL_ID_LEN:
        raise RpcError(INVALID_PARAMS, 'modelId 无效。')
    effort = params.get('effort')
    if effort is not None and (not isinstance(effort, str) or len(effort) > MAX_EFFORT_LEN):
        raise RpcError(INVALID_PARAMS, 'effort 无效。')
    body = {
        'workspacePath': str(workspace),
        'thread': _json_clone(thread, max_bytes=MAX_PAYLOAD_BYTES),
        'modelId': model_id,
        'effort': effort or None,
    }
    payload = (json.dumps(body, ensure_ascii=False, separators=(',', ':'), allow_nan=False) + '\n').encode('utf-8')
    if len(payload) > MAX_PAYLOAD_BYTES:
        raise RpcError(INVALID_PARAMS, '提问内容超过大小限制。')
    return request_id, payload


def _normalize_models(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise ValueError('models must be a list')
    result: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        mid, kind, model = entry.get('id'), entry.get('kind'), entry.get('model')
        if not isinstance(mid, str) or not mid or not isinstance(kind, str) or not isinstance(model, str):
            continue
        label, efforts = entry.get('label'), entry.get('efforts')
        result.append(
            {
                'id': mid,
                'label': label if isinstance(label, str) and label else (model or mid),
                'kind': kind,
                'model': model,
                'efforts': [e for e in efforts if isinstance(e, str)] if isinstance(efforts, list) else [],
            }
        )
    return result


def _close_quietly(*streams: Any) -> None:
    for stream in streams:
        if stream is not None and not getattr(stream, 'closed', False):
            try:
                stream.close()
            except Exception:
                pass


def _signal_proc(proc: Any, *, force: bool) -> None:
    try:
        if proc.poll() is not None:
            return
    except Exception:
        return
    pid = getattr(proc, 'pid', None)
    if os.name != 'nt' and isinstance(pid, int) and pid > 0:
        try:
            os.killpg(pid, signal.SIGKILL if force else signal.SIGTERM)
            return
        except OSError:
            pass
    try:
        (proc.kill if force else proc.terminate)()
    except OSError:
        pass


def _dispose_handles(
    proc: Any | None, job: Any | None, *, graceful: bool = False, close_streams: bool = False
) -> None:
    if job is not None:
        try:
            job.terminate()
        except Exception:
            pass
    if proc is not None:
        if graceful and job is None:
            _signal_proc(proc, force=False)
            try:
                proc.wait(timeout=0.3)
            except subprocess.TimeoutExpired:
                _signal_proc(proc, force=True)
            except Exception:
                pass
        else:
            _signal_proc(proc, force=True)
        if close_streams:
            _close_quietly(getattr(proc, 'stdin', None), getattr(proc, 'stdout', None))
        try:
            proc.wait(timeout=1.0)
        except Exception:
            pass


class _QuestionRun:
    def __init__(self, request_id: str) -> None:
        self.request_id = request_id
        self.lock = threading.Lock()
        self.proc: Any | None = None
        self.job: Any | None = None
        self.timer: threading.Timer | None = None
        self.thread: threading.Thread | None = None
        self.events: list[dict[str, str]] = []
        self.done = False
        self.stopped = False
        self.terminal = False
        self.disposed = False
        self.finished_at: float | None = None

    def append_event(self, kind: str, text: str) -> None:
        if self.done or self.stopped:
            return
        if kind in ('answer', 'error'):
            if self.terminal:
                return
            self.terminal = True
        elif kind == 'partial' and self.events and self.events[-1]['kind'] == 'partial':
            self.events[-1] = {'kind': 'partial', 'text': text}
            return
        if len(self.events) >= MAX_BUFFERED_EVENTS:
            if kind in ('partial', 'delta'):
                return
            del self.events[next((i for i, e in enumerate(self.events) if e['kind'] in ('partial', 'delta')), 0)]
        self.events.append({'kind': kind, 'text': text})


class QuestionService:
    """Thread-safe RPC backend for reading side questions."""

    def __init__(
        self,
        workspace: Path,
        *,
        vault: Any | None = None,
        models_fn: Callable[[Path], Any] | None = None,
        popen: Callable[..., Any] | None = None,
        job_factory: Callable[[], Any] | None = None,
        command: list[str] | None = None,
        cwd: Path | None = None,
        timeout_seconds: float = QUESTION_TIMEOUT_SECONDS,
    ) -> None:
        self.workspace = Path(workspace)
        self._workspace_token = secrets.token_urlsafe(32)
        self._vault = vault
        self._vault_lock = threading.Lock()
        self._vault_loaded = False
        self._models_fn = models_fn
        self._popen = popen or subprocess.Popen
        self._job_factory = job_factory if job_factory is not None else (_WindowsJob if os.name == 'nt' else None)
        self._command = list(command) if command is not None else None
        self._cwd = Path(cwd) if cwd is not None else ROOT
        self._timeout_seconds = float(timeout_seconds)
        self._runs_lock = threading.Lock()
        self._runs: dict[str, _QuestionRun] = {}
        self._closed = False

    def handlers(self) -> dict[str, Callable[[dict[str, Any]], Any]]:
        return {
            'question.load': self._handle_load,
            'question.save': self._handle_save,
            'question.models': self._handle_models,
            'question.start': self._handle_start,
            'question.poll': self._handle_poll,
            'question.stop': self._handle_stop,
        }

    def close(self) -> None:
        with self._runs_lock:
            self._closed = True
            runs = list(self._runs.values())
            self._runs.clear()
        for run in runs:
            self._finalize_run(run, reason='close')
        deadline = time.monotonic() + 2.0
        for run in runs:
            with run.lock:
                thread = run.thread
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=max(0.0, deadline - time.monotonic()))

    def _get_vault(self) -> Any:
        if self._vault is None:
            from windows_app.question_vault import QuestionVault

            self._vault = QuestionVault(self.workspace)
        return self._vault

    def _require_workspace(self, params: dict[str, Any]) -> None:
        token = params.get('workspace')
        if (
            not isinstance(token, str)
            or not token
            or not hmac.compare_digest(token.encode('utf-8'), self._workspace_token.encode('utf-8'))
        ):
            raise RpcError(
                INVALID_PARAMS, '工作区令牌无效，请重新加载对话。', {'error_type': 'InvalidWorkspaceToken'}
            )

    def _handle_load(self, _params: dict[str, Any]) -> dict[str, Any]:
        with self._vault_lock:
            try:
                loaded = self._get_vault().load()
                if not isinstance(loaded, list):
                    raise ValueError('vault.load must return a list')
            except Exception:
                self._vault_loaded = False
                raise RpcError(
                    APP_ERROR, '无法解密对话记录，原文件已保留。', {'error_type': 'QuestionVaultError'}
                ) from None
            self._vault_loaded = True
            return {'workspace': self._workspace_token, 'threads': loaded}

    def _handle_save(self, params: dict[str, Any]) -> dict[str, Any]:
        self._require_workspace(params)
        threads = _validate_threads(params.get('threads'))
        with self._vault_lock:
            if not self._vault_loaded:
                raise RpcError(
                    APP_ERROR,
                    '对话尚未成功加载，已拒绝保存以避免覆盖原文件。',
                    {'error_type': 'QuestionVaultLocked'},
                )
            try:
                self._get_vault().save(threads)
            except Exception:
                raise RpcError(
                    APP_ERROR, '对话未能保存，请检查磁盘和系统凭据。', {'error_type': 'QuestionVaultError'}
                ) from None
        return {}

    def _handle_models(self, params: dict[str, Any]) -> dict[str, Any]:
        self._require_workspace(params)
        try:
            fn = self._models_fn
            if fn is None:
                from windows_app.question_worker import models as worker_models

                fn = worker_models
            return {'models': _normalize_models(fn(self.workspace))}
        except Exception:
            raise RpcError(
                APP_ERROR, '无法读取可用模型列表，请检查本地配置。', {'error_type': 'QuestionModelsError'}
            ) from None

    def _prune_runs_locked(self, now: float) -> None:
        for rid in [
            r
            for r, run in self._runs.items()
            if run.done and run.finished_at is not None and now - run.finished_at >= FINISHED_RUN_TTL_SECONDS
        ]:
            del self._runs[rid]
        finished = sorted((run.finished_at or 0.0, rid) for rid, run in self._runs.items() if run.done)
        for _, rid in finished[: max(0, len(finished) - MAX_FINISHED_RUNS)]:
            self._runs.pop(rid, None)

    def _spawn_worker(self, scratch: str) -> tuple[Any | None, Any]:
        job = self._job_factory() if self._job_factory is not None else None
        cmd = (
            self._command
            if self._command is not None
            else [str(worker_executable()), '-m', 'windows_app.question_worker']
        )
        env = {
            **os.environ,
            'TEMP': scratch,
            'TMP': scratch,
            'TMPDIR': scratch,
            'PYTHONDONTWRITEBYTECODE': '1',
            'PYTHONUTF8': '1',
            'PYTHONIOENCODING': 'utf-8',
        }
        kwargs: dict[str, Any] = {
            'stdin': subprocess.PIPE,
            'stdout': subprocess.PIPE,
            'stderr': subprocess.DEVNULL,
            'cwd': str(self._cwd),
            'env': env,
        }
        if os.name == 'nt':
            kwargs['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0) | getattr(
                subprocess, 'CREATE_NEW_PROCESS_GROUP', 0
            )
        else:
            kwargs['start_new_session'] = True
        proc = None
        try:
            proc = self._popen(cmd, **kwargs)
            if job is not None:
                job.assign(proc)  # Strictly assign to kill-on-close job before touching stdin.
            if getattr(proc, 'stdin', None) is None:
                raise OSError('worker stdin unavailable')
            return job, proc
        except Exception:
            _dispose_handles(proc, job, close_streams=True)
            raise

    def _handle_start(self, params: dict[str, Any]) -> dict[str, Any]:
        self._require_workspace(params)
        request_id, payload = _validate_start_params(params, self.workspace)
        with self._runs_lock:
            if self._closed:
                raise RpcError(APP_ERROR, '提问服务正在关闭。', {'error_type': 'QuestionClosed'})
            self._prune_runs_locked(time.monotonic())
            existing = self._runs.get(request_id)
            if existing is not None and not existing.done:
                raise RpcError(INVALID_PARAMS, '相同的 requestId 仍在运行。')
            if sum(1 for r in self._runs.values() if not r.done) >= MAX_ACTIVE_RUNS:
                raise RpcError(APP_ERROR, '同时进行的提问过多，请稍后再试。', {'error_type': 'QuestionBusy'})
            run = _QuestionRun(request_id)
            self._runs[request_id] = run

        job = proc = scratch = None
        try:
            # CLI figure files need an owner that survives forced worker termination.
            scratch = tempfile.TemporaryDirectory(prefix='icn-question-', ignore_cleanup_errors=True)
            job, proc = self._spawn_worker(scratch.name)
            with self._runs_lock, run.lock:
                closed, stopped = self._closed, run.stopped or run.done
                if closed or stopped:
                    if self._runs.get(request_id) is run:
                        self._runs.pop(request_id, None)
                    run.stopped = run.done = run.disposed = True
                    run.finished_at = run.finished_at or time.monotonic()
                else:
                    run.proc, run.job = proc, job
                    seconds = int(round(self._timeout_seconds))
                    timer = threading.Timer(
                        self._timeout_seconds,
                        self._finalize_run,
                        args=(run,),
                        kwargs={'reason': 'timeout', 'error_text': f'提问超时（{seconds} 秒），请稍后重试。'},
                    )
                    timer.daemon = True
                    thread_obj = threading.Thread(
                        target=self._reader_loop,
                        args=(run, proc, payload, scratch),
                        name=f'icn-question-{request_id[:24]}',
                        daemon=True,
                    )
                    timer.start()  # Start under run.lock so close() never joins an unstarted thread.
                    try:
                        thread_obj.start()
                    except Exception:
                        timer.cancel()
                        run.proc = run.job = None
                        raise
                    run.timer, run.thread = timer, thread_obj
            if closed or stopped:
                _dispose_handles(proc, job, close_streams=True)
                scratch.cleanup()
                if closed:
                    raise RpcError(APP_ERROR, '提问服务正在关闭。', {'error_type': 'QuestionClosed'})
            return {}
        except RpcError:
            raise
        except Exception:
            with self._runs_lock:
                if self._runs.get(request_id) is run:
                    self._runs.pop(request_id, None)
            with run.lock:
                run.stopped = run.done = run.disposed = True
                run.finished_at = run.finished_at or time.monotonic()
                run.proc = run.job = None
            _dispose_handles(proc, job, close_streams=True)
            if scratch:
                scratch.cleanup()
            raise RpcError(APP_ERROR, '无法启动提问进程。', {'error_type': 'QuestionLaunchError'}) from None

    def _handle_poll(self, params: dict[str, Any]) -> dict[str, Any]:
        self._require_workspace(params)
        request_id = _require_request_id(params)
        with self._runs_lock:
            self._prune_runs_locked(time.monotonic())
            run = self._runs.get(request_id)
        if run is None:
            return {'events': [], 'done': True}
        with run.lock:
            events, run.events, done = run.events, [], run.done
        if done:
            with self._runs_lock:
                if self._runs.get(request_id) is run:
                    self._runs.pop(request_id, None)
        return {'events': events, 'done': done}

    def _handle_stop(self, params: dict[str, Any]) -> dict[str, Any]:
        self._require_workspace(params)
        request_id = _require_request_id(params)
        with self._runs_lock:
            run = self._runs.get(request_id)
        if run is not None:
            self._finalize_run(run, reason='stop')
        return {}

    def _finalize_run(self, run: _QuestionRun, *, reason: str, error_text: str | None = None) -> None:
        with run.lock:
            if reason == 'timeout' and (run.done or run.stopped):
                return
            timer, run.timer = run.timer, None
            if reason == 'timeout' and error_text:
                run.append_event('error', error_text)
            elif reason in ('stop', 'close'):
                run.stopped = True
            elif not run.done and not run.stopped and not run.terminal and error_text:
                run.append_event('error', error_text)
            run.done = True
            run.finished_at = run.finished_at or time.monotonic()
            if not run.disposed and (run.proc is not None or run.job is not None):
                run.disposed = True
                proc, run.proc, job, run.job = run.proc, None, run.job, None
            else:
                proc = job = None
        if timer is not None:
            timer.cancel()
        if proc is not None or job is not None:
            _dispose_handles(proc, job, graceful=(reason == 'stop'), close_streams=False)

    def _reader_loop(
        self, run: _QuestionRun, proc: Any, payload: bytes, scratch: tempfile.TemporaryDirectory
    ) -> None:
        stdin, stdout = getattr(proc, 'stdin', None), getattr(proc, 'stdout', None)
        try:
            if stdin is not None:
                try:
                    stdin.write(payload)
                    stdin.flush()
                except OSError:
                    pass
                finally:
                    _close_quietly(stdin)
            if stdout is not None:
                while raw := stdout.readline():
                    line = (
                        raw.decode('utf-8', errors='replace').strip()
                        if isinstance(raw, (bytes, bytearray))
                        else str(raw).strip()
                    )
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    kind, text = obj.get('kind'), obj.get('text')
                    if not isinstance(kind, str) or not isinstance(text, str):
                        continue
                    with run.lock:
                        if run.stopped or run.done or run.terminal:
                            break
                        run.append_event(kind, text)
                        if run.terminal:
                            break
        except Exception:
            pass
        finally:
            _close_quietly(stdin, stdout)
            try:
                proc.wait(timeout=1.0)
            except Exception:
                pass
            rc = getattr(proc, 'returncode', None)
            msg = (
                '提问进程异常结束，请检查模型配置后重试。'
                if rc not in (0, None)
                else '服务未返回回答，请稍后重试。'
            )
            self._finalize_run(run, reason='exit', error_text=msg)
            scratch.cleanup()

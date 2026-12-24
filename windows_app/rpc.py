"""Pure-Python JSON-RPC 2.0 over stdio server for the Tauri 2 Windows host.

Protocol:
  - One JSON object per line on stdin (JSON-RPC 2.0 request).
  - One JSON object per line on stdout (JSON-RPC 2.0 response).
  - All incidental logging from Python libraries is redirected to stderr so
    stdout stays strictly framed.
"""
from __future__ import annotations

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Callable, TextIO
import urllib.request
from uuid import uuid4

from windows_app import note_features
from windows_app.settings import ClientError, default_workspace

PROTOCOL_VERSION = '1.0'

# Standard JSON-RPC 2.0 error codes
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
APP_ERROR = -32000
REVIEW_BLOCKED = -32010

DEFAULT_UI_PREFERENCES: dict[str, Any] = {
    'appearance': 'system',
    'surface': 'paper',
    'accent': 'clay',
    'scale': 1.0,
    'export_annotations': True,
    'material': 'mica',
    'low_memory_asr': False,
}

DEFAULT_READER_STATE: dict[str, Any] = {
    'last_note': '',
    'positions': {},
    'course_order': {},
    'setup_seen': False,
}


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.{uuid4().hex[:6]}.tmp')
    raw = json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8')
    try:
        tmp.write_bytes(raw)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _read_json(path: Path, fallback: Any) -> Any:
    if not path.is_file():
        return fallback
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return fallback


def _github_profile() -> dict[str, Any] | None:
    gh = shutil.which('gh')
    if not gh:
        return None
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    try:
        result = subprocess.run(
            [gh, 'api', '--hostname', 'github.com', 'user', '--jq', '{login, name, id}'],
            creationflags=flags,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=6,
        )
        if result.returncode != 0:
            return None
        user = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    name = (user.get('name') or '').strip() or user.get('login') or ''
    login = user.get('login') or ''
    avatar_data_url = ''
    try:
        user_id = int(user['id'])
        url = f'https://avatars.githubusercontent.com/u/{user_id}?s=64'
        with urllib.request.urlopen(url, timeout=5) as response:
            raw = response.read(256 * 1024)
            if raw:
                mime = response.headers.get_content_type() or 'image/png'
                avatar_data_url = f'data:{mime};base64,' + base64.b64encode(raw).decode('ascii')
    except (KeyError, ValueError, OSError):
        pass
    return {'name': name, 'login': login, 'avatar_data_url': avatar_data_url}


def _params_dict(params: Any) -> dict[str, Any]:
    if params is None:
        return {}
    if isinstance(params, dict):
        return params
    raise _RpcError(INVALID_PARAMS, '请求参数必须为 JSON 对象。')


class _RpcError(Exception):
    def __init__(self, code: int, message: str, data: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


class RpcServer:
    """Thread-safe JSON-RPC 2.0 dispatcher wrapping Controller and workspace helpers."""

    def __init__(self, controller_factory: Callable[[Path], Any], workspace: Path, *, max_workers: int = 6):
        self._controller_factory = controller_factory
        self.workspace = Path(workspace)
        self._controller: Any | None = None
        self._controller_lock = threading.Lock()
        self._shutdown_event = threading.Event()
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix='icn-rpc')
        self._enrollment_lock = threading.Lock()
        self._enrollment: Any | None = None
        self._state_lock = threading.Lock()
        self._handlers: dict[str, Callable[[dict[str, Any]], Any]] = self._build_handlers()

    def controller(self) -> Any:
        with self._controller_lock:
            if self._controller is None:
                self._controller = self._controller_factory(self.workspace)
            return self._controller

    def close(self) -> None:
        self._shutdown_event.set()
        self._executor.shutdown(wait=True, cancel_futures=False)
        with self._enrollment_lock:
            self._close_enrollment_locked()
        with self._controller_lock:
            if self._controller is not None:
                try:
                    self._controller.close()
                finally:
                    self._controller = None

    def _close_enrollment_locked(self) -> None:
        if self._enrollment is not None:
            close = getattr(self._enrollment, 'close', None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass
            self._enrollment = None

    def _build_handlers(self) -> dict[str, Callable[[dict[str, Any]], Any]]:
        return {
            # Lifecycle
            'rpc.ping': lambda _p: {'pong': True, 'ts': time.time()},
            'rpc.info': lambda _p: {
                'protocol': PROTOCOL_VERSION,
                'workspace': str(self.workspace),
                'platform': sys.platform,
                'python': sys.version.split()[0],
                'pid': os.getpid(),
            },
            'rpc.shutdown': self._handle_shutdown,

            # Status & Telemetry
            'status.get': lambda _p: self.controller().status(),
            'hardware.sample': lambda _p: self.controller().hardware_sample(),
            'attention.list': lambda _p: self.controller().attention(),
            'attention.acknowledge': lambda p: self.controller().acknowledge_attention(list(p.get('ids') or [])),

            # Notes & Reader
            'notes.list': lambda _p: self.controller().list_notes(),
            'notes.read': lambda p: self.controller().read_note(str(p['note_id'])),
            'notes.display': lambda p: self.controller().display_note(str(p['note_id'])),
            'notes.related_corpus': lambda p: self.controller().related_corpus(p.get('catalog') or []),
            'notes.search': self._handle_notes_search,
            'notes.approve': lambda p: self.controller().approve(str(p['note_id']), p.get('version')),
            'notes.approve_many': lambda p: self.controller().approve_many(dict(p.get('versions') or {})),
            'notes.reprocess': lambda p: self.controller().reprocess(
                str(p['note_id']), str(p['stage']), p.get('version')
            ),
            'notes.export_markdown': lambda p: self.controller().export_markdown(str(p['note_id']), str(p['path'])),

            # Annotations
            'annotations.list': lambda _p: self.controller().list_annotations(),
            'annotations.for_note': lambda p: self.controller().annotations_for_note(
                str(p['note_id']), p.get('note')
            ),
            'annotations.upsert': lambda p: self.controller().upsert_annotation(dict(p.get('payload') or p)),
            'annotations.delete': lambda p: self.controller().delete_annotation(str(p['id'])),
            'annotations.export_markdown': lambda p: self.controller().export_annotations_markdown(str(p['path'])),

            # Recognition & Queue
            'courses.list': lambda p: self.controller().courses(p.get('campus')),
            'queue.scan': lambda p: self.controller().scan(p.get('course_ids')),
            'queue.enqueue': lambda p: self.controller().enqueue(list(p.get('lecture_ids') or [])),
            'queue.enqueue_file': lambda p: self.controller().enqueue_file(
                str(p['path']), p.get('title', ''), p.get('course_title', '')
            ),
            'queue.pause': lambda _p: self.controller().pause(),
            'queue.resume': lambda p: self.controller().resume(p.get('confirmed_review_ids')),

            # Sync & Publication
            'sync.notes': lambda _p: self.controller().sync_notes(),
            'sync.compare_remote': lambda p: self.controller().compare_remote(str(p['note_id'])),
            'sync.keep_remote': lambda p: self.controller().keep_remote(str(p['note_id'])),
            'sync.publish': lambda p: self.controller().publish(str(p['note_id'])),
            'sync.publish_many': lambda p: self.controller().publish_many(list(p.get('requests') or [])),
            'sync.local_titles': lambda _p: self.controller().local_title_candidates(),
            'sync.save_local_title': lambda p: self.controller().save_local_title(
                str(p['sub_id']), str(p.get('topic', ''))
            ),

            # Course Materials
            'materials.references': lambda _p: self.controller().materials.references(),
            'materials.save': self._handle_materials_save,
            'materials.generate': self._handle_materials_generate,
            'materials.restore': self._handle_materials_restore,

            # Settings, AI & Prompts
            'settings.get': lambda _p: self.controller().settings(),
            'settings.save': lambda p: self.controller().save_settings(dict(p.get('payload') or {})),
            'settings.import_project': lambda p: self.controller().import_project(str(p['path'])),
            'settings.update_cloud': lambda p: self.controller().update_cloud(str(p['repo']), str(p.get('ids', ''))),
            'ai.list_models': lambda p: self.controller().list_models(dict(p.get('service') or {})),
            'prompts.get': lambda _p: self.controller().summary_prompts(),
            'prompts.save': lambda p: self.controller().save_summary_prompts(dict(p.get('payload') or {})),
            'env.prepare_model': lambda _p: self.controller().prepare_model(),
            'env.doctor': self._handle_env_doctor,

            # Profile, UI preferences, Reader state, Accounts
            'profile.github': lambda _p: _github_profile(),
            'ui.get_preferences': self._handle_get_preferences,
            'ui.save_preferences': self._handle_save_preferences,
            'ui.get_reader_state': self._handle_get_reader_state,
            'ui.save_reader_state': self._handle_save_reader_state,
            'accounts.list': self._handle_accounts_list,
            'accounts.create': self._handle_accounts_create,

            # Campus TOTP Enrollment
            'enrollment.start': self._handle_enrollment_start,
            'enrollment.submit_captcha': self._handle_enrollment_captcha,
            'enrollment.submit_sms': self._handle_enrollment_sms,
            'enrollment.cancel': self._handle_enrollment_cancel,
        }

    # --- Handlers ---

    def _handle_shutdown(self, _params: dict[str, Any]) -> dict[str, Any]:
        self._shutdown_event.set()
        return {'ok': True}

    def _handle_notes_search(self, params: dict[str, Any]) -> dict[str, Any]:
        query = str(params.get('query') or '')
        items = params.get('items')
        ctrl = self.controller()
        if items is None:
            items = ctrl.list_notes()
        return note_features.search_notes(ctrl, items, query)

    def _handle_materials_save(self, params: dict[str, Any]) -> dict[str, Any]:
        course = str(params['course'])
        files = list(params.get('files') or [])
        ctrl = self.controller()
        ctrl.materials.save(course, files)
        return {'ok': True, 'references': ctrl.materials.references()}

    def _handle_materials_generate(self, params: dict[str, Any]) -> dict[str, Any]:
        note_id = str(params['note_id'])
        plan = dict(params['plan'])
        ctrl = self.controller()
        ctrl.materials.generate(ctrl, note_id, plan)
        return {'ok': True, 'note': ctrl.display_note(note_id)}

    def _handle_materials_restore(self, params: dict[str, Any]) -> dict[str, Any]:
        note_id = str(params['note_id'])
        ctrl = self.controller()
        ctrl.materials.restore(note_id)
        return {'ok': True, 'note': ctrl.display_note(note_id)}

    def _handle_env_doctor(self, _params: dict[str, Any]) -> dict[str, Any]:
        from windows_app.settings import diagnostic
        ctrl = self.controller()
        current = ctrl.work.load()
        return diagnostic(current.get('values', {}), ai=current.get('ai'))

    def _prefs_path(self) -> Path:
        return self.workspace / 'ui-preferences.json'

    def _reader_state_path(self) -> Path:
        return self.workspace / 'reader-state.json'

    def _accounts_path(self) -> Path:
        return default_workspace() / 'accounts.json'

    def _handle_get_preferences(self, _params: dict[str, Any]) -> dict[str, Any]:
        with self._state_lock:
            saved = _read_json(self._prefs_path(), {})
            merged = dict(DEFAULT_UI_PREFERENCES)
            if isinstance(saved, dict):
                merged.update(saved)
            return merged

    def _handle_save_preferences(self, params: dict[str, Any]) -> dict[str, Any]:
        updates = params.get('preferences') if 'preferences' in params else params
        if not isinstance(updates, dict):
            raise _RpcError(INVALID_PARAMS, 'preferences 必须为对象。')
        with self._state_lock:
            current = dict(DEFAULT_UI_PREFERENCES)
            saved = _read_json(self._prefs_path(), {})
            if isinstance(saved, dict):
                current.update(saved)
            allowed = set(DEFAULT_UI_PREFERENCES.keys())
            for key, value in updates.items():
                if key in allowed:
                    current[key] = value
            _atomic_write_json(self._prefs_path(), current)
            return current

    def _handle_get_reader_state(self, _params: dict[str, Any]) -> dict[str, Any]:
        with self._state_lock:
            saved = _read_json(self._reader_state_path(), {})
            state = dict(DEFAULT_READER_STATE)
            if isinstance(saved, dict):
                state.update(saved)
            return state

    def _handle_save_reader_state(self, params: dict[str, Any]) -> dict[str, Any]:
        updates = params.get('state') if 'state' in params else params
        if not isinstance(updates, dict):
            raise _RpcError(INVALID_PARAMS, 'state 必须为对象。')
        with self._state_lock:
            current = dict(DEFAULT_READER_STATE)
            saved = _read_json(self._reader_state_path(), {})
            if isinstance(saved, dict):
                current.update(saved)
            if 'last_note' in updates and isinstance(updates['last_note'], str):
                current['last_note'] = updates['last_note']
            if 'setup_seen' in updates:
                current['setup_seen'] = bool(updates['setup_seen'])
            if isinstance(updates.get('positions'), dict):
                positions = dict(current.get('positions') or {})
                positions.update(updates['positions'])
                current['positions'] = positions
            if isinstance(updates.get('course_order'), dict):
                order = dict(current.get('course_order') or {})
                order.update(updates['course_order'])
                current['course_order'] = order
            _atomic_write_json(self._reader_state_path(), current)
            return current

    def _handle_accounts_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        root = default_workspace()
        with self._state_lock:
            raw = _read_json(self._accounts_path(), {})
        items = [{'id': 'default', 'name': '默认账号', 'path': str(root)}]
        if isinstance(raw, dict):
            for uid, name in raw.items():
                if isinstance(uid, str) and re.fullmatch(r'[0-9a-f]{32}', uid):
                    items.append({'id': uid, 'name': str(name)[:60], 'path': str(root / 'Accounts' / uid)})
        return {'accounts': items, 'current': str(self.workspace)}

    def _handle_accounts_create(self, params: dict[str, Any]) -> dict[str, Any]:
        name = str(params.get('name') or '').strip()[:60]
        if not name:
            raise _RpcError(INVALID_PARAMS, '请输入账号显示名称。')
        uid = uuid4().hex
        root = default_workspace()
        path = root / 'Accounts' / uid
        with self._state_lock:
            raw = _read_json(self._accounts_path(), {})
            if not isinstance(raw, dict):
                raw = {}
            raw[uid] = name
            _atomic_write_json(self._accounts_path(), raw)
        return {'id': uid, 'name': name, 'path': str(path)}

    def _handle_enrollment_start(self, params: dict[str, Any]) -> dict[str, Any]:
        from scripts.mac_otp_enrollment import Enrollment
        stuid = str(params.get('stuid') or '').strip()
        password = str(params.get('password') or '')
        if not stuid or not password:
            raise _RpcError(INVALID_PARAMS, '请填写学号和密码。')
        with self._enrollment_lock:
            self._close_enrollment_locked()
            self._enrollment = Enrollment(stuid, password)
            return self._enrollment.start()

    def _handle_enrollment_captcha(self, params: dict[str, Any]) -> dict[str, Any]:
        with self._enrollment_lock:
            if self._enrollment is None:
                raise _RpcError(APP_ERROR, '绑定流程尚未开始。')
            return self._enrollment.submit_captcha(params.get('answer'))

    def _handle_enrollment_sms(self, params: dict[str, Any]) -> dict[str, Any]:
        code = str(params.get('code') or '').strip()
        with self._enrollment_lock:
            if self._enrollment is None:
                raise _RpcError(APP_ERROR, '绑定流程尚未开始。')
            result = self._enrollment.submit_sms(code)
            secret = result.get('secret') if isinstance(result, dict) else None
            if secret:
                self.controller().save_settings({'UIS_OTP_SECRET': secret})
                self._close_enrollment_locked()
            return result

    def _handle_enrollment_cancel(self, _params: dict[str, Any]) -> dict[str, Any]:
        with self._enrollment_lock:
            self._close_enrollment_locked()
        return {'ok': True}

    # --- Dispatch ---

    def dispatch(self, request: Any) -> dict[str, Any] | None:
        if not isinstance(request, dict) or request.get('jsonrpc') != '2.0':
            return _error_response(None, INVALID_REQUEST, '无效的 JSON-RPC 2.0 请求。')
        req_id = request.get('id')
        is_notification = 'id' not in request
        method = request.get('method')
        if not isinstance(method, str) or not method:
            return None if is_notification else _error_response(req_id, INVALID_REQUEST, '缺少 method 字段。')
        handler = self._handlers.get(method)
        if handler is None:
            return None if is_notification else _error_response(req_id, METHOD_NOT_FOUND, f'未知方法: {method}')
        try:
            params = _params_dict(request.get('params'))
            result = handler(params)
            if is_notification:
                return None
            return {'jsonrpc': '2.0', 'id': req_id, 'result': result}
        except _RpcError as err:
            if is_notification:
                return None
            return _error_response(req_id, err.code, err.message, err.data)
        except ClientError as err:
            if is_notification:
                return None
            text = str(err)
            code = REVIEW_BLOCKED if 'SummaryReviewBlocked' in text else APP_ERROR
            return _error_response(req_id, code, text, {'error_type': type(err).__name__})
        except KeyError as err:
            if is_notification:
                return None
            return _error_response(req_id, INVALID_PARAMS, f'缺少必要参数: {err}')
        except Exception as err:
            # Never leak internal exception bodies, secrets, or URLs.
            if is_notification:
                return None
            return _error_response(
                req_id,
                APP_ERROR,
                '后端处理失败，请查看运行日志或重试。',
                {'error_type': type(err).__name__},
            )

    def serve(self, inp: TextIO, out: TextIO) -> None:
        write_lock = threading.Lock()
        futures = []

        def emit(payload: dict[str, Any]) -> None:
            line = json.dumps(payload, ensure_ascii=False, separators=(',', ':')) + '\n'
            with write_lock:
                out.write(line)
                out.flush()

        def handle_line(raw_line: str) -> None:
            try:
                request = json.loads(raw_line)
            except ValueError:
                emit(_error_response(None, PARSE_ERROR, 'JSON 解析失败。'))
                return
            response = self.dispatch(request)
            if response is not None:
                emit(response)

        try:
            for raw in inp:
                if self._shutdown_event.is_set():
                    break
                line = raw.strip()
                if not line:
                    continue
                # Fast-path shutdown synchronously so the loop exits immediately.
                try:
                    preview = json.loads(line)
                    if isinstance(preview, dict) and preview.get('method') == 'rpc.shutdown':
                        response = self.dispatch(preview)
                        if response is not None:
                            emit(response)
                        break
                except ValueError:
                    emit(_error_response(None, PARSE_ERROR, 'JSON 解析失败。'))
                    continue
                futures.append(self._executor.submit(handle_line, line))
                futures = [f for f in futures if not f.done()]
        finally:
            for future in futures:
                try:
                    future.result(timeout=30)
                except Exception:
                    pass
            self.close()


def _error_response(req_id: Any, code: int, message: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
    error: dict[str, Any] = {'code': code, 'message': message}
    if data:
        error['data'] = data
    return {'jsonrpc': '2.0', 'id': req_id, 'error': error}


def _default_controller_factory(workspace: Path) -> Any:
    from windows_app.controller import Controller
    return Controller(workspace)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='iCourseNotes JSON-RPC 2.0 stdio bridge')
    parser.add_argument('--workspace', type=Path, default=default_workspace())
    args = parser.parse_args(argv)

    # Preserve real protocol stdout before redirecting Python stdout to stderr.
    protocol_out = sys.stdout
    sys.stdout = sys.stderr

    workspace = args.workspace.resolve()
    if workspace.parent.name == 'Accounts' and re.fullmatch(r'[0-9a-f]{32}', workspace.name):
        os.environ['ICOURSE_SUMMARY_PROMPTS_FILE'] = str(workspace / 'summary-prompts.json')

    server = RpcServer(_default_controller_factory, workspace)
    try:
        server.serve(sys.stdin, protocol_out)
    except KeyboardInterrupt:
        server.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

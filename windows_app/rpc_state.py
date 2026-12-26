"""Workspace-local reader preferences and the shared desktop account registry."""
from __future__ import annotations

import json
from pathlib import Path
import plistlib
import re
import sys
import threading
from typing import Any
from uuid import uuid4

from windows_app.rpc_errors import INVALID_PARAMS, RpcError
from windows_app.settings import default_workspace

MAX_STATE_ENTRIES = 2000

DEFAULT_UI_PREFERENCES: dict[str, Any] = {
    'appearance': 'system',
    'surface': 'paper',
    'accent': 'clay',
    'scale': 1.0,
    'export_annotations': True,
    'material': 'mica',
    'low_memory_asr': False,
}


def _reader_state(path: Path) -> dict[str, Any]:
    return {
        'last_note': '',
        'positions': {},
        'course_order': {},
        'setup_seen': False,
        **_read_object(path),
    }


def _atomic_write_json(path: Path, data: Any) -> None:
    from src.runtime.files import atomic
    raw = json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8')
    atomic(path, raw)


def _read_object(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        saved = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return saved if isinstance(saved, dict) else {}


def _discover_legacy_accounts(root: Path) -> dict[str, str]:
    """Read legacy QSettings('iCourseNotes', 'LocalAccounts') and Accounts/ dirs without Qt."""
    found: dict[str, str] = {}

    if sys.platform == 'win32':
        try:
            import winreg  # type: ignore
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\iCourseNotes\LocalAccounts') as key:
                idx = 0
                while True:
                    try:
                        name, value, _ = winreg.EnumValue(key, idx)
                        idx += 1
                    except OSError:
                        break
                    if isinstance(name, str) and re.fullmatch(r'[0-9a-f]{32}', name):
                        found[name] = str(value or f'账号 · {name[:6]}')[:60]
        except OSError:
            pass
    elif sys.platform == 'darwin':
        plist = Path.home() / 'Library/Preferences/com.icoursenotes.LocalAccounts.plist'
        if plist.is_file():
            try:
                data = plistlib.loads(plist.read_bytes())
                if isinstance(data, dict):
                    for uid, val in data.items():
                        if isinstance(uid, str) and re.fullmatch(r'[0-9a-f]{32}', uid):
                            found[uid] = str(val or f'账号 · {uid[:6]}')[:60]
            except (OSError, ValueError, plistlib.InvalidFileException):
                pass

    accounts_dir = root / 'Accounts'
    if accounts_dir.is_dir():
        try:
            for entry in accounts_dir.iterdir():
                if entry.is_dir() and re.fullmatch(r'[0-9a-f]{32}', entry.name):
                    found.setdefault(entry.name, f'账号 · {entry.name[:6]}')
        except OSError:
            pass
    return found


class WorkspaceState:
    def __init__(self, workspace: Path):
        self.workspace = workspace
        self._prefs = workspace / 'ui-preferences.json'
        self._reader = workspace / 'reader-state.json'
        self._lock = threading.Lock()

    def _preferences(self) -> dict[str, Any]:
        return {**DEFAULT_UI_PREFERENCES, **_read_object(self._prefs)}

    def get_preferences(self, _params: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            return self._preferences()

    def save_preferences(self, params: dict[str, Any]) -> dict[str, Any]:
        updates = params.get('preferences', params)
        if not isinstance(updates, dict):
            raise RpcError(INVALID_PARAMS, 'preferences 必须为对象。')
        with self._lock:
            current = self._preferences()
            current.update((key, value) for key, value in updates.items() if key in DEFAULT_UI_PREFERENCES)
            _atomic_write_json(self._prefs, current)
            return current

    def get_reader_state(self, _params: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            return _reader_state(self._reader)

    def save_reader_state(self, params: dict[str, Any]) -> dict[str, Any]:
        updates = params.get('state', params)
        if not isinstance(updates, dict):
            raise RpcError(INVALID_PARAMS, 'state 必须为对象。')
        with self._lock:
            current = _reader_state(self._reader)
            if 'last_note' in updates and isinstance(updates['last_note'], str):
                current['last_note'] = updates['last_note'][:256]
            if 'setup_seen' in updates:
                current['setup_seen'] = bool(updates['setup_seen'])
            if isinstance(updates.get('positions'), dict):
                positions = dict(current.get('positions') or {})
                for k, v in updates['positions'].items():
                    if isinstance(k, str) and len(positions) < MAX_STATE_ENTRIES:
                        positions[k[:256]] = v
                current['positions'] = positions
            if isinstance(updates.get('course_order'), dict):
                order = dict(current.get('course_order') or {})
                for k, v in updates['course_order'].items():
                    if isinstance(k, str) and isinstance(v, list) and len(order) < MAX_STATE_ENTRIES:
                        order[k[:128]] = [str(x)[:128] for x in v[:200]]
                current['course_order'] = order
            _atomic_write_json(self._reader, current)
            return current

    def accounts_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        root = default_workspace()
        with self._lock:
            registry = root / 'accounts.json'
            raw = _read_object(registry)
            legacy = _discover_legacy_accounts(root)
            migrated = False
            for uid, name in legacy.items():
                if uid not in raw:
                    raw[uid] = name
                    migrated = True
            if migrated:
                _atomic_write_json(registry, raw)
        items = [{'id': 'default', 'name': '默认账号', 'path': str(root)}]
        for uid, name in raw.items():
            if isinstance(uid, str) and re.fullmatch(r'[0-9a-f]{32}', uid):
                items.append({'id': uid, 'name': str(name)[:60], 'path': str(root / 'Accounts' / uid)})
        return {'accounts': items, 'current': str(self.workspace), 'legacy_migrated': migrated}

    def accounts_create(self, params: dict[str, Any]) -> dict[str, Any]:
        name = str(params.get('name') or '').strip()[:60]
        if not name:
            raise RpcError(INVALID_PARAMS, '请输入账号显示名称。')
        uid = uuid4().hex
        root = default_workspace()
        path = root / 'Accounts' / uid
        with self._lock:
            registry = root / 'accounts.json'
            raw = _read_object(registry)
            raw[uid] = name
            _atomic_write_json(registry, raw)
        return {'id': uid, 'name': name, 'path': str(path)}

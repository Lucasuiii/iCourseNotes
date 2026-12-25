"""MCP agent catalog detection and safe atomic JSON/TOML config installation for Windows."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import sys
from typing import Any

from windows_app.settings import ClientError

try:
    import tomllib
except ImportError:  # pragma: no cover - Python 3.12+ always includes tomllib
    tomllib = None  # type: ignore[assignment]

_TOML_TABLE_RE = re.compile(r'^\s*(\[{1,2})([^\[\]#]+?)(\]{1,2})\s*(?:#.*)?$')


def _mcp_home() -> Path:
    override = os.environ.get('ICOURSE_MCP_HOME')
    if override:
        return Path(override).expanduser()
    return Path.home()


def _mcp_appdata(home: Path) -> Path:
    override = os.environ.get('ICOURSE_MCP_APPDATA')
    if override:
        return Path(override).expanduser()
    if os.name == 'nt':
        return Path(os.environ.get('APPDATA') or (home / 'AppData' / 'Roaming'))
    return home / 'Library' / 'Application Support'


def _short_path(path: Path, home: Path) -> str:
    try:
        rel = path.relative_to(home)
        return '~/' + rel.as_posix()
    except ValueError:
        return str(path)


def _python_executable() -> Path:
    return Path(sys.executable).resolve()


def _server_file() -> Path:
    return Path(__file__).resolve().with_name('mcp_server.py')


def mcp_server_entry(workspace: Path | str, *, include_type: bool = False) -> dict[str, Any]:
    ws = Path(workspace).resolve()
    entry: dict[str, Any] = {
        'command': str(_python_executable()),
        'args': ['-m', 'windows_app.mcp_server', '--workspace', str(ws)],
    }
    if include_type:
        entry = {'type': 'stdio', **entry}
    return entry


def _toml_str(value: object) -> str:
    chars = ['"']
    for ch in str(value):
        if ch == '\\':
            chars.append('\\\\')
        elif ch == '"':
            chars.append('\\"')
        elif ch == '\n':
            chars.append('\\n')
        elif ch == '\r':
            chars.append('\\r')
        elif ch == '\t':
            chars.append('\\t')
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            chars.append(f'\\u{ord(ch):04x}')
        else:
            chars.append(ch)
    chars.append('"')
    return ''.join(chars)


def mcp_toml_snippet(entry: dict[str, Any]) -> str:
    lines = [
        '[mcp_servers.icoursenotes]',
        f"command = {_toml_str(entry['command'])}",
        'args = [' + ', '.join(_toml_str(a) for a in entry['args']) + ']',
    ]
    if entry.get('env'):
        lines.append('')
        lines.append('[mcp_servers.icoursenotes.env]')
        for k, v in entry['env'].items():
            lines.append(f'{k} = {_toml_str(v)}')
    return '\n'.join(lines)


def _has_cli(kind: str, *, allow_host: bool) -> bool:
    if not allow_host:
        return False
    try:
        from src.ai.cli_provider import executable
        return bool(executable(kind))
    except Exception:
        return bool(shutil.which(kind))


def mcp_agents_catalog() -> list[dict[str, Any]]:
    home = _mcp_home()
    appdata = _mcp_appdata(home)
    isolated = bool(os.environ.get('ICOURSE_MCP_HOME'))

    ag_cfg = home / '.gemini' / 'config' / 'mcp_config.json'
    claude_code_cfg = home / '.claude.json'
    claude_desktop_cfg = appdata / 'Claude' / 'claude_desktop_config.json'
    codex_cfg = home / '.codex' / 'config.toml'
    cursor_cfg = home / '.cursor' / 'mcp.json'

    agents = [
        {
            'id': 'antigravity',
            'name': 'Antigravity',
            'format': 'json',
            'include_type': False,
            'config_path': ag_cfg,
            'detected': bool(
                ag_cfg.is_file()
                or (home / '.gemini').is_dir()
                or (not isolated and (shutil.which('agy') or shutil.which('antigravity')))
            ),
        },
        {
            'id': 'claude_code',
            'name': 'Claude Code',
            'format': 'json',
            'include_type': True,
            'config_path': claude_code_cfg,
            'detected': bool(
                claude_code_cfg.is_file()
                or (home / '.claude').is_dir()
                or _has_cli('claude', allow_host=not isolated)
            ),
        },
        {
            'id': 'claude_desktop',
            'name': 'Claude Desktop',
            'format': 'json',
            'include_type': False,
            'config_path': claude_desktop_cfg,
            'detected': bool(
                claude_desktop_cfg.is_file()
                or claude_desktop_cfg.parent.is_dir()
            ),
        },
        {
            'id': 'codex',
            'name': 'Codex',
            'format': 'toml',
            'include_type': False,
            'config_path': codex_cfg,
            'detected': bool(
                codex_cfg.is_file()
                or (home / '.codex').is_dir()
                or _has_cli('codex', allow_host=not isolated)
            ),
        },
        {
            'id': 'cursor',
            'name': 'Cursor',
            'format': 'json',
            'include_type': False,
            'config_path': cursor_cfg,
            'detected': bool(
                cursor_cfg.is_file()
                or (home / '.cursor').is_dir()
                or (not isolated and shutil.which('cursor'))
            ),
        },
    ]
    for item in agents:
        item['short_path'] = _short_path(item['config_path'], home)
    return agents


def _entry_matches(cur: object, expected: dict[str, Any]) -> bool:
    if not isinstance(cur, dict):
        return False
    if cur.get('command') != expected['command'] or cur.get('args') != expected['args']:
        return False
    if 'type' in expected and cur.get('type', 'stdio') != expected['type']:
        return False
    return True


def _inspect_agent(workspace: Path, agent: dict[str, Any]) -> dict[str, Any]:
    cfg_path: Path = agent['config_path']
    entry = mcp_server_entry(workspace, include_type=bool(agent['include_type']))
    configured = False
    up_to_date = False
    config_error = None
    try:
        exists = cfg_path.is_file()
        raw = cfg_path.read_text(encoding='utf-8').strip() if exists else ''
    except (OSError, UnicodeError):
        config_error = 'PermissionDenied'
        raw = ''

    if raw and not config_error:
        if agent['format'] == 'toml':
            if tomllib is None:
                config_error = 'UnsupportedTOML'
            else:
                try:
                    data = tomllib.loads(raw)
                except ValueError:
                    config_error = 'InvalidTOML'
                else:
                    if not isinstance(data, dict):
                        config_error = 'InvalidSchema'
                    else:
                        servers = data.get('mcp_servers')
                        if isinstance(servers, dict) and isinstance(servers.get('icoursenotes'), dict):
                            configured = True
                            up_to_date = _entry_matches(servers['icoursenotes'], entry)
        else:
            try:
                data = json.loads(raw)
            except ValueError:
                config_error = 'InvalidJSON'
            else:
                if not isinstance(data, dict):
                    config_error = 'InvalidSchema'
                else:
                    servers = data.get('mcpServers')
                    if isinstance(servers, dict) and isinstance(servers.get('icoursenotes'), dict):
                        configured = True
                        up_to_date = _entry_matches(servers['icoursenotes'], entry)

    return {
        'id': agent['id'],
        'name': agent['name'],
        'format': agent['format'],
        'detected': agent['detected'],
        'configured': configured,
        'up_to_date': up_to_date,
        'config_error': config_error,
        'config_path': str(cfg_path),
        'short_path': agent['short_path'],
    }


def _notes_count(workspace: Path) -> int:
    try:
        from windows_app.mcp_server import NotesRepository
        return int(NotesRepository(workspace).list_notes().get('total') or 0)
    except Exception:
        return 0


def mcp_status_payload(workspace: Path | str) -> dict[str, Any]:
    ws = Path(workspace).resolve()
    base_entry = mcp_server_entry(ws, include_type=False)
    agents = [_inspect_agent(ws, a) for a in mcp_agents_catalog()]
    visible_targets = [a for a in agents if a['detected'] or a['configured']]
    primary = agents[0]
    server_path = _server_file()
    py_exe = _python_executable()
    server_ok = server_path.is_file()
    python_ok = py_exe.is_file()
    snippet_json = json.dumps({'mcpServers': {'icoursenotes': base_entry}}, ensure_ascii=False, indent=2)
    snippet_toml = mcp_toml_snippet(base_entry)
    return {
        'ok': True,
        'server_available': server_ok,
        'python_available': python_ok,
        'configured': any(a['configured'] for a in agents),
        'up_to_date': bool(visible_targets) and all(a['up_to_date'] for a in visible_targets),
        'config_error': primary['config_error'],
        'config_path': primary['config_path'],
        'server_path': str(server_path),
        'notes_count': _notes_count(ws),
        'connected_count': sum(1 for a in visible_targets if a['configured']),
        'up_to_date_count': sum(1 for a in visible_targets if a['up_to_date']),
        'detected_count': len(visible_targets),
        'snippet_json': snippet_json,
        'snippet_toml': snippet_toml,
        'agents': agents,
    }


def _read_editable_json(cfg_path: Path) -> dict[str, Any]:
    if not cfg_path.exists():
        return {}
    try:
        raw = cfg_path.read_text(encoding='utf-8').strip()
    except (OSError, UnicodeError) as exc:
        raise ClientError(f'无法读取 {cfg_path.name}：{type(exc).__name__}') from None
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        raise ClientError(f'{cfg_path.name} 不是有效的 JSON，请先检查后再重试') from None
    if not isinstance(data, dict):
        raise ClientError(f'{cfg_path.name} 顶层必须是 JSON 对象')
    servers = data.get('mcpServers')
    if servers is not None and not isinstance(servers, dict):
        raise ClientError(f'{cfg_path.name} 中的 mcpServers 必须是对象')
    return data


def _strip_toml_icoursenotes(raw: str) -> str:
    out_lines: list[str] = []
    skipping = False
    for line in raw.splitlines(keepends=True):
        m = _TOML_TABLE_RE.match(line)
        if m:
            parts = [p.strip().strip('"').strip("'") for p in m.group(2).split('.')]
            if len(parts) >= 2 and parts[0] == 'mcp_servers' and parts[1] == 'icoursenotes':
                skipping = True
                continue
            skipping = False
        if not skipping:
            out_lines.append(line)
    return ''.join(out_lines).rstrip()


def _normalize_toml_without_target(data: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for k, v in data.items():
        if k == 'mcp_servers' and isinstance(v, dict):
            rest = {sk: sv for sk, sv in v.items() if sk != 'icoursenotes'}
            if rest:
                cleaned[k] = rest
        else:
            cleaned[k] = v
    return cleaned


def _prepare_toml_write(cfg_path: Path, entry: dict[str, Any] | None = None) -> str | None:
    if tomllib is None:
        raise ClientError('当前 Python 缺少 tomllib，无法安全编辑 config.toml')
    old_raw = ''
    old_data: dict[str, Any] = {}
    if cfg_path.exists():
        try:
            old_raw = cfg_path.read_text(encoding='utf-8')
        except (OSError, UnicodeError) as exc:
            raise ClientError(f'无法读取 {cfg_path.name}：{type(exc).__name__}') from None
        if old_raw.strip():
            try:
                old_data = tomllib.loads(old_raw)
            except ValueError:
                raise ClientError(f'{cfg_path.name} 不是有效的 TOML，请先检查后再重试') from None
            if not isinstance(old_data, dict):
                raise ClientError(f'{cfg_path.name} 顶层必须是 TOML 表')
            ms = old_data.get('mcp_servers')
            if ms is not None and not isinstance(ms, dict):
                raise ClientError(f'{cfg_path.name} 中的 mcp_servers 必须是表')

    stripped = _strip_toml_icoursenotes(old_raw)
    if entry is None:
        if 'icoursenotes' not in (old_data.get('mcp_servers') or {}):
            return None
        new_raw = (stripped + '\n') if stripped else ''
    else:
        block = mcp_toml_snippet(entry)
        new_raw = (stripped + '\n\n' + block + '\n') if stripped else (block + '\n')

    try:
        new_data = tomllib.loads(new_raw) if new_raw.strip() else {}
    except ValueError:
        raise ClientError(f'生成的 {cfg_path.name} TOML 校验失败，已取消写入') from None
    if _normalize_toml_without_target(old_data) != _normalize_toml_without_target(new_data):
        raise ClientError(f'{cfg_path.name} 存在内联或非标准 mcp_servers.icoursenotes 定义，请先手动检查')
    if entry is not None and new_data.get('mcp_servers', {}).get('icoursenotes') != entry:
        raise ClientError(f'{cfg_path.name} 校验未通过，已取消写入')
    if entry is None and 'icoursenotes' in (new_data.get('mcp_servers') or {}):
        raise ClientError(f'{cfg_path.name} 存在内联 mcp_servers.icoursenotes 定义，请先手动检查')
    return new_raw


def _atomic_write_text(cfg_path: Path, text: str) -> None:
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cfg_path.with_name(cfg_path.name + '.app-tmp')
    tmp.write_text(text, encoding='utf-8')
    if os.name != 'nt':
        mode = (cfg_path.stat().st_mode & 0o777) if cfg_path.exists() else 0o600
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
    tmp.replace(cfg_path)


def _select_agents(workspace: Path, agent: str | None, *, install: bool) -> list[dict[str, Any]]:
    catalog = mcp_agents_catalog()
    target = (agent or 'all').strip()
    if target != 'all':
        matched = [a for a in catalog if a['id'] == target]
        if not matched:
            raise ClientError(f'未知 Agent：{target}')
        return matched
    if install:
        picked = [a for a in catalog if a['detected'] or _inspect_agent(workspace, a)['configured']]
        return picked or [catalog[0]]
    return [a for a in catalog if a['config_path'].is_file()]


def install_mcp(workspace: Path | str, agent: str | None = None) -> dict[str, Any]:
    ws = Path(workspace).resolve()
    if not _server_file().is_file():
        raise ClientError('未找到 windows_app/mcp_server.py，请重新安装应用。')
    if not _python_executable().is_file():
        raise ClientError(f'未找到 Python 运行环境：{_python_executable()}')

    targets = _select_agents(ws, agent, install=True)
    writes: list[tuple[Path, str]] = []
    for item in targets:
        if _inspect_agent(ws, item)['up_to_date']:
            continue
        cfg_path: Path = item['config_path']
        entry = mcp_server_entry(ws, include_type=bool(item['include_type']))
        if item['format'] == 'toml':
            text = _prepare_toml_write(cfg_path, entry=entry)
            if text is not None:
                writes.append((cfg_path, text))
        else:
            data = _read_editable_json(cfg_path)
            servers = dict(data.get('mcpServers') or {})
            servers['icoursenotes'] = entry
            data['mcpServers'] = servers
            writes.append((cfg_path, json.dumps(data, ensure_ascii=False, indent=2) + '\n'))

    for cfg_path, text in writes:
        try:
            _atomic_write_text(cfg_path, text)
        except OSError as exc:
            raise ClientError(f'写入 {cfg_path.name} 失败：{type(exc).__name__}') from None
    return mcp_status_payload(ws)


def uninstall_mcp(workspace: Path | str, agent: str | None = None) -> dict[str, Any]:
    ws = Path(workspace).resolve()
    targets = _select_agents(ws, agent, install=False)
    writes: list[tuple[Path, str]] = []
    for item in targets:
        cfg_path: Path = item['config_path']
        if not cfg_path.is_file():
            continue
        if item['format'] == 'toml':
            text = _prepare_toml_write(cfg_path, entry=None)
            if text is not None:
                writes.append((cfg_path, text))
        else:
            data = _read_editable_json(cfg_path)
            servers = dict(data.get('mcpServers') or {})
            if 'icoursenotes' not in servers:
                continue
            del servers['icoursenotes']
            data['mcpServers'] = servers
            writes.append((cfg_path, json.dumps(data, ensure_ascii=False, indent=2) + '\n'))

    for cfg_path, text in writes:
        try:
            _atomic_write_text(cfg_path, text)
        except OSError as exc:
            raise ClientError(f'写入 {cfg_path.name} 失败：{type(exc).__name__}') from None
    return mcp_status_payload(ws)

"""MCP agent catalog detection and safe JSON/TOML config installation."""
import json
import os
from pathlib import Path
import re
import shutil

import bridge_external
import bridge_notes
from bridge_runtime import Workspace

try:
    import tomllib
except ImportError:
    tomllib = None

_TOML_TABLE_RE = re.compile(r'^\s*(\[{1,2})([^\[\]#]+?)(\]{1,2})\s*(?:#.*)?$')


def _mcp_home():
    if override := os.environ.get('ICOURSE_MCP_HOME'):
        return Path(override).expanduser()
    return Path.home()


def _mcp_short_path(path, home):
    try:
        rel = path.relative_to(home)
        return '~/' + rel.as_posix()
    except ValueError:
        return str(path)


def mcp_server_entry(b: Workspace, include_type=False):
    entry = {
        'command': str(b.PY),
        'args': [str(b.HERE / 'notes_mcp.py')],
        'env': {'ICOURSE_PROJECT_ROOT': str(b.BASE)},
    }
    if include_type:
        entry = {'type': 'stdio', **entry}
    return entry


def _mcp_toml_str(value):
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


def mcp_toml_snippet(entry):
    lines = [
        '[mcp_servers.icoursenotes]',
        f"command = {_mcp_toml_str(entry['command'])}",
        'args = [' + ', '.join(_mcp_toml_str(a) for a in entry['args']) + ']',
    ]
    if entry.get('env'):
        lines.append('')
        lines.append('[mcp_servers.icoursenotes.env]')
        for k, v in entry['env'].items():
            lines.append(f'{k} = {_mcp_toml_str(v)}')
    return '\n'.join(lines)


def _mcp_has_bin(name, extra_dirs=(), allow_host=True):
    for d in extra_dirs:
        if d.is_file() and os.access(d, os.X_OK):
            return True
    return bool(allow_host and shutil.which(name))


def mcp_agents_catalog():
    home = _mcp_home()
    isolated = bool(os.environ.get('ICOURSE_MCP_HOME'))
    single_override = os.environ.get('ICOURSE_MCP_CONFIG')
    if single_override and not isolated:
        cfg = Path(single_override).expanduser()
        return [{
            'id': 'antigravity',
            'name': 'Antigravity',
            'format': 'json',
            'include_type': False,
            'config_path': cfg,
            'short_path': _mcp_short_path(cfg, home),
            'detected': True,
        }]

    ag_cfg = Path(single_override).expanduser() if single_override else (home / '.gemini' / 'config' / 'mcp_config.json')
    claude_code_cfg = Path(os.environ['ICOURSE_CLAUDE_CODE_CONFIG']).expanduser() if os.environ.get('ICOURSE_CLAUDE_CODE_CONFIG') else (home / '.claude.json')
    claude_desktop_cfg = Path(os.environ['ICOURSE_CLAUDE_DESKTOP_CONFIG']).expanduser() if os.environ.get('ICOURSE_CLAUDE_DESKTOP_CONFIG') else (home / 'Library' / 'Application Support' / 'Claude' / 'claude_desktop_config.json')
    codex_cfg = Path(os.environ['ICOURSE_CODEX_CONFIG']).expanduser() if os.environ.get('ICOURSE_CODEX_CONFIG') else (home / '.codex' / 'config.toml')
    cursor_cfg = Path(os.environ['ICOURSE_CURSOR_CONFIG']).expanduser() if os.environ.get('ICOURSE_CURSOR_CONFIG') else (home / '.cursor' / 'mcp.json')

    nvm_claudes = []
    nvm_root = home / '.nvm' / 'versions' / 'node'
    if nvm_root.is_dir():
        try:
            nvm_claudes = list(nvm_root.glob('*/bin/claude'))
        except OSError:
            nvm_claudes = []

    agents = [
        {
            'id': 'antigravity',
            'name': 'Antigravity',
            'format': 'json',
            'include_type': False,
            'config_path': ag_cfg,
            'detected': bool(
                single_override
                or ag_cfg.is_file()
                or (home / '.gemini').is_dir()
                or (not isolated and (Path('/Applications/Antigravity.app').exists() or shutil.which('agy')))
            ),
        },
        {
            'id': 'claude_code',
            'name': 'Claude Code',
            'format': 'json',
            'include_type': True,
            'config_path': claude_code_cfg,
            'detected': bool(
                os.environ.get('ICOURSE_CLAUDE_CODE_CONFIG')
                or claude_code_cfg.is_file()
                or (home / '.claude').is_dir()
                or _mcp_has_bin('claude', [home / '.local' / 'bin' / 'claude', *nvm_claudes], allow_host=not isolated)
            ),
        },
        {
            'id': 'claude_desktop',
            'name': 'Claude Desktop',
            'format': 'json',
            'include_type': False,
            'config_path': claude_desktop_cfg,
            'detected': bool(
                os.environ.get('ICOURSE_CLAUDE_DESKTOP_CONFIG')
                or claude_desktop_cfg.is_file()
                or claude_desktop_cfg.parent.is_dir()
                or (not isolated and Path('/Applications/Claude.app').exists())
            ),
        },
        {
            'id': 'codex',
            'name': 'Codex',
            'format': 'toml',
            'include_type': False,
            'config_path': codex_cfg,
            'detected': bool(
                os.environ.get('ICOURSE_CODEX_CONFIG')
                or codex_cfg.is_file()
                or (home / '.codex').is_dir()
                or (not isolated and (Path('/Applications/Codex.app').exists() or shutil.which('codex')))
            ),
        },
        {
            'id': 'cursor',
            'name': 'Cursor',
            'format': 'json',
            'include_type': False,
            'config_path': cursor_cfg,
            'detected': bool(
                os.environ.get('ICOURSE_CURSOR_CONFIG')
                or cursor_cfg.is_file()
                or (home / '.cursor').is_dir()
                or (not isolated and (Path('/Applications/Cursor.app').exists() or shutil.which('cursor')))
            ),
        },
    ]
    for item in agents:
        item['short_path'] = _mcp_short_path(item['config_path'], home)
    return agents


def mcp_config_path():
    return mcp_agents_catalog()[0]['config_path']


def _mcp_entry_matches(cur, expected):
    if not isinstance(cur, dict):
        return False
    if cur.get('command') != expected['command'] or cur.get('args') != expected['args']:
        return False
    env = cur.get('env')
    if not isinstance(env, dict) or env.get('ICOURSE_PROJECT_ROOT') != expected['env']['ICOURSE_PROJECT_ROOT']:
        return False
    if 'type' in expected and cur.get('type', 'stdio') != expected['type']:
        return False
    return True


def _inspect_agent_mcp(b: Workspace, agent):
    cfg_path = agent['config_path']
    entry = mcp_server_entry(b, include_type=agent['include_type'])
    configured = False
    up_to_date = False
    config_error = None
    try:
        exists = cfg_path.is_file()
        raw = cfg_path.read_text().strip() if exists else ''
    except OSError:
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
                            up_to_date = _mcp_entry_matches(servers['icoursenotes'], entry)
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
                        up_to_date = _mcp_entry_matches(servers['icoursenotes'], entry)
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


def _mcp_notes_count(b: Workspace):
    count = 0
    published = set()
    try:
        storage = b.notes_store()
        if storage.exists('index.enc'):
            lectures_list = storage.read('index.enc').get('lectures', [])
            published = {x.get('sub_id') for x in lectures_list}
            count += len(lectures_list)
    except Exception:
        pass
    try:
        from local_library import lectures as archive_lectures
        archive = b.library_store()
        if archive.exists('index.enc'):
            count += len(archive_lectures(archive))
    except Exception:
        pass
    try:
        ext = bridge_external.external_summary_store(b)
        count += len(bridge_external.external_summary_index(ext))
    except Exception:
        pass
    try:
        count += len([x for x in bridge_notes.local_lectures(b) if x['sub_id'] not in published or x['status'] not in ('completed', 'delivered')])
    except Exception:
        pass
    return count


def mcp_status_payload(b: Workspace):
    base_entry = mcp_server_entry(b, include_type=False)
    agents = [_inspect_agent_mcp(b, a) for a in mcp_agents_catalog()]
    visible_targets = [a for a in agents if a['detected'] or a['configured']]
    primary = agents[0]
    server_ok = (b.HERE / 'notes_mcp.py').is_file()
    python_ok = b.PY.is_file() and os.access(b.PY, os.X_OK)
    snippet = json.dumps({'mcpServers': {'icoursenotes': base_entry}}, ensure_ascii=False, indent=2)
    toml_snippet = mcp_toml_snippet(base_entry)
    return {
        'ok': True,
        'server_available': server_ok,
        'python_available': python_ok,
        'configured': any(a['configured'] for a in agents),
        'up_to_date': bool(visible_targets) and all(a['up_to_date'] for a in visible_targets),
        'config_error': primary['config_error'],
        'config_path': primary['config_path'],
        'server_path': str(b.HERE / 'notes_mcp.py'),
        'notes_count': _mcp_notes_count(b),
        'connected_count': sum(1 for a in visible_targets if a['configured']),
        'up_to_date_count': sum(1 for a in visible_targets if a['up_to_date']),
        'detected_count': len(visible_targets),
        'snippet_json': snippet,
        'snippet_toml': toml_snippet,
        'agents': agents,
    }


def _read_editable_mcp_config(b: Workspace, cfg_path):
    if not cfg_path.exists():
        return {}
    try:
        raw = cfg_path.read_text().strip()
    except OSError as e:
        raise b.Refused(f'无法读取 {cfg_path.name}：{type(e).__name__}') from None
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        raise b.Refused(f'{cfg_path.name} 不是有效的 JSON，请先检查后再重试') from None
    if not isinstance(data, dict):
        raise b.Refused(f'{cfg_path.name} 顶层必须是 JSON 对象')
    servers = data.get('mcpServers')
    if servers is not None and not isinstance(servers, dict):
        raise b.Refused(f'{cfg_path.name} 中的 mcpServers 必须是对象')
    return data


def _strip_toml_icoursenotes(raw):
    out_lines = []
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


def _normalize_toml_without_target(data):
    cleaned = {}
    for k, v in data.items():
        if k == 'mcp_servers' and isinstance(v, dict):
            rest = {sk: sv for sk, sv in v.items() if sk != 'icoursenotes'}
            if rest:
                cleaned[k] = rest
        else:
            cleaned[k] = v
    return cleaned


def _prepare_toml_mcp_write(b: Workspace, cfg_path, entry=None):
    if tomllib is None:
        raise b.Refused('当前 Python 缺少 tomllib，无法安全编辑 config.toml')
    old_raw = ''
    old_data = {}
    if cfg_path.exists():
        try:
            old_raw = cfg_path.read_text()
        except OSError as e:
            raise b.Refused(f'无法读取 {cfg_path.name}：{type(e).__name__}') from None
        if old_raw.strip():
            try:
                old_data = tomllib.loads(old_raw)
            except ValueError:
                raise b.Refused(f'{cfg_path.name} 不是有效的 TOML，请先检查后再重试') from None
            if not isinstance(old_data, dict):
                raise b.Refused(f'{cfg_path.name} 顶层必须是 TOML 表')
            ms = old_data.get('mcp_servers')
            if ms is not None and not isinstance(ms, dict):
                raise b.Refused(f'{cfg_path.name} 中的 mcp_servers 必须是表')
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
        raise b.Refused(f'生成的 {cfg_path.name} TOML 校验失败，已取消写入') from None
    if _normalize_toml_without_target(old_data) != _normalize_toml_without_target(new_data):
        raise b.Refused(f'{cfg_path.name} 存在内联或非标准 mcp_servers.icoursenotes 定义，请先手动检查')
    if entry is not None and new_data.get('mcp_servers', {}).get('icoursenotes') != entry:
        raise b.Refused(f'{cfg_path.name} 校验未通过，已取消写入')
    if entry is None and 'icoursenotes' in (new_data.get('mcp_servers') or {}):
        raise b.Refused(f'{cfg_path.name} 存在内联 mcp_servers.icoursenotes 定义，请先手动检查')
    return new_raw


def _atomic_write_text(cfg_path, text):
    mode = (cfg_path.stat().st_mode & 0o777) if cfg_path.exists() else 0o600
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cfg_path.with_name(cfg_path.name + '.app-tmp')
    tmp.write_text(text)
    os.chmod(tmp, mode)
    tmp.replace(cfg_path)


def _prepare_agent_install(b: Workspace, agent):
    status = _inspect_agent_mcp(b, agent)
    if status['up_to_date']:
        return None
    cfg_path = agent['config_path']
    entry = mcp_server_entry(b, include_type=agent['include_type'])
    if agent['format'] == 'toml':
        text = _prepare_toml_mcp_write(b, cfg_path, entry=entry)
        return (cfg_path, text)
    data = _read_editable_mcp_config(b, cfg_path)
    servers = dict(data.get('mcpServers') or {})
    servers['icoursenotes'] = entry
    data['mcpServers'] = servers
    return (cfg_path, json.dumps(data, ensure_ascii=False, indent=2) + '\n')


def _prepare_agent_uninstall(b: Workspace, agent):
    cfg_path = agent['config_path']
    if not cfg_path.is_file():
        return None
    if agent['format'] == 'toml':
        text = _prepare_toml_mcp_write(b, cfg_path, entry=None)
        return (cfg_path, text) if text is not None else None
    data = _read_editable_mcp_config(b, cfg_path)
    servers = dict(data.get('mcpServers') or {})
    if 'icoursenotes' not in servers:
        return None
    del servers['icoursenotes']
    data['mcpServers'] = servers
    return (cfg_path, json.dumps(data, ensure_ascii=False, indent=2) + '\n')


def _select_mcp_agents(b: Workspace, agent_arg, install=True):
    catalog = mcp_agents_catalog()
    target = (agent_arg or 'all').strip()
    if target != 'all':
        matched = [a for a in catalog if a['id'] == target]
        if not matched:
            raise b.Refused('未知 Agent：' + target)
        return matched
    if install:
        picked = [a for a in catalog if a['detected'] or _inspect_agent_mcp(b, a)['configured']]
        return picked or [catalog[0]]
    return [a for a in catalog if a['config_path'].is_file()]


def cmd_mcp_status(b: Workspace, args):
    b.out(mcp_status_payload(b))


def cmd_mcp_install(b: Workspace, args):
    if not (b.HERE / 'notes_mcp.py').is_file():
        raise b.Refused('未找到 notes_mcp.py，请重新构建应用')
    if not b.PY.is_file() or not os.access(b.PY, os.X_OK):
        raise b.Refused('未找到 Python 运行环境：' + str(b.PY))
    targets = _select_mcp_agents(b, getattr(args, 'agent', None), install=True)
    writes = [item for agent in targets if (item := _prepare_agent_install(b, agent)) is not None]
    for cfg_path, text in writes:
        try:
            _atomic_write_text(cfg_path, text)
        except OSError as e:
            raise b.Refused(f'写入 {cfg_path.name} 失败：{type(e).__name__}') from None
    b.out(mcp_status_payload(b))


def cmd_mcp_uninstall(b: Workspace, args):
    targets = _select_mcp_agents(b, getattr(args, 'agent', None), install=False)
    writes = []
    for agent in targets:
        item = _prepare_agent_uninstall(b, agent)
        if item is not None:
            writes.append(item)
    for cfg_path, text in writes:
        try:
            _atomic_write_text(cfg_path, text)
        except OSError as e:
            raise b.Refused(f'写入 {cfg_path.name} 失败：{type(e).__name__}') from None
    b.out(mcp_status_payload(b))

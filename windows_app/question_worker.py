"""Windows side-question worker and model catalog.

Reads one stdin JSON line (or repeated lines with ``--live-agent``) of
``{workspacePath, thread, modelId, effort}``, resolves model config locally
without leaking secrets, runs ``src.ai.side_question.answer`` over a fresh
``QuestionRepository`` per request, and streams redacted NDJSON on stdout.
"""

from __future__ import annotations

from contextlib import contextmanager, redirect_stdout
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import sys
from types import SimpleNamespace
from typing import Any, Iterable

from src.ai.desktop_api import LOCAL_KINDS, endpoint, validate_model_options
from windows_app.ai_services import resolve_service
from windows_app.mcp_server import NotesRepository, Refused
from windows_app.settings import ClientError, Settings, _ensure_local_bin_on_path, resolve_workspace_mode

DEEPSEEK_EFFORTS: tuple[str, ...] = ('off', 'low', 'high', 'max')
_CLI_KINDS = ('claude', 'codex')
_LIVE_KINDS = ('agy', 'codex')
_UNSET = object()
_MAX_REQUEST_CHARS = 8 * 1024 * 1024
_SECRET_KEYS = (
    'DB_ENCRYPTION_KEY',
    'UISPSW',
    'UIS_OTP_SECRET',
    'GH_TOKEN',
    'DEEPSEEK_API_KEY',
    'GEMINI_API_KEY',
    'DASHSCOPE_API_KEY',
    'DOUBAO_ASR_API_KEY',
    'TAVILY_API_KEY',
    'SMTP_PASSWORD',
)
_SECRET_RE = (re.compile(r'Bearer\s+[A-Za-z0-9._~+/=-]{6,}', re.I), re.compile(r'\bsk-[A-Za-z0-9_-]{8,}\b'))
_REDACTED = '[已脱敏]'
_LOGIN_ERRORS = {
    'claude': '请先在终端登录 Claude Code，再重新生成。',
    'codex': '请先在终端登录 Codex CLI，再重新生成。',
    'agy': '请先在 Antigravity 中完成登录，再重试。',
}


def _collect_secrets(data: dict[str, Any] | None, *, env_tavily: str | None = None) -> list[str]:
    vals: list[Any] = [env_tavily]
    if isinstance(data, dict):
        vals.append(data.get('local_key'))
        if isinstance(data.get('values'), dict):
            vals.extend(data['values'].get(k) for k in _SECRET_KEYS)
        if isinstance(data.get('ai'), dict):
            vals.extend(s.get('key') for s in (data['ai'].get('services') or ()) if isinstance(s, dict))
    return sorted({v for v in vals if isinstance(v, str) and len(v) >= 6}, key=len, reverse=True)


def _redact(text: Any, secrets: Iterable[str] = (), *, mask: bool = False) -> str:
    out = '' if text is None else str(text)
    for secret in secrets:
        if secret and secret in out:
            out = out.replace(secret, _REDACTED)
    if mask:
        for pat in _SECRET_RE:
            out = pat.sub(_REDACTED, out)
    return out


class _RedactingStream:
    """Line-buffered stdout wrapper keeping output strictly redacted NDJSON."""

    def __init__(self, target: Any, secrets: Iterable[str], error_target: Any, *, single_terminal: bool = False):
        self._target, self._error, self._secrets, self._buf = target, error_target, list(secrets), ''
        self._single_terminal = single_terminal
        self.terminal: str | None = None

    def _emit_line(self, line: str) -> None:
        if not line:
            return
        try:
            obj = json.loads(line)
        except ValueError:
            obj = None
        if isinstance(obj, dict) and isinstance(obj.get('kind'), str) and isinstance(obj.get('text'), str):
            kind = obj['kind']
            if kind in ('answer', 'error'):
                if self._single_terminal and self.terminal is not None:
                    return
                self.terminal = kind
            obj['text'] = _redact(obj['text'], self._secrets, mask=kind == 'error')
            self._target.write(json.dumps(obj, ensure_ascii=False) + '\n')
            self._target.flush()
        else:
            self._error.write(_redact(line, self._secrets, mask=True) + '\n')
            self._error.flush()

    def write(self, data: str) -> int:
        self._buf += data
        while '\n' in self._buf:
            line, self._buf = self._buf.split('\n', 1)
            self._emit_line(line)
        return len(data)

    def flush(self) -> None:
        if self._buf:
            line, self._buf = self._buf, ''
            self._emit_line(line)
        self._target.flush()


def _load_settings_data(workspace: Path) -> dict[str, Any] | None:
    # A new workspace has no settings yet. An unreadable one has unknown
    # permissions and must never be treated as a personal workspace.
    try:
        path = workspace / 'settings.private'
        path.lstat()
        if path.is_symlink() or not path.is_file():
            return None
    except FileNotFoundError:
        return {}
    except OSError:
        return None
    try:
        data = Settings(workspace).load()
    except (ClientError, OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def live_settings(workspace: Path, model_id: str) -> dict[str, Any] | None:
    provider, _, model = model_id.partition(':')
    if provider not in _LIVE_KINDS or not model.strip():
        return None
    data = _load_settings_data(workspace)
    if data is None or resolve_workspace_mode(data) != 'personal':
        return None
    return data


def _validate_service(raw: Any) -> tuple[str, str, dict[str, Any]] | None:
    if not isinstance(raw, dict):
        return None
    svc_id, raw_kind = str(raw.get('id') or '').strip(), str(raw.get('kind') or '').strip()
    if not svc_id or not raw_kind:
        return None
    candidate = dict(raw, kind=raw_kind)
    if candidate.get('effort') in (None, ''):
        candidate.pop('effort', None)
    if raw_kind in LOCAL_KINDS and candidate.get('maxTokens') is None:
        candidate['maxTokens'] = 16384
    try:
        svc = resolve_service(candidate, {})
        validate_model_options(svc)
    except (ClientError, ValueError, KeyError, TypeError):
        return None
    kind = 'agy' if raw_kind == 'antigravity' else raw_kind
    if raw_kind in LOCAL_KINDS:
        cfg = {
            'kind': kind,
            'model': svc['model'],
            'base': '',
            'key': '',
            'effort': None if kind == 'agy' else svc.get('effort'),
        }
    else:
        cfg = {
            'kind': kind,
            'model': svc['model'],
            'base': svc['base'].strip(),
            'key': svc['key'].strip(),
            'maxTokens': svc['maxTokens'],
        }
        cfg.update({k: svc[k] for k in ('effort', 'completionTokens', 'jsonMode') if k in svc})
    return svc_id, str(raw.get('name') or '').strip(), cfg


def _entry(eid: str, label: str, kind: str, model: str, efforts: list[str], secrets: list[str]) -> dict[str, Any]:
    return {
        'id': eid,
        'label': _redact(label, secrets, mask=True),
        'kind': kind,
        'model': model,
        'efforts': efforts,
    }


def _configured_models(data: dict[str, Any], secrets: list[str]) -> list[dict[str, Any]]:
    from src.ai import cli_provider

    ai = data.get('ai') if isinstance(data.get('ai'), dict) else {}
    primary = str(ai.get('primary') or '').strip()
    services = sorted(
        (s for s in (ai.get('services') or ()) if isinstance(s, dict)),
        key=lambda s: 0 if primary and str(s.get('id') or '').strip() == primary else 1,
    )
    out, seen = [], set()
    for raw in services:
        validated = _validate_service(raw)
        if not validated or (eid := f'service:{validated[0]}') in seen:
            continue
        seen.add(eid)
        _, name, cfg = validated
        kind, model = cfg['kind'], cfg['model']
        efforts = (
            list(DEEPSEEK_EFFORTS)
            if kind == 'deepseek'
            else (list(cli_provider.EFFORTS[kind]) if kind in _CLI_KINDS else [])
        )
        out.append(_entry(eid, f'{name} · {model}' if name else model, kind, model, efforts, secrets))
    return out


def _agy_models(secrets: list[str]) -> list[dict[str, Any]]:
    from src.ai import agy_provider

    if not agy_provider.find_agy_executable():
        return []
    try:
        rows = agy_provider.available_models()
    except Exception:
        rows = {}
    rows = rows if isinstance(rows, dict) and rows else dict(agy_provider.AGY_MODELS)
    return [
        _entry(f'agy:{m}', str(l or m).strip() or m, 'agy', m, [], secrets)
        for mid, l in rows.items()
        if (m := str(mid or '').strip()) and agy_provider.CLI_MODEL_ID.fullmatch(m)
    ]


def _cli_models(kind: str, secrets: list[str]) -> list[dict[str, Any]]:
    from src.ai import cli_provider

    try:
        cli_provider.executable(kind)
    except Exception:
        return []
    supported = list(cli_provider.EFFORTS[kind])
    try:
        cat = cli_provider.catalog(kind)
        models_map = cat.get('models') if isinstance(cat, dict) else None
        efforts_map = cat.get('efforts') if isinstance(cat, dict) and isinstance(cat.get('efforts'), dict) else {}
    except Exception:
        models_map, efforts_map = None, {}
    entries = [
        _entry(
            f'{kind}:{m}',
            str(l or m).strip() or m,
            kind,
            m,
            [e for e in supported if isinstance(efforts_map.get(mid), list) and e in efforts_map[mid]],
            secrets,
        )
        for mid, l in (models_map or {}).items()
        if isinstance(models_map, dict) and (m := str(mid or '').strip()) and cli_provider.MODEL.fullmatch(m)
    ]
    return entries or [
        _entry(
            f'{kind}:default',
            'Claude Code · 默认' if kind == 'claude' else 'Codex CLI · 默认',
            kind,
            'default',
            supported,
            secrets,
        )
    ]


def models(workspace: Path | str) -> list[dict[str, Any]]:
    """Return available side-question models without exposing credentials."""
    _ensure_local_bin_on_path()
    data = _load_settings_data(Path(workspace).expanduser().resolve()) or {}
    secrets = _collect_secrets(data, env_tavily=os.environ.get('TAVILY_API_KEY'))
    return [
        *_configured_models(data, secrets),
        *_agy_models(secrets),
        *_cli_models('codex', secrets),
        *_cli_models('claude', secrets),
    ]


def resolve_config(settings_data: dict[str, Any], model_id: str, effort: str | None = None) -> dict[str, Any]:
    """Resolve modelId and optional effort into a side_question config dict."""
    if not isinstance(model_id, str) or not model_id.strip():
        raise ValueError('missing modelId')
    if effort not in (None, '') and not isinstance(effort, str):
        raise ValueError('invalid effort')
    ident, req_effort = model_id.strip(), (None if effort in (None, '') else effort)
    if ident.startswith('service:'):
        target = ident[8:]
        ai = settings_data.get('ai') if isinstance(settings_data, dict) else None
        raw = next(
            (
                s
                for s in (ai.get('services') if isinstance(ai, dict) else ()) or ()
                if isinstance(s, dict) and str(s.get('id') or '').strip() == target
            ),
            None,
        )
        validated = _validate_service(raw)
        if not validated:
            raise ValueError('unknown service')
        cfg = validated[2]
        if req_effort is not None:
            cfg['effort'] = req_effort
            if cfg['kind'] == 'deepseek':
                endpoint(cfg)
            elif cfg['kind'] in _CLI_KINDS:
                validate_model_options({**cfg, 'maxTokens': 16384})
            else:
                raise ValueError('effort not supported')
        return cfg
    prefix, sep, model = ident.partition(':')
    if not sep or not model or prefix not in ('agy', *_CLI_KINDS) or (prefix == 'agy' and req_effort is not None):
        raise ValueError('invalid modelId or effort')
    validate_model_options(
        {
            'kind': 'antigravity' if prefix == 'agy' else prefix,
            'model': model,
            'maxTokens': 16384,
            'effort': None if prefix == 'agy' else req_effort,
        }
    )
    return {
        'kind': prefix,
        'model': model,
        'effort': None if prefix == 'agy' else req_effort,
        'base': '',
        'key': '',
    }


class QuestionRepository(NotesRepository):
    """Cached, read-only NotesRepository. Scope/kinds are enforced solely by side_context.Context."""

    bridge = SimpleNamespace(Refused=Refused)

    @staticmethod
    def reader_id(row: dict[str, Any]) -> str:
        return str(row['note_id'])

    @lru_cache(maxsize=1)
    def catalog(self) -> tuple[list[dict], list[str]]:
        return super().catalog()


def _parse_request(raw: str) -> tuple[Path, dict[str, Any], str, str | None]:
    if not raw or not raw.strip() or len(raw) > _MAX_REQUEST_CHARS:
        raise ValueError('invalid request')
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError('invalid request')
    ws_raw, thread, model_id, effort = (payload.get(k) for k in ('workspacePath', 'thread', 'modelId', 'effort'))
    if not isinstance(ws_raw, str) or not ws_raw.strip() or not isinstance(thread, dict):
        raise ValueError('invalid request')
    workspace = Path(ws_raw).expanduser().resolve()
    if (
        not workspace.is_dir()
        or not isinstance(model_id, str)
        or not model_id.strip()
        or (effort is not None and not isinstance(effort, str))
    ):
        raise ValueError('invalid request')
    copy = dict(thread)
    if isinstance(copy.get('contextID'), str) and copy['contextID'].strip():
        copy['noteID'] = copy['contextID'].strip()
    return workspace, copy, model_id.strip(), effort


def _classify_error(exc: BaseException, kind: str | None) -> str:
    from src.ai.agy_provider import AgyProviderError
    from src.ai.side_context import ContextFull
    from src.ai.side_question import LoginRequired

    if isinstance(exc, ContextFull):
        return '所选内容超过当前可用上下文，请减少引用或附加笔记后再试。'
    if isinstance(exc, LoginRequired):
        return _LOGIN_ERRORS.get(kind or '', '请先完成对应 CLI 登录，再重新生成。')
    if isinstance(exc, AgyProviderError):
        msg = str(exc)
        if '登录' in msg:
            return _LOGIN_ERRORS['agy']
        if '上限' in msg or '额度' in msg:
            return 'Antigravity 用量已达上限，请等待额度恢复后重试。'
        return (
            'Antigravity 请求超时，请稍后重试。'
            if '超时' in msg
            else 'Antigravity 调用失败，请检查登录状态与可用额度后重试。'
        )
    if isinstance(exc, (ValueError, ClientError)):
        return '无效的提问请求或模型配置，请检查后重试。'
    return '未能完成提问，请检查笔记、模型、登录状态和额度。'


@contextmanager
def _tavily_env(data: dict[str, Any], thread: dict[str, Any], base_tavily: str | None):
    values = data.get('values') if isinstance(data.get('values'), dict) else {}
    raw_settings = values.get('TAVILY_API_KEY')
    settings_key = raw_settings.strip() if isinstance(raw_settings, str) else ''
    env_key = base_tavily.strip() if isinstance(base_tavily, str) else ''
    active_key = (settings_key or env_key) if thread.get('web') is True else ''
    previous = os.environ.get('TAVILY_API_KEY')
    if active_key:
        os.environ['TAVILY_API_KEY'] = active_key
    else:
        os.environ.pop('TAVILY_API_KEY', None)
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop('TAVILY_API_KEY', None)
        else:
            os.environ['TAVILY_API_KEY'] = previous


def _bind_live_request(workspace: Path, thread: dict[str, Any], state: dict[str, Any]) -> None:
    thread_id = thread.get('id')
    if not isinstance(thread_id, str) or not thread_id.strip():
        raise ValueError('missing thread id')
    binding = (workspace, thread_id)
    if state.get('binding') is None:
        state['binding'] = binding
    elif state['binding'] != binding:
        raise ValueError('live agent binding mismatch')


def _emit_error(exc: BaseException, state: dict[str, Any]) -> None:
    if state.get('terminal') is not None:
        return
    clean = _redact(_classify_error(exc, state.get('kind')), state.get('secrets', ()), mask=True)
    state['terminal'] = 'error'
    sys.stdout.write(json.dumps({'kind': 'error', 'text': clean}, ensure_ascii=False) + '\n')
    sys.stdout.flush()


def run_request(raw: str, *, state: dict[str, Any] | None = None, live: Any = None) -> None:
    """Execute one stdin JSON line and stream redacted NDJSON to stdout."""
    ctx = state if state is not None else {}
    base_tavily = os.environ.get('TAVILY_API_KEY') if 'base_tavily' not in ctx else ctx['base_tavily']
    ctx['secrets'] = _collect_secrets({}, env_tavily=base_tavily)
    ctx['kind'] = None
    ctx['terminal'] = None
    _ensure_local_bin_on_path()
    with redirect_stdout(sys.stderr):
        workspace, thread, model_id, effort = _parse_request(raw)
        if live is not None:
            _bind_live_request(workspace, thread, ctx)
            data = live_settings(workspace, model_id)
            if data is None:
                raise ValueError('live agent requires a direct model in a personal workspace')
        else:
            data = _load_settings_data(workspace) or {}
        ctx['secrets'] = secrets = _collect_secrets(data, env_tavily=base_tavily)
        config = resolve_config(data, model_id, effort)
        ctx['kind'] = config['kind']
        repo = QuestionRepository(workspace)
        from src.ai import side_question
    stream = _RedactingStream(sys.stdout, secrets, sys.stderr, single_terminal=live is not None)
    try:
        with _tavily_env(data, thread, base_tavily), redirect_stdout(stream):
            if live is None:
                side_question.answer(repo, thread, config)
            else:
                side_question.answer(repo, thread, config, live=live)
        stream.flush()
    finally:
        ctx['terminal'] = stream.terminal


def run_live(*, base_tavily: Any = _UNSET) -> int:
    """Serve repeated JSON lines over a bound persistent LiveAgent."""
    tavily = os.environ.get('TAVILY_API_KEY') if base_tavily is _UNSET else base_tavily
    state: dict[str, Any] = {
        'secrets': _collect_secrets({}, env_tavily=tavily),
        'kind': None,
        'terminal': None,
        'base_tavily': tavily,
        'binding': None,
    }
    try:
        from src.ai import side_question

        live = side_question.LiveAgent(persistent=True)
    except Exception as exc:
        _emit_error(exc, state)
        return 1
    try:
        while True:
            raw = sys.stdin.readline(_MAX_REQUEST_CHARS + 1)
            if not raw:
                return 0
            try:
                run_request(raw, state=state, live=live)
            except Exception as exc:
                _emit_error(exc, state)
                return 1
            if state.get('terminal') == 'error':
                return 1
            if state.get('terminal') != 'answer':
                _emit_error(RuntimeError('missing terminal event'), state)
                return 1
    finally:
        live.close()


def main(argv: list[str] | None = None) -> int:
    args = [] if argv is None else list(argv)
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if callable(reconfigure := getattr(stream, 'reconfigure', None)):
            try:
                reconfigure(encoding='utf-8')
            except (OSError, ValueError):
                pass
    base_tavily = os.environ.get('TAVILY_API_KEY')
    if not args:
        state: dict[str, Any] = {
            'secrets': _collect_secrets({}, env_tavily=base_tavily),
            'kind': None,
            'terminal': None,
            'base_tavily': base_tavily,
        }
        try:
            run_request(sys.stdin.readline(_MAX_REQUEST_CHARS + 1), state=state)
            return 0
        except Exception as exc:
            _emit_error(exc, state)
            return 1
    if args != ['--live-agent']:
        _emit_error(
            ValueError('invalid arguments'),
            {'secrets': _collect_secrets({}, env_tavily=base_tavily), 'kind': None, 'terminal': None},
        )
        return 1
    return run_live(base_tavily=base_tavily)


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))

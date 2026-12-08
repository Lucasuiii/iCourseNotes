"""Local Antigravity (agy) CLI provider for API-key-free lecture summarization.

Follows the same isolated sandbox contract as macos-app/bridge/app_bridge.py:
only the prompt text passes via stdin into an empty temporary workspace with all
file/network/command/MCP tools denied, so school credentials never reach the CLI.
"""
from __future__ import annotations

import base64
import contextlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from types import SimpleNamespace


AGY_MODEL_PATTERN = re.compile(
    r'gemini-4-(?:(?:hydrogen|neon)-(?:low|medium|high|xhigh)|carbon-(?:low|medium|high))'
)
DEFAULT_AGY_MODEL = 'gemini-4-neon-medium'
AGY_MODELS: tuple[tuple[str, str], ...] = (
    ('gemini-4-neon-medium', 'Gemini 4 Neon · 标准（推荐）'),
    ('gemini-4-neon-high', 'Gemini 4 Neon · 深度思考'),
    ('gemini-4-neon-low', 'Gemini 4 Neon · 快速'),
    ('gemini-4-hydrogen-medium', 'Gemini 4 Hydrogen · 标准'),
    ('gemini-4-hydrogen-high', 'Gemini 4 Hydrogen · 深度思考'),
    ('gemini-4-carbon-medium', 'Gemini 4 Carbon · 标准'),
)
AGY_TIMEOUT = 720

_ENV_ALLOWLIST = frozenset({
    'HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'SYSTEMROOT', 'WINDIR',
    'COMSPEC', 'PATHEXT', 'PATH', 'USER', 'USERNAME', 'LOGNAME', 'SHELL',
    'TMPDIR', 'TEMP', 'TMP', 'LANG', 'LC_ALL',
    'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY',
})


def is_agy_enabled(env: dict[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    return str(source.get('AGY_ENABLED', '')).strip().lower() in ('1', 'true', 'yes', 'on')


def normalize_agy_model(model: str | None) -> str:
    value = (model or '').strip()
    return value if AGY_MODEL_PATTERN.fullmatch(value) else DEFAULT_AGY_MODEL


def find_agy_executable() -> str | None:
    if found := shutil.which('agy'):
        return found
    try:
        home = Path.home()
    except RuntimeError:
        return None
    candidates = [
        home / '.local' / 'bin' / 'agy',
        home / 'AppData' / 'Local' / 'agy' / 'bin' / 'agy.exe',
    ]
    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def summarize_with_agy(prompt: str, *, model: str | None = None, timeout: int = AGY_TIMEOUT) -> tuple[str, str]:
    """Run one sandboxed, tool-free summarization turn via the local agy CLI."""
    executable = find_agy_executable()
    if not executable:
        raise RuntimeError('未找到本机 Antigravity CLI（agy），请先安装并登录后重试。')

    chosen_model = normalize_agy_model(model or os.environ.get('AGY_MODEL'))
    env = {k: v for k, v in os.environ.items() if k.upper() in _ENV_ALLOWLIST}
    settings = {
        'allowNonWorkspaceAccess': False,
        'useG1Credits': False,
        'permissions': {'deny': [f'{action}(*)' for action in (
            'read_file', 'write_file', 'read_url', 'execute_url', 'download_url',
            'command', 'unsandboxed', 'mcp',
        )]},
    }
    request = json.dumps({'event': 'user', 'message': {'content': prompt}}, ensure_ascii=False) + '\n'
    args = [
        executable,
        '--input-format', 'stream-json',
        '--output-format', 'stream-json',
        '--model', chosen_model,
        '--print-timeout', f'{timeout}s',
        '--sandbox',
        '--disable-slash-commands',
        '--settings', json.dumps(settings),
    ]
    options = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {'start_new_session': True}

    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix='icourse-agy-') as directory:
        try:
            with subprocess.Popen(
                args, cwd=directory, env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                **options,
            ) as proc:
                try:
                    stdout, stderr = proc.communicate(request.encode('utf-8'), timeout=timeout + 15)
                except subprocess.TimeoutExpired:
                    with contextlib.suppress(OSError):
                        proc.kill()
                    proc.communicate()
                    raise RuntimeError('Antigravity 成稿超时，请稍后重试。') from None
        except OSError as exc:
            raise RuntimeError(f'无法启动 Antigravity CLI：{type(exc).__name__}') from None

    results = []
    for line in stdout.split(b'\n'):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get('event') == 'result' and isinstance(event.get('result'), dict):
            results.append(event['result'])

    result = results[0] if len(results) == 1 else {}
    if proc.returncode != 0 or result.get('status') != 'SUCCESS':
        diag = (json.dumps(result) + stderr.decode('utf-8', errors='replace')).lower()
        if re.search(r'\b429\b|resource.exhausted|rate.limit|quota', diag):
            raise RuntimeError('Antigravity 用量已达上限，请等待额度恢复后重试。')
        if re.search(r'\b401\b|unauthenticated|not.logged.in|log.in.required|sign.in|no.credentials|not.authenticated', diag):
            raise RuntimeError('请先在 Antigravity 中完成登录，再重试成稿。')
        if 'model' in diag and re.search(r'unknown|unavailable|not found|invalid|not recognized', diag):
            raise RuntimeError(f'Antigravity 模型档位 {chosen_model} 当前不可用，请在设置中更换档位。')
        raise RuntimeError('Antigravity 成稿失败，请检查网络、登录状态与可用额度后重试。')

    markdown = result.get('response')
    if not isinstance(markdown, str) or not markdown.strip() or len(markdown.encode('utf-8')) > 2 * 1024 * 1024:
        raise RuntimeError('Antigravity 返回的成稿为空或超出长度限制。')

    markdown = markdown.strip()
    fenced = re.fullmatch(r'```(?:markdown|md)[ \t]*\n(.*)\n```', markdown, re.I | re.S)
    text = fenced.group(1).strip() if fenced else markdown
    elapsed = time.time() - t0
    print(f'[Summarizer] Done (antigravity/{chosen_model}): {len(prompt)} chars input → {len(text)} chars output in {elapsed:.0f}s')
    return text, f'antigravity/{chosen_model}'


def _extract_json_object(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith('```'):
        cleaned = re.sub(r'^```[a-zA-Z0-9_-]*\s*', '', cleaned)
        cleaned = re.sub(r'\s*```$', '', cleaned).strip()
    try:
        json.loads(cleaned)
        return cleaned
    except ValueError:
        pass
    start = cleaned.find('{')
    end = cleaned.rfind('}')
    if start != -1 and end > start:
        candidate = cleaned[start:end + 1]
        json.loads(candidate)
        return candidate
    raise ValueError('Antigravity vision reply is not valid JSON')


def vision_chat_with_agy(
    messages: list[dict],
    *,
    model: str | None = None,
    response_json: bool = True,
    timeout: int = 360,
):
    """Run one sandboxed multimodal turn via local agy CLI reading staged temp images."""
    executable = find_agy_executable()
    if not executable:
        raise RuntimeError('未找到本机 Antigravity CLI（agy），请先安装并登录后重试。')

    chosen_model = normalize_agy_model(
        (model or '').removeprefix('antigravity/') or os.environ.get('AGY_MODEL')
    )
    env = {k: v for k, v in os.environ.items() if k.upper() in _ENV_ALLOWLIST}
    settings = {
        'allowNonWorkspaceAccess': False,
        'useG1Credits': False,
        'permissions': {'deny': [f'{action}(*)' for action in (
            'write_file', 'edit_file', 'read_url', 'execute_url', 'download_url',
            'command', 'unsandboxed', 'mcp',
        )]},
    }
    options = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {'start_new_session': True}

    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix='icourse-agy-vision-') as directory:
        root = Path(directory)
        prompt_parts: list[str] = []
        image_index = 0
        for msg in messages or []:
            content = msg.get('content')
            if isinstance(content, str):
                prompt_parts.append(content)
                continue
            if not isinstance(content, list):
                continue
            for item in content:
                if not isinstance(item, dict):
                    continue
                kind = item.get('type')
                if kind == 'text':
                    prompt_parts.append(str(item.get('text') or ''))
                elif kind == 'image_url':
                    url = str((item.get('image_url') or {}).get('url') or '')
                    match = re.match(r'^data:image/([a-zA-Z0-9.+-]+);base64,(.+)$', url, re.DOTALL)
                    if not match:
                        continue
                    ext = match.group(1).lower()
                    suffix = '.png' if 'png' in ext else '.webp' if 'webp' in ext else '.jpg'
                    image_index += 1
                    img_path = root / f'candidate_{image_index:02d}{suffix}'
                    img_path.write_bytes(base64.b64decode(match.group(2)))
                    prompt_parts.append(f'[请用 read_file 查看本地图片: {img_path}]')

        if image_index:
            prompt_parts.append(
                f'\n重要执行说明：以上共有 {image_index} 张候选课堂原图已存放在当前临时工作区中。'
                '请务必先批量并行调用 read_file 查看这些图片后再做判断。'
            )
        if response_json:
            prompt_parts.append(
                '最终回复请严格只输出一个合法的纯 JSON 对象（不要使用 Markdown 代码块包裹，不要附带任何解释性前后缀）。'
            )

        prompt = '\n'.join(part for part in prompt_parts if part)
        request = json.dumps({'event': 'user', 'message': {'content': prompt}}, ensure_ascii=False) + '\n'
        effective_timeout = max(180, int(timeout or 300))
        args = [
            executable,
            '--input-format', 'stream-json',
            '--output-format', 'stream-json',
            '--model', chosen_model,
            '--print-timeout', f'{effective_timeout}s',
            '--sandbox',
            '--disable-slash-commands',
            '--settings', json.dumps(settings),
        ]

        try:
            with subprocess.Popen(
                args, cwd=directory, env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                **options,
            ) as proc:
                try:
                    stdout, stderr = proc.communicate(request.encode('utf-8'), timeout=effective_timeout + 20)
                except subprocess.TimeoutExpired:
                    with contextlib.suppress(OSError):
                        proc.kill()
                    proc.communicate()
                    raise RuntimeError('Antigravity 看图选图超时，请稍后重试。') from None
        except OSError as exc:
            raise RuntimeError(f'无法启动 Antigravity CLI：{type(exc).__name__}') from None

    results = []
    for line in stdout.split(b'\n'):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get('event') == 'result' and isinstance(event.get('result'), dict):
            results.append(event['result'])

    last = results[-1] if results else {}
    if proc.returncode != 0 or last.get('status') != 'SUCCESS':
        diag = (json.dumps(last) + stderr.decode('utf-8', errors='replace')).lower()
        if re.search(r'\b429\b|resource.exhausted|rate.limit|quota', diag):
            raise RuntimeError('Antigravity 用量已达上限，请等待额度恢复后重试。')
        raise RuntimeError(f"Antigravity 看图选图未成功（code={proc.returncode}, status={last.get('status')}）。")

    raw_text = str(last.get('response') or '').strip()
    if not raw_text:
        raise RuntimeError('Antigravity 看图选图返回了空内容。')

    content_text = _extract_json_object(raw_text) if response_json else raw_text
    usage_data = last.get('usage') if isinstance(last.get('usage'), dict) else {}
    usage = SimpleNamespace(
        prompt_tokens=usage_data.get('input_tokens'),
        completion_tokens=usage_data.get('output_tokens'),
    )
    elapsed = time.time() - t0
    print(f'[Figures] Done (antigravity/{chosen_model}): {image_index} images -> {len(content_text)} chars JSON in {elapsed:.0f}s')
    return SimpleNamespace(
        choices=[SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=content_text))],
        usage=usage,
    )


class _AgyCompletions:
    def __init__(self, default_model: str | None = None):
        self._default_model = default_model

    def create(self, *, model=None, messages=None, response_format=None, timeout=360, **_kwargs):
        want_json = isinstance(response_format, dict) and response_format.get('type') == 'json_object'
        return vision_chat_with_agy(
            messages or [],
            model=model or self._default_model,
            response_json=want_json,
            timeout=max(300, int(timeout or 300)),
        )


class AgyVisionClient:
    """OpenAI-compatible facade routing multimodal figure selection through local agy CLI."""

    def __init__(self, model: str | None = None):
        self._model = model
        self.chat = SimpleNamespace(completions=_AgyCompletions(model))

    def with_options(self, **_kwargs):
        return self

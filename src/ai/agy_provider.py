"""Unified local Antigravity (agy) CLI provider shared by macOS and Windows.

Runs one sandboxed CLI turn per call inside an empty temporary workspace with an
explicit environment allowlist so campus credentials and private database keys
never reach the CLI. When images are staged for visual inspection, only
workspace-local ``read_file`` is enabled and results are accepted only after
``read_file`` completion is observed in the CLI event stream.

Capability boundaries in AGY-only mode (no cloud LLM API keys configured):
- Lecture summarization and visual figure selection use local ``agy``.
- Automatic glossary extraction runs via structured JSON when supported, using
  strict evidence validation (falling back to cloud providers if configured).
- ASR unclear-window review, DeepSeek homework vision OCR, and DeepSeek
  independent theory review remain disabled / unavailable (never forged).
"""
from __future__ import annotations

import base64
import contextlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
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
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
INLINE_PROMPT_MAX_BYTES = 48 * 1024
_PART_BYTES = 16 * 1024
_PART_LINES = 250

_ENV_ALLOWLIST = frozenset({
    'HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'SYSTEMROOT', 'WINDIR',
    'COMSPEC', 'PATHEXT', 'PATH', 'USER', 'USERNAME', 'LOGNAME', 'SHELL',
    'TMPDIR', 'TEMP', 'TMP', 'LANG', 'LC_ALL',
    'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY',
})

_BASE_DENY_TOOLS = (
    'write_file', 'edit_file', 'read_url', 'execute_url', 'download_url',
    'command', 'unsandboxed', 'mcp',
)

_FIGURE_REL_REF = re.compile(r'!\[[^\]\n]*\]\((?:\./)?(figures/[^)\n]+)\)')


class AgyProviderError(RuntimeError):
    """Safe, user-facing failure from local Antigravity CLI execution."""


def is_agy_enabled(env: dict[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    return str(source.get('AGY_ENABLED', '')).strip().lower() in ('1', 'true', 'yes', 'on')


def normalize_agy_model(model: str | None) -> str:
    value = (model or '').strip()
    return value if AGY_MODEL_PATTERN.fullmatch(value) else DEFAULT_AGY_MODEL


def _is_windows() -> bool:
    return os.name == 'nt'


def find_agy_executable() -> str | None:
    """Locate the agy CLI binary, preferring user-local installs before PATH."""
    candidates: list[Path] = []
    try:
        home = Path.home()
    except RuntimeError:
        home = None
    if home is not None:
        if _is_windows():
            candidates.extend((
                home / 'AppData' / 'Local' / 'agy' / 'bin' / 'agy.exe',
                home / '.local' / 'bin' / 'agy.exe',
                home / '.local' / 'bin' / 'agy',
            ))
        else:
            candidates.append(home / '.local' / 'bin' / 'agy')
    for path in candidates:
        if path.is_file() and (_is_windows() or os.access(path, os.X_OK)):
            return str(path)
    return shutil.which('agy')


def _spawn_options() -> dict:
    if _is_windows():
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
        return {'creationflags': flags}
    return {'start_new_session': True}


def _terminate_process_tree(proc) -> None:
    """Kill the entire agy process group (POSIX) or process tree (Windows)."""
    pid = getattr(proc, 'pid', None)
    if _is_windows():
        if isinstance(pid, int) and pid > 0:
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                subprocess.run(
                    ['taskkill', '/F', '/T', '/PID', str(pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                )
    else:
        if isinstance(pid, int) and pid > 0:
            with contextlib.suppress(OSError):
                os.killpg(pid, signal.SIGKILL)
    with contextlib.suppress(OSError):
        proc.kill()
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        proc.communicate(timeout=5)


def _stage_workspace_files(workspace: Path, staged_files: dict[str, bytes | Path]) -> dict[Path, str]:
    root = workspace.resolve()
    staged_map: dict[Path, str] = {}
    for rel, payload in staged_files.items():
        rel_path = Path(rel)
        if rel_path.is_absolute() or '..' in rel_path.parts:
            raise ValueError(f'Unsafe staged path: {rel}')
        target = (root / rel_path).resolve()
        if not target.is_relative_to(root):
            raise ValueError(f'Staged path escapes workspace: {rel}')
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(payload, Path):
            shutil.copyfile(payload, target)
        else:
            target.write_bytes(payload)
        staged_map[target] = rel_path.as_posix()
    return staged_map


def _prompt_parts(data: bytes) -> dict[str, bytes]:
    """Bound both bytes and lines so each read can fetch a whole UTF-8 part."""
    parts = {}
    start = 0
    while start < len(data):
        end = min(start + _PART_BYTES, len(data))
        while end < len(data) and data[end] & 0xC0 == 0x80:
            end -= 1
        lines = data[start:end].splitlines(keepends=True)
        if len(lines) > _PART_LINES:
            end = start + sum(map(len, lines[:_PART_LINES]))
        elif end < len(data) and len(lines) > 1 and not lines[-1].endswith(b'\n'):
            end -= len(lines[-1])
        parts[f'prompt/{len(parts)+1:06d}.txt'] = data[start:end]
        start = end
    return parts


def _parse_stream_events(stdout: bytes, workspace_root: Path, staged_map: dict[Path, str]) -> tuple[list[dict], set[str]]:
    results: list[dict] = []
    read_paths: set[str] = set()
    for line in stdout.split(b'\n'):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get('event')
        if kind == 'result' and isinstance(event.get('result'), dict):
            results.append(event['result'])
        elif kind == 'step_update' and isinstance(event.get('step_update'), dict):
            step = event['step_update']
            if (
                step.get('step_type') == 'tool'
                and step.get('tool_name') == 'read_file'
                and step.get('state') == 'DONE'
                and not step.get('error')
                and not step.get('is_error')
            ):
                info = step.get('tool_info')
                params = info.get('parameters') if isinstance(info, dict) else None
                if not isinstance(params, dict):
                    continue
                path_keys = ('Path', 'path', 'file_path', 'target_file')
                raw_path = next((params[k] for k in path_keys if params.get(k)), None)
                if not isinstance(raw_path, str) or not raw_path.strip():
                    continue
                candidate = Path(raw_path)
                if not candidate.is_absolute():
                    candidate = workspace_root / candidate
                with contextlib.suppress(OSError, RuntimeError):
                    resolved = candidate.resolve()
                    rel = staged_map.get(resolved)
                    if not rel:
                        continue
                    # A completed range request does not prove the whole part was read.
                    if rel.startswith('prompt/') and set(params) - set(path_keys):
                        continue
                    read_paths.add(rel)
    return results, read_paths


def _diagnose_failure(chosen_model: str, result: dict, stderr: bytes, *, timeout_message: str) -> AgyProviderError:
    diag = (json.dumps(result) + stderr.decode('utf-8', errors='replace')).lower()
    if re.search(r'\b429\b|resource.exhausted|rate.limit|quota', diag):
        return AgyProviderError('Antigravity 用量已达上限，请等待额度恢复后重试。')
    if re.search(r'\b401\b|unauthenticated|not.logged.in|log.in.required|sign.in|no.credentials|not.authenticated', diag):
        return AgyProviderError('请先在 Antigravity 中完成登录，再重试。')
    if 'model' in diag and re.search(r'unknown|unavailable|not found|invalid|not recognized', diag):
        return AgyProviderError(f'Antigravity 模型档位 {chosen_model} 当前不可用，请在设置中更换档位。')
    if re.search(r'deadline.exceeded|timed.out|timeout', diag):
        return AgyProviderError(timeout_message)
    if re.search(r'unknown (setting|option|flag)', diag):
        return AgyProviderError('这版 Antigravity CLI 不支持所需选项，请更新 agy。')
    return AgyProviderError('Antigravity 调用失败，请检查网络、登录状态与可用额度后重试。')


# CLI model ids are passed as a single argument, never as shell fragments.
CLI_MODEL_ID = re.compile(r'[a-z0-9][a-z0-9._-]{0,95}')


def available_models() -> dict[str, str]:
    exe = find_agy_executable()
    if not exe:
        raise AgyProviderError('未找到 agy，请检查安装。')
    env = {k: v for k, v in os.environ.items() if k.upper() in _ENV_ALLOWLIST}
    try:
        with tempfile.TemporaryDirectory(prefix='icourse-models-') as directory:
            result = subprocess.run([exe, 'models'], cwd=directory, env=env, timeout=20,
                                    stdin=subprocess.DEVNULL, capture_output=True, check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise AgyProviderError('无法获取模型，请检查 agy 登录和网络。') from exc
    models = {}
    for line in result.stdout.decode('utf-8', 'replace').splitlines():
        key, _, label = line.partition('\t')
        if CLI_MODEL_ID.fullmatch(key) and label.strip() and 'orchestrator' not in key:
            models[key] = label.strip()
    if not models:
        raise AgyProviderError('agy 未返回可用模型。')
    return models


def _run_agy_turn(
    prompt: str,
    *,
    model: str | None = None,
    timeout: int = AGY_TIMEOUT,
    staged_files: dict[str, bytes | Path] | None = None,
    executable: str | None = None,
    timeout_message: str = 'Antigravity 请求超时，请稍后重试。',
    prefix: str = 'icourse-agy-',
    exact_model: bool = False,
) -> tuple[str, str, dict, set[str]]:
    exe = executable or find_agy_executable()
    if not exe:
        raise AgyProviderError('未找到本机 Antigravity CLI（agy），请先安装并登录后重试。')

    raw_model = (model or '').removeprefix('antigravity/') or os.environ.get('AGY_MODEL')
    if exact_model and not CLI_MODEL_ID.fullmatch(model or ''):
        raise AgyProviderError('无效的 agy 模型。')
    chosen_model = model if exact_model else normalize_agy_model(raw_model)
    env = {k: v for k, v in os.environ.items() if k.upper() in _ENV_ALLOWLIST}
    workspace_files: dict[str, bytes | Path] = dict(staged_files or {})
    prompt_bytes = prompt.encode('utf-8')
    effective_prompt = prompt
    parts = {}
    if len(prompt_bytes) > INLINE_PROMPT_MAX_BYTES:
        parts = _prompt_parts(prompt_bytes)
        if any(Path(name).parts and Path(name).parts[0].casefold() == 'prompt' for name in workspace_files):
            raise AgyProviderError('请求材料与临时指令目录重名。')
        workspace_files.update(parts)
        effective_prompt = (
            f'完整任务按原顺序拆成 {len(parts)} 个 UTF-8 文件，从 prompt/000001.txt 到 '
            f'prompt/{len(parts):06d}.txt。请用 read_file 逐个读取所有文件，每次只传文件路径，'
            '不要指定行号、偏移或长度。按编号原样拼接，读完全部材料和末尾要求后再作答。'
        )
        if staged_files:
            effective_prompt += '请按任务中的要求另行读取配图。'
    deny = list(_BASE_DENY_TOOLS) if workspace_files else ['read_file', *_BASE_DENY_TOOLS]
    settings = {
        'allowNonWorkspaceAccess': False,
        'useG1Credits': False,
        'permissions': {'deny': [f'{action}(*)' for action in deny]},
    }
    request = json.dumps({'event': 'user', 'message': {'content': effective_prompt}}, ensure_ascii=False) + '\n'
    effective_timeout = max(1, int(timeout or AGY_TIMEOUT))
    args = [
        exe,
        '--input-format', 'stream-json',
        '--output-format', 'stream-json',
        '--model', chosen_model,
        '--print-timeout', f'{effective_timeout}s',
        '--sandbox',
        '--disable-slash-commands',
        '--settings', json.dumps(settings),
    ]

    with tempfile.TemporaryDirectory(prefix=prefix) as directory:
        root = Path(directory).resolve()
        staged_map = _stage_workspace_files(root, workspace_files)
        try:
            with subprocess.Popen(
                args, cwd=directory, env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                **_spawn_options(),
            ) as proc:
                try:
                    stdout, stderr = proc.communicate(request.encode('utf-8'), timeout=effective_timeout + 15)
                except subprocess.TimeoutExpired:
                    _terminate_process_tree(proc)
                    raise AgyProviderError(timeout_message) from None
                except BaseException:
                    if proc.poll() is None:
                        _terminate_process_tree(proc)
                    raise
        except OSError as exc:
            raise AgyProviderError(f'无法启动 Antigravity CLI：{type(exc).__name__}') from None

    results, read_paths = _parse_stream_events(stdout, root, staged_map)
    result = results[-1] if len(results) == 1 else (results[-1] if workspace_files and results else {})
    if proc.returncode != 0 or result.get('status') != 'SUCCESS':
        raise _diagnose_failure(chosen_model, result, stderr, timeout_message=timeout_message)
    missing = parts.keys() - read_paths
    if missing:
        raise AgyProviderError(f'Antigravity 未完整读取 {len(missing)}/{len(parts)} 段请求材料，已拒绝回复。')
    read_paths.difference_update(parts)

    response = result.get('response')
    if not isinstance(response, str) or not response.strip() or len(response.encode('utf-8')) > MAX_RESPONSE_BYTES:
        raise AgyProviderError('Antigravity 返回的内容为空或超出长度限制。')

    usage = result.get('usage') if isinstance(result.get('usage'), dict) else {}
    return response.strip(), chosen_model, usage, read_paths


def _load_json_tolerant(text: str) -> tuple[str, object]:
    try:
        return text, json.loads(text)
    except ValueError:
        from src.pipeline.summary_review import loads_model_json
        return text, loads_model_json(text)


def _extract_json_object(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith('```'):
        cleaned = re.sub(r'^```[a-zA-Z0-9_-]*\s*', '', cleaned)
        cleaned = re.sub(r'\s*```$', '', cleaned).strip()
    try:
        _, parsed = _load_json_tolerant(cleaned)
        if isinstance(parsed, dict):
            return cleaned
    except ValueError:
        pass
    start = cleaned.find('{')
    end = cleaned.rfind('}')
    if start != -1 and end > start:
        candidate = cleaned[start:end + 1]
        _, parsed = _load_json_tolerant(candidate)
        if isinstance(parsed, dict):
            return candidate
    raise ValueError('Antigravity reply is not valid JSON')


def summarize_with_agy(
    prompt: str,
    *,
    model: str | None = None,
    timeout: int = AGY_TIMEOUT,
    executable: str | None = None,
    figures: dict[str, bytes | Path] | None = None,
    extract_json: bool = False,
    quiet: bool = False,
) -> tuple[str, str]:
    """Run one sandboxed summarization turn via local agy CLI.

    When ``figures`` is provided (e.g. ``{'figures/board.jpg': path}``), images
    are staged into the isolated temp workspace so agy can inspect them with
    ``read_file``; any cited ``figures/...`` reference is rejected unless a
    completed ``read_file`` tool step was observed for that staged image.
    """
    t0 = time.time()
    raw, chosen_model, _, read_paths = _run_agy_turn(
        prompt,
        model=model,
        timeout=timeout,
        staged_files=figures,
        executable=executable,
        timeout_message='Antigravity 成稿超时，请稍后重试。',
        prefix='icourse-agy-',
    )
    if extract_json:
        text = _extract_json_object(raw)
    else:
        fenced = re.fullmatch(r'```(?:markdown|md)[ \t]*\n(.*)\n```', raw, re.I | re.S)
        text = fenced.group(1).strip() if fenced else raw

    if figures:
        cited = {match.group(1) for match in _FIGURE_REL_REF.finditer(text)}
        if cited and not cited.issubset(read_paths):
            raise AgyProviderError('Antigravity 引用了未实际读取验证的课堂图片，已拒绝保存。')

    elapsed = time.time() - t0
    if not quiet:
        print(f'[Summarizer] Done (antigravity/{chosen_model}): {len(prompt)} chars input → {len(text)} chars output in {elapsed:.0f}s')
    return text, f'antigravity/{chosen_model}'


def vision_chat_with_agy(
    messages: list[dict],
    *,
    model: str | None = None,
    response_json: bool = True,
    timeout: int = 360,
):
    """Run one sandboxed multimodal turn via local agy CLI reading staged temp images."""
    prompt_parts: list[str] = []
    staged_files: dict[str, bytes] = {}
    id_to_relpath: dict[str, str] = {}
    review_figure_refs = False
    pending_image_id: str | None = None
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
                text_val = str(item.get('text') or '')
                prompt_parts.append(text_val)
                if text_val.startswith('image_id='):
                    pending_image_id = text_val.split('=', 1)[1].strip()
                elif text_val.startswith('figure_id='):
                    review_figure_refs = True
            elif kind == 'image_url':
                url = str((item.get('image_url') or {}).get('url') or '')
                match = re.match(r'^data:image/([a-zA-Z0-9.+-]+);base64,(.+)$', url, re.DOTALL)
                if not match:
                    continue
                ext = match.group(1).lower()
                suffix = '.png' if 'png' in ext else '.webp' if 'webp' in ext else '.jpg'
                image_index += 1
                rel_name = f'candidate_{image_index:02d}{suffix}'
                staged_files[rel_name] = base64.b64decode(match.group(2))
                if pending_image_id:
                    id_to_relpath[pending_image_id] = rel_name
                    pending_image_id = None
                prompt_parts.append(f'[请用 read_file 查看当前工作区图片: {rel_name}]')

    if image_index:
        if review_figure_refs:
            prompt_parts.append(
                f'\n补充说明：以上共有 {image_index} 张随笔记附带的课堂配图已存放在当前临时工作区中。'
                '如需核对图片中的公式、符号或图表细节，请用 read_file 查看对应图片。'
            )
        else:
            prompt_parts.append(
                f'\n重要执行说明：以上共有 {image_index} 张候选课堂原图已存放在当前临时工作区中。'
                '请务必先批量并行调用 read_file 查看这些图片后再做判断。'
            )
    if response_json:
        prompt_parts.append(
            '最终回复请严格只输出一个合法的纯 JSON 对象（不要使用 Markdown 代码块包裹，不要附带任何解释性前后缀）。'
        )

    prompt = '\n'.join(part for part in prompt_parts if part)
    effective_timeout = max(180, int(timeout or 300))

    t0 = time.time()
    raw_text, chosen_model, usage_data, read_paths = _run_agy_turn(
        prompt,
        model=model,
        timeout=effective_timeout,
        staged_files=staged_files,
        timeout_message='Antigravity 看图选图超时，请稍后重试。',
        prefix='icourse-agy-vision-',
    )

    if staged_files and not review_figure_refs and not read_paths:
        raise AgyProviderError('Antigravity 未实际读取任何候选图片，已拒绝未经看图的选图结果。')

    if staged_files and not review_figure_refs and not id_to_relpath and not set(staged_files).issubset(read_paths):
        raise AgyProviderError('Antigravity 未实际读取所有作业图片，已拒绝不完整的读图结果。')

    content_text = _extract_json_object(raw_text) if response_json else raw_text
    if response_json and staged_files:
        _, parsed = _load_json_tolerant(content_text)
        rows = parsed.get('figures') if isinstance(parsed, dict) else None
        if isinstance(rows, list):
            for row in rows:
                if not isinstance(row, dict):
                    continue
                ident = row.get('image_id')
                rel = id_to_relpath.get(ident) if isinstance(ident, str) else None
                if rel is not None and rel not in read_paths:
                    raise AgyProviderError('Antigravity 选择了未实际读取的候选图片，已拒绝该选图结果。')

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
    """OpenAI-compatible facade for multimodal requests through the local agy CLI."""

    def __init__(self, model: str | None = None):
        self._model = model
        self.chat = SimpleNamespace(completions=_AgyCompletions(model))

    def with_options(self, **_kwargs):
        return self

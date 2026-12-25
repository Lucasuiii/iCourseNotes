"""Non-interactive local agents. Only user-selected inputs enter the CLI."""
import base64
import json
import os
from pathlib import Path
import re
import queue
import threading
import shutil
import signal
import subprocess
import tempfile
import time
from types import SimpleNamespace

KINDS = ('claude', 'codex')
MODEL = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9._:-]{0,159}(?:\[1m\])?')
CLAUDE = ['-p', '--safe-mode', '--no-session-persistence', '--strict-mcp-config',
          '--input-format', 'stream-json', '--output-format', 'stream-json', '--verbose',
          '--tools', '', '--permission-mode', 'dontAsk']


def executable(kind):
    if kind not in KINDS:
        raise ValueError('Unknown agent')
    if os.name == 'nt':
        # Launch native executables only, never pass model arguments through cmd.exe.
        found = shutil.which(kind + '.exe')
        if found and os.path.isabs(found):
            return Path(found)
        try:
            local_bin = Path.home() / '.local' / 'bin' / f'{kind}.exe'
            if local_bin.is_file():
                return local_bin
        except (RuntimeError, OSError, NotImplementedError):
            pass
        if kind == 'codex':
            appdata = os.environ.get('APPDATA', '')
            if appdata:
                npm_openai = Path(appdata) / 'npm' / 'node_modules' / '@openai'
                for pattern in (
                    'codex/node_modules/@openai/codex-win32-*/vendor/*/bin/codex.exe',
                    'codex/node_modules/@openai/codex-win32-*/vendor/*/codex/codex.exe',
                    'codex-win32-*/vendor/*/bin/codex.exe',
                    'codex-win32-*/vendor/*/codex/codex.exe',
                ):
                    for candidate in sorted(npm_openai.glob(pattern)):
                        if candidate.is_file():
                            return candidate
        raise RuntimeError(f'请安装 {kind}.exe 并加入 PATH。')
    home = Path.home()
    paths = [home/'.local/bin'/kind, Path('/opt/homebrew/bin')/kind, Path('/usr/local/bin')/kind]
    if kind == 'codex':
        paths += [Path('/Applications/Codex.app/Contents/Resources/codex'),
                  Path('/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex')]
    versions = home/'.nvm/versions/node'
    paths.extend(sorted(versions.glob('v*/bin/' + kind),
                        key=lambda p: tuple(map(int, re.findall(r'\d+', p.parents[1].name))), reverse=True))
    found = shutil.which(kind)
    if found and os.path.isabs(found):
        paths.append(Path(found))
    for path in paths:
        if path.is_file() and os.access(path, os.X_OK):
            return path
    raise RuntimeError(f'未找到 {kind}，请先安装并登录。')


def launch(kind, args, cwd):
    exe = executable(kind)
    env = {k: os.environ[k] for k in ('HOME', 'USER', 'TMPDIR', 'LANG', 'LC_ALL') if k in os.environ}
    if os.name == 'nt':
        for key in ('SYSTEMROOT', 'USERPROFILE', 'LOCALAPPDATA', 'APPDATA', 'TEMP', 'TMP', 'PATH'):
            if key in os.environ:
                env[key] = os.environ[key]
        return subprocess.Popen([str(exe), *args], cwd=cwd, env=env,
                                creationflags=subprocess.CREATE_NO_WINDOW,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    env['PATH'] = str(exe.parent) + ':/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin'
    return subprocess.Popen([str(exe), *args], cwd=cwd, env=env, start_new_session=True,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def stop(proc):
    if os.name == 'nt' and proc.poll() is None:
        subprocess.run(['taskkill.exe', '/PID', str(proc.pid), '/T', '/F'],
                       capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        if proc.poll() is None:
            proc.kill()
        proc.wait()
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(2)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
        except ProcessLookupError:
            pass
    proc.stdin.close()
    proc.stdout.close()


# Ultra permits automatic delegation, incompatible with ICN's single-agent runs.
EFFORTS = {'claude': ('low', 'medium', 'high', 'xhigh', 'max'),
           'codex': ('none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')}


def validate_effort(kind, effort):
    if effort is not None and effort not in EFFORTS[kind]:
        raise ValueError('Invalid CLI effort')


def supported_efforts(kind, row):
    if kind == 'claude':
        levels = row.get('supportedEffortLevels') if row.get('supportsEffort', True) else []
    else:
        levels = [item.get('reasoningEffort') for item in row.get('supportedReasoningEfforts') or []
                  if isinstance(item, dict)]
    return [level for level in EFFORTS[kind] if isinstance(levels, list) and level in levels]


def catalog(kind):
    claude = kind == 'claude'
    args = CLAUDE if claude else [
        'app-server', '--listen', 'stdio://']
    with tempfile.TemporaryDirectory(prefix='icn-list-') as folder:
        proc = launch(kind, args, folder)
        def send(obj):
            proc.stdin.write(json.dumps(obj).encode() + b'\n')
            proc.stdin.flush()
        try:
            if claude:
                send(dict(type='control_request', request_id='icn', request=dict(subtype='initialize')))
            else:
                send(dict(method='initialize', id=1, params=dict(clientInfo=dict(name='icn', version='1'))))
                send(dict(method='initialized'))
                send(dict(method='model/list', id=2, params={}))
            # Windows selectors cannot watch anonymous pipes.
            output = queue.SimpleQueue()
            def read_pipe():
                try:
                    while part := os.read(proc.stdout.fileno(), 65536):
                        output.put(part)
                finally:
                    output.put(b'')
            threading.Thread(target=read_pipe, daemon=True).start()
            deadline = time.monotonic() + 20
            results, efforts, buf = {}, {}, b''
            while time.monotonic() < deadline:
                try:
                    part = output.get(timeout=max(0, deadline - time.monotonic()))
                except queue.Empty:
                    break
                if not part or time.monotonic() > deadline:
                    break
                buf += part
                while b'\n' in buf:
                    line, buf = buf.split(b'\n', 1)
                    event = json.loads(line)
                    if claude and event.get('type') == 'control_response':
                        rows = event['response'].get('response', {}).get('models', [])
                    elif not claude and event.get('id') == 2:
                        rows = event.get('result', {}).get('data', [])
                    else:
                        continue
                    for row in rows:
                        model = row.get('value' if claude else 'model', '')
                        if MODEL.fullmatch(model) and not row.get('hidden'):
                            results[model] = row.get('displayName') or model
                            efforts[model] = supported_efforts(kind, row)
                    cursor = event.get('result', {}).get('nextCursor')
                    if cursor and not claude:
                        send(dict(method='model/list', id=2, params=dict(cursor=cursor)))
                    elif results:
                        return dict(models=results, efforts=efforts)
                    else:
                        raise RuntimeError('模型目录为空，请检查本机登录。')
        finally:
            stop(proc)
    raise RuntimeError('未能读取模型目录，请检查 CLI 版本与登录。')


def parts(messages):
    for msg in messages:
        content = msg['content']
        if isinstance(content, str):
            yield 'text', content
            continue
        for item in content:
            if item['type'] == 'text':
                yield 'text', item['text']
            elif item['type'] == 'image_url':
                prefix, _, data = item['image_url']['url'].partition(';base64,')
                if prefix not in ('data:image/jpeg', 'data:image/png', 'data:image/webp', 'data:image/gif') or not data:
                    raise ValueError('Expected embedded image')
                yield prefix[5:], data
            else:
                raise ValueError('Unsupported input')


def complete(kind, model, messages, timeout, response_format=None, effort=None):
    validate_effort(kind, effort)
    if not MODEL.fullmatch(model):
        raise ValueError('Invalid agent model')
    with tempfile.TemporaryDirectory(prefix='icn-turn-') as folder:
        content, images = [], []
        for typ, value in parts(messages):
            if typ == 'text':
                content.append(dict(type='text', text=value))
            elif kind == 'claude':
                content.append(dict(type='image', source=dict(type='base64', media_type=typ, data=value)))
            else:
                path = Path(folder) / f"image-{len(images)+1}.{typ.split('/')[1]}"
                path.write_bytes(base64.b64decode(value, validate=True))
                images.append(str(path))
                content.append(dict(type='text', text=f'[附件图片 {len(images)}]'))
        if (response_format or {}).get('type') == 'json_object':
            content.append(dict(type='text', text='请只输出符合要求的 JSON 对象，不加代码围栏。'))
        if kind == 'claude':
            args = CLAUDE.copy()
            if effort:
                args += ['--effort', effort]
            if model != 'default':
                args += ['--model', model]
            payload = json.dumps(dict(type='user', message=dict(role='user', content=content)), ensure_ascii=False) + '\n'
        else:
            out = Path(folder)/'answer.txt'
            args = ['exec', '--ephemeral', '--ignore-user-config', '--skip-git-repo-check',
                    '--no-subagents', '--sandbox', 'read-only', '-c', 'web_search="disabled"',
                    '--disable', 'shell_tool', '--disable', 'unified_exec', '--disable', 'apps',
                    '--disable', 'plugins', '--model', model, '--output-last-message', str(out)]
            if effort:
                args += ['-c', f'model_reasoning_effort="{effort}"']
            for image in images:
                args += ['--image', image]
            args.append('-')
            payload = '\n\n'.join(p['text'] for p in content)
        proc = launch(kind, args, folder)
        try:
            stdout, _ = proc.communicate(payload.encode(), timeout=max(1, timeout or 360))
            if proc.returncode:
                raise RuntimeError(f'{kind} 调用失败，请检查登录、所选模型与额度。')
            if kind == 'claude':
                events = (json.loads(line) for line in stdout.splitlines() if line.strip())
                answer = next((event for event in events if event.get('type') == 'result'), {})
                if answer.get('is_error') or answer.get('subtype') != 'success':
                    raise RuntimeError('Claude Code 未完成请求。')
                text = answer.get('result')
            else:
                text = out.read_text(encoding='utf-8')
            if not isinstance(text, str) or not text.strip():
                raise RuntimeError('模型未返回内容。')
        except subprocess.TimeoutExpired:
            raise RuntimeError(f'{kind} 调用超时。') from None
        finally:
            stop(proc)
    return SimpleNamespace(choices=[SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=text))],
                           usage=SimpleNamespace(prompt_tokens=None, completion_tokens=None))

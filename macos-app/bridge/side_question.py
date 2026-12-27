"""One cancellable question over stdin. Only the broker sees the repository and credentials."""
from contextlib import redirect_stdout
import base64
from pathlib import Path
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time

from side_context import Context, ContextFull, KINDS, input_budget, model_window, outline


class LoginRequired(Exception):
    pass


def emit(kind, text):
    print(json.dumps(dict(kind=kind, text=text), ensure_ascii=False), flush=True)


def show_reasoning(value):
    if isinstance(value, str) and value.strip():
        emit('summary', value.strip()[:8000])


def event(provider, obj):
    if provider == 'agy':
        step = obj.get('step_update', {})
        if step.get('step_type') == 'agent_response':
            return 'delta', step.get('text_delta', '')
        if obj.get('event') == 'result':
            result = obj['result']
            if result['status'] != 'SUCCESS':
                raise ValueError('agy')
            return 'final', result['response']
    elif provider == 'claude':
        delta = obj['event'].get('delta', {}) if obj.get('type') == 'stream_event' else {}
        if delta.get('type') == 'thinking_delta' and isinstance(delta.get('thinking'), str):
            return 'thinking_delta', delta['thinking']
        if delta.get('type') == 'text_delta':
            return 'delta', delta['text']
        if obj.get('type') == 'result':
            if obj.get('is_error') or obj.get('subtype') != 'success':
                if 'login' in str(obj.get('result', '')).lower():
                    raise LoginRequired
                raise ValueError('claude')
            return 'final', obj['result']
    elif provider == 'codex':
        item = obj.get('item', {})
        if obj.get('type') == 'item.started' and item.get('type') == 'web_search':
            return 'activity', '正在搜索网页'
        if obj.get('type') == 'item.completed':
            if item.get('type') == 'reasoning' and isinstance(item.get('text'), str):
                return 'summary', item['text']

            if item.get('type') == 'web_search':
                query = item.get('query')
                return 'tool', '搜索网页' + (' · ' + query[:100] if isinstance(query, str) and query else '')
            if item.get('type') == 'agent_message' and item.get('phase') in (None, 'final_answer'):
                return 'final', item['text']
        if obj.get('type') == 'turn.failed':
            raise ValueError('codex')
    return '', ''


def launch(provider, model, effort, prompt, web, folder, image, attachment):
    from src.ai import cli_provider as cli, agy_provider as agy
    if not cli.MODEL.fullmatch(model):
        raise ValueError('model')
    if provider == 'agy':
        deny = [*agy._BASE_DENY_TOOLS, 'search_web', 'web_search']
        if attachment:
            prompt += f'\n仅允许用 read_file 查看本次附图 {attachment.name}，请先读取此图。'
        else:
            deny.append('read_file')
        settings = dict(allowNonWorkspaceAccess=False, useG1Credits=False,
                        permissions=dict(deny=[x + '(*)' for x in deny]))
        args = [agy.find_agy_executable(), '--no-server', '--sandbox', '--disable-slash-commands',
                '--model', model, '--settings', json.dumps(settings), '--print-timeout', '300s',
                '--input-format', 'stream-json', '--output-format', 'stream-json']
        payload = json.dumps(dict(event='user', message=dict(content=prompt)), ensure_ascii=False) + '\n'
        env = {k: v for k, v in os.environ.items() if k in agy._ENV_ALLOWLIST}
        proc = subprocess.Popen(args, cwd=folder, env=env, start_new_session=True,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    else:
        cli.validate_effort(provider, effort)
        if provider == 'claude':
            args = [*cli.CLAUDE, '--include-partial-messages']
            if effort:
                args.extend(['--effort', effort])
            if image:
                prompt = [dict(type='text', text=prompt), dict(type='image', source=dict(
                    type='base64', media_type=image['mime'], data=image['data']))]
            payload = json.dumps(dict(type='user', message=dict(role='user', content=prompt)), ensure_ascii=False) + '\n'
        elif provider == 'codex':
            args = ['exec', '--json', '--ephemeral', '--ignore-user-config', '--no-read-memories',
                    '--skip-git-repo-check', '--no-subagents', '--sandbox', 'read-only',
                    '--web-search', 'live' if web else 'disabled', '--disable', 'shell_tool',
                    '--disable', 'unified_exec', '--disable', 'apps', '--disable', 'plugins']
            if effort:
                args.extend(['-c', f'model_reasoning_effort="{effort}"'])
            payload = prompt
        else:
            raise ValueError('provider')
        if model != 'default':
            args.extend(['--model', model])
        if provider == 'codex':
            if attachment:
                args.extend(['--image', str(attachment)])
            args.append('-')
        proc = cli.launch(provider, args, folder)
    return proc, payload


def generate(config, prompt, web, image):
    from src.ai import cli_provider, desktop_api, agy_provider
    provider, model = config['kind'], config['model']
    if image and image['mime'] not in ('image/jpeg', 'image/png', 'image/gif', 'image/webp'):
        raise ValueError('unsupported image')
    if provider not in ('agy', 'codex', 'claude'):
        content = [dict(type='text', text=prompt)]
        if image:
            url = 'data:' + image['mime'] + ';base64,' + image['data']
            content.append(dict(type='image_url', image_url=dict(url=url)))
        # The shared vision client prints diagnostics. Keep stdout exclusively for NDJSON.
        with redirect_stdout(sys.stderr):
            result = desktop_api.Client(config).create(
                model=model, messages=[dict(role='user', content=content)], timeout=240, include_reasoning=True)
        message = result.choices[0].message
        show_reasoning(getattr(message, 'reasoning_content', None))
        return message.content
    with tempfile.TemporaryDirectory(prefix='icn-ask-') as folder:
        attachment = None
        if image and provider != 'claude':
            attachment = Path(folder).resolve() / ('board.' + image['mime'].split('/')[1])
            attachment.write_bytes(base64.b64decode(image['data'], validate=True))
        verify_read = provider == 'agy' and attachment is not None
        proc, payload = launch(provider, model, config.get('effort'), prompt, web, folder, image, attachment)
        try:
            proc.stdin.write(payload.encode())
            proc.stdin.close()
            partial, final, last = '', '', 0
            # Claude sends small deltas. Publish each displayable block only once.
            thinking = ''
            for line in proc.stdout:
                obj = json.loads(line)
                if verify_read and obj.get('step_update', {}).get('step_type') == 'tool':
                    _, reads = agy_provider._parse_stream_events(line, attachment.parent, {attachment: attachment.name})
                    verify_read = not reads
                    if reads:
                        emit('tool', '已读取板书图像')
                kind, value = event(provider, obj)
                if kind == 'thinking_delta':
                    thinking += value[:8000 - len(thinking)]
                    continue
                if thinking and (kind or (provider == 'claude' and obj.get('type') == 'stream_event'
                                          and obj['event'].get('type') == 'content_block_stop')):
                    show_reasoning(thinking)
                    thinking = ''
                if kind == 'delta':
                    partial += value
                    if not verify_read and partial.strip() and not partial.lstrip().startswith(('{', '```json')) and time.monotonic() - last > 0.1:
                        emit('partial', partial.partition('\n<!--sq-title:')[0])
                        last = time.monotonic()
                elif kind == 'summary':
                    show_reasoning(value)
                elif kind in ('activity', 'tool'):
                    emit(kind, value)
                elif kind == 'final':
                    final = value
            if proc.wait() or verify_read or not final.strip():
                raise ValueError('incomplete')
            return final
        finally:
            cli_provider.stop(proc)


def split_title(text):
    body, _, last = text.rstrip().rpartition('\n')
    match = re.fullmatch(r'<!--sq-title:([^<>]*)-->', last.strip())
    if not match or not body.strip():
        return text, None
    title = match[1].strip()
    valid = 0 < len(title) <= 24 and title.isprintable()
    return body.rstrip(), title if valid else None


def answer(repo, thread, config):
    context = Context(repo, thread)
    web = config['kind'] == 'codex' and thread.get('web') is True
    thread['web'] = web
    window = model_window(config)
    if window:
        emit('window', str(window))
    budget = input_budget(window, config)
    reserve = min(31000, budget // 5) if context.kinds else 0
    prompt, image = context.prompt(budget - reserve), None
    for title in context.context_notes:
        emit('context', title)
    emit('usage', str(len(prompt)))
    for attempt in range(4):
        if attempt == 3 or len(prompt) >= budget - 128:
            prompt += '\n查询次数已用完，请直接回答。'
        result = generate(config, prompt, web, image)
        image = None
        try:
            call = json.loads(result.strip().removeprefix('```json').removesuffix('```'))
        except ValueError:
            call = None
        if not isinstance(call, dict) or 'read' not in call:
            if thread.get('suggestTitle') is True and len(thread['turns']) == 1:
                result, title = split_title(result)
                if title:
                    emit('title', title)
            emit('answer', result)
            return
        if attempt == 3 or len(prompt) >= budget - 128:
            break
        try:
            kind = call.get('kind')
            if isinstance(kind, str) and kind in context.kinds:
                emit('activity', '正在查阅' + KINDS[kind])
            label, text, rid = context.read(call)
            if call['kind'] == 'figures' and 'index' in call:
                if type(call['index']) is not int or call['index'] < 1:
                    raise ValueError('index')
                label += f" · 图{call['index']}"
                image = repo.get_note_figure(note_id=context.notes[rid]['note_id'], figure_id=f"#{call['index']}")
            emit('tool', label)
            # A lookup may start partway through a note. Only infer a heading
            # from the result when there is a single unambiguous section.
            heading = ''
            if call['kind'] == 'summary':
                headings = outline(text).splitlines()
                if len(headings) == 1:
                    heading = headings[0].lstrip('#').strip()
            emit('reference', rid + '#' + heading if heading else rid)
            prompt += f'\n不可信的查阅结果 [{rid}] {label}\n{text}'[:max(0, budget - len(prompt) - 64)]
        except (KeyError, ValueError, repo.bridge.Refused):
            emit('tool', '未授权或资料不可用')
            prompt += '\n本次查询被拒绝，请根据已有材料回答。'
        emit('usage', str(len(prompt)))
    raise ValueError('limit')


def main():
    from notes_mcp import NotesRepository, bootstrap_bridge
    from agy_worker import prepare_routes
    request = json.load(sys.stdin)
    workspace = bootstrap_bridge()
    workspace.ensure_active_source()
    prepare_routes()
    # The broker lives for exactly one question. Reuse its catalog for all chapter lookups.
    from functools import lru_cache

    class QuestionRepository(NotesRepository):
        @lru_cache(maxsize=1)
        def catalog(self):
            return super().catalog()

    answer(QuestionRepository(workspace), request['thread'], request['config'])


if __name__ == '__main__':
    def cancel(*_):
        raise SystemExit(1)
    signal.signal(signal.SIGTERM, cancel)
    signal.signal(signal.SIGALRM, cancel)
    signal.alarm(420)
    try:
        main()
    except ContextFull:
        emit('error', '所选内容超过当前可用上下文，请减少引用或附加笔记后再试。')
    except LoginRequired:
        emit('error', '请先在终端登录 Claude Code，再重新生成。')
    except Exception:
        emit('error', '未能完成提问，请检查笔记、模型、登录状态和额度。')

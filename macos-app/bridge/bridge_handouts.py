"""Local-only handout editions. Never mutate a candidate, approval or synced note."""
import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import subprocess

if (Path(__file__).parent / 'handouts.py').is_file():
    from handouts import InvalidHandout, identity, select_pages, supplement
else:
    from src.ai.handouts import InvalidHandout, identity, select_pages, supplement

import bridge_external
import bridge_notes
from bridge_runtime import Refused, Workspace

REQUEST = 'handout-request.enc'
INDEX = 'revisions.enc'


def _provider(b):
    # The independently updated recognition engine can predate exact model selection.
    path = Path(__file__).resolve().parents[1] / 'engine/source/src/ai/agy_provider.py'
    if not path.is_file():
        path = Path(__file__).resolve().parents[2] / 'src/ai/agy_provider.py'
    if not path.is_file():
        return bridge_external._agy_provider(b)
    spec = importlib.util.spec_from_file_location('handout_agy', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def cmd_models(b, args):
    provider = _provider(b)
    if not hasattr(provider, 'available_models'):
        raise Refused('请更新识别引擎以获取新模型。')
    try:
        b.out(dict(ok=True, models=provider.available_models()))
    except provider.AgyProviderError as exc:
        raise Refused(str(exc)) from exc


def validate(plan, cid):
    pattern = re.compile(r'[^\s\x00-\x1f]{1,256}') if plan.get('api') else Workspace.AGY_MODEL
    if plan.get('course') != cid or not pattern.fullmatch(plan['model']):
        raise Refused('课程或模型不匹配，请重新选择资料。')
    if plan.get('search') is not None:
        if (plan['pages'] or len(plan['instructions']) > 2000 or not plan['search']['sources']
                or not re.fullmatch('[0-9a-f]{64}', plan['search']['scope'])):
            raise Refused('请重新选择找页范围。')
        return None
    if not 1 <= len(plan['pages']) <= 24 or len(plan['instructions']) > 2000:
        raise Refused('每讲请选择 1–24 页，补充要求限 2000 字。')
    files = {}
    for index, page in enumerate(plan['pages'], 1):
        if not (type(page['number']) is int and page['number'] > 0
                and re.fullmatch('[a-fA-F0-9-]{36}', page['id'])
                and re.fullmatch('[a-f0-9]{64}', page['digest'])):
            raise Refused('资料页信息无效。')
        ext = 'txt' if page.get('text') else 'jpg'
        files[f'page-{index}.{ext}'] = base64.b64decode(page['data'], validate=True)
    if sum(map(len, files.values())) > 32*1024*1024:
        raise Refused('选取内容超过 32 MB，请减少页数。')
    return files


def queue_plans(b, selected):
    plans = json.load(sys.stdin)
    wanted = {row['sub_id']: row['course_id'] for row in selected}
    for sid, plan in plans.items():
        if sid not in wanted:
            raise Refused('润色课次不在当前队列。')
        validate(plan, wanted[sid])
        if plan.get('api'):
            _service(b, plan)
    if any(not p.get('api') for p in plans.values()):
        bridge_external.agy_executable(b)
    return plans


def _service(b, plan):
    # The plan identifies the approved destination. Only Keychain provides the
    # actual endpoint and credentials, including when a queue is resumed.
    service = getattr(b, 'handout_api', None)
    if (not service or any(plan['api'].get(k) != service[k] for k in ('id', 'base', 'kind', 'model'))
            or plan['api'].get('effort') != service.get('effort')):
        raise Refused('润色服务、模型或推理强度已更改，请重新确认。')
    return service


def _api_turn(b, plan, prompt, files, timeout):
    service = _service(b, plan)
    from agy_worker import needs_adapter, prepare_routes
    # Installed projects can pin an older API client than the app.
    bundled = Path(__file__).resolve().parents[1] / 'engine/source/src/ai/desktop_api.py'
    if needs_adapter(service) or bundled.is_file():
        prepare_routes()
    from src.ai.desktop_api import Client
    content = [{'type': 'text', 'text': prompt}]
    for name, data in (files or {}).items():
        if name.endswith('.txt'):
            content.append({'type': 'text', 'text': name + '\n' + data.decode('utf-8')})
        else:
            if plan.get('textOnly'):
                raise Refused('所选模式只允许发送文字。')
            content.append({'type': 'text', 'text': name})
            url = 'data:image/jpeg;base64,' + base64.b64encode(data).decode('ascii')
            content.append({'type': 'image_url', 'image_url': {'url': url}})
    if all(x['type'] == 'text' for x in content):
        content = '\n\n'.join(x['text'] for x in content)
    # Page selection needs only an array of indices. Avoid spending its output
    # budget on reasoning unless the user explicitly enabled it for this profile.
    thinking = service['kind'] == 'deepseek' and service.get('effort') not in (None, 'off')
    limit = service['maxTokens'] if thinking else (8192 if files else 2048)
    stage = '生成补充' if files else '自动找页'
    try:
        result = Client(service).create(model=plan['model'], messages=[dict(role='user', content=content)],
                                        timeout=timeout, max_tokens=limit, extra_body={'thinking': {'type': 'disabled'}})
        return result.choices[0].message.content
    except Exception as exc:
        # Never expose credentials, response bodies, local paths or prompts.
        import requests
        match = re.fullmatch(r'HTTP ([0-9]{3})', str(exc))
        if match:
            code = match[1]
            hint = {'401': '请检查密钥。', '403': '请检查模型权限。', '402': '请检查余额。',
                    '404': '请检查模型 ID 和接口地址。', '413': '请减少页数或使用提取文字。',
                    '429': '请求受限，请稍后重试。'}.get(code)
            if code in ('400', '422'):
                hint = ('请确认模型支持图片，或改用提取文字。' if files and not plan.get('textOnly')
                        else '请检查模型和参数，或缩小资料范围。')
            reason = f'HTTP {code} · ' + (hint or '服务暂时无法处理请求。')
        elif isinstance(exc, (requests.Timeout, TimeoutError)):
            reason = '请求超时，请缩小资料范围。'
        elif isinstance(exc, requests.RequestException):
            reason = '无法连接模型服务，请检查网络和接口地址。'
        elif str(exc) == 'AI output limit reached':
            reason = '输出达到上限，请降低推理强度或减少页数。'
        elif service['kind'] in ('claude', 'codex'):
            reason = '请检查本机 CLI 安装、登录、模型权限和额度。'
        else:
            reason = '模型未返回完整内容，请检查输出上限或更换模型。'
        raise Refused(f'{stage}失败（{service["kind"]}）：{reason}原文未改动。') from None


def _turn(b, plan, prompt, files, timeout):
    if plan.get('api'):
        return _api_turn(b, plan, prompt, files, timeout)
    provider = _provider(b)
    options = {}
    if hasattr(provider, 'CLI_MODEL_ID'):
        options['exact_model'] = True
    elif provider.normalize_agy_model(plan['model']) != plan['model']:
        raise Refused('此版本引擎不支持所选模型，请更新后重试。')
    try:
        result, model, _, seen = provider._run_agy_turn(
            prompt, model=plan['model'], staged_files=files, timeout=timeout, **options)
    except provider.AgyProviderError as exc:
        raise Refused(str(exc)) from None
    if (files and files.keys() - seen) or model != plan['model']:
        raise Refused('模型未读完所选资料，未保存补充。可减少页数后重试。')
    return result


def _pages(plan, picks=None):
    helper = Path(__file__).resolve().parents[2] / 'MacOS/HandoutPages'
    if not helper.is_file():
        raise Refused('请使用包含找页工具的 macOS 应用，或手动填写页码。')
    payload = dict(course=plan['course'], search=plan['search'], picks=picks, textOnly=plan.get('textOnly', False))
    try:
        result = subprocess.run([str(helper)], input=json.dumps(payload).encode(),
                                capture_output=True, timeout=600 if picks is None else 90,
                                env={k: os.environ[k] for k in ('HOME', 'TMPDIR', 'LANG') if k in os.environ})
    except (OSError, subprocess.TimeoutExpired):
        raise Refused('读取讲义失败或超时，请缩小范围。') from None
    if result.returncode:
        raise Refused('无法读取讲义，请检查文件和页码设置，或改用手动选页。')
    return json.loads(result.stdout)


def _progress(b, stage, **counts):
    # Dedicated stderr frames for the interactive app. Never emit text or file paths.
    if getattr(b, 'interactive_handout', False):
        print('ICN_HANDOUT ' + json.dumps(dict(stage=stage, **counts)), file=sys.stderr, flush=True)


def suggest(b, note, plan):
    # Only opaque 1-based candidate numbers cross the model boundary.
    _progress(b, 'extracting')
    pages = _pages(plan)

    interactive = getattr(b, 'interactive_handout', False)
    exhaustive = interactive and plan['search'].get('exhaustive') is True
    batch = 0

    def indexed(total, candidates, characters):
        nonlocal batch
        batch += 1
        _progress(b, 'matching', total=total, candidates=candidates, characters=characters,
                  batch=batch, batches=(total+63)//64 if exhaustive else 1)

    try:
        chosen = select_pages(note, pages, lambda *args: _turn(b, plan, *args), on_index=indexed,
                              exhaustive=exhaustive, limit=24 if interactive else 12)
    except InvalidHandout as exc:
        raise Refused(str(exc)) from None
    _progress(b, 'reading', selected=len(chosen))
    return _pages(plan, chosen)


def generate(b, note, plan):
    files = validate(plan, note['course_id'])
    if files is None:
        plan = dict(plan, pages=suggest(b, note, plan), search=None)
        files = validate(plan, note['course_id'])
    def generate_turn(prompt, files, timeout):
        _progress(b, 'generating', selected=len(files))
        result = _turn(b, plan, prompt, files, timeout)
        _progress(b, 'validating')
        return result

    try:
        return supplement(note, plan, files, generate_turn)
    except InvalidHandout as exc:
        raise Refused(str(exc)) from None


def read_base(b, args):
    if args.control:
        path = Path(args.control).resolve()
        path.relative_to(b.WORK.resolve())
        b.require_repository(path)
        return bridge_notes.local_note(b, path)
    if args.sub_id.startswith('archive-'):
        import local_library
        return local_library.note(b.library_store(), args.sub_id)
    if args.external:
        item = bridge_external.external_summary_index(bridge_external.external_summary_store(b))[args.sub_id]
        return bridge_external.external_summary_store(b).read(item['artifact'])
    return b.note_cache_module().read_remote(b.notes_store(), args.sub_id)


def cmd_handout(b, args):
    store = b.store(b.STATE/'note-editions')
    if args.action == 'automatic':
        path = Path(args.control).resolve()
        path.relative_to(b.WORK.resolve())
        b.require_repository(path)
        staged = b.store(path/'handouts')
        with staged.lock():
            plan = staged.read(REQUEST)
            # A resumed worker cannot repeat a paid request.
            (staged.root/REQUEST).unlink()
    elif args.action == 'generate':
        plan = json.load(sys.stdin)

    note = read_base(b, args)
    sid = note['sub_id']
    # Serialize only this lecture during the model call. Other lectures can
    # finish independently and merge their editions under the short index lock.
    lock = hashlib.sha256(sid.encode()).hexdigest() + '.lock'
    with store.lock(name=lock):
        old = bridge_notes.local_note_editions(b).get(sid)
        current = bridge_notes.note_with_local_edition(note, {sid: old})
        if args.action == 'undo':
            if not current.get('handout_undo'):
                raise Refused('没有可撤销的讲义补充。')
        else:
            if not note.get('summary') or plan['course'] != note['course_id']:
                raise Refused('未找到匹配的课堂摘要。')
            if old and current is note:
                raise Refused('已有本地版本基于另一份原稿，请先核对笔记来源。')
            # Preserve pre-existing local corrections across regenerations.
            base = old.get('original') if old and current.get('handout_edition') else old
            source = bridge_notes.note_with_local_edition(note, {sid: base})
            updated = generate(b, source, plan)
            updated.update(identity(note), original=base)
            _progress(b, 'saving')
        if identity(read_base(b, args)) != identity(note):
            raise Refused('润色期间原笔记已变化，未覆盖。')
        with store.lock():
            data = store.read(INDEX) if store.exists(INDEX) else {'schema': 1, 'notes': {}}
            if data['schema'] != 1 or data['notes'].get(sid) != old:
                raise Refused('本地版本已变化，请重新打开。')
            history = data.setdefault('previous', {})
            if args.action == 'undo':
                previous = history.pop(sid, old.get('original'))
                if previous:
                    data['notes'][sid] = previous
                else:
                    del data['notes'][sid]
            else:
                history[sid] = old
                data['notes'][sid] = updated
            store.save(INDEX, data)
    b.out({'ok': True})

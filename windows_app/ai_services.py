"""Desktop API profiles. Only the recognition worker activates routes."""
from src.ai.cli_provider import KINDS, MODEL, validate_effort
from src.ai.agy_provider import AGY_MODEL_PATTERN
from windows_app.settings import ClientError

TASK_NAMES = {'summary': '摘要', 'review': '复核', 'revision': '修订', 'vision': '配图', 'transcript': '转录校对'}


def public_profiles(config):
    return {**config, 'services': [{k: v for k, v in s.items() if k != 'key'}
                                  for s in config.get('services', [])]}


def resolve_service(draft, previous):
    from src.ai.desktop_api import endpoint
    service = dict(draft)
    if service['kind'] in (*KINDS, 'antigravity'):
        return dict(service, base='', key='')
    if not service.get('key'):
        old = next((s for s in previous.get('services', []) if s['id'] == service['id']), None)
        if not old or any(old[k] != service[k] for k in ('kind', 'base')):
            raise ClientError('新增服务或更换地址、协议后，请填写 API 密钥。')
        service['key'] = old['key']
    try:
        endpoint(service)
    except ValueError:
        raise ClientError('请检查 API 密钥及基础地址。远程地址需 HTTPS，请勿填写完整请求路径。') from None
    return service


def profiles(draft, previous):
    services = [resolve_service(s, previous) for s in draft['services']]
    for s in services:
        if not s['name'] or not s['model'].isprintable() or not 1 <= len(s['model']) <= 256 or any(
                c.isspace() for c in s['model']) or not 256 <= s['maxTokens'] <= 131072:
            raise ClientError('请检查服务名称、模型 ID 和最大输出长度。')
        validate_model(s, s['model'])
    config = dict(draft, services=services)
    routes(config)
    return config


def validate_model(service, model):
    kind = service['kind']
    if kind in KINDS:
        try:
            validate_effort(kind, service.get('effort'))
        except ValueError:
            raise ClientError('请检查推理强度。') from None
    if (kind in KINDS and not MODEL.fullmatch(model)
            or kind == 'antigravity' and not AGY_MODEL_PATTERN.fullmatch(model)):
        raise ClientError('本机模型 ID 无效。')


def task_service(config, task):
    choice = config.get('tasks', {}).get(task, {})
    uid = choice.get('service') or config.get('primary')
    service = next((s for s in config.get('services', []) if s['id'] == uid), None)
    if not service:
        raise ClientError('请在 AI 服务中配置默认模型或指定任务服务。')
    model = choice.get('model') or service['model']
    if not model.isprintable() or len(model) > 256 or any(c.isspace() for c in model):
        raise ClientError('模型 ID 不能包含空白字符，最长 256 个字符。')
    validate_model(service, model)
    return dict(service, model=model)


def routes(config):
    if not config.get('primary'):
        return {}
    task_service(config, 'handout')
    return {task: task_service(config, task) for task in TASK_NAMES}


def available_models(draft, previous):
    from src.ai.desktop_api import model_catalog
    service = resolve_service(draft, previous)
    try:
        if service['kind'] in KINDS:
            from src.ai.cli_provider import catalog
            return catalog(service['kind'])['models']
        if service['kind'] == 'antigravity':
            from src.ai.agy_provider import available_models
            return available_models()
        return model_catalog(service)
    except Exception:
        raise ClientError('未能获取模型，请检查地址和密钥，或手动输入模型 ID。') from None

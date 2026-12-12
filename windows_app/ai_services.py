"""Desktop API profiles. Only the recognition worker activates routes."""
from windows_app.settings import ClientError

TASK_NAMES = {'summary': '摘要', 'review': '复核', 'revision': '修订', 'vision': '配图', 'transcript': '转录校对'}


def public_profiles(config):
    return {**config, 'services': [{k: v for k, v in s.items() if k != 'key'}
                                  for s in config.get('services', [])]}


def resolve_service(draft, previous):
    from src.ai.desktop_api import endpoint
    service = dict(draft)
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
    config = dict(draft, services=services)
    routes(config)
    return config


def routes(config):
    if not config.get('primary'):
        return {}
    services = {s['id']: s for s in config['services']}
    result = {}
    for task in TASK_NAMES:
        choice = config.get('tasks', {}).get(task, {})
        service = services.get(choice.get('service') or config['primary'])
        if not service:
            raise ClientError('请重新选择默认服务与各任务的服务。')
        model = choice.get('model') or service['model']
        if not model.isprintable() or len(model) > 256 or any(c.isspace() for c in model):
            raise ClientError('模型 ID 不能包含空白字符，最长 256 个字符。')
        result[task] = dict(service, model=model)
    return result


def available_models(draft, previous):
    from src.ai.desktop_api import models
    service = resolve_service(draft, previous)
    try:
        return models(service)
    except Exception:
        raise ClientError('未能获取模型，请检查地址和密钥，或手动输入模型 ID。') from None

"""Explicit per-task desktop routes. Never retry or switch hosts implicitly."""
import json
from types import SimpleNamespace
from urllib.parse import urlsplit

import requests

from src.ai.cli_provider import KINDS as CLI_KINDS

LOCAL_KINDS = (*CLI_KINDS, 'antigravity')
TASKS = ('summary', 'review', 'revision', 'vision', 'transcript')
_routes = {}


def endpoint(service):
    kind = service['kind']
    if kind not in ('openai', 'anthropic', 'deepseek'):
        raise ValueError('Unknown API protocol')
    if kind == 'deepseek' and service.get('effort') not in (None, 'off', 'low', 'high', 'max'):
        raise ValueError('Invalid DeepSeek effort')
    base = service['base'].strip().rstrip('/')
    url = urlsplit(base)
    local = url.hostname in ('localhost', '127.0.0.1', '::1')
    if (not url.hostname or url.username is not None or url.query or url.fragment
            or '\\' in base or any(c.isspace() for c in base)
            or not (url.scheme == 'https' or (url.scheme == 'http' and local))
            or kind == 'deepseek' and base != 'https://api.deepseek.com/v1'):
        raise ValueError('Invalid API base URL')
    if base.endswith(('/chat/completions', '/messages', '/responses', '/models')):
        raise ValueError('Expected API base, not request URL')
    if kind == 'anthropic' and not base.endswith('/v1'):
        base += '/v1'
    key = service['key'].strip()
    if not key or not key.isascii() or not key.isprintable():
        raise ValueError('Invalid API key')
    headers = ({'x-api-key': key, 'anthropic-version': '2023-06-01'} if kind == 'anthropic'
               else {'Authorization': 'Bearer ' + key})
    return base, headers


def request(service, path, *, body=None, timeout=20):
    base, headers = endpoint(service)
    # Avoid implicit .netrc credentials overriding a selected account.
    with requests.Session() as session:
        session.auth = lambda r: r
        response = session.request('GET' if body is None else 'POST', base + path, headers=headers,
                                   json=body, timeout=(8, timeout), allow_redirects=False)
        if response.status_code != 200:
            raise RuntimeError('HTTP ' + str(response.status_code))
        return response.json()


def valid_model_id(value):
    return (isinstance(value, str) and 1 <= len(value) <= 256 and value.isprintable()
            and not any(char.isspace() for char in value))


def validate_model_options(service):
    """Check a pending or active selection without credentials or routing side effects."""
    model = service.get('model')
    if not valid_model_id(model):
        raise ValueError('Invalid model')
    limit = service.get('maxTokens')
    if type(limit) is not int or not 256 <= limit <= 131072:
        raise ValueError('Invalid output limit')
    kind = service.get('kind')
    if kind in CLI_KINDS:
        from src.ai.cli_provider import MODEL, validate_effort
        validate_effort(kind, service.get('effort'))
        if not MODEL.fullmatch(model):
            raise ValueError('Invalid CLI model')
    elif kind == 'antigravity':
        from src.ai.agy_provider import AGY_MODEL_PATTERN
        if not AGY_MODEL_PATTERN.fullmatch(model):
            raise ValueError('Invalid Antigravity model')


def model_catalog(service):
    result = {}
    for row in request(service, '/models').get('data', []):
        if not isinstance(row, dict):
            continue
        ident = row.get('id')
        if not valid_model_id(ident):
            continue
        name = row.get('name') or row.get('display_name')
        title = name if isinstance(name, str) and 0 < len(name) <= 160 and name.isprintable() else ident
        size = row.get('context_window')
        if type(size) is int and size > 0:
            title += ' · ' + (f'{size // 1024}K' if size % 1024 == 0 else f'{size:,}') + ' 上下文'
        result[ident] = title
    if not result:
        raise ValueError('No model IDs')
    return dict(sorted(result.items())[:1000])


def models(service):
    return list(model_catalog(service))


def configure(raw):
    global _routes
    _routes = {}
    if not raw:
        return
    routes = json.loads(raw)
    if not isinstance(routes, dict) or set(routes) != set(TASKS):
        raise ValueError('Incomplete AI routes')
    for service in routes.values():
        validate_model_options(service)
        if service.get('kind') in LOCAL_KINDS:
            if service.get('key') or service.get('base'):
                raise ValueError('Unexpected credentials on local route')
        else:
            endpoint(service)
    _routes = routes


def route(task):
    if not _routes:
        return None
    service = _routes[task]
    return Client(service), service['model']


def route_snapshot(task):
    """Secret-free route description for dependency fingerprints and audits."""
    service = _routes.get(task)
    if not isinstance(service, dict):
        return None
    keep = ('kind', 'base', 'model', 'effort', 'maxTokens', 'completionTokens', 'jsonMode')
    return {key: service[key] for key in keep if key in service}


def anthropic_content(content):
    if isinstance(content, str):
        return content
    result = []
    for part in content:
        if part['type'] == 'text':
            result.append({'type': 'text', 'text': part['text']})
        elif part['type'] == 'image_url':
            media, sep, data = part['image_url']['url'].partition(';base64,')
            if not sep or media not in ('data:image/jpeg', 'data:image/png', 'data:image/webp', 'data:image/gif'):
                raise ValueError('Expected embedded image')
            result.append({'type': 'image', 'source': {'type': 'base64', 'media_type': media[5:], 'data': data}})
        else:
            raise ValueError('Unsupported content')
    return result


def _optional_token_count(value):
    return value if type(value) is int and value >= 0 else None


def _cache_usage(protocol, usage):
    if not isinstance(usage, dict):
        return None, None
    if protocol == 'deepseek':
        return (_optional_token_count(usage.get('prompt_cache_hit_tokens')),
                _optional_token_count(usage.get('prompt_cache_miss_tokens')))
    if protocol == 'openai':
        details = usage.get('prompt_tokens_details')
        hit = details.get('cached_tokens') if isinstance(details, dict) else None
        return _optional_token_count(hit), None
    if protocol == 'anthropic':
        return _optional_token_count(usage.get('cache_read_input_tokens')), None
    return None, None


class Client:
    """Subset used by the shared summary, image and editorial pipelines."""
    def __init__(self, service):
        self.service = service
        self.protocol = service['kind']
        self.chat = SimpleNamespace(completions=self)

    def with_options(self, *, max_retries):
        if max_retries != 0:
            raise ValueError('Implicit retries disabled')
        return self

    def create(self, *, model, messages, timeout=180, max_tokens=None, response_format=None,
               temperature=None, extra_body=None, reasoning_effort=None, include_reasoning=False):
        if self.protocol in CLI_KINDS:
            from src.ai.cli_provider import complete
            if self.service.get('key') or self.service.get('base') or model != self.service['model']:
                raise ValueError('CLI service mismatch')
            return complete(self.protocol, model, messages, timeout, response_format, self.service.get('effort'))
        if self.protocol == 'antigravity':
            from src.ai.agy_provider import AgyVisionClient, normalize_agy_model
            if model != self.service['model'] or normalize_agy_model(model) != model:
                raise ValueError('Antigravity model mismatch')
            return AgyVisionClient(model).chat.completions.create(
                model=model, messages=messages, timeout=timeout, response_format=response_format)
        limit = self.service['maxTokens']
        if max_tokens:
            limit = min(max_tokens, limit)
        body = {'model': model, 'messages': messages}
        if self.protocol == 'anthropic':
            system = '\n\n'.join(m['content'] for m in messages if m['role'] == 'system')
            if system:
                body['system'] = system
            body['messages'] = [{'role': m['role'], 'content': anthropic_content(m['content'])}
                                for m in messages if m['role'] != 'system']
            body['max_tokens'] = limit
            data = request(self.service, '/messages', body=body, timeout=timeout)
            content = ''.join(p['text'] for p in data['content'] if p['type'] == 'text')
            if data.get('stop_reason') == 'max_tokens':
                raise ValueError('AI output limit reached')
            finished = data.get('stop_reason') == 'end_turn'
            usage = data.get('usage') or {}
            counts = (usage.get('input_tokens'), usage.get('output_tokens'))
        else:
            if self.protocol == 'openai':
                # Some gateways reject DeepSeek's "original" image detail.
                body['messages'] = [dict(m, content=[
                    {'type': 'image_url', 'image_url': {'url': p['image_url']['url']}}
                    if p['type'] == 'image_url' else p for p in m['content']
                ]) if isinstance(m['content'], list) else m for m in messages]
            body['max_completion_tokens' if self.service.get('completionTokens') else 'max_tokens'] = limit
            if response_format and self.service.get('jsonMode', True):
                body['response_format'] = response_format
            if self.protocol == 'deepseek':
                body.update(extra_body or {})
                if temperature is not None:
                    body['temperature'] = temperature
                # A named profile overrides both fields together, including tasks
                # that normally disable thinking. Absent effort preserves task defaults.
                effort = self.service.get('effort')
                if effort is not None:
                    enabled = effort != 'off'
                    body['thinking'] = {'type': 'enabled' if enabled else 'disabled'}
                    body.pop('reasoning_effort', None)
                    reasoning_effort = effort if enabled else None
                if reasoning_effort:
                    body['reasoning_effort'] = reasoning_effort
            data = request(self.service, '/chat/completions', body=body, timeout=timeout)
            choice = data['choices'][0]
            if choice.get('finish_reason') == 'length':
                raise ValueError('AI output limit reached')
            content = choice['message']['content']
            finished = choice.get('finish_reason') == 'stop' and not choice['message'].get('refusal')
            usage = data.get('usage') or {}
            counts = (usage.get('prompt_tokens'), usage.get('completion_tokens'))
        if not finished or not isinstance(content, str) or not content.strip():
            raise ValueError('Incomplete AI response')
        if response_format:
            text = content.strip()
            if text.startswith('```') and text.endswith('```'):
                content = text.partition('\n')[2][:-3].strip()
        message = SimpleNamespace(content=content)
        if include_reasoning:
            if self.protocol == 'anthropic':
                message.reasoning_content = '\n'.join(
                    p['thinking'] for p in data['content']
                    if p.get('type') == 'thinking' and isinstance(p.get('thinking'), str))
            else:
                message.reasoning_content = choice['message'].get('reasoning_content')
        choice = SimpleNamespace(message=message, finish_reason='stop')
        hits, misses = _cache_usage(self.protocol, usage)
        return SimpleNamespace(choices=[choice], usage=SimpleNamespace(
            prompt_tokens=counts[0], completion_tokens=counts[1],
            prompt_cache_hit_tokens=hits, prompt_cache_miss_tokens=misses))

"""Keep the selected CLI id when running against an older project engine."""
from pathlib import Path
import importlib.util
import json
import os
import re
import runpy
import sys

MODEL_ID = re.compile(r'[a-z0-9][a-z0-9._-]{0,95}')


def require_model(provider, model):
    if not MODEL_ID.fullmatch(model):
        raise ValueError('Invalid Antigravity model id')
    # Older engines silently map newly listed ids to Neon. Extend only this
    # process's legacy registry for the selected id, never the installed files.
    if provider.normalize_agy_model(model) != model:
        pattern = provider.AGY_MODEL_PATTERN.pattern
        provider.AGY_MODEL_PATTERN = re.compile(f'(?:{pattern})|{re.escape(model)}')
    if provider.normalize_agy_model(model) != model:
        raise ValueError('Incompatible Antigravity engine')


def needs_adapter(service):
    kind = service.get('kind')
    return kind in ('antigravity', 'claude', 'codex') or (kind == 'deepseek' and service.get('effort') is not None)


def adapter_kinds(routes):
    return {s['kind'] for s in json.loads(routes or '{}').values() if needs_adapter(s)}


def prepare_routes(*extra_modules):
    """Use the app's routing adapters even when a project pins an older engine."""
    import src.ai
    folder = Path(__file__).resolve().parents[1] / 'engine/source/src/ai'
    if not folder.is_dir():
        folder = Path(__file__).resolve().parents[2] / 'src/ai'
    for name in ('agy_provider', 'cli_provider', 'desktop_api', *extra_modules):
        spec = importlib.util.spec_from_file_location('src.ai.' + name, folder / (name + '.py'))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        sys.modules[spec.name] = module
        setattr(src.ai, name, module)


if __name__ == '__main__':
    model, flag, module = sys.argv[1:4]
    if (flag, module) != ('-m', 'scripts.local_history_refresh'):
        raise SystemExit(2)
    sys.path[0] = str(Path.cwd())
    if model == '--routes':
        if not adapter_kinds(os.environ.get('ICOURSE_AI_ROUTES')):
            raise SystemExit('Missing task model assignments')
        prepare_routes()
    else:
        from src.ai import agy_provider
        require_model(agy_provider, model)
    sys.argv = [module, *sys.argv[4:]]
    runpy.run_module(module, run_name='__main__', alter_sys=True)

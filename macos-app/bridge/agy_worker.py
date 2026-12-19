"""Keep the selected CLI id when running against an older project engine."""
from pathlib import Path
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


if __name__ == '__main__':
    model, flag, module = sys.argv[1:4]
    if (flag, module) != ('-m', 'scripts.local_history_refresh'):
        raise SystemExit(2)
    sys.path[0] = str(Path.cwd())
    from src.ai import agy_provider
    require_model(agy_provider, model)
    sys.argv = [module, *sys.argv[4:]]
    runpy.run_module(module, run_name='__main__', alter_sys=True)

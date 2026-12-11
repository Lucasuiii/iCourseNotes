"""Authenticated stage files and GitHub artifact transport."""
from pathlib import Path
import json
import os
import re
import subprocess

from scripts import sharded_qwen_pilot as shards


_POOL_RUNS = set()


def is_pool_run(run):
    return str(run) in _POOL_RUNS


def root():
    return shards.root()


def out(name):
    directory = root()/'out'
    directory.mkdir(mode=0o700, exist_ok=True)
    return directory/name


def decode(path, role):
    return shards.unseal(Path(path), role, slot=0 if role == 'queue' else None)


def encode(files, role, path):
    shards.seal(files, role, Path(path), slot=0 if role == 'queue' else None)
    if role == 'prepared' and os.environ.get('POOL_ARTIFACTS') == 'true':
        spec = json.loads(files['specification.json'])
        thin = {'mode': spec['mode'], 'plan': spec.get('plan', {})}
        shards.seal({'specification.json': shards.encoded(thin)}, 'worker-plan', out('worker-plan.enc'))
        # Workers need original blocks, not another whole audio/database/PPT copy.
        worker_files = {n: b for n, b in files.items()
                        if n == 'specification.json' or re.fullmatch(r'chunk-[0-9]+\.flac|completed-[0-9]+\.json', n)}
        shards.seal(worker_files, 'prepared', out('worker-input')/'prepared.enc')


def artifact(name, target, *, run=None, required=False, _direct=False):
    """API failure or expiry is not equivalent to a confirmed absent checkpoint."""
    run = run or os.environ['GITHUB_RUN_ID']
    repo = os.environ['GITHUB_REPOSITORY']
    from scripts.coordination_transport import read_json as coordination_json
    pages = coordination_json(lambda: subprocess.check_output(['gh', 'api', '--paginate', '--slurp',
        f'repos/{repo}/actions/runs/{run}/artifacts?per_page=100'], stderr=subprocess.PIPE, timeout=120))
    if any(a['name'] == 'qwen-production-pool-audit' for page in pages for a in page['artifacts']):
        _POOL_RUNS.add(str(run))
    found = [a for page in pages for a in page['artifacts'] if a['name'] == name]
    if not found:
        pooled = os.environ.get('POOL_ARTIFACTS') == 'true' or any(a['name'] == 'qwen-production-pool-audit'
                            for page in pages for a in page['artifacts'])
        if pooled and not _direct and name not in ('qwen-production-queue', 'qwen-production-pool-audit'):
            from scripts.production_pool import artifact_runs
            for source in artifact_runs(str(run), name, allow_legacy=str(run) != os.environ['GITHUB_RUN_ID'] and str(run) not in _POOL_RUNS):
                if artifact(name, target, run=source, _direct=True): return True
        if required: raise ValueError('Required recovery artifact is absent')
        return False
    if len(found) != 1 or found[0]['expired']:
        raise ValueError('Recovery artifact is expired or ambiguous')
    shards.command(['gh', 'run', 'download', run, '--repo', repo, '--name', name, '--dir', str(target)])
    return True


def write_outputs(**values):
    shards.outputs(**values)


def read_preparation():
    return decode(root() / 'inbox' / 'prepared.enc', 'prepared')

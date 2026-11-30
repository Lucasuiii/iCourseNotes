"""Reclaim expired Git refs used by the cloud recognition controller."""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlencode

from cryptography.exceptions import InvalidTag

from scripts import production_pool as pool
from scripts.coordination_transport import CoordinationError, read_json
from scripts.history_refresh import WORKFLOW as HISTORY_WORKFLOW
from scripts.production_db import auth_env, command, read_command
from scripts.sharded_qwen_pilot import key


# Match the lifetime of ordinary stage checkpoints. Historical approvals have
# their own expiry and still need the preview's journal while they are live.
RETENTION = timedelta(days=7)
REF = re.compile(r'refs/heads/codex/(?:runner-(?:pool|source)-([0-9]+)|asr-queue-([0-9]+)-[0-9]+)')


def group_refs(output):
    groups = defaultdict(dict)
    for line in output.splitlines():
        sha, ref = line.split()
        match = REF.fullmatch(ref)
        if match:
            groups[match[1] or match[2]][ref] = sha
    return groups


def finished_before(run, cutoff):
    return (run['status'] == 'completed' and run.get('conclusion') in pool.TERMINAL
            and datetime.fromisoformat(run['updated_at']) <= cutoff)


def children_are_expired(state, children, cutoff):
    prefix = f"icourse-stage-{state['run_id']}-"
    titles = {child['display_title']: child for child in children}
    if len(titles) != len(children):
        return False
    for ticket in state['tickets']:
        child = titles.pop(prefix + ticket['nonce'], None)
        if child is None:
            if ticket.get('run'):
                return False
            # An unacknowledged dispatch with no child after the retention
            # window is expired, as in the controller's owner handoff.
            continue
        if (ticket.get('run') and str(child['id']) != str(ticket['run'])
                or 'dispatch_rejected_http' in ticket
                or child['head_sha'] != state['sha']
                or not finished_before(child, cutoff)):
            return False
    return not titles


def read_children(repo, branch):
    query = urlencode({'branch': branch, 'event': 'workflow_dispatch', 'per_page': 100})
    endpoint = f'{repo}/actions/workflows/{pool.WORKFLOW}/runs?{query}'
    pages = read_json(lambda: subprocess.check_output(
        ['gh', 'api', '--paginate', '--slurp', endpoint], stderr=subprocess.PIPE, timeout=120))
    children = [child for page in pages for child in page['workflow_runs']]
    if not pages or any(page['total_count'] != len(children) for page in pages):
        raise ValueError('Incomplete child run listing')
    return children


def owner_run(owner):
    _, state = owner.read()
    if (not isinstance(state, dict) or set(state) != {'schema', 'run_id'} or state['schema'] != 1
            or not re.fullmatch(r'[0-9]+', state['run_id'])):
        raise ValueError('Runner-pool owner missing or unreadable')
    return state['run_id']


def has_open_history_review(repo, run_id):
    name = 'icourse-history-review'
    result = pool.api(f'{repo}/actions/runs/{run_id}/artifacts?name={name}&per_page=100')
    artifacts = result['artifacts']
    if result['total_count'] != len(artifacts):
        raise ValueError('Incomplete historical approval listing')
    return any(a['name'] == name and not a['expired'] for a in artifacts)


def inspect_group(run_id, refs, repo, encryption_key, cutoff):
    journal = f'refs/heads/codex/runner-pool-{run_id}'
    if journal not in refs:
        return 'missing controller journal'
    parent = pool.api(f'{repo}/actions/runs/{run_id}', allow_404=True)
    if parent is None:
        return 'parent run unavailable'
    if str(parent['id']) != run_id or not finished_before(parent, cutoff):
        return 'parent run active or within retention'
    if parent['path'].split('@')[0] == HISTORY_WORKFLOW and has_open_history_review(repo, run_id):
        return 'historical approval still available'
    with closing(pool.PoolStore(run_id, encryption_key)) as store:
        revision, state = pool.read_state(store)
    if revision != refs[journal] or state['run_id'] != run_id or state['sha'] != parent['head_sha']:
        return 'controller journal changed or mismatched'
    branch = f'codex/runner-source-{run_id}'
    if refs.get(f'refs/heads/{branch}', state['sha']) != state['sha']:
        return 'source ref mismatched'
    if not children_are_expired(state, read_children(repo, branch), cutoff):
        return 'child run active, recent, or unresolved'
    return None


def delete_refs(remote, env, refs):
    leases = [f'--force-with-lease={ref}:{sha}' for ref, sha in refs.items()]
    deletes = [f':{ref}' for ref in refs]
    command(['git', 'push', '--atomic', *leases, remote, *deletes], env=env)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Delete eligible refs instead of listing them')
    args = parser.parse_args()
    repository = os.environ['GITHUB_REPOSITORY']
    repo = f'repos/{repository}'
    remote = f'https://github.com/{repository}.git'
    env = auth_env()
    cutoff = datetime.now(timezone.utc) - RETENTION
    output = read_command(['git', 'ls-remote', '--heads', remote, 'refs/heads/codex/runner-*',
                           'refs/heads/codex/asr-queue-*'], env=env).decode()
    groups = group_refs(output)
    if not groups:
        print('No run-specific coordination refs found.', flush=True)
        return
    encryption_key = key()
    candidates = {}
    incomplete = False
    with closing(pool.OwnerStore(encryption_key)) as owner:
        protected = owner_run(owner)
        for run_id, refs in sorted(groups.items()):
            if run_id == protected:
                print(f'Keep {run_id}: current runner-pool owner', flush=True)
                continue
            try:
                reason = inspect_group(run_id, refs, repo, encryption_key, cutoff)
            except (CoordinationError, InvalidTag, subprocess.SubprocessError, KeyError, ValueError) as error:
                reason = f'verification incomplete ({type(error).__name__})'
                incomplete = True
            if reason:
                print(f'Keep {run_id}: {reason}', flush=True)
                continue
            candidates.update(refs)
            print(f'Eligible {run_id}: {len(refs)} refs', flush=True)
        if args.apply and candidates:
            if owner_run(owner) != protected:
                raise ValueError('Runner-pool owner changed during cleanup')
            delete_refs(remote, env, candidates)
    verb = 'Deleted' if args.apply else 'Would delete'
    result = f'{verb} {len(candidates)} refs; {sum(map(len, groups.values())) - len(candidates)} retained.'
    print(result, flush=True)
    if summary := os.environ.get('GITHUB_STEP_SUMMARY'):
        with Path(summary).open('a') as output:
            output.write(result + '\n')
    if incomplete:
        raise SystemExit('Some groups could not be verified; their refs were retained.')


if __name__ == '__main__':
    main()

"""Formal recognition stage for the production pipeline."""
from __future__ import annotations
import json
import os
import shutil

from scripts import sharded_qwen_pilot as shards
from scripts.production import artifacts
from src.pipeline import qwen_plan


def shared_local_checkpoints(plan):
    """Read every prior worker before any replacement worker may claim blocks."""
    saved = {}
    for worker_id in range(len(plan['shards'])):
        destination = artifacts.root()/'shared-recovery'/str(worker_id)
        if artifacts.artifact(f'qwen-production-shared-{plan["course_slot"]}-{worker_id}',
                    destination, run=str(plan['run_id'])):
            with shards.environment({'GITHUB_RUN_ID': str(plan['run_id']),
                                     'COURSE_SLOT': str(plan['course_slot'])}):
                local = json.loads(artifacts.decode(destination/'shared-local.enc', f'shared-local-{worker_id}')['local.json'])
            if local['plan_hash'] != qwen_plan.fingerprint(plan) or local['worker_id'] != worker_id:
                raise ValueError('Dynamic local checkpoint belongs to another input')
            saved[worker_id] = local['chunks']
    return saved


def shared_results(plan, *, require_complete=True):
    """Read-only complete original blocks for gather and private export."""
    from scripts.shared_asr_worker import store_for
    from src.pipeline.asr_queue import SharedQueue
    store = store_for(plan)
    try:
        return SharedQueue(plan, store).results(require_complete=require_complete)
    finally:
        store.close()


def worker():
    files = artifacts.read_preparation(); spec = json.loads(files['specification.json'])
    if int(os.environ['SHARD_ID']) == -1:
        if spec['mode'] == 'failed': raise ValueError('Preparation failed')
        return
    plan = spec['plan']; qwen_plan.validate_plan(plan)
    if plan.get('execution') == 'shared_queue':
        from scripts.shared_asr_worker import run_worker, store_for
        from src.pipeline.asr_queue import SharedQueue
        worker_id = int(os.environ['SHARD_ID'])
        attempt = int(os.environ.get('GITHUB_RUN_ATTEMPT', '1'))
        previous = shared_local_checkpoints(plan) if attempt > 1 else {}
        store = store_for(plan)
        try:
            SharedQueue(plan, store).restore_rows([row for rows in previous.values() for row in rows], attempt)
            report = run_worker(plan, files, store, worker_id, attempt,
                                previous_rows=previous.get(worker_id, []))
        finally:
            store.close()
        artifacts.out('worker-audit.json').write_bytes(shards.encoded(report))
        return
    shard_id = int(os.environ['SHARD_ID'])
    assigned = plan['shards'][shard_id]['chunk_ids']
    audio = {'manifest.json': shards.encoded(plan)}
    audio.update({f'chunk-{i}.flac': files[f'chunk-{i}.flac'] for i in assigned})
    if f'completed-{shard_id}.json' in files:
        audio['completed.json'] = files[f'completed-{shard_id}.json']
    artifacts.encode(audio, f'input-{shard_id}', artifacts.root()/'inbox'/f'shard-{shard_id}.enc')
    if artifacts.artifact(f'qwen-production-asr-{os.environ["COURSE_SLOT"]}-{shard_id}', artifacts.root()/'previous'):
        shutil.copyfile(artifacts.root()/'previous'/'worker-result.enc', artifacts.out('worker-result.enc'))
    shards.worker()

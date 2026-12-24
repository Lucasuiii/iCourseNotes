"""Seed a synthetic encrypted workspace and verify isolated bundled Python RPC.

Intended to run using the *installed* isolated Python runtime with Runner Python
removed from PATH so any fallback to host Python fails immediately.
"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys


def main() -> int:
    if len(sys.argv) != 4:
        print('usage: smoke_verify.py <workspace> <bundle_root> <python_exe>', file=sys.stderr)
        return 2

    ws = Path(sys.argv[1]).resolve()
    bundle = Path(sys.argv[2]).resolve()
    py = str(Path(sys.argv[3]).resolve())

    if not Path(sys.executable).resolve().is_relative_to(bundle):
        raise SystemExit(f'Wrong Python executable (expected inside {bundle}): {sys.executable}')

    # Seed synthetic local note encrypted via the real windows_app Store + Settings.
    from scripts.local_history.storage import Store
    from windows_app.settings import Settings

    work = Settings(ws)
    key = work.load()['local_key']

    note_store = Store(ws / 'jobs' / '2026122401', key)
    note_store.save('note.enc', {
        'id': 'local:2026122401',
        'course_id': '101',
        'course_title': '数据结构',
        'term_label': '2026-2027 秋季学期',
        'title': '第 08 讲 最大流与最小割',
        'date': '2026-12-24',
        'source': 'local',
        'publishable': True,
        'summary': '## 最大流最小割定理\n\n网络最大流等于最小割容量。',
        'transcript': '合成转录文本',
        'figures': {'figures': []},
        'summary_model': 'synthetic-test',
    })
    queue_store = Store(ws / 'queue', key)
    queue_store.save('queue.enc', {
        'paused': False,
        'jobs': [{
            'id': '2026122401',
            'kind': 'file',
            'title': '第 08 讲 最大流与最小割',
            'course_title': '数据结构',
            'date': '2026-12-24',
            'status': 'awaiting_content_review',
        }],
    })

    # Save a remote AI service key to verify has_key parity across save / get / doctor.
    reqs = [
        {'jsonrpc': '2.0', 'id': 1, 'method': 'rpc.ping'},
        {'jsonrpc': '2.0', 'id': 2, 'method': 'rpc.info'},
        {'jsonrpc': '2.0', 'id': 3, 'method': 'settings.save', 'params': {'payload': {'ai_profiles': {
            'primary': 's-ds',
            'services': [{
                'id': 's-ds',
                'name': 'DeepSeek',
                'kind': 'deepseek',
                'base': 'https://api.deepseek.com/v1',
                'model': 'deepseek-reasoner',
                'effort': 'high',
                'maxTokens': 8192,
                'key': 'sk-ci-dummy-key',
            }],
            'tasks': {'handout': {'service': 's-ds', 'model': 'deepseek-chat'}},
        }}}},
        {'jsonrpc': '2.0', 'id': 4, 'method': 'settings.get'},
        {'jsonrpc': '2.0', 'id': 5, 'method': 'env.doctor'},
        {'jsonrpc': '2.0', 'id': 6, 'method': 'notes.list'},
        {'jsonrpc': '2.0', 'id': 7, 'method': 'notes.read', 'params': {'note_id': 'local:2026122401'}},
        {'jsonrpc': '2.0', 'id': 8, 'method': 'rpc.shutdown'},
    ]
    proc = subprocess.run(
        [py, '-m', 'windows_app.rpc', '--workspace', str(ws)],
        cwd=str(bundle),
        input='\n'.join(json.dumps(r, ensure_ascii=False) for r in reqs) + '\n',
        text=True,
        encoding='utf-8',
        capture_output=True,
        timeout=90,
    )
    if proc.returncode != 0:
        raise SystemExit(f'RPC failed: rc={proc.returncode} stderr={proc.stderr}')

    res: dict[int, dict] = {}
    for line in proc.stdout.splitlines():
        if line.strip():
            obj = json.loads(line)
            if isinstance(obj.get('id'), int):
                res[obj['id']] = obj

    for i in range(1, 9):
        if i not in res or 'result' not in res[i]:
            raise SystemExit(f'RPC req {i} failed: {res.get(i)}')

    for label, rid in (('save', 3), ('get', 4), ('doctor', 5)):
        svc = res[rid]['result']['ai']['services'][0]
        if svc.get('has_key') is not True:
            raise SystemExit(f'{label} has_key mismatch: {svc}')
        if 'key' in svc or 'sk-ci-dummy-key' in json.dumps(res[rid]):
            raise SystemExit(f'{label} leaked secret key')

    if res[6]['result'][0]['id'] != 'local:2026122401':
        raise SystemExit(f"Unexpected notes.list result: {res[6]['result']}")
    if '最大流最小割定理' not in res[7]['result'].get('summary', ''):
        raise SystemExit(f"Unexpected notes.read summary: {res[7]['result']}")

    print('ISOLATED_RPC_OK', json.dumps({'notes': len(res[6]['result']), 'rpc_python': res[2]['result']['python']}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

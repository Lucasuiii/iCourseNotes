"""Read-only GitHub Actions state for the desktop attention list."""
from datetime import datetime
import json
import subprocess
import time

from windows_app.settings import DEFAULT_REPOSITORY


def _read(path):
    reply = subprocess.run(['gh', 'api', path], capture_output=True, check=True, timeout=20)
    return json.loads(reply.stdout)


def cloud_items(settings):
    values = settings['values']
    repo = values.get('GITHUB_REPOSITORY', DEFAULT_REPOSITORY)
    root = f'repos/{repo}/actions'
    runs = _read(root+'/workflows/check.yml/runs?per_page=10').get('workflow_runs', [])
    if runs and runs[0]['status'] != 'completed':
        return []
    latest = next((run for run in runs if run['status'] == 'completed' and run['conclusion'] != 'cancelled'), None)
    if not latest:
        return [{'id': 'cloud:no-run', 'kind': 'sync', 'title': '待核对云端每日检查', 'detail': '近期没有完成的每日检查。'}]
    run_id = int(latest['id'])
    updated = datetime.fromisoformat(latest['updated_at'].replace('Z', '+00:00')).timestamp()
    title = '云端每日检查异常'
    if latest['conclusion'] == 'success':
        if time.time()-updated <= 26*3600:
            return []
        detail = '距离最近一次成功运行已超过 26 小时。'
        state = 'stale'
    else:
        jobs = _read(f'{root}/runs/{run_id}/jobs?per_page=30').get('jobs', [])
        succeeded = {job['name'].split(' / ')[-1] for job in jobs if job['conclusion'] == 'success'}
        if {'plan', 'finalize'} <= succeeded:
            title, detail, state = '云端部分课次未完成', '查看本次运行中需要处理的课次。', 'partial'
        else:
            detail, state = '查看本次运行的失败阶段。', 'failed'
    return [{'id': f'cloud:{run_id}:{state}', 'kind': 'sync', 'title': title, 'detail': detail,
             'url': f'https://github.com/{repo}/actions/runs/{run_id}'}]

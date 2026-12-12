"""GitHub Actions cloud schedule health checks for the macOS app."""
from datetime import datetime
import json
import time
from pathlib import Path
import shutil
import subprocess
import urllib.request

from bridge_runtime import Refused, Workspace

CLOUD_WORKFLOW = 'check.yml'
CLOUD_STALE_SECONDS = 26 * 3600  # A daily schedule that has not succeeded for longer is silently broken.


def cmd_profile(b: Workspace, args):
    """Use the active CLI identity, never the repository owner or a public fallback."""
    result = subprocess.run(
        ['gh', 'api', '--hostname', 'github.com', 'user', '--jq', '{login, name, id}'],
        capture_output=True, text=True, timeout=6, stdin=subprocess.DEVNULL,
    )
    if result.returncode:
        raise Refused('GitHub 账号不可用')
    user = json.loads(result.stdout)
    b.out({'ok': True, 'login': user['login'], 'name': user.get('name'), 'id': user['id']})


def github_get(path):
    """Read-only GitHub API through the logged-in gh CLI; the public API without it."""
    gh = shutil.which('gh') or next((p for p in ('/opt/homebrew/bin/gh', '/usr/local/bin/gh') if Path(p).exists()), None)
    if gh:
        r = subprocess.run([gh, 'api', path], capture_output=True, text=True, timeout=30)
        if r.returncode == 0:
            return json.loads(r.stdout)
    request = urllib.request.Request('https://api.github.com/' + path, headers={'Accept': 'application/vnd.github+json'})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read())


def iso_time(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp() if value else None


def cloud_health(runs, now):
    """runs: newest first. Returns (health, consecutive_failures, last_success_at).

    A run whose planning and finalization succeeded but where some lecture failed is
    "partial": the others were published and mailed, so it neither counts as a failure
    streak nor makes the schedule look stale.
    """
    finished = [r for r in runs if r['status'] == 'completed' and r.get('conclusion') != 'cancelled']
    worked = lambda r: r.get('conclusion') == 'success' or r.get('partial') is True
    failures = 0
    for r in finished:
        if worked(r):
            break
        failures += 1
    last_success = next((r['updated'] for r in finished if worked(r)), None)
    if runs and runs[0]['status'] != 'completed':
        health = 'running'
    elif finished and not worked(finished[0]):
        health = 'failing'
    elif last_success is None or now - last_success > CLOUD_STALE_SECONDS:
        health = 'stale'
    elif finished and finished[0].get('partial') is True:
        health = 'partial'
    else:
        health = 'ok'
    return health, failures, last_success


def cmd_cloud(b: Workspace, args):
    """Daily cloud check status: run states only, no logs or private data."""
    now = time.time()
    try:
        data = github_get(f'repos/{b.CLOUD_REPOSITORY}/actions/workflows/{CLOUD_WORKFLOW}/runs?per_page=10')
    except Exception as e:
        raise b.Refused('无法读取云端运行状态（' + type(e).__name__ + '）')
    runs = []
    for r in data.get('workflow_runs', [])[:10]:
        runs.append({'id': r['id'], 'status': b.safe_code(r.get('status')), 'conclusion': b.safe_code(r.get('conclusion')),
                     'event': b.safe_code(r.get('event')), 'created': iso_time(r.get('created_at')),
                     'updated': iso_time(r.get('updated_at')), 'url': r.get('html_url')})
    for run in runs:
        if run['status'] != 'completed' or run['conclusion'] == 'success':
            continue
        try:
            jobs = github_get(f'repos/{b.CLOUD_REPOSITORY}/actions/runs/{run["id"]}/jobs?per_page=30').get('jobs', [])
        except Exception:
            run['failed_jobs'] = []
            break  # Leave older runs unclassified rather than spending more requests.
        name = lambda j: str(j.get('name', '')).split(' / ')[-1]
        ok = {name(j) for j in jobs if j.get('conclusion') == 'success'}
        run['failed_jobs'] = [name(j)[:40] for j in jobs if j.get('conclusion') in ('failure', 'timed_out')]
        run['partial'] = {'plan', 'finalize'} <= ok and bool(run['failed_jobs'])
        if run['partial'] is False and run is not runs[0]:
            break  # The streak is known once a full failure past the newest run is found.
    health, failures, last_success = cloud_health(runs, now)
    latest = runs[0] if runs else None
    b.out({'ok': True, 'checked_at': now, 'health': health, 'consecutive_failures': failures,
           'last_success_at': last_success, 'latest': latest, 'runs': runs})

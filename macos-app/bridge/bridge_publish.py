"""Approval, single/batch publication, remote comparison, and keep-remote actions."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

import bridge_notes
from bridge_runtime import Workspace, render_template


def cmd_approve(b: Workspace, args):
    """Local review decision only; nothing leaves this Mac until `push`."""
    control = b.lecture_control(args.control)
    from bridge_review import editing
    with editing(control):
        _approve_locked(b, args, control)


def _approve_locked(b, args, control):
    if not (control / 'app_publish.py').exists():
        raise b.Refused('该课次不是由本地应用启动，请沿用原有交付流程')
    note = bridge_notes.local_note(b, control)
    if not note['publishable']:
        raise b.Refused(note.get('publish_block_reason') or '当前不可审核通过')
    if getattr(args, 'version', None) and (note['approved'] or note.get('publication')
                                         or args.version != note.get('review_version')):
        raise b.Refused('笔记或审核状态已变化，请刷新')
    if args.summary_sha256 != note.get('summary_sha256'):
        raise b.Refused('内容已变化，请重新阅读后再审核')
    checks = [c for c in json.loads(args.checks or '[]') if isinstance(c, str) and c.strip()]
    if not getattr(args, 'confirm', False) and len(checks) < 4:
        raise b.Refused('请确认已阅读并通过审核')
    if getattr(args, 'confirm', False):
        checks = ['用户已阅读并确认这份笔记可发布']
    b.write_json(control / 'app-approval.json', {
        'summary_sha256': args.summary_sha256,
        'checks': checks,
        'notes': (args.notes or '')[:2000],
        'approval_mode': 'single_confirmation' if getattr(args, 'confirm', False) else 'checklist',
        'approved_at': time.time(),
    })
    b.out({'ok': True, 'approved': True})


def cmd_unapprove(b: Workspace, args):
    control = b.lecture_control(args.control)
    if (control / 'app-publication-started.json').exists() or (control / 'app-publication-request.json').exists():
        raise b.Refused('已经开始推送，不能撤回审核')
    (control / 'app-approval.json').unlink(missing_ok=True)
    b.out({'ok': True, 'approved': False})


def reset_failed_attempt(b: Workspace, control):
    """A failed push that never reached GitHub (no notes journal) may be retried once the user
    has chosen again; earlier attempt files are archived, never deleted."""
    status = bridge_notes.publication_status(b, control)
    if (status.get('status') != 'failed' or (control / 'notes-publication.json').exists()
            or status.get('mail_reserved') or b.pid_alive(status.get('pid'), 'app_publish.py')):
        raise b.Refused('已经开始或完成推送，不会重复推送')
    n = 1
    while (control / f'app-attempt-{n}').exists():
        n += 1
    archive = control / f'app-attempt-{n}'
    archive.mkdir(mode=0o700)
    for name in ('app-publication-started.json', 'app-publication-request.json', 'app-publication-status.json',
                 'app-publication-launch.json', 'editorial-approval.json'):
        if (control / name).exists():
            (control / name).rename(archive / name)
    st = b.read_json(control / 'execution-status.json') or {}
    st.update(status='awaiting_content_review', phase='independent_review', error_type=None, updated=time.time())
    b.write_json(control / 'execution-status.json', st)


def cmd_push(b: Workspace, args):
    control = b.lecture_control(args.control)
    with (control / 'app-push.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise b.Refused('这堂课正在准备推送，请稍候') from None
        return push_lecture(b, args, control)


def install_publisher(b: Workspace, control):
    # Only publication code is upgraded. Frozen ASR/source/checkpoints stay bound to their original run.
    previous = control / 'publisher-history'
    files = b.read_json(control / 'control-files.json') or {}
    for name in ('app_publish.py', 'publication_support.py'):
        text = render_template((b.TEMPLATES / name).read_text(), b.read_json(control / 'selection.json'), control.name)
        compile(text, str(control / name), 'exec')
        target = control / name
        if target.exists() and target.read_text() != text:
            previous.mkdir(exist_ok=True, mode=0o700)
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
            shutil.copyfile(target, previous / (name + '.' + digest))
        target.write_text(text)
        files[name] = hashlib.sha256(text.encode()).hexdigest()
    b.write_json(control / 'control-files.json', files)


def push_lecture(b: Workspace, args, control):
    if not (control / 'app_publish.py').exists():
        raise b.Refused('该课次不是由本地应用启动，缺少应用发布脚本')
    if (not args.dry_run and ((control / 'app-publication-started.json').exists()
                              or (control / 'app-publication-request.json').exists())):
        reset_failed_attempt(b, control)
    if not args.dry_run:
        sel = b.read_json(control / 'selection.json')
        _, remote = bridge_notes.remote_lecture(b, sel['course_id'], sel['sub_id'])
        if remote and remote['has_summary'] and remote['summary_sha256'] != args.overwrite_remote:
            b.out({'ok': False, 'conflict': True, 'message': '云端已经有这堂课的笔记，请先选择保留云端或用本机覆盖'})
            return
    approval = b.read_json(control / 'app-approval.json')
    note = bridge_notes.local_note(b, control)
    if getattr(args, 'expected_summary', None) and note.get('summary_sha256') != args.expected_summary:
        raise b.Refused('批量确认后内容已变化，请重新审核')
    if not note['publishable']:
        raise b.Refused(note.get('publish_block_reason') or '当前不可推送')
    if args.dry_run and not approval:
        approval = {'summary_sha256': note.get('summary_sha256'), 'checks': [], 'notes': ''}
    if not approval:
        raise b.Refused('请先在笔记中审核通过')
    if approval['summary_sha256'] != note.get('summary_sha256'):
        raise b.Refused('审核后内容已变化，请重新审核')
    request = dict(approval, email=bool(args.email), dry_run=bool(args.dry_run), requested=time.time())
    if args.overwrite_remote:
        if not re.fullmatch(r'[0-9a-f]{64}', args.overwrite_remote):
            raise b.Refused('覆盖确认无效')
        request['overwrite_remote_sha256'] = args.overwrite_remote
    name = 'app-dry-run-request.json' if args.dry_run else 'app-publication-request.json'
    if not args.dry_run and (control / name).exists():
        raise b.Refused('已经提交过推送请求，不会重复推送')
    install_publisher(b, control)
    b.write_json(control / name, request)
    cmd = [str(b.PY), str(control / 'app_publish.py'), '--request', name]
    publisher_env = dict(b.ENV, ICOURSE_APP_BRIDGE=str(b.HERE / 'app_bridge.py'))
    if args.dry_run:
        p = subprocess.run(cmd, cwd=b.BASE, env=publisher_env, capture_output=True, timeout=900)
        result = b.read_json(control / 'app-dry-run-result.json') or {'status': 'failed', 'error_type': 'DryRunNoResult'}
        b.out({'ok': p.returncode == 0, 'dry_run': True, 'result': result})
        return
    b.write_json(control / 'app-publication-status.json', {'status': 'queued', 'updated': time.time()})
    with (control / 'app-publication-private.log').open('ab') as log:
        try:
            child = subprocess.Popen(cmd, cwd=b.BASE, env=publisher_env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        except OSError:
            b.write_json(control / 'app-publication-status.json', {'status': 'failed', 'error_type': 'PublisherLaunchFailed', 'updated': time.time()})
            raise
    b.write_json(control / 'app-publication-launch.json', {'pid': child.pid, 'started': time.time()})
    b.out({'ok': True, 'started': True, 'pid': child.pid})


def batch_state(b: Workspace):
    state = b.read_json(b.STATE / 'push-batch.json')
    if state and state.get('status') == 'running' and not b.pid_alive(state.get('pid'), 'app_push_queue.py'):
        state = dict(state, status='interrupted', error_type='BatchWorkerExited')
    return state


def cmd_push_batch_status(b: Workspace, args):
    b.out({'ok': True, 'batch': batch_state(b), 'local': bridge_notes.local_lectures(b)})


def cmd_push_many(b: Workspace, args):
    b.STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (b.STATE / 'push-batch.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (batch_state(b) or {}).get('status') == 'running':
            raise b.Refused('上一批仍在推送，请等待完成')
        items = json.loads(args.items)
        if not isinstance(items, list) or not items:
            raise b.Refused('请选择要推送的课次')
        prepared = []
        seen = set()
        for item in items:
            control = b.lecture_control(item['control'])
            note = bridge_notes.local_note(b, control)
            approval = b.read_json(control / 'app-approval.json') or {}
            publication = bridge_notes.publication_status(b, control)
            retryable = (publication.get('status') == 'failed' and not (control / 'notes-publication.json').exists()
                         and not publication.get('mail_reserved') and not b.pid_alive(publication.get('pid'), 'app_publish.py'))
            if not note.get('publishable') and not retryable:
                raise b.Refused('所选课次已开始推送或需要核查，请刷新列表')
            if not note.get('approved') or approval.get('summary_sha256') != item.get('summary_sha256'):
                raise b.Refused('审核内容已变化，请重新审核后选择')
            if note['sub_id'] in seen:
                raise b.Refused('同一课次不能在一批里重复推送')
            seen.add(note['sub_id'])
            overwrite = item.get('overwrite_remote_sha256')
            if overwrite and not re.fullmatch(r'[0-9a-f]{64}', overwrite):
                raise b.Refused('云端覆盖确认无效')
            prepared.append({'control': str(control), 'sub_id': note['sub_id'], 'course_title': note['course_title'],
                             'date': note['date'], 'summary_sha256': item['summary_sha256'],
                             'overwrite_remote_sha256': overwrite, 'status': 'pending'})
        b.write_json(b.STATE / 'push-batch.json', {'status': 'starting', 'items': prepared, 'email': bool(args.email),
                                                   'started': time.time(), 'bridge': str(b.HERE / 'app_bridge.py')})
        with (b.STATE / 'push-batch-private.log').open('ab') as log:
            child = subprocess.Popen([str(b.PY), str(b.TEMPLATES / 'app_push_queue.py'), '--state', str(b.STATE / 'push-batch.json')],
                                     cwd=b.BASE, env=dict(b.ENV, ICOURSE_PROJECT_ROOT=str(b.BASE)),
                                     stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        state = b.read_json(b.STATE / 'push-batch.json')
        state.update(pid=child.pid, status='running')
        b.write_json(b.STATE / 'push-batch.json', state)
    b.out({'ok': True, 'started': True, 'pid': child.pid})


def cmd_compare(b: Workspace, args):
    """Is this lecture already in data? Shows both versions so the user can choose."""
    control = b.lecture_control(args.control)
    note = bridge_notes.local_note(b, control)
    revision, remote = bridge_notes.remote_lecture(b, note['course_id'], note['sub_id'])
    figs = (note.get('figures') or {}).get('figures') or []
    b.out({'ok': True, 'revision': b.safe_code(revision), 'conflict': bool(remote and remote['has_summary']), 'remote': remote,
           'local': {'summary_sha256': note.get('summary_sha256'), 'summary_chars': len(note.get('summary') or ''),
                     'transcript_chars': len(note.get('transcript') or ''), 'figures': len(figs),
                     'review': (note.get('review') or {}).get('status'), 'figures_status': (note.get('figures') or {}).get('status')}})


def cmd_keep_remote(b: Workspace, args):
    """Keep the cloud note: the local result is set aside, never written to data."""
    control = b.lecture_control(args.control)
    if (control / 'app-publication-started.json').exists():
        reset_failed_attempt(b, control)
    sel = b.read_json(control / 'selection.json')
    revision, remote = bridge_notes.remote_lecture(b, sel['course_id'], sel['sub_id'])
    if not (remote and remote['has_summary']):
        raise b.Refused('云端目前没有这堂课的笔记，无需保留云端版本')
    b.write_json(control / 'app-superseded.json', {'kept_remote': True, 'remote_revision': revision,
                                                   'remote_summary_sha256': remote['summary_sha256'], 'decided_at': time.time()})
    st = b.read_json(control / 'execution-status.json') or {}
    st.update(status='superseded_by_remote', phase='complete', updated=time.time())
    b.write_json(control / 'execution-status.json', st)
    b.out({'ok': True, 'kept_remote': True})


def cmd_remote(b: Workspace, args):
    """Cheap remote check: the data branch head versus the local notes cache."""
    b.provider_env()
    from scripts.production_db import auth_env
    url = 'https://github.com/' + os.environ['GITHUB_REPOSITORY'] + '.git'
    refs = subprocess.run(['git', 'ls-remote', '--heads', url, 'refs/heads/data'], env=auth_env(),
                          capture_output=True, text=True, timeout=60)
    if refs.returncode:
        raise b.Refused('无法连接 GitHub（git ls-remote 失败）')
    head = refs.stdout.split()[0] if refs.stdout.strip() else None
    if not head:
        raise b.Refused('该仓库缺少 data 分支，请先在自己的 fork 准备笔记库。')
    s = b.notes_store()
    cache = b.note_cache_module()
    try:
        index = s.read('index.enc') if s.exists('index.enc') else {}
    except Exception:
        index = {}
    complete = cache._cache_complete(s, index) if index else False
    b.out({'ok': True, 'repository': os.environ['GITHUB_REPOSITORY'], 'remote_head': b.safe_code(head),
           'cached_revision': b.safe_code(index.get('revision')) if complete else None,
           'synced_at': index.get('synced_at') if complete else None,
           'up_to_date': bool(head) and complete and head == index.get('revision'), 'checked_at': time.time(),
           'local': bridge_notes.local_lectures(b)})

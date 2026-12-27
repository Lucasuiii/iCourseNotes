"""Queue status, playback scanning, queue startup, pause, resume, and claim publishing."""
import contextlib
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import time

import bridge_external
from bridge_runtime import Workspace, render_template

# The shared engine owns stage classification.  Fall back only when the
# active source predates the engine module so an old project remains readable.
try:
    from src.engine.progress import read_acquisition as _read_acquisition
    from src.engine.progress import read_acquisition_for_stage as _read_acquisition_for_stage
    from src.engine.progress import read_stage as _read_stage
    from src.engine.stages import ACQUISITION_STEPS, LOCAL_STAGES, REVIEW_STAGES
    from src.engine.stages import TERMINAL_STATUSES, safe_to_pause
except ImportError:  # pragma: no cover - legacy active source
    LOCAL_STAGES = {'starting', 'authentication', 'source_selection', 'acquisition', 'vad', 'gpu_wait', 'asr'}
    ACQUISITION_STEPS = {'waiting_slot', 'playback_url', 'aac_probe', 'aac_decode',
                         'mp4_prepare', 'mp4_fallback', 'mp4_decode', 'audio_decode',
                         'audio_validation'}
    REVIEW_STAGES = ('awaiting_content_review', 'awaiting_review', 'awaiting_publication', 'publishing',
                     'publication_failed', 'completed', 'delivered')
    TERMINAL_STATUSES = frozenset({'completed', 'completed_editorial', 'complete', 'delivered',
                                   'published', 'not_needed', 'no_content', 'superseded',
                                   'superseded_by_remote', 'cancelled'})

    def safe_to_pause(stage):
        return stage in LOCAL_STAGES

    def _read_stage(path):
        return Workspace.read_json(Path(path)/'stage.json') or {}

    def _read_acquisition(path):
        return Workspace.read_json(Path(path)/'acquisition-progress.json') or {}

    _read_acquisition_for_stage = None
_SETTLED = TERMINAL_STATUSES


def queue_dirs(b: Workspace):
    rows = [p for p in b.WORK.glob('local-latest-new-*') if p.is_dir() and b.matches_repository(p) and (p / 'targets.json').exists()]
    return sorted(rows, key=lambda p: p.stat().st_mtime, reverse=True)


def read_acquisition_progress(b: Workspace, lecture_dir, phase, execution_started=None):
    if _read_acquisition_for_stage is not None:
        return _read_acquisition_for_stage(lecture_dir, phase, execution_started, allowed_steps=ACQUISITION_STEPS)
    stage = _read_stage(lecture_dir)
    if stage.get('stage') != phase or phase not in ('authentication', 'source_selection', 'acquisition'):
        return None
    started = b.number(stage.get('time'))
    if started is None or (execution_started and started < execution_started):
        return None
    if phase != 'acquisition':
        return {'step': phase, 'started': started, 'updated': started}
    progress = _read_acquisition(lecture_dir)
    step = progress.get('step')
    step_started = b.number(progress.get('started'))
    updated = b.number(progress.get('updated'))
    if step not in ACQUISITION_STEPS or step_started is None or updated is None:
        return None
    if not started <= step_started <= updated <= time.time() + 5:
        return None
    return {'step': step, 'started': step_started, 'updated': updated,
            'decoded_bytes': b.number(progress.get('decoded_bytes'))}


def lecture_status(b: Workspace, item, crypto, queue_entry=None):
    control = Path(item['control'])
    sid, cid = item['sub_id'], item['course_id']
    status = b.read_json(control / 'execution-status.json') or dict(queue_entry or {}) or {'status': 'pending'}
    row = {'course_id': cid, 'sub_id': sid, 'course_title': item.get('course_title'), 'date': item.get('date'),
           'title': item.get('title'), 'control': str(control), 'output': item.get('output'),
           'status': b.safe_code(status.get('status')) or 'pending', 'phase': b.safe_code(status.get('phase')),
           'transcript_only': item.get('transcript_only') is True,
           'agy_model': b.safe_code(item.get('agy_summary_model') or item.get('agy_model')),
           'summary_version': b.safe_code(status.get('summary_version')),
           'handout_status': status.get('handout_status'),
           'handout_error': str(status.get('handout_error') or '')[:240] if status.get('handout_status') == 'failed' else None,
           'summary_error': status.get('summary_error') if status.get('phase') == 'agy_summary' else None,
           'error_type': b.safe_code(status.get('error_type')), 'data_commit': b.safe_code(status.get('data_commit')),
           'email_status': b.safe_code(status.get('email_status')), 'cleanup_complete': status.get('cleanup_complete') is True,
           'saved_blocks': b.number(status.get('saved_blocks')), 'planned_blocks': b.number(status.get('planned_blocks'))}
    tag = cid + '-' + sid + '.enc'
    lecture_dir = control / ('lecture-' + sid)
    if crypto and (lecture_dir / tag).is_file():
        try:
            saved = crypto(lecture_dir).read(tag)
            spec = saved.get('spec', {})
            coverage = saved.get('recognition_coverage') or {}
            rows = saved.get('final_rows', saved.get('rows')) or []
            if rows and all(not str(r.get('text') or '').strip() for r in rows):
                row['failure_reason'] = ('no_speech_old_downmix' if 'channel_mix' not in
                                         (spec.get('audio_diagnostics') or {}) else 'no_speech')
            if status.get('superseded_by'):
                row['superseded_by'] = Path(status['superseded_by']).name
            row.update(stage=b.safe_code(saved.get('stage')), saved_blocks=len(saved.get('rows', [])),
                       planned_blocks=len(spec.get('plan', {}).get('blocks', [])) or row['planned_blocks'],
                       audio_seconds=b.number(spec.get('audio_seconds')),
                       missing_seconds=b.number(coverage.get('missing_seconds')),
                       checkpoint_time=(lecture_dir / tag).stat().st_mtime)
            if row['status'] == 'running':
                row['runtime_error_type'] = None
            else:
                row['runtime_error_type'] = b.safe_code(saved.get('last_error_type'))
        except Exception as e:
            row['checkpoint_error'] = type(e).__name__
    if row['status'] in ('running', 'starting'):
        row['worker_alive'] = b.pid_alive(status.get('worker_pid')) or b.pid_alive(status.get('pid'))
    if row['phase'] == 'agy_summary':
        row['stage'] = 'agy_summary'
        if row['status'] == 'running' and not row['worker_alive']:
            row.update(status='failed', summary_error='Gemini 成稿已中断，可以重试，转录已保留')
    if row['status'] in ('running', 'starting', 'paused', 'failed'):
        attempt = status.get('resume_attempt')
        marker = f'app-resume-{attempt}-started.json' if type(attempt) is int else 'execution-started.json'
        execution_started = b.number((b.read_json(control / marker) or {}).get('started'))
        row['attempt_started'] = execution_started
        if row['status'] in ('running', 'starting') and not row.get('worker_alive'):
            row['status'] = 'interrupted'
        if row.get('stage') == 'asr' and execution_started and row.get('worker_alive'):
            saved, planned = row.get('saved_blocks'), row.get('planned_blocks')
            initial = b.number((b.read_json(control / marker) or {}).get('initial_blocks'))
            elapsed = time.time() - execution_started
            if initial is not None and saved and planned and planned > saved >= initial + 3 and elapsed > 10:
                row['remaining'] = elapsed * (planned - saved) / (saved - initial)
        row['acquisition_progress'] = read_acquisition_progress(b, lecture_dir, row.get('stage') or row.get('phase'), execution_started)
    if (control / 'review-ready.json').exists() and not (control / 'editorial-approval.json').exists() \
            and row['status'] not in ('completed', 'delivered'):
        row['status'] = 'awaiting_content_review'
    publication = b.read_json(control / 'app-publication-status.json')
    if publication:
        row['publication'] = {k: publication.get(k) for k in ('status', 'error_type', 'notes_commit', 'data_commit',
                                                               'email_status', 'cleanup_complete', 'dry_run')}
    perf = b.read_json(control / 'performance-latest.json')
    if perf:
        row['performance'] = {k: b.number(perf.get(k)) for k in ('time', 'gpu_active_percent', 'system_watts',
                                                                 'gpu_watts', 'ram_gib', 'swap_gib')}
    row['safe_to_pause'] = safe_to_pause(row.get('stage') or row.get('phase') or 'starting')
    return row


def queue_snapshot(b: Workspace, root, crypto):
    q = b.read_json(root / 'queue-status.json') or {'status': 'not_started'}
    targets = b.read_json(root / 'targets.json') or []
    pid = q.get('pid')
    lectures = [lecture_status(b, t, crypto, (q.get('lectures') or {}).get(t['sub_id']) if isinstance(q.get('lectures'), dict) else None) for t in targets]
    result = {'control': str(root), 'name': root.name, 'status': b.safe_code(q.get('status')) or 'not_started',
              'started': b.number(q.get('started')), 'finished': b.number(q.get('finished')),
              'current_sub_id': b.safe_code(q.get('current_sub_id')),
              'active_sub_ids': [x for x in map(b.safe_code, q.get('active_sub_ids') or []) if x],
              'coordinator_alive': b.pid_alive(pid, 'app_queue.py') or b.pid_alive(pid, 'run_queue.py') or b.pid_alive(pid, 'resume_queue.py'),
              'pause_requested': (root / 'app-pause-request.json').exists(), 'app_managed': (root / 'app_queue.py').exists(),
              'error_type': b.safe_code(q.get('error_type')), 'lectures': lectures}
    if result['status'] == 'running' and not result['coordinator_alive']:
        result['status'] = 'interrupted'
    if not result['coordinator_alive'] and result['status'] in REVIEW_STAGES and lectures:
        result['status'] = after_review_status(lectures, result['status'])
    return result


def after_review_status(lectures, current):
    states = []
    for row in lectures:
        published = (row.get('publication') or {}).get('status')
        states.append('completed' if published in ('completed', 'delivered', 'published') else row.get('status'))
    for status in ('publishing', 'publication_failed', 'awaiting_content_review', 'awaiting_review', 'awaiting_publication'):
        if status in states:
            return status
    return 'completed' if all(s in _SETTLED for s in states) else current


def history(b: Workspace, root, sub_id, seconds=3600):
    control = next((Path(t['control']) for t in b.read_json(root / 'targets.json', []) if t['sub_id'] == sub_id), None)
    if not control or not (control / 'performance.jsonl').exists():
        return []
    path = control / 'performance.jsonl'
    rows = []
    with path.open('rb') as f:
        size = path.stat().st_size
        f.seek(max(0, size - 768 * 1024))
        if size > 768 * 1024:
            f.readline()
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if time.time() - r.get('time', 0) <= seconds:
                rows.append({k: b.number(r.get(k)) for k in ('time', 'gpu_active_percent', 'system_watts', 'gpu_watts',
                                                              'ram_gib', 'swap_gib', 'saved_blocks', 'planned_blocks')})
    return rows


def cmd_status(b: Workspace, args):
    crypto = None
    try:
        # The project may alias work/ to its task directory. Probe the private leaf.
        b.notes_store()
        crypto = b.store
    except Exception as e:
        crypto_error = type(e).__name__
    else:
        crypto_error = None
    queues = queue_dirs(b)
    launch = b.read_json(b.LAUNCH) or {}
    chosen = Path(args.queue).resolve() if args.queue else None
    if chosen is None and launch.get('control') and Path(launch['control']).is_dir():
        chosen = Path(launch['control'])
    if chosen:
        b.require_repository(chosen)
    snapshots = []
    for root in queues[:args.limit]:
        snapshots.append(queue_snapshot(b, root, crypto if root == chosen or args.decrypt_all else None))
    if chosen and all(Path(s['control']) != chosen for s in snapshots) and (chosen / 'targets.json').exists():
        snapshots.insert(0, queue_snapshot(b, chosen, crypto))
    info = b.read_json(b.RUNTIME / 'active-source.json') or {}
    b.out({'ok': True, 'time': time.time(), 'latest_control': str(chosen) if chosen else None,
           'queues': snapshots, 'worker_active': b.worker_active(), 'crypto_error': crypto_error,
           'external_summaries_ready': bridge_external.external_summary_inbox(b),
           'source': {'path': info.get('path'), 'sha': b.safe_code(info.get('sha'))},
           'free_disk_gib': shutil.disk_usage(b.WORK).free / 2**30,
           'history': history(b, chosen, args.history_sub, 3600) if chosen and args.history_sub else []})


def empty_recognition(b: Workspace, control, cid, sid):
    """Every saved ASR block of the lecture checkpoint is empty (the material gate stops it)."""
    lecture, tag = Path(control) / ('lecture-' + sid), cid + '-' + sid + '.enc'
    if not (lecture / tag).is_file():
        return False
    try:
        saved = b.store(lecture).read(tag)
    except Exception:
        return False
    rows = saved.get('final_rows', saved.get('rows')) or []
    return bool(rows) and all(not str(r.get('text') or '').strip() for r in rows)


def supersede_failed(b: Workspace, control, new_control):
    """A failed lecture restarted with current code: keep every file, only retire its status."""
    st = b.read_json(control / 'execution-status.json') or {}
    st.update(status='superseded', previous_status=st.get('status'), superseded_by=str(new_control),
              superseded_at=time.time(), updated=time.time())
    b.write_json(control / 'execution-status.json', st)


def abandoned_preparation(b: Workspace, row):
    """A lecture directory from a start that stopped before a queue was written."""
    if row['status'] != 'prepared':
        return False
    control = Path(row['control'])
    if not (control / 'preparation-result.json').exists():
        return True
    resolved = control.resolve()
    for q in queue_dirs(b):
        for t in b.read_json(q / 'targets.json') or []:
            try:
                if Path(t.get('control', '')).resolve() == resolved:
                    return False
            except OSError:
                continue
    return True


def mark_preparation_failed(b: Workspace, controls, step):
    for c in controls:
        b.write_json(c / 'execution-status.json', {'status': 'failed', 'phase': 'preparation', 'error_type': 'PreparationFailed',
                                                   'failed_step': step, 'updated': time.time()})


def local_controls(b: Workspace, cid, sid):
    rows = []
    for p in sorted(b.WORK.glob('local-latest-' + cid + '-' + sid + '-*')):
        if not b.matches_repository(p):
            continue
        st = b.read_json(p / 'execution-status.json') or {}
        state = b.safe_code(st.get('status')) or ('prepared' if (p / 'selection.json').exists() else 'unknown')
        if state == 'running' and st.get('phase') == 'agy_summary' and not b.pid_alive(st.get('pid'), 'app_run_once.py'):
            state = 'failed'
        rows.append({'control': str(p), 'status': state, 'phase': b.safe_code(st.get('phase'))})
    return rows


def transcript_finished(row):
    return row['status'] == 'transcript_ready' or (row['status'], row.get('phase')) == ('completed', 'agy_summary')


def seed_transcript(b: Workspace, controls, lecture, cid, sid):
    from cryptography.exceptions import InvalidTag

    for row in reversed(controls):
        if not transcript_finished(row):
            continue
        previous = Path(row['control']) / ('lecture-' + sid)
        tag = cid + '-' + sid + '.enc'
        if not ((previous / tag).is_file() and (previous / 'manifest.enc').is_file()):
            continue
        try:
            saved = b.store(previous)
            checkpoint = saved.read(tag)
            manifest = saved.read('manifest.enc')
        except (OSError, ValueError, InvalidTag):
            continue
        if (checkpoint.get('stage') == 'transcript_ready' and manifest.get('transcript_only') is True
                and checkpoint.get('recognition_coverage', {}).get('complete') is True):
            from scripts.local_history.runtime import ASR_REUSE_CHECKPOINT
            b.store(lecture).save(ASR_REUSE_CHECKPOINT, {'checkpoint': checkpoint, 'manifest': manifest})
            return True
    return False


def blocks_new_run(b: Workspace, row):
    return (not transcript_finished(row) and row['status'] not in ('failed', 'superseded', 'cancelled')
            and not abandoned_preparation(b, row))


def local_courses(b):
    return b.ENV.get('COURSE_IDS', '') if b.PERSONAL else b.ENV.get('ICOURSE_LOCAL_COURSES')


def matches_subscription(b: Workspace, inventory, source=None):
    saved = local_courses(b)
    source = source or {}
    if 'saved_courses' in source and source['saved_courses'] != saved:
        return False
    if 'saved_courses' not in source and not b.PERSONAL and saved is not None:
        return False
    expected = source.get('scan_courses', saved)
    return expected is None or {str(c['course_id']) for c in inventory.get('courses', [])} == set(expected.split(','))


def summarize_inventory(b: Workspace, control):
    inv = b.read_json(control / 'inventory.json')
    if not inv:
        status = b.read_json(control / 'inventory-status.json') or {}
        return {'ok': False, 'control': str(control), 'error_type': b.safe_code(status.get('error_type')) or 'InventoryMissing'}
    source = b.read_json(control / 'source.json') or {}
    if not matches_subscription(b, inv, source):
        return {'ok': False, 'error_type': 'CoursesChanged'}
    started = (control / 'execution-started.json').exists() or (control / 'targets.json').exists()

    def lecture(r, **extra):
        row = {k: r.get(k) for k in ('course_id', 'course_title', 'sub_id', 'title', 'date', 'available', 'has_summary',
                                     'deleted', 'session_selected', 'local_not_needed', 'local_pending')}
        row['local_controls'] = local_controls(b, r['course_id'], r['sub_id'])
        row.update(extra)
        return row

    ready = []
    for r in inv.get('unrecognized_available', []):
        existing = [x for x in local_controls(b, r['course_id'], r['sub_id']) if x['status'] not in ('unknown',)]
        blocking = [x for x in existing if blocks_new_run(b, x)]
        ready.append(lecture(r, selectable=not blocking and not started, local_existing=bool(blocking),
                             has_local_transcript=any(transcript_finished(x) for x in existing),
                             local_restart=any(x['status'] == 'failed' or abandoned_preparation(b, x) for x in existing) and not blocking))
    deferred = [lecture(r, resource_error=b.safe_code(r.get('resource_error'))) for r in inv.get('deferred_unavailable', [])]
    courses = []
    for c in inv.get('courses', []):
        courses.append({'course_id': c['course_id'], 'course_title': c['course_title'],
                        'lectures': [{k: r.get(k) for k in ('sub_id', 'title', 'date', 'available', 'has_summary', 'deleted',
                                                             'session_selected', 'local_not_needed', 'local_pending')}
                                     for r in c['lectures'] if r.get('date', '') <= inv.get('today', '9999')][:12]})
    return {'ok': True, 'control': str(control), 'today': inv.get('today'), 'mode': b.safe_code(inv.get('mode')),
            'baseline_revision': b.safe_code(inv.get('baseline_revision')), 'started': started,
            'supports_eight_lanes': supports_eight_lanes(control / 'repo'),
            'temporary_courses': source.get('temporary_courses', False), 'scanned_at': (control / 'inventory.json').stat().st_mtime, 'ready': ready, 'deferred': deferred, 'courses': courses}


def cleanup_inventory(b: Workspace, control):
    """Remove scan scratch data and archive a legacy SQLite baseline if fetched."""
    inventory = b.read_json(control / 'inventory.json')
    if not inventory or inventory.get('status') != 'complete':
        raise b.Refused('扫描结果不完整，已保留原始快照供检查')
    cleanup = {'status': 'complete', 'plaintext_inventory_and_private_log_removed': True, 'by': 'local-app'}
    plain = control / 'baseline-inventory.db'
    if plain.exists():
        b.ensure_active_source()
        from templates.inventory_snapshots import LEGACY, save_inventory
        with contextlib.closing(sqlite3.connect(plain.as_uri() + '?mode=ro', uri=True)) as c:
            if c.execute('pragma integrity_check').fetchone()[0] != 'ok':
                raise b.Refused('库存数据库完整性检查失败')
        raw = plain.read_bytes()
        old = control / 'recovery' / LEGACY
        if old.exists() and b.store(old.parent).read_bytes(LEGACY) != raw:
            raise b.Refused('库存备份校验不一致，已保留明文供检查')
        blocks = save_inventory(control, b.STATE, b.key(), raw, inventory['baseline_revision'])
        plain.unlink()
        cleanup.update(inventory_baseline_encrypted=True, sqlite_integrity_verified=True,
                       snapshot_storage='shared', snapshot_new_blocks=blocks)
    for p in control.glob('*private.log'):
        p.unlink()
    shutil.rmtree(control / 'inventory-scratch', ignore_errors=True)
    b.write_json(control / 'inventory-cleanup.json', cleanup)


def supports_eight_lanes(source):
    # Linked projects can run an older engine that only accepts 1 or 2.
    return (source / 'scripts/local_history/providers.py').is_file()


def qwen_decode_width(source, env):
    return 8 if supports_eight_lanes(source) and env.get('ICOURSE_QWEN_LOW_MEMORY') != '1' else 2


def source_identity(b: Workspace):
    source = b.active_source()
    if b.BUNDLED:
        return source, (source/'revision').read_text().strip()
    sha = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=source, text=True).strip()
    dirty = subprocess.check_output(['git', 'status', '--porcelain', '--untracked-files=no'], cwd=source, text=True).strip()
    if dirty:
        raise b.Refused('当前源码有未提交改动，不能冻结新的识别计划')
    return source, sha


def pending_lectures(b: Workspace):
    """Snapshot only this workspace's pending lectures before checking playback.
    Queue startup still checks live controls before accepting any selection.
    """
    pending = set()
    for path in b.WORK.glob('local-latest-[0-9]*-[0-9]*-*/execution-status.json'):
        if not b.matches_repository(path.parent):
            continue
        _, _, cid, sid, _ = path.parent.name.split('-', 4)
        # An unreadable local status blocks only its own lecture, never the entire scan.
        state = b.read_json(path)
        if not isinstance(state, dict) or state.get('status') in (
                'running', 'awaiting_content_review', 'awaiting_review', 'awaiting_publication',
                'publishing', 'published', 'no_content'):
            pending.add(f'{cid}/{sid}')
    return sorted(pending)


def cmd_scan(b: Workspace, args):
    saved = local_courses(b)
    temporary = getattr(args, 'course_ids', None)
    selected = temporary if temporary is not None else saved
    if selected is not None and not all(b.ID.fullmatch(x) and x.isascii() for x in selected.split(',')):
        raise b.Refused('请在课程订阅中勾选本地课程或填写课程 ID，也可使用本学期选课。')
    source, sha = source_identity(b)
    stamp = datetime.now().strftime('%Y-%m-%d-%H%M%S')
    control = b.WORK / ('local-latest-new-' + stamp)
    control.mkdir(mode=0o700)
    (control / 'repo').symlink_to(source, target_is_directory=True)
    b.write_json(control / 'source.json', {'path': str(source), 'sha': sha, 'repository': b.CLOUD_REPOSITORY, 'saved_courses': saved, 'scan_courses': selected, 'temporary_courses': temporary is not None})
    b.write_json(control / 'local-pending.json', pending_lectures(b))
    shutil.copyfile(b.TEMPLATES / 'inventory.py', control / 'inventory.py')
    try:
        p = subprocess.run([str(b.PY), str(control / 'inventory.py')], cwd=b.BASE,
                           env=dict(b.ENV, ICOURSE_SHARED_INVENTORY_SNAPSHOTS='1'),
                           capture_output=True, timeout=args.timeout)
        code = p.returncode
    except subprocess.TimeoutExpired:
        code = 'timeout'
    if code != 0:
        status = b.read_json(control / 'inventory-status.json') or {}
        error_type = 'InventoryTimeout' if code == 'timeout' else (b.safe_code(status.get('error_type')) or 'InventoryFailed')
        reply = {'ok': False, 'control': str(control), 'error_type': error_type}
        if error_type == 'ScanBaselineUnavailable':
            reply['message'] = '无法确认或下载 GitHub 笔记库，请检查网络后重试。'
        b.out(reply)
        return
    cleanup_inventory(b, control)
    b.STATE.mkdir(mode=0o700, exist_ok=True)
    b.write_json(b.STATE / 'last-scan.json', {'control': str(control), 'time': time.time()})
    b.require_repository(control)
    b.out(summarize_inventory(b, control))


def cmd_inventory(b: Workspace, args):
    if args.control:
        control = Path(args.control).resolve()
    else:
        last = b.read_json(b.STATE / 'last-scan.json') or {}
        if not last.get('control') or not Path(last['control']).is_dir():
            b.out({'ok': False, 'error_type': 'NoScanYet'})
            return
        control = Path(last['control'])
    control.relative_to(b.WORK.resolve())
    b.require_repository(control)
    b.out(summarize_inventory(b, control))


def publish_claims(b: Workspace, rows):
    """Tell the daily cloud run that these lectures are being recognised on this Mac."""
    source = b.active_source()
    if not (source / 'src/runtime/local_claims.py').exists():
        return {'status': 'skipped', 'reason': 'source_without_claim_support'}
    try:
        b.provider_env()
        from src.runtime import local_claims
        from src.data.database import Database
        from scripts.production_db import publish
        tmp = b.STATE / 'claim-tmp'
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True, mode=0o700)
        try:
            db = Database(str(tmp / 'claims.db'))
            with db.conn:
                for row in rows:
                    db.conn.execute('INSERT OR REPLACE INTO meta(key,value) VALUES (?,?)',
                                    local_claims.make(row['course_id'], row['sub_id']))
            db.conn.close()
            with open(os.devnull, 'w') as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
                publish(tmp / 'claims.db')
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        return {'status': 'published', 'lectures': len(rows)}
    except Exception as e:
        return {'status': 'failed', 'error_type': type(e).__name__}


def launch_claims_async(b: Workspace, control):
    """Publish local claims in a detached subprocess so slow GitHub I/O never blocks queue startup."""
    initial = {'status': 'publishing', 'time': time.time()}
    b.write_json(control / 'local-claim.json', initial)
    try:
        subprocess.Popen([str(b.PY), str(b.HERE / 'app_bridge.py'), 'publish-claims', '--control', str(control)],
                         cwd=b.BASE, env=dict({k: v for k, v in b.ENV.items() if k != 'ICOURSE_AI_ROUTES'},
                                              ICOURSE_PROJECT_ROOT=str(b.BASE)),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return initial
    except Exception as e:
        failed = {'status': 'failed', 'error_type': type(e).__name__, 'time': time.time()}
        b.write_json(control / 'local-claim.json', failed)
        return failed


def cmd_publish_claims(b: Workspace, args):
    control = queue_control(b, args.control)
    targets = b.read_json(control / 'targets.json') or []
    if any(row.get('transcript_only') for row in targets):
        raise b.Refused('仅转录队列不登记云端识别占用')
    claim = publish_claims(b, targets)
    b.write_json(control / 'local-claim.json', dict(claim, time=time.time()))
    b.out({'ok': True, 'claim': claim})


def route_stamp(env):
    raw = env.get('ICOURSE_AI_ROUTES')
    if not raw:
        return None
    routes = json.loads(raw)
    for service in routes.values():
        service.pop('key', None)
    return hashlib.sha256(json.dumps(routes, sort_keys=True).encode()).hexdigest()


def handout_stamp(b):
    service = getattr(b, 'handout_api', None)
    if not service:
        return None
    public = {k: service[k] for k in ('id', 'kind', 'base', 'model', 'effort') if k in service}
    return hashlib.sha256(json.dumps(public, sort_keys=True).encode()).hexdigest()


def cmd_start(b: Workspace, args):
    agy_model = getattr(args, 'agy_model', None)
    deepseek = getattr(args, 'deepseek', False)
    from agy_worker import adapter_kinds
    adapters = set() if agy_model else adapter_kinds(b.ENV.get('ICOURSE_AI_ROUTES'))
    if 'antigravity' in adapters:
        bridge_external.agy_executable(b)
    if agy_model:
        if not b.AGY_MODEL.fullmatch(agy_model):
            raise b.Refused('请选择支持的 Antigravity 模型和推理档位')
        b.ENV.pop('ICOURSE_AI_ROUTES', None)
        bridge_external.agy_executable(b)
    control = Path(args.control).resolve()
    control.relative_to(b.WORK.resolve())
    b.require_repository(control)
    inv = b.read_json(control / 'inventory.json')
    if not inv or inv.get('status') != 'complete':
        raise b.Refused('扫描结果不完整，请重新检查新回放')
    source = b.read_json(control / 'source.json') or {}
    if not matches_subscription(b, inv, source):
        raise b.Refused('订阅已更改，请重新检查回放。')
    if (control / 'execution-started.json').exists() or (control / 'targets.json').exists():
        raise b.Refused('这次扫描已经启动过队列，请重新检查新回放')
    if b.worker_active():
        raise b.Refused('已有本地识别进程在运行，不能同时加载第二个模型')
    wanted = [x for x in args.sub_ids.split(',') if x]
    if not wanted or not all(b.ID.match(x) for x in wanted):
        raise b.Refused('没有选择课次')
    ready = {r['sub_id']: r for r in inv.get('unrecognized_available', [])}
    missing = [x for x in wanted if x not in ready]
    if missing:
        raise b.Refused('所选课次不在本次可识别列表中')
    retired = {}
    prior_controls = {}
    for sid in wanted:
        existing = local_controls(b, ready[sid]['course_id'], sid)
        if any(blocks_new_run(b, row) for row in existing):
            raise b.Refused('课次 ' + sid + ' 已有本地任务，请在识别进度中续跑，避免重复识别')
        prior_controls[sid] = existing
        retired[sid] = [Path(row['control']) for row in existing if row['status'] == 'failed' or abandoned_preparation(b, row)]
    source, sha = source_identity(b)
    if b.ENV.get('ICOURSE_AI_ROUTES') and not (source / 'src/ai/desktop_api.py').is_file():
        raise b.Refused('项目后端尚不支持多服务配置。请更新项目后端后再开始，未发送课程内容。')
    if sha != inv['source_sha'] or Path(os.readlink(control / 'repo')).resolve() != source:
        raise b.Refused('扫描后源码已变化，请重新检查新回放')
    stamp = control.name.removeprefix('local-latest-new-')
    selected = sorted((dict(ready[s]) for s in wanted), key=lambda x: (x['date'], int(x['sub_id'])), reverse=True)
    personal = b.PERSONAL
    width = qwen_decode_width(source, b.ENV)
    prepared = []
    plans = {}
    if getattr(args, 'handouts', False):
        import bridge_handouts
        plans = bridge_handouts.queue_plans(b, selected)
    for row in selected:
        cid, sid, day = row['course_id'], row['sub_id'], row['date']
        r = b.WORK / f'local-latest-{cid}-{sid}-{stamp}'
        output = b.OUTPUTS / r.name
        r.mkdir(mode=0o700)
        output.mkdir(mode=0o700, exist_ok=True)
        (r / 'repo').symlink_to(source, target_is_directory=True)
        runtime_scripts = ['read_progress.py', 'finalize.py', 'deliver_corrected.py', 'cleanup_completed.py']
        app_scripts = ['app_run_once.py', 'app_publish.py', 'publication_support.py']
        if personal:
            runtime_scripts = []
            app_scripts = ['app_run_once.py']
        for name in runtime_scripts:
            text = render_template((b.RUNTIME / 'templates' / name).read_text().replace(b.UPSTREAM, b.CLOUD_REPOSITORY), row, r.name)
            compile(text, str(r / name), 'exec')
            (r / name).write_text(text)
        for name in app_scripts:
            text = render_template((b.TEMPLATES / name).read_text(), row, r.name)
            compile(text, str(r / name), 'exec')
            (r / name).write_text(text)
        queue_env = 'SUMMARY_FIGURES=true\nCOURSE_IDS=' + cid + '\n'
        if not personal:
            queue_env += f'GITHUB_REPOSITORY={b.CLOUD_REPOSITORY}\n'
        queue_env += 'AGY_ENABLED=true\nAGY_MODEL=' + agy_model + '\n' if agy_model else 'AGY_ENABLED=false\n'
        if deepseek or agy_model:
            queue_env += 'GEMINI_API_KEY=\nDASHSCOPE_API_KEY=\n'
        (r / 'queue.env').write_text(queue_env)
        if adapters:
            row['agent_routes'] = True
        if agy_model:
            row['agy_summary_model'] = agy_model
        b.write_json(r / 'selection.json', row)
        shutil.copyfile(control / 'source.json', r / 'source.json')
        cmd = [str(b.PY), '-m', 'scripts.local_history_refresh', '--env-file', str(r / 'queue.env'), '--run-dir', str(r / ('lecture-' + sid)),
               '--campus-mode', 'auto', '--automatic-terms', '--mlx-batch-size', str(width), '--review-scope', 'theory']
        if agy_model or adapters:
            cmd[1:1] = [str(b.HERE / 'agy_worker.py'), agy_model or '--routes']
        preparation = [(['doctor'], 'doctor-private.log'), (['plan', '--new-lecture', sid, '--course-id', cid, '--date', day], 'plan-private.log')]
        for suffix, name in preparation:
            with (r / name).open('wb') as log:
                code = subprocess.run(cmd + suffix, cwd=source, env=b.ENV, stdout=log, stderr=subprocess.STDOUT).returncode
            if code:
                step = name.split('-')[0]
                mark_preparation_failed(b, [Path(x['control']) for x in prepared] + [r], step)
                raise b.Refused('课次 ' + sid + ' 准备失败（' + step + '），未启动识别。多为网络暂时不可用，可直接重新开始。')
        seeded = seed_transcript(b, prior_controls[sid], r / ('lecture-' + sid), cid, sid)
        b.write_json(r / 'preparation-result.json', {'doctor_passed': bool(preparation), 'plan_created': bool(preparation), 'inference_calls': 0, 'data_writes': 0,
                                                      'mail_calls': 0, 'common_source': str(source), 'prepared_by': 'local-app'})
        files = {n: hashlib.sha256((r / n).read_bytes()).hexdigest()
                 for n in ['app_run_once.py', 'read_progress.py', 'app_publish.py', 'finalize.py'] if (r / n).is_file()}
        b.write_json(r / 'control-files.json', files)
        for old in retired.get(sid, []):
            supersede_failed(b, old, r)
        if sid in plans:
            b.store(r/'handouts').save(bridge_handouts.REQUEST, plans[sid])
        row.update(control=str(r), output=str(output))
        prepared.append(row)
        start_description = '完整识别包含转录、课件 OCR、作业读图、配图、摘要与理论复核，完成后进入待审核。'
        if seeded:
            start_description += '\n已找到完整转录，核对音频与识别配置后沿用。'
        if agy_model:
            start_description += '\nAntigravity ' + agy_model + ' 负责生成初稿。'
        (output / 'start-report.md').write_text('# 本机识别启动\n\n' + day + '《' + row['course_title'] + '》（' + cid + '/' + sid + '）。\n\n' + start_description + '\n')
    if any(plan.get('api') for plan in plans.values()):
        b.write_json(control / 'handout-routing.json', {'digest': handout_stamp(b)})
    if digest := route_stamp(b.ENV):
        b.write_json(control / 'ai-routing.json', {'digest': digest})
    b.write_json(control / 'targets.json', prepared)
    shutil.copyfile(b.TEMPLATES / 'app_queue.py', control / 'app_queue.py')
    if not personal:
        shutil.copyfile(b.RUNTIME / 'templates/read_queue.py', control / 'read_progress.py')
    pid = launch_queue(b, control, [])
    b.write_json(b.LAUNCH, {'control': str(control), 'started': time.time(), 'scope': 'local app: user-selected new lectures; newest-first',
                            'ready_lectures': len(prepared), 'deferred_lectures': len(inv.get('deferred_unavailable', []))})
    claim = {'status': 'skipped'} if personal else launch_claims_async(b, control)
    b.out({'ok': True, 'started': True, 'pid': pid, 'control': str(control), 'claim': claim,
           'lectures': [{'date': x['date'], 'course_title': x['course_title'], 'sub_id': x['sub_id']} for x in prepared]})


def launch_queue(b: Workspace, control, extra):
    env = dict(b.ENV, ICOURSE_APP_BRIDGE=str(b.HERE / 'app_bridge.py'), ICOURSE_PROJECT_ROOT=str(b.BASE))
    routing = control / 'handout-routing.json'
    if routing.exists():
        digest = handout_stamp(b)
        if not digest or digest != (b.read_json(routing) or {}).get('digest'):
            raise b.Refused('请恢复原有的润色 API 服务和模型后再续跑。')
        env['ICOURSE_HANDOUT_API'] = json.dumps(b.handout_api)
    with (control / 'coordinator-private.log').open('ab') as log:
        child = subprocess.Popen([str(b.PY), str(control / 'app_queue.py')] + extra, cwd=b.BASE,
                                 env=env,
                                 stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    b.write_json(control / ('launch-result.json' if not extra else 'app-resume-launch.json'),
                 {'pid': child.pid, 'started': time.time(), 'single_model': True, 'checkpoint_blocks': 2, 'args': extra,
                  'shared_environment': str(b.PY), 'independent_review_before_publication': True})
    return child.pid


def queue_control(b: Workspace, path):
    control = Path(path).resolve()
    control.relative_to(b.WORK.resolve())
    if not (control / 'targets.json').exists():
        raise b.Refused('不是识别队列目录')
    b.require_repository(control)
    return control


def cmd_pause(b: Workspace, args):
    control = queue_control(b, args.control)
    if not (control / 'app_queue.py').exists():
        raise b.Refused('该队列由旧流程启动，应用只能查看，不能暂停')
    q = b.read_json(control / 'queue-status.json') or {}
    if not b.pid_alive(q.get('pid'), 'app_queue.py'):
        raise b.Refused('队列当前没有在运行')
    targets = {t['sub_id']: t for t in b.read_json(control / 'targets.json', [])}
    active = [targets[s] for s in (q.get('active_sub_ids') or [q.get('current_sub_id')]) if s in targets]
    if args.after_current:
        b.write_json(control / 'app-pause-request.json', {'requested': time.time(), 'mode': 'after_current'})
        b.out({'ok': True, 'pause_requested': True, 'signalled_worker': False, 'after_current': True})
        return
    snapshots = [(t, lecture_status(b, t, b.store)) for t in active]
    if any(s.get('phase') == 'agy_summary' for _, s in snapshots):
        b.write_json(control / 'app-pause-request.json', {'requested': time.time(), 'mode': 'after_current'})
        b.out({'ok': True, 'pause_requested': True, 'signalled_worker': False, 'after_current': True})
        return
    if any(s.get('phase') == 'content_validation' for _, s in snapshots) and not any(s.get('safe_to_pause') for _, s in snapshots):
        raise b.Refused('正在导出审核材料，几秒后即完成，请稍候再暂停')
    local = [(t, s) for t, s in snapshots if s.get('safe_to_pause')]
    cloud = [s for _, s in snapshots if not s.get('safe_to_pause') and s.get('phase') != 'content_validation']
    if cloud and not local and not args.force:
        stage = cloud[0].get('stage') or cloud[0].get('phase')
        b.out({'ok': False, 'needs_confirmation': True, 'stage': stage,
               'message': '当前处于云端阶段（' + str(stage) + '），立即暂停会让进行中的请求记为不明确，续跑时后端会拒绝自动重放。建议等待其完成。'})
        return
    b.write_json(control / 'app-pause-request.json', {'requested': time.time(), 'stage': (local or snapshots or [(None, {})])[0][1].get('stage')})
    signalled = False
    for t, _ in (local if not args.force else [(t, s) for t, s in snapshots if s.get('phase') != 'content_validation']):
        worker = (b.read_json(Path(t['control']) / 'execution-status.json') or {}).get('worker_pid')
        if b.pid_alive(worker, 'scripts.local_history_refresh'):
            os.kill(worker, signal.SIGINT)
            signalled = True
    b.out({'ok': True, 'pause_requested': True, 'signalled_worker': signalled,
           'stage': (local or snapshots or [(None, {})])[0][1].get('stage'),
           'finishing_cloud_stage': len(cloud) if not args.force else 0})


def edit_queue(b: Workspace, args):
    control = queue_control(b, args.control)
    q = b.read_json(control / 'queue-status.json') or {}
    if q.get('status') != 'paused' or b.pid_alive(q.get('pid'), 'app_queue.py') or b.worker_active():
        raise b.Refused('请先暂停并等待队列停止。')
    targets = b.read_json(control / 'targets.json', [])
    target = next((t for t in targets if t['sub_id'] == args.sub_id), None)
    if not target:
        raise b.Refused('未找到该课次。')
    lecture = Path(target['control']).resolve()
    lecture.relative_to(b.WORK.resolve())
    b.require_repository(lecture)
    status = lecture / 'execution-status.json'
    if status.exists() or (lecture / 'execution-started.json').exists():
        raise b.Refused('只能调整尚未开始的课次。')
    if args.action == 'cancel':
        b.write_json(status, {'status': 'cancelled'})
    else:
        targets.remove(target)
        b.write_json(control / 'targets.json', [target] + targets)
    b.out({'ok': True})


def cmd_resume(b: Workspace, args):
    control = queue_control(b, args.control)
    if not (control / 'app_queue.py').exists():
        raise b.Refused('该队列由旧流程启动，请使用原有续跑脚本')
    q = b.read_json(control / 'queue-status.json') or {}
    if b.pid_alive(q.get('pid'), 'app_queue.py'):
        raise b.Refused('队列仍在运行')
    if b.worker_active():
        raise b.Refused('已有本地识别进程在运行，不能同时加载第二个模型')
    targets = b.read_json(control / 'targets.json', [])
    routing = control / 'ai-routing.json'
    if routing.exists():
        digest = (b.read_json(routing) or {}).get('digest')
        if not digest or digest != route_stamp(b.ENV):
            raise b.Refused('服务、地址或模型已变化。请恢复创建队列时的 AI 设置，或重新扫描课次。')
    else:
        b.ENV.pop('ICOURSE_AI_ROUTES', None)
    for t in targets:
        state = b.read_json(Path(t['control']) / 'execution-status.json') or {}
        if state.get('phase') == 'agy_summary' and state.get('status') == 'running' and b.pid_alive(state.get('pid'), 'app_run_once.py'):
            raise b.Refused('Gemini 仍在为该课次成稿，请等待当前请求结束')
    only = getattr(args, 'only', None)
    if not only:
        for target in targets:
            lecture = Path(target['control'])
            state = b.read_json(lecture / 'execution-status.json') or {}
            if state.get('status') not in ('starting', 'running') or state.get('phase') == 'agy_summary':
                continue
            row = lecture_status(b, target, b.store)
            if row['status'] != 'interrupted' or row.get('worker_alive'):
                raise b.Refused('仍有课次在运行或等待审核，请稍后检查。')
            stage = _read_stage(lecture / ('lecture-' + target['sub_id']))
            if not safe_to_pause(stage.get('stage')) or not row.get('safe_to_pause'):
                raise b.Refused('中断时可能正在调用云端服务，请核对任务记录后再处理。')
            b.write_json(lecture / 'execution-status.json', dict(state, status='paused', error_type='Interrupted'))
    if only:
        targets = [t for t in targets if t['sub_id'] == only]
        if not args.retry_failed or len(targets) != 1 or lecture_status(b, targets[0], None)['status'] != 'failed':
            raise b.Refused('只能单独重试失败的课次。')
        if '--only' not in (control / 'app_queue.py').read_text():
            raise b.Refused('此旧队列只支持整批重试。')
    confirm_review = getattr(args, 'confirm_review_retry', False) is True
    if args.retry_failed:
        blocked = []
        for t in targets:
            lecture = Path(t['control'])
            state = b.read_json(lecture / 'execution-status.json') or {}
            if state.get('status') != 'failed' or state.get('phase') == 'agy_summary':
                continue
            if empty_recognition(b, lecture, t['course_id'], t['sub_id']):
                _, current = source_identity(b)
                name = (t.get('date') or '') + ' ' + (t.get('course_title') or t['sub_id'])
                if (b.read_json(lecture / 'source.json') or {}).get('sha') != current:
                    raise b.Refused(name + ' 的识别结果全部为空，而续跑只能沿用当初的旧代码，会原样失败。'
                                    '请点“检查新回放”重新选择这堂课，用当前代码从头识别（旧检查点保留）。')
                raise b.Refused(name + ' 的录音里没有识别到语音，重试会得到同样结果，已不再重复运行。')
            if state.get('error_type') == 'SummaryReviewBlocked':
                blocked.append((t.get('date') or '') + ' ' + (t.get('course_title') or t['sub_id']))
        if blocked and not confirm_review:
            b.out({
                'ok': False,
                'needs_confirmation': True,
                'message': '、'.join(blocked) + ' 上次因摘要审查或修订状态未明确（SummaryReviewBlocked）而停止。重试将保留已有转录和初稿，重新调用 AI 审查/配图。请先确认上一次请求无需保留且网络与额度正常后再继续。',
            })
            return
        if confirm_review and '--confirm-review-retry' not in (control / 'app_queue.py').read_text():
            raise b.Refused('此旧队列创建于本次更新前，请用终端附加 --confirm-review-retry 运行，或重新扫描课次。')
    (control / 'app-pause-request.json').unlink(missing_ok=True)
    extra = ['--resume'] + (['--retry-failed'] if args.retry_failed else [])
    if args.retry_failed and confirm_review:
        extra.append('--confirm-review-retry')
    if only:
        extra += ['--only', only]
    pid = launch_queue(b, control, extra)
    if b.WORK.is_dir():
        b.write_json(b.LAUNCH, {'control': str(control), 'started': time.time(), 'scope': 'local app: resumed queue'})
    b.out({'ok': True, 'resumed': True, 'pid': pid, 'retry_failed': args.retry_failed})

"""Scoped Windows publication, remote comparison and one-attempt mail receipts."""
from contextlib import closing
from datetime import datetime
import hashlib
import json
from pathlib import Path
import smtplib
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from scripts.local_history.storage import Store
from scripts.production_db import load_remote, update_remote
from scripts.validate_db import validate_database
from src.pipeline import history_refresh as policy
from windows_app.library import note_payload
from windows_app.settings import ClientError

EDITABLE_FIELDS = ('transcript', 'summary', 'summary_model', 'processed_at', 'error_count', 'error_stage', 'error_msg')


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _remote_state(conn, target):
    cid, sid, date = (target[key] for key in ('course_id', 'sub_id', 'date'))
    conn.row_factory = sqlite3.Row
    course = conn.execute('SELECT 1 FROM courses WHERE course_id=?', (cid,)).fetchone()
    row = conn.execute('SELECT * FROM lectures WHERE sub_id=?', (sid,)).fetchone()
    if not course or (row and (row['course_id'] != cid or row['date'] != date or row['deleted_at']
                              or (row['emailed_at'] and not row['summary']))):
        return True, None
    return False, policy.lesson_state(conn, cid, sid) if row else None


def _same_content(old, fresh):
    if not old:
        return False
    fields = ('transcript', 'summary', 'summary_model')
    return (all(old['lecture'][key] == fresh['lecture'][key] for key in fields)
            and old['ppt'] == fresh['ppt'] and old['meta'] == fresh['meta'])


def _reviewed_candidate(path, source, target, note, *, expected_publication=None):
    from src.engine import artifacts
    from src.pipeline.recognition_coverage import missing_recognition_notice, validate_coverage_report
    from src.pipeline.summary_review import validate_published

    validate_database(str(path))
    fresh = policy.candidate(path, target)
    meta_raw = {item['key']: item['value'] for item in fresh['meta']}
    meta = {key: json.loads(value) for key, value in meta_raw.items()
            if key.startswith(('summary_review:', 'qwen_pipeline:'))}
    sid, cid = target['sub_id'], target['course_id']
    artifacts.verify_candidate_identities(meta_raw, sid, expected_publication=expected_publication)
    audit = meta.get('summary_review:'+sid, {})
    if audit.get('status') not in ('passed', 'revised'):
        raise ClientError('此笔记还缺少通过的理论摘要复核。')
    summary = fresh['lecture']['summary']
    validate_published(audit, cid, sid, summary, target['date'])
    state = source.read(cid+'-'+sid+'.enc')
    recorded = meta.get('qwen_pipeline:'+sid, {})
    coverage = validate_coverage_report(state['spec']['plan'], recorded['recognition_coverage'])
    if (coverage != state.get('recognition_coverage') or recorded.get('transcript_sha256') != _sha(fresh['lecture']['transcript'].encode())
            or (not coverage['complete'] and missing_recognition_notice(coverage) not in summary)):
        raise ClientError('识别覆盖率或转录核验失败。')
    if note_payload(path, cid, sid) | {'id': note['id'], 'publishable': True} != note:
        raise ClientError('笔记与已检查的识别文件不一致，请重新审核。')
    return fresh


def _insert(conn, table, item):
    columns = ','.join('"'+column+'"' for column in item)
    values = ','.join('?' for _ in item)
    conn.execute(f'INSERT INTO {table} ({columns}) VALUES ({values})', tuple(item.values()))


def _apply(path, target, fresh, overwrite, source=None, revision=None):
    cid, sid = target['course_id'], target['sub_id']
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute('PRAGMA foreign_keys=ON')
        blocked, old = _remote_state(conn, target)
        if blocked:
            raise ClientError('云端课次已删除、移出课程或身份变化。')
        if _same_content(old, fresh):
            return False
        replacing = bool(old and old['lecture']['summary'])
        if replacing and (not overwrite or policy.digest(old) != overwrite):
            raise ClientError('云端版本已变化，请重新核对后再确认覆盖。')
        if overwrite and not replacing:
            raise ClientError('要覆盖的云端版本已变化，请重新核对。')
        if replacing and source is not None:
            source.save(f'replaced-{revision}.enc', old)
        incoming = fresh['lecture']
        if old:
            assignments = ','.join(column+'=?' for column in EDITABLE_FIELDS)
            conn.execute(f'UPDATE lectures SET {assignments},retry_generation=? WHERE course_id=? AND sub_id=?',
                         [incoming[column] for column in EDITABLE_FIELDS]
                         + [(old['lecture']['retry_generation'] or 0)+1, cid, sid])
        else:
            _insert(conn, 'lectures', incoming)
        conn.execute('DELETE FROM ppt_pages WHERE sub_id=?', (sid,))
        for row in fresh['ppt']:
            _insert(conn, 'ppt_pages', row)
        conn.execute('DELETE FROM meta WHERE key IN (?,?,?,?)', policy.scope_keys(cid, sid))
        for item in fresh['meta']:
            _insert(conn, 'meta', item)
    validate_database(str(path))
    return True


def _deliver_once(note, source):
    from src.api.emailer import Emailer

    class OneAttemptEmailer(Emailer):
        def _deliver(self, msg):
            source.save('mail-attempt.enc', {'status': 'reserved', 'summary_sha256': _sha(note['summary'].encode())})
            try:
                with smtplib.SMTP_SSL(self.host, self.port, timeout=30) as server:
                    server.login(self.sender, self.password)
                    rejected = server.sendmail(self.sender, self.receivers, msg.as_string())
                    if rejected:
                        return False
                    # A failed QUIT after acceptance must never trigger a resend.
                    source.save('mail-attempt.enc', {'status': 'sent', 'summary_sha256': _sha(note['summary'].encode()),
                                'sent_at': datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d %H:%M:%S')})
            except Exception:
                return False
            return True

    mailer = OneAttemptEmailer()
    if not (mailer.sender and mailer.password and mailer.receivers):
        return False
    item = dict(note, sub_title=note['title'], figure_state=note['figures'])
    return mailer.send([item])


def _mail(source, target, fresh, note, remote, state):
    if state['lecture']['emailed_at']:
        return 'already_emailed', '云端已有邮件回执。', None
    if not source.exists('mail-attempt.enc'):
        try:
            _deliver_once(note, source)
        except Exception:
            pass
    if not source.exists('mail-attempt.enc'):
        return 'not_sent', '邮件未发送，请检查发件配置。', None
    receipt = source.read('mail-attempt.enc')
    if receipt['status'] != 'sent' or receipt.get('summary_sha256') != _sha(note['summary'].encode()):
        return 'unconfirmed', '邮件尝试已记录，发送结果需要人工核对。', None

    def record_receipt(path, revision):
        with closing(sqlite3.connect(path)) as conn, conn:
            _, current = _remote_state(conn, target)
            if not _same_content(current, fresh):
                raise ClientError('云端笔记已变化，邮件回执保存在本机。')
            if current['lecture']['emailed_at']:
                return False
            conn.execute('UPDATE lectures SET emailed_at=? WHERE course_id=? AND sub_id=?',
                         (receipt['sent_at'], target['course_id'], target['sub_id']))
        return True

    try:
        revision = update_remote(record_receipt, message='chore: record local lecture mail receipt', verify=True)
        remote.unlink()
        load_remote(remote)
        with closing(sqlite3.connect(remote)) as conn:
            _, confirmed = _remote_state(conn, target)
        if not _same_content(confirmed, fresh) or not confirmed['lecture']['emailed_at']:
            raise ClientError('邮件回执回读失败。')
    except Exception:
        return 'receipt_pending', 'SMTP 已接受，云端回执待核对。', None
    return 'sent', 'SMTP 已接受，云端回执已核对。', revision


def perform(root, settings, job, target, command):
    source = Store(root/'jobs'/job['id'], settings['local_key'])
    cid, sid = target['course_id'], target['sub_id']
    with source.lock(), TemporaryDirectory(dir=source.root) as temp:
        base = Path(temp)
        remote = base/'remote.db'
        revision = load_remote(remote)
        if not revision:
            raise ClientError('云端笔记库不存在，请确认仓库设置。')
        with closing(sqlite3.connect(remote)) as conn:
            blocked, old = _remote_state(conn, target)
        existing = bool(old and old['lecture']['summary'])
        remote_hash = policy.digest(old) if existing else None
        if command == 'keep_remote':
            if not existing or job.get('remote_sha256') != remote_hash:
                raise ClientError('云端已变化，请重新核对。')
            return {'status': 'superseded', 'message': '已保留云端版本。本机笔记可继续阅读。'}

        note = source.read('note.enc')
        data = source.read_bytes('candidate.db.enc')
        local_hash = _sha(data)
        path = base/'candidate.db'
        path.write_bytes(data)
        fresh = policy.candidate(path, target)
        if command == 'compare':
            return {'local': note, 'remote': note_payload(remote, cid, sid, 'data') if existing else None,
                    'local_sha256': local_hash, 'remote_sha256': remote_hash, 'blocked': blocked,
                    'conflict': existing and not _same_content(old, fresh)}
        if (job.get('expected_sha256') != local_hash
                or job.get('approval_sha256') != _sha(note['summary'].encode())
                or (job.get('approval_candidate_sha256') and job['approval_candidate_sha256'] != local_hash)):
            raise ClientError('本机笔记已变化，请重新审核和核对。')
        fresh = _reviewed_candidate(path, source, target, note,
                                    expected_publication=job.get('approval_publication_identity'))
        overwrite = job.get('overwrite_sha256')
        if job.get('dry_run'):
            changed = _apply(remote, target, fresh, overwrite)
            return {'status': 'checked', 'message': '课次、摘要、配图和覆盖权限检查通过。' if changed else '云端已是此版本。'}

        def apply(path, current):
            return _apply(path, target, fresh, overwrite, source, current)

        try:
            update_remote(apply, message='chore: publish locally recognized lecture', verify=True)
        except subprocess.TimeoutExpired:
            raise ClientError('推送结果需要核对，请重新打开云端对照。') from None
        remote.unlink()
        revision = load_remote(remote)
        with closing(sqlite3.connect(remote)) as conn:
            _, confirmed = _remote_state(conn, target)
        if not _same_content(confirmed, fresh):
            raise ClientError('云端回读尚未确认，请重新打开云端对照。')
        result = {'status': 'published', 'revision': revision, 'message': '已推送并核对云端笔记。'}
        if job.get('email'):
            status, message, final = _mail(source, target, fresh, note, remote, confirmed)
            result.update(email_status=status, message=result['message']+message, revision=final or revision)
        return result

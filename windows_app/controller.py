"""Desktop controller. Remote calls and model execution run in isolated workers."""
from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from zoneinfo import ZoneInfo

from scripts.local_history import annotations as annotations_mod
from scripts.local_history.storage import Store
from windows_app.materials import Materials
from windows_app.library import list_remote, read_remote, remote_summaries
from windows_app.note_features import export_payload, write_markdown
from windows_app.settings import ClientError, DEFAULT_VAD, ROOT, Settings, diagnostic, resolve_workspace_mode, worker_executable
from windows_app.telemetry import HardwareSampler

from src.engine.queue import MAX_PARALLEL, can_launch


def blocked_reviews(jobs):
    return [job for job in jobs if job['status'] == 'failed'
            and 'SummaryReviewBlocked' in str(job.get('error') or '')]


class Controller:
    def __init__(self, workspace):
        self.work = Settings(workspace)
        self.workspace = self.work.root
        self.web_root = ROOT / 'frontend/reader'
        self._key = self.work.load()['local_key']
        self._store = Store(self.workspace / 'queue', self._key)
        self.materials = Materials(self.workspace, self._key)
        self._annotations_store = Store(self.workspace / 'annotations', self._key)
        self._ownership = self._store.lock()
        try:
            self._ownership.__enter__()
        except RuntimeError:
            raise ClientError('此工作区已在另一个 iCourseNotes 窗口中打开。') from None
        self._lock = threading.RLock()
        self._idle = threading.Condition(self._lock)
        self._cache_lock = threading.Lock()
        self._cloud_lock = threading.Lock()
        self._cloud_items = []
        self._cloud_checked = float('-inf')
        self._thread = None
        self._active = {}
        self._confirmed_review_jobs = set()
        self._exclusive = None
        self._closed = False
        self._found = {}
        self._hardware = HardwareSampler()
        try:
            self._state = self._store.read('queue.enc') if self._store.exists('queue.enc') else {'jobs': [], 'paused': False}
            interrupted = [job for job in self._state['jobs'] if job['status'] == 'running']
            if interrupted:
                for job in interrupted:
                    job['status'] = 'paused'
                    self._job_store(job['id']).root.joinpath('pause').touch(exist_ok=True)
                self._state['paused'] = True
                self._save()
        except Exception:
            self._ownership.__exit__(*sys.exc_info())
            raise

    def close(self):
        with self._lock:
            self._closed = True
            if self._active or any(r['status'] == 'queued' for r in self._state['jobs']):
                self._pause_locked()
                self._save()
                self._idle.notify_all()
            thread = self._thread
        if thread is not None:
            thread.join()
        with self._idle:
            self._idle.wait_for(lambda: self._exclusive is None)
        self._ownership.__exit__(None, None, None)

    def _job_store(self, job_id):
        if not re.fullmatch(r'[0-9]{1,24}', str(job_id)):
            raise ClientError('笔记编号无效。')
        return Store(self.workspace / 'jobs' / job_id, self._key)

    def _save(self):
        self._store.save('queue.enc', self._state)

    def _request(self, command, *, job=None, course_ids=None, campus=None, extra=None):
        request = {'command': command, 'root': str(self.workspace), 'settings': self.work.load()}
        if extra:
            request.update(extra)
        if command not in ('doctor', 'run', 'reprocess'):
            request['settings'].pop('ai', None)
        if command == 'courses':
            values = request['settings']['values']
            login = {key: values.get(key, '') for key in ('STUID', 'UISPSW', 'UIS_OTP_SECRET')}
            if campus:
                if campus.get('STUID', login['STUID']) != login['STUID']:
                    login = {}
                login.update(campus)
            request['settings'] = {'values': login}
        if course_ids is not None:
            request['course_ids'] = course_ids
        if job is not None:
            request['job'] = job
        options = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {}
        try:
            reply = subprocess.run([worker_executable(), '-m', 'windows_app.worker'], cwd=ROOT,
                                   input=json.dumps(request, ensure_ascii=False).encode(),
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   timeout=None if command in ('run', 'reprocess') else 1800, **options)
            if reply.returncode:
                code = reply.returncode & 0xFFFFFFFF
                reason = '内存访问冲突' if code == 0xC0000005 else '异常退出'
                raise ClientError(f'工作进程{reason}（0x{code:08X}）。可从已保存的检查点继续。')
            packet = json.loads(reply.stdout)
        except (ValueError, OSError, subprocess.SubprocessError):
            raise ClientError('工作进程没有返回有效结果。请检查运行依赖后重试。') from None
        if not packet.get('ok'):
            raise ClientError(packet.get('message') or '工作未完成。')
        return packet['result']

    @contextmanager
    def _idle_operation(self, label):
        with self._lock:
            if self._closed:
                raise ClientError('工作区正在关闭。')
            if (self._thread and self._thread.is_alive()) or self._exclusive:
                raise ClientError('请等当前任务完成或暂停后重试。')
            self._exclusive = label
        try:
            yield
        finally:
            with self._idle:
                self._exclusive = None
                self._idle.notify_all()

    def has_active_jobs(self):
        with self._lock:
            return bool(self._thread and self._thread.is_alive())

    def settings(self):
        current = self.work.load()
        workspace_mode = resolve_workspace_mode(current)
        status = dict(diagnostic(current.get('values', {}), check_gpu=False, ai=current.get('ai'), workspace_mode=workspace_mode))
        from windows_app.ai_services import public_profiles
        status['ai'] = public_profiles(current.get('ai', {}))
        status['local_course_mode'] = current.get('local_course_mode', 'follow')
        status['workspace_mode'] = workspace_mode
        status['cloud_courses'] = current.get('cloud_courses', {}).get(status.get('repository'), '')
        return status

    def summary_prompts(self):
        from src.ai import summary_prompts
        try:
            return summary_prompts.prompt_snapshot()
        except ValueError as error:
            raise ClientError(str(error)) from None

    def save_summary_prompts(self, payload):
        from src.ai import summary_prompts
        with self._idle_operation('settings'):
            try:
                summary_prompts.save_config(payload)
                return summary_prompts.prompt_snapshot()
            except ValueError as error:
                raise ClientError(str(error)) from None

    def list_models(self, service):
        from windows_app.ai_services import available_models
        return available_models(service, self.work.load().get('ai', {}))

    def update_cloud(self, repo, ids):
        with self._idle_operation('settings'):
            self.work.update_cloud(repo, ids)

    def prepare_model(self, mirror=None):
        extra = {'mirror': mirror} if mirror else None
        with self._lock:
            if self._closed:
                raise ClientError('工作区正在关闭。')
        return self._request('prepare_model', extra=extra)

    def import_project(self, path):
        with self._idle_operation('settings'):
            self.work.import_project(path)
            self._found = {}
            return self.settings()

    def save_settings(self, payload, *, prompts=None):
        changes = dict(payload)
        changes.pop('gpu', None)  # GPU info is reported by torch, never written.
        if 'doubao_enabled' in changes:
            changes['DOUBAO_ASR_ENABLED'] = changes.pop('doubao_enabled')
        if 'agy_enabled' in changes:
            changes['AGY_ENABLED'] = changes.pop('agy_enabled')
        if 'agy_model' in changes:
            changes['AGY_MODEL'] = changes.pop('agy_model')
        for old, name in (('model_path', 'model'), ('vad_path', 'vad_model')):
            if old in changes:
                previous = self.work.load()['values'].get(name)
                value = changes.pop(old)
                if previous != value and not (name == 'vad_model' and value == str(DEFAULT_VAD)):
                    changes[name] = value
        with self._idle_operation('settings'):
            self.work.save(changes, prompts=prompts)
            self._found = {}
            return self.settings()

    def status(self):
        with self._lock:
            now = time.time()
            jobs = []
            for row in self._state['jobs']:
                job = {field: row[field] for field in ('id', 'kind', 'title', 'course_title', 'date', 'status', 'error', 'claim') if field in row}
                if row.get('handout_error'):
                    job['error'] = row['handout_error']
                if row['status'] in ('running', 'paused', 'failed', 'blocked'):
                    job.update(self._progress(row['id']))
                if row['kind'] == 'campus':
                    try:
                        claim = json.loads((self.workspace/'claims'/row['id']/'status.json').read_text(encoding='utf-8'))
                        job['claim'] = claim['status']
                    except (OSError, ValueError, KeyError):
                        pass
                started = row.get('attempt_started_at')
                finished = now if row['status'] == 'running' else row.get('attempt_finished_at')
                if started is not None and finished is not None:
                    job['elapsed_seconds'] = max(0, finished - started)
                jobs.append(job)
            running = bool(self._thread and self._thread.is_alive())
            return {'jobs': jobs, 'running': running, 'busy': running or self._exclusive is not None,
                    'active_job': self._focused_job(),
                    'active_jobs': list(self._active),
                    'paused': self._state['paused']}

    def _progress(self, job_id):
        from src.engine.progress import read_snapshot
        return read_snapshot(self.workspace/'jobs'/job_id)

    def _focused_job(self):
        return next((job_id for job_id in self._active if self._progress(job_id).get('stage') == 'asr'),
                    next(iter(self._active), None))

    def hardware_sample(self):
        with self._lock:
            job_id = self._focused_job()
        if job_id is None:
            return None
        path = self.workspace/'jobs'/job_id/'hardware-device.json'
        try:
            gpu = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            gpu = None
        if not isinstance(gpu, dict):
            gpu = None
        return dict(self._hardware.sample(gpu), job_id=job_id)

    def courses(self, campus=None):
        with self._idle_operation('courses'):
            return self._request('courses', campus=campus)

    def scan(self, course_ids=None):
        with self._idle_operation('scan'):
            rows = self._request('scan', course_ids=course_ids)
            with self._lock:
                seen = {job.get('sub_id') for job in self._state['jobs']}
                self._found = {row['id']: row for row in rows if row['id'] not in seen}
                return list(self._found.values())

    def _add(self, targets):
        with self._lock:
            if self._closed:
                raise ClientError('工作区正在关闭。')
            if self._exclusive:
                raise ClientError('请等当前操作完成后再加入队列。')
            known = {job.get('sub_id') for job in self._state['jobs']}
            now = max(time.time_ns(), 1 + max((int(r['id']) for r in self._state['jobs']), default=0))
            for index, item in enumerate(targets):
                if item.get('sub_id') and item['sub_id'] in known:
                    raise ClientError('课次已经在本机队列里。')
                self._state['jobs'].append(dict(item, id=str(now+index), status='queued'))
                known.add(item.get('sub_id'))
            self._save()
            self._start()
            self._idle.notify_all()
        return self.status()

    def enqueue(self, lecture_ids, *, plans=None):
        with self._lock:
            if not isinstance(lecture_ids, list) or not lecture_ids or len(set(lecture_ids)) != len(lecture_ids):
                raise ClientError('请选择要识别的课次。')
            chosen = set(lecture_ids)
            if not chosen.issubset(self._found):
                raise ClientError('课次列表已变化，请重新检查新回放。')
            targets = [dict(row, kind='campus') for sid, row in self._found.items() if sid in chosen]
            for target in targets:
                plan = (plans or {}).get(str(target['course_id']))
                if plan:
                    target['handout'] = plan
            result = self._add(targets)
            for sid in chosen:
                self._found.pop(sid, None)
            return result

    def enqueue_file(self, path, title='', course_title='本机导入'):
        path = Path(path).expanduser().resolve()
        if not path.is_file():
            raise ClientError('未找到所选音视频文件。')
        return self._add([{'kind': 'file', 'path': str(path), 'title': title or path.stem,
                           'course_title': course_title,
                           'date': datetime.now(ZoneInfo('Asia/Taipei')).date().isoformat()}])

    def _start(self):
        if (self._closed or self._state['paused'] or self._exclusive or (self._thread and self._thread.is_alive())
                or not any(job['status'] == 'queued' for job in self._state['jobs'])):
            return
        self._thread = threading.Thread(target=self._run_queue, name='icourse-windows-queue', daemon=True)
        self._thread.start()

    def _run_queue(self):
        try:
            with self._idle:
                while True:
                    pending = next((r for r in self._state['jobs'] if r['status'] == 'queued'), None)
                    if not self._active and (self._state['paused'] or pending is None):
                        return
                    ready = can_launch((self._progress(job_id).get('stage') for job_id in self._active), MAX_PARALLEL)
                    if pending is not None and ready and not self._state['paused']:
                        self._launch_job(pending)
                    else:
                        self._idle.wait(timeout=.35)
        finally:
            with self._lock:
                self._thread = None
                self._start()

    def _launch_job(self, job):
        job_id = job['id']
        job_root = self._job_store(job_id).root
        for name in ('pause', 'hardware-device.json', 'stage.json', 'acquisition-progress.json', 'resume-state.json'):
            (job_root/name).unlink(missing_ok=True)
        confirm_review = job_id in self._confirmed_review_jobs
        self._confirmed_review_jobs.discard(job_id)
        job.update(status='running', attempt_started_at=time.time())
        job.pop('attempt_finished_at', None)
        job.pop('error', None)
        self._save()
        thread = threading.Thread(target=self._run_job, args=(job, confirm_review), name=f'icourse-windows-{job_id}', daemon=True)
        self._active[job_id] = thread
        thread.start()

    def _run_job(self, job, confirm_review=False):
        try:
            payload = dict(job, confirm_review_retry=True) if confirm_review else dict(job)
            plan = payload.pop('handout', None)
            result = self._request('run', job=payload)
            if plan and result['status'] in ('awaiting_content_review', 'complete'):
                try:
                    self.materials.generate(self, 'local:'+job['id'], plan)
                except Exception:
                    result['handout_error'] = '自动润色失败，原文已保留。请在课程资料中重试。'
        except Exception as error:
            detail = str(error) if isinstance(error, ClientError) else type(error).__name__
            result = {'status': 'failed', 'error': detail}
        with self._idle:
            job.update(result)
            job['attempt_finished_at'] = time.time()
            self._active.pop(job['id'])
            if result['status'] in ('paused', 'blocked'):
                self._pause_locked()
            try:
                self._save()
            finally:
                self._idle.notify_all()

    def _pause_locked(self):
        self._state['paused'] = True
        self._confirmed_review_jobs.clear()
        for job_id in self._active:
            self._job_store(job_id).root.joinpath('pause').touch(exist_ok=True)

    def pause(self):
        with self._idle:
            if not (self._active or any(r['status'] == 'queued' for r in self._state['jobs'])):
                return self.status()
            self._pause_locked()
            self._save()
            self._idle.notify_all()
        return self.status()

    def resume(self, confirmed_review_ids=()):
        with self._lock:
            if self._closed:
                raise ClientError('工作区正在关闭。')
            if self._exclusive or (self._thread and self._thread.is_alive()):
                raise ClientError('正在保存检查点，请稍候。')
            blocked = {job['id'] for job in blocked_reviews(self._state['jobs'])}
            if blocked != set(confirmed_review_ids):
                raise ClientError('课次上次因摘要审查或修订状态未明确（SummaryReviewBlocked）而停止，请确认后再重试。')
            for job in self._state['jobs']:
                if job['status'] in ('paused', 'blocked', 'failed'):
                    if job['id'] in blocked:
                        self._confirmed_review_jobs.add(job['id'])
                    else:
                        self._confirmed_review_jobs.discard(job['id'])
                    job['status'] = 'queued'
                    job.pop('error', None)
            self._state['paused'] = False
            self._save()
            self._start()
        return self.status()

    @staticmethod
    def _note_sub_id(note, job):
        return note.get('sub_id') or (job.get('sub_id') if job.get('kind') == 'campus' else None)

    def list_notes(self):
        with self._cache_lock:
            rows = list(list_remote(self.workspace, self._key))
        with self._lock:
            for job in self._state['jobs']:
                store = self._job_store(job['id'])
                if not store.exists('note.enc'):
                    continue
                note = store.read('note.enc')
                sub_id = self._note_sub_id(note, job)
                row = ({key: note[key] for key in ('id', 'title', 'course_title', 'term_label', 'date', 'source', 'publishable')} |
                       {'status': job['status'], 'approved': bool(job.get('approval_sha256')),
                        'course_id': note.get('course_id'),
                        'review_version': self._review_version(note)})
                if sub_id:
                    row['sub_id'] = sub_id
                rows.append(row)
        return sorted(rows, key=lambda row: (row.get('date') or '', row['id']), reverse=True)

    def _local_job(self, note_id):
        if not re.fullmatch(r'local:[0-9]{1,24}', str(note_id)):
            raise ClientError('请选择一份本机笔记。')
        job = next((j for j in self._state['jobs'] if 'local:'+j['id'] == note_id), None)
        if job is None:
            raise ClientError('本机笔记不存在。')
        return job

    def related_corpus(self, catalog):
        with self._cache_lock:
            rows = remote_summaries(self.workspace, self._key)
        for row in catalog:
            if row['id'].startswith('local:'):
                rows.append(dict(row, summary=self.read_note(row['id'])['summary']))
        return [dict(id=row['id'], course_id=str(row.get('course_id') or ''), term=row.get('term_label'),
                     date=row.get('date'), course_title=row.get('course_title'), title=row.get('title'),
                     summary=row['summary']) for row in rows if row.get('summary')]

    def display_note(self, note_id):
        return self.materials.display(dict(self.read_note(note_id), id=note_id))

    def read_note(self, note_id):
        if str(note_id).startswith('data:'):
            with self._cache_lock:
                return read_remote(self.workspace, self._key, note_id)
        with self._lock:
            job = self._local_job(note_id)
            store = self._job_store(job['id'])
            note = store.read('note.enc')
            can_reprocess = (job['status'] == 'awaiting_content_review' and job['kind'] == 'campus'
                             and not job.get('approval_sha256') and note.get('publishable')
                             and store.exists('candidate.db.enc') and store.exists('manifest.enc')
                             and store.exists(job['course_id'] + '-' + job['sub_id'] + '.enc'))
            result = dict(note, review_version=self._review_version(note), can_reprocess=bool(can_reprocess),
                          approved=bool(job.get('approval_sha256')), status=job['status'])
            sub_id = self._note_sub_id(note, job)
            if sub_id:
                result['sub_id'] = sub_id
            return result

    @staticmethod
    def _review_version(note):
        return hashlib.sha256(json.dumps(note, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def reprocess(self, note_id, stage, version):
        if stage not in ('summary', 'figures', 'review'):
            raise ClientError('请选择处理阶段。')
        with self._idle_operation('reprocess'):
            with self._lock:
                job = self._local_job(note_id)
                note = self.read_note(note_id)
                if not note['can_reprocess'] or version != note['review_version']:
                    raise ClientError('笔记或审核状态已变化，请刷新。')
                request = dict(job, reprocess_stage=stage)
            return self._request('reprocess', job=request)

    def approve_many(self, versions):
        skipped = []
        for note_id, version in versions.items():
            try:
                if not version:
                    raise ClientError('缺少笔记版本。')
                self.approve(note_id, version)
            except (ClientError, OSError, ValueError):
                skipped.append(note_id)
        return skipped

    def approve(self, note_id, version=None):
        with self._lock:
            if self._closed:
                raise ClientError('工作区正在关闭。')
            if self._exclusive:
                raise ClientError('请等当前操作完成。')
            job = self._local_job(note_id)
            note = self.read_note(note_id)
            if version is not None and (version != note['review_version'] or note['approved']
                                        or job['status'] != 'awaiting_content_review'):
                raise ClientError('笔记或审核状态已变化，请刷新。')
            if not note.get('publishable') or job['status'] not in ('awaiting_content_review', 'awaiting_publication'):
                raise ClientError('此笔记尚不能进入发布。')
            candidate = self._job_store(job['id']).read_bytes('candidate.db.enc')
            previous = dict(job)
            job.update(approval_sha256=hashlib.sha256(note['summary'].encode()).hexdigest(),
                       approval_candidate_sha256=hashlib.sha256(candidate).hexdigest(),
                       status='awaiting_publication')
            if note.get('publication_identity'):
                job['approval_publication_identity'] = note['publication_identity']
            else:
                job.pop('approval_publication_identity', None)
            try:
                self._save()
            except Exception:
                job.clear()
                job.update(previous)
                raise

    def _approved_job(self, note_id):
        job = self._local_job(note_id)
        if job['status'] != 'awaiting_publication' or not job.get('approval_sha256'):
            raise ClientError('发布前请先审核通过。')
        return job

    def compare_remote(self, note_id):
        # Batch dialog can compare several lectures simultaneously. Comparison
        # is read-only and uses the immutable candidate of an approved job.
        with self._lock:
            request = dict(self._approved_job(note_id))
        return self._request('compare', job=request)

    def keep_remote(self, note_id, *, remote_sha256):
        with self._idle_operation('keep_remote'):
            with self._lock:
                job = self._approved_job(note_id)
                request = dict(job, remote_sha256=remote_sha256)
            result = self._request('keep_remote', job=request)
            with self._lock:
                job.update(status='superseded')
                job.pop('publication_issue', None)
                self._save()
            return result

    def _publish_one(self, note_id, *, overwrite_sha256=None, expected_sha256=None, email=False, dry_run=False):
        with self._lock:
            job = self._approved_job(note_id)
            request = dict(job, overwrite_sha256=overwrite_sha256, expected_sha256=expected_sha256,
                           email=bool(email and not dry_run), dry_run=dry_run)
        try:
            result = self._request('publish', job=request)
        except ClientError as error:
            if not dry_run:
                with self._lock:
                    job['publication_issue'] = str(error)
                    job['publication_checked_at'] = time.time_ns()
                    self._save()
            raise
        if not dry_run:
            with self._lock:
                job['status'] = result['status']
                job.pop('publication_issue', None)
                if result.get('email_status') in ('unconfirmed', 'receipt_pending', 'not_sent'):
                    job['publication_issue'] = result['message']
                    job['publication_checked_at'] = time.time_ns()
                self._save()
        return result

    def publish(self, note_id, *, overwrite_sha256=None, expected_sha256=None, email=False, dry_run=False):
        with self._idle_operation('publish'):
            return self._publish_one(note_id, overwrite_sha256=overwrite_sha256, expected_sha256=expected_sha256,
                                     email=email, dry_run=dry_run)

    def publish_many(self, requests, *, email=False, dry_run=False):
        ids = [request['note_id'] for request in requests]
        if not ids or len(set(ids)) != len(ids):
            raise ClientError('请选择要推送的课次。')
        with self._idle_operation('publish'):
            results = []
            for request in requests:
                try:
                    result = self._publish_one(request['note_id'], overwrite_sha256=request.get('overwrite_sha256'),
                                               expected_sha256=request.get('expected_sha256'), email=email, dry_run=dry_run)
                except ClientError as error:
                    result = {'status': 'failed', 'message': str(error)}
                results.append(dict(result, note_id=request['note_id']))
            return {'results': results}

    def _attention_items(self):
        items = list(self._cloud_items)
        for job in self._state['jobs']:
            status = job['status']
            kind = None
            if job.get('publication_issue'):
                title, detail, kind = '推送或邮件待核对', job['publication_issue'], 'publication'
                version = job.get('publication_checked_at', '')
            elif status in ('failed', 'blocked'):
                title, detail, kind = '识别待处理', job.get('error', ''), 'recognition'
                version = job.get('attempt_finished_at', '')
            elif status in ('awaiting_content_review', 'awaiting_publication'):
                title = '待审核' if status == 'awaiting_content_review' else '待推送'
                detail, kind = ' · '.join((job['date'], job['title'])), 'review' if status == 'awaiting_content_review' else 'publication'
                version = job.get('approval_sha256', '')
            if kind:
                item = {'id': f'{kind}:{job["id"]}:{status}:{version}', 'kind': kind,
                        'title': title+' · '+job['course_title'], 'detail': detail}
                if kind == 'review':
                    item['note_id'] = 'local:'+job['id']
                items.append(item)
        return items

    def attention(self):
        if (self.work.load()['values'].get('DB_ENCRYPTION_KEY') and time.monotonic()-self._cloud_checked >= 300
                and self._cloud_lock.acquire(blocking=False)):
            try:
                self._cloud_checked = time.monotonic()
                try:
                    items = self._request('cloud')
                except ClientError:
                    items = [{'id': 'cloud:unavailable', 'kind': 'sync', 'title': '无法读取云端运行状态',
                              'detail': '请检查 GitHub 登录和网络。'}]
                with self._lock:
                    self._cloud_items = items
            finally:
                self._cloud_lock.release()
        with self._lock:
            acknowledged = self._state.get('acknowledged_attention', [])
            return [item for item in self._attention_items() if item['id'] not in acknowledged]

    def acknowledge_attention(self, ids):
        with self._lock:
            current = {item['id'] for item in self._attention_items()}
            acknowledged = set(self._state.get('acknowledged_attention', []))
            self._state['acknowledged_attention'] = sorted(current.intersection(acknowledged.union(ids)))
            self._save()

    def sync_notes(self, *, share_titles=False, update_shared_titles=False):
        with self._idle_operation('sync'), self._cache_lock:
            extra = {}
            if share_titles:
                extra['share_titles'] = True
            if update_shared_titles:
                extra['update_shared_titles'] = True
            return self._request('sync', extra=extra or None)

    def local_title_candidates(self):
        from windows_app.library import local_title_rows
        with self._cache_lock:
            return local_title_rows(self.workspace, self._key)

    def save_local_title(self, sub_id, topic):
        from windows_app.library import save_local_title
        with self._cache_lock:
            try:
                return save_local_title(self.workspace, self._key, sub_id, topic)
            except ValueError as error:
                raise ClientError(str(error)) from None

    def list_annotations(self, *, lecture_key=None, course=None, tag=None, unresolved_only=False):
        return annotations_mod.list_active(
            self._annotations_store,
            lecture_key=lecture_key,
            course=course,
            tag=tag,
            unresolved_only=unresolved_only,
        )

    def upsert_annotation(self, payload):
        return annotations_mod.upsert_item(self._annotations_store, payload)

    def delete_annotation(self, ann_id):
        return annotations_mod.delete_item(self._annotations_store, ann_id)

    def annotations_for_note(self, note_id, note=None):
        sub_id = (note or {}).get('sub_id')
        lkey = annotations_mod.canonical_lecture_key(sub_id=sub_id, note_id=note_id)
        return annotations_mod.list_active(self._annotations_store, lecture_key=lkey, note_id=note_id)

    def export_markdown(self, note_id, path, *, include_annotations=True, **options):
        note = export_payload(self, note_id, **options)
        anns = self.annotations_for_note(note_id, note) if include_annotations else []
        write_markdown(note, path, annotations=anns, include_annotations=include_annotations,
                       include_transcript=options.get('transcript', False))

    def export_annotations_markdown(self, path, *, items=None, title='课程标记与疑点汇总'):
        records = self.list_annotations() if items is None else items
        text = annotations_mod.render_summary_markdown(records, title=title)
        Path(path).write_text(text, encoding='utf-8')

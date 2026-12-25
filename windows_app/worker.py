"""One private worker process per client operation, with a settings snapshot."""
from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from functools import partial
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from zoneinfo import ZoneInfo

from windows_app.settings import ClientError, DEFAULT_REPOSITORY, DEFAULT_VAD, ROOT, resolve_workspace_mode, worker_executable
from src.engine.manifest import CHECKPOINT_COMPAT_VERSION


def _is_personal_workspace(settings):
    return resolve_workspace_mode(settings) == 'personal'


def _read_low_memory_asr(root):
    if not root:
        return False
    prefs_path = Path(root) / 'ui-preferences.json'
    if not prefs_path.is_file():
        return False
    try:
        data = json.loads(prefs_path.read_text(encoding='utf-8'))
        return bool(isinstance(data, dict) and data.get('low_memory_asr'))
    except (OSError, ValueError):
        return False


def configure(settings, *, model_download=False, root=None):
    from windows_app import cuda_setup
    try:
        cuda_setup.ensure_managed_paths()
    except RuntimeError:
        pass
    try:
        local_bin = str(Path.home() / '.local' / 'bin')
        if Path(local_bin).is_dir() and local_bin.casefold() not in os.environ.get('PATH', '').casefold():
            os.environ['PATH'] = local_bin + os.pathsep + os.environ.get('PATH', '')
    except RuntimeError:
        pass
    values = settings['values']
    os.environ.update({name: value for name, value in values.items() if name not in ('model', 'vad_model')})
    for old, active in (('STUID', 'StuId'), ('UISPSW', 'UISPsw')):
        if old in values:
            os.environ[active] = values[old]
    low_mem = '1' if _read_low_memory_asr(root) else '0'
    os.environ.update(GITHUB_REPOSITORY=values.get('GITHUB_REPOSITORY', DEFAULT_REPOSITORY),
                      DB_ENCRYPTION_KEY=values.get('DB_ENCRYPTION_KEY', ''),
                      SILERO_VAD_PATH=values.get('vad_model') or str(DEFAULT_VAD),
                      AGY_ENABLED=values.get('AGY_ENABLED', 'false'),
                      AGY_MODEL=values.get('AGY_MODEL', ''),
                      ICOURSE_QWEN_LOW_MEMORY=low_mem,
                      SEND_EMAIL='false', PUBLISH_RESULTS='false', SUMMARY_FIGURES='true',
                      HF_HUB_OFFLINE='0' if model_download else '1',
                      HF_HUB_DISABLE_TELEMETRY='1', GIT_TERMINAL_PROMPT='0')


def prepare_model(settings):
    import threading
    import huggingface_hub
    from huggingface_hub import snapshot_download
    from src.ai.qwen_model import MODEL, REVISION
    from windows_app import cuda_setup
    from windows_app.cuda import MODEL_FILES, REQUIRED_MODEL_FILES, resolve_model

    if settings['values'].get('model'):
        raise ClientError('已选择本机模型目录。请在设置中选择使用自动缓存后再下载。')

    started_at = time.time()
    cuda_setup.write_env_progress(
        'model',
        active=True,
        stage='preparing',
        stage_label='正在连接模型仓库…',
        percent=0.0,
        detail=MODEL,
        started_at=started_at,
    )

    state_lock = threading.Lock()
    file_bars: dict[int, dict] = {}
    overall = {'done': 0, 'total': 0, 'last_emit': 0.0, 'detail': ''}

    def emit(force: bool = False) -> None:
        now = time.monotonic()
        with state_lock:
            if not force and (now - overall['last_emit']) < 0.25:
                return
            overall['last_emit'] = now
            downloaded = sum(b['current'] for b in file_bars.values())
            total = sum(b['total'] for b in file_bars.values() if b['total'] > 0)
            detail = overall['detail']
            if overall['total'] > 0:
                prefix = f'({overall["done"]}/{overall["total"]}) '
                detail = (prefix + detail).strip() if detail else f'已完成 {overall["done"]}/{overall["total"]} 个文件'
            pct: float | None = None
            if total > 0:
                pct = min(97.0, (downloaded / total) * 97.0)
            elif overall['total'] > 0:
                pct = min(97.0, (overall['done'] / overall['total']) * 97.0)
        cuda_setup.write_env_progress(
            'model',
            active=True,
            stage='downloading',
            stage_label='正在下载 Qwen3-ASR-1.7B 权重…',
            percent=pct,
            downloaded_bytes=downloaded if downloaded > 0 else None,
            total_bytes=total if total > 0 else None,
            detail=detail,
            started_at=started_at,
        )

    class _SnapshotProgressTqdm:
        _cls_lock = threading.RLock()

        def __init__(self, *args, **kwargs):
            self._is_bytes = kwargs.get('unit') == 'B'
            self._desc = str(kwargs.get('desc') or '').strip()
            self._total = int(kwargs.get('total') or 0)
            self._current = int(kwargs.get('initial') or 0)
            self._id = id(self)
            with state_lock:
                if self._is_bytes:
                    file_bars[self._id] = {'current': self._current, 'total': self._total}
                    if self._desc:
                        overall['detail'] = self._desc
                else:
                    if self._total > 0:
                        overall['total'] = max(overall['total'], self._total)
                    overall['done'] = max(overall['done'], self._current)
            emit(force=False)

        def update(self, n=1):
            delta = int(n or 0)
            with state_lock:
                self._current += delta
                if self._is_bytes:
                    entry = file_bars.setdefault(self._id, {'current': 0, 'total': self._total})
                    entry['current'] = self._current
                    if self._total > 0:
                        entry['total'] = self._total
                else:
                    overall['done'] = self._current
            emit(force=False)

        def set_description(self, desc=None, refresh=True):
            if desc:
                with state_lock:
                    self._desc = str(desc).strip()
                    if self._is_bytes:
                        overall['detail'] = self._desc
            if refresh:
                emit(force=False)

        def set_postfix_str(self, *_args, **_kwargs):
            pass

        def refresh(self, **_kwargs):
            emit(force=False)

        def close(self):
            emit(force=True)

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            self.close()
            return False

        @classmethod
        def get_lock(cls):
            return cls._cls_lock

        @classmethod
        def set_lock(cls, lock):
            cls._cls_lock = lock

    try:
        # Sync huggingface_hub's cached ENDPOINT with the runtime mirror choice.
        hf_constants = getattr(huggingface_hub, 'constants', None)
        if hf_constants is not None and hasattr(hf_constants, 'ENDPOINT'):
            hf_constants.ENDPOINT = os.environ.get('HF_ENDPOINT') or 'https://huggingface.co'
        path = snapshot_download(
            MODEL,
            revision=REVISION,
            allow_patterns=MODEL_FILES,
            tqdm_class=_SnapshotProgressTqdm,
        )
        # Self-heal partial cached snapshots missing required config files (e.g. preprocessor_config.json).
        missing_required = [name for name in REQUIRED_MODEL_FILES if not (Path(path) / name).is_file()]
        if missing_required:
            hf_download = getattr(huggingface_hub, 'hf_hub_download', None)
            if hf_download is None:
                from huggingface_hub import hf_hub_download as hf_download
            for filename in missing_required:
                hf_download(MODEL, filename=filename, revision=REVISION, force_download=True)
        cuda_setup.write_env_progress(
            'model',
            active=True,
            stage='verifying',
            stage_label='正在校验模型权重完整性…',
            percent=98.0,
            detail=MODEL,
            started_at=started_at,
        )
        resolved = str(resolve_model(path))
    except Exception as err:
        cuda_setup.write_env_progress(
            'model',
            active=False,
            stage='error',
            stage_label='模型下载失败',
            percent=None,
            detail='',
            started_at=started_at,
            error=str(err),
        )
        raise

    cuda_setup.write_env_progress(
        'model',
        active=False,
        stage='done',
        stage_label='Qwen3-ASR-1.7B 权重已就绪',
        percent=100.0,
        detail=resolved,
        started_at=started_at,
    )
    return {'model_path': resolved}


def claim_job(root, settings, job):
    from scripts.local_history.storage import Store, atomic
    from scripts.production_db import publish
    from src.data.database import Database
    from src.runtime.local_claims import is_active, make

    require_remote(settings)
    target = _target(job)
    store = Store(root/'claims'/job['id'], settings['local_key'])
    with store.lock():
        if store.exists('claim.enc') and is_active(store.read('claim.enc')['value']):
            return {'status': 'claimed'}
        try:
            with TemporaryDirectory(dir=store.root) as temp:
                path = Path(temp)/'claim.db'
                key, value = make(target['course_id'], target['sub_id'])
                with closing(Database(str(path)).conn) as conn, conn:
                    conn.execute('INSERT INTO meta(key,value) VALUES (?,?)', (key, value))
                publish(path)
            store.save('claim.enc', {'value': value})
            result = {'status': 'claimed'}
        except Exception:
            result = {'status': 'claim_failed'}
        atomic(store.root/'status.json', json.dumps(result).encode())
        return result


def _start_claim(root, settings, job):
    options = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {}
    request = json.dumps({'command': 'claim', 'root': str(root), 'settings': {k: v for k, v in settings.items() if k != 'ai'}, 'job': job}).encode()
    try:
        child = subprocess.Popen([worker_executable(), '-m', 'windows_app.worker'], cwd=ROOT,
                                 stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options)
        with child.stdin as stdin:
            stdin.write(request)
    except OSError:
        pass


def require_remote(settings):
    if not settings['values'].get('DB_ENCRYPTION_KEY'):
        raise ClientError('请先在设置里关联已有笔记库的数据库密钥。')


def current_courses(settings):
    from src.api.personal_courses import my_courses
    from src.runtime.desktop_checks import check_campus
    from src.runtime.local_setup import validate_input

    try:
        login = validate_input({k: v for k, v in settings['values'].items() if v})
    except ValueError:
        raise ClientError('请检查校园账号及二次验证密钥格式。') from None
    rows = []
    status = check_campus(login, on_verified=lambda vpn: rows.extend(my_courses(vpn)))
    if status not in ('direct', 'webvpn'):
        raise ClientError({
            'missing': '请先在设置中填写校园账号和密码。',
            'rejected': '请核对校园账号和密码。',
            'otp_required': '请在设置中填写已绑定的二次验证密钥。',
            'otp_rejected': '二次验证失败，请检查密钥和系统时间。',
            'otp_invalid': '请检查二次验证密钥格式。',
            'captcha_required': '学校要求输入图形验证码，请先在浏览器完成一次 UIS 登录。',
        }.get(status, '无法读取本学期课表，请检查校园网络或使用默认订阅。'))
    return rows


def scan_courses(course_ids, meta, defaults):
    from src.data.replay_catalog import parse_course_ids
    from src.pipeline.history_refresh import numeric
    if course_ids is not None:
        if not isinstance(course_ids, list) or not course_ids:
            raise ClientError('请至少选择一门课程。')
        return list(dict.fromkeys(numeric(c) for c in course_ids))
    raw = (meta.get('subscribed_course_ids') or meta.get('course_ids') or '').strip()
    return [numeric(c) for c in (parse_course_ids(raw) if raw else map(str, defaults))]


def _build_local_scan_catalog(root, settings):
    from scripts.local_history.storage import Store
    from src.data.replay_catalog import ReplayCatalog, ReplayState

    lectures = {}
    q_store = Store(root / 'queue', settings['local_key'])
    if q_store.exists('queue.enc'):
        state = q_store.read('queue.enc')
        for row in (state.get('jobs') or []):
            sid = str(row.get('sub_id') or '').strip()
            cid = str(row.get('course_id') or '').strip()
            if sid and cid and row.get('status') in ('complete', 'published', 'awaiting_content_review', 'awaiting_publication', 'no_content'):
                lectures[sid] = ReplayState(cid, True, False)
    return ReplayCatalog({}, lectures)


def scan(root, settings, course_ids=None):
    from scripts.local_history.runtime import check_actions
    from scripts.local_history.scan_baseline import ScanBaselineUnavailable, ScanReadBudget, load_scan_catalog
    from src.api.auth_recovery import initial_authenticated_session
    from src.api.media_client import create_media_client
    from src.api.webvpn import WebVPNSession
    from src.pipeline.history_refresh import numeric
    from src.runtime import config
    from src.runtime.campus_access import choose_access_mode
    from src.runtime.session_rules import lecture_is_selected

    personal = _is_personal_workspace(settings)
    if course_ids is None and (personal or settings.get('local_course_mode') == 'custom'):
        raw_local = settings['values'].get('COURSE_IDS', '')
        course_ids = list(filter(None, raw_local.split(','))) if raw_local else None
        if not personal and not course_ids:
            raise ClientError('请先选择本地课程，或使用本学期选课。')
    if not (config.STUDENT_ID and config.PASSWORD):
        raise ClientError('请先填写校园账号。')
    if personal:
        catalog = _build_local_scan_catalog(root, settings)
        if not course_ids:
            # In personal mode without explicit IDs, fall back to enrolled semester courses.
            enrolled = current_courses(settings)
            course_ids = [str(c.get('id') or '') for c in enrolled if c.get('id')]
            if not course_ids:
                raise ClientError('本学期未查询到选课，请在「课程订阅」填写课程 ID。')
    else:
        require_remote(settings)
        actions_budget = ScanReadBudget(18)
        try:
            check_actions(os.environ['GITHUB_REPOSITORY'], read=actions_budget.read)
        except (OSError, subprocess.SubprocessError, ValueError):
            raise ClientError('无法检查 GitHub Actions 状态，请检查网络和 GitHub 登录后重试。') from None
        with TemporaryDirectory(dir=root) as temp:
            baseline = Path(temp) / 'baseline.db'
            try:
                _, catalog = load_scan_catalog(baseline, root / 'scan-baseline')
            except ScanBaselineUnavailable as error:
                raise ClientError(str(error)) from None
    courses = scan_courses(course_ids, catalog.subscriptions, config.COURSE_IDS)
    if not courses:
        raise ClientError('没有订阅课程。请在设置里填写课程 ID。')
    mode = choose_access_mode('auto')
    vpn = initial_authenticated_session(max_attempts=1, factory=partial(WebVPNSession, access_mode=mode))
    client = None
    try:
        client = create_media_client(vpn, access_mode=mode)
        today = datetime.now(ZoneInfo('Asia/Taipei')).date().isoformat()
        found = []
        for course in courses:
            detail = client.get_course_detail(course)
            for row in detail['lectures']:
                sid = numeric(str(row['sub_id']))
                old = catalog.lectures.get(sid)
                if ((old and (course != old.course_id or old.has_summary or old.deleted)) or not row['has_playback'] or row['date'] > today
                        or not lecture_is_selected(course, row, config.COURSE_SESSION_RULES,
                            config.COURSE_SESSION_OVERRIDE_DATES, exclusions=config.COURSE_SESSION_EXCLUSIONS)):
                    continue
                if client.get_video_url(course, sid):
                    found.append({'id': sid, 'sub_id': sid, 'course_id': course, 'date': row['date'],
                                  'title': row['sub_title'], 'course_title': detail['title']})
        return sorted(found, key=lambda row: (row['date'], int(row['id'])), reverse=True)
    finally:
        if client is not None:
            client.close_media_session()
        vpn.session.close()


def _engine(settings):
    from scripts.local_history.storage import file_hash, tree_hash
    from windows_app.cuda import cuda_identity, resolve_model
    model = resolve_model(settings['values'].get('model'))
    gpu = cuda_identity()
    vad = Path(settings['values'].get('vad_model') or DEFAULT_VAD)
    if not vad.is_file():
        raise ClientError('缺少 Silero VAD 文件。')
    identity = dict(gpu, kind='torch_cuda',
                    weights_hash=tree_hash(model, ['*.safetensors', '*.json', '*.txt']),
                    vad_sha256=file_hash(vad))
    return model, identity


def _target(job):
    from src.engine.manifest import lecture_target
    return lecture_target(job['course_id'], job['sub_id'], job['date'], preview_only=True)


def _write_resume_state(root, resuming):
    from src.engine.progress import StageProgress
    StageProgress(Path(root)).mark_resuming(resuming)


def _summary_provider_snapshot(settings, config_mod):
    from src.ai.agy_provider import is_agy_enabled, normalize_agy_model
    from src.engine.manifest import provider_configuration
    values = (settings or {}).get('values') or {}
    agy_enabled = is_agy_enabled(values) or is_agy_enabled()
    agy_model = normalize_agy_model(values.get('AGY_MODEL') or os.environ.get('AGY_MODEL')) if agy_enabled else None
    from windows_app.ai_services import routes
    selected = {} if agy_enabled else routes((settings or {}).get('ai', {}))
    providers = None if selected or config_mod is None else config_mod.resolve_model_providers()
    return provider_configuration(
        agy_enabled=agy_enabled,
        agy_model=agy_model,
        routes=selected or None,
        providers=providers,
    )


def reconcile_campus_manifest(manifest, *, frozen, source_hash, has_finalized_output=False,
                              summary_provider=None, compat_version=None):
    """Compatibility wrapper around the shared checkpoint reconciliation."""
    from src.engine.manifest import CHECKPOINT_COMPAT_VERSION as CURRENT, reconcile_checkpoint
    try:
        return reconcile_checkpoint(
            manifest, frozen=frozen, source_hash=source_hash,
            has_finalized_output=has_finalized_output, summary_provider=summary_provider,
            compat_version=CURRENT if compat_version is None else compat_version,
        )
    except ValueError as error:
        raise ClientError(str(error)) from None


def configure_ai(settings):
    from src.ai import desktop_api
    from src.ai.agy_provider import is_agy_enabled
    from windows_app.ai_services import routes
    selected = {} if is_agy_enabled() else routes((settings or {}).get('ai', {}))
    desktop_api.configure(json.dumps(selected) if selected else '')


def _campus(store, settings, job, model, identity, paused):
    from scripts.local_history.runtime import process
    from scripts.local_history.storage import tree_hash
    from scripts.production_db import load_remote
    from src.runtime import config
    from src.engine.stages import NO_CONTENT
    from windows_app.library import note_payload
    from scripts.local_history.providers import create_transcriber

    configure_ai(settings)
    personal = _is_personal_workspace(settings)
    if not personal:
        require_remote(settings)
    target = _target(job)
    rules = {name: os.environ.get(name, '') for name in ('COURSE_IDS', 'COURSE_SESSION_RULES',
              'COURSE_SESSION_EXCLUSIONS', 'COURSE_SESSION_OVERRIDE_DATES')}
    from src.engine.manifest import frozen_job
    frozen = frozen_job(run_id=job['id'], model_path=str(model), backend=identity,
                        targets=[target], repository='personal' if personal else os.environ['GITHUB_REPOSITORY'],
                        cloud_review=bool(config.DOUBAO_ASR_API_KEY), session_rules=rules)
    source_hash = tree_hash(ROOT, ['src/**/*.py', 'scripts/local_history/*.py', 'windows_app/torch_backend.py',
                                   'windows_app/worker.py', 'prompts/**/*'])
    tag = job['course_id'] + '-' + job['sub_id']
    prior = store.read(tag + '.enc') if store.exists(tag + '.enc') else {}
    resuming = bool(isinstance(prior, dict) and (
        prior.get('spec') or prior.get('rows') or prior.get('ppt_complete') or prior.get('final_rows')
    ))
    _write_resume_state(store.root, resuming)
    summary_provider = _summary_provider_snapshot(settings, config)
    manifest = None
    if store.exists('manifest.enc'):
        existing_manifest = store.read('manifest.enc')
        has_asr_progress = bool(isinstance(prior, dict) and (prior.get('rows') or prior.get('final_rows')))
        has_finalized = store.exists('review.enc') or store.exists('note.enc')
        try:
            manifest, migrated = reconcile_campus_manifest(
                existing_manifest,
                frozen=frozen,
                source_hash=source_hash,
                has_finalized_output=has_finalized,
                summary_provider=summary_provider,
            )
            if migrated:
                store.save('manifest.enc', manifest)
        except ClientError:
            if has_asr_progress or has_finalized:
                raise
            # No ASR blocks or finalized outputs exist yet: safe to rebuild after model repair or setting change.
            for stale_name in ('manifest.enc', 'baseline.db.enc', tag + '.enc'):
                (store.root / stale_name).unlink(missing_ok=True)
            for db_name in ('candidate.db', 'candidate.db-wal', 'candidate.db-shm'):
                (store.root / tag / db_name).unlink(missing_ok=True)
            resuming = False
            _write_resume_state(store.root, False)
    if manifest is None:
        with TemporaryDirectory(dir=store.root) as temp:
            baseline = Path(temp) / 'baseline.db'
            if personal:
                from src.data.database import Database
                with closing(Database(str(baseline)).conn):
                    pass
                revision = 'personal'
            else:
                revision = load_remote(baseline)
                with closing(sqlite3.connect(baseline)) as conn:
                    row = conn.execute('select course_id,summary,deleted_at from lectures where sub_id=?',
                                       (job['sub_id'],)).fetchone()
                if row and (str(row[0]) != job['course_id'] or row[1] or row[2]):
                    raise ClientError('云端已处理或忽略这堂课，请重新检查新回放。')
            store.save_bytes('baseline.db.enc', baseline.read_bytes())
        manifest = dict(
            frozen,
            baseline_revision=revision,
            source_sha256=source_hash,
            initial_source_sha256=source_hash,
            summary_provider=summary_provider,
            initial_summary_provider=summary_provider,
            checkpoint_compat_version=CHECKPOINT_COMPAT_VERSION,
        )
        store.save('manifest.enc', manifest)
    if not paused() and not personal:
        _start_claim(store.root.parents[1], settings, job)
    outcome = process(store, manifest, target, time.monotonic()+36000,
                      transcriber_factory=partial(create_transcriber, 'torch_cuda', identity=identity),
                      pause_requested=paused, confirm_review_retry=bool(job.get('confirm_review_retry')))
    candidate = store.root / tag / 'candidate.db'
    if outcome == NO_CONTENT:
        for name in ('audio.raw', 'candidate.db', 'candidate.db-wal', 'candidate.db-shm'):
            (candidate.parent / name).unlink(missing_ok=True)
        return {'status': 'no_content'}
    note = note_payload(candidate, job['course_id'], job['sub_id'])
    store.save_bytes('candidate.db.enc', candidate.read_bytes())
    store.save('note.enc', dict(note, id='local:'+job['id'], publishable=not personal))
    for name in ('audio.raw', 'candidate.db', 'candidate.db-wal', 'candidate.db-shm'):
        (candidate.parent / name).unlink(missing_ok=True)
    return {'status': 'complete' if personal else 'awaiting_content_review'}


def _local_file(store, settings, job, model, identity, paused):
    from scripts.local_history.gpu_lock import exclusive_gpu
    from scripts.local_history.runtime import Paused
    from scripts.local_history.storage import file_hash
    from src.engine.progress import StageProgress
    from src.pipeline.pcm_recognition import pcm_sha256, plan_pcm, recognize_pcm_blocks
    from src.pipeline.prepared_lecture import finalize_recognition, results_from_rows
    from src.runtime.audio_preparation import downmix_outputs, resolve_channel_phase
    from src.runtime import config
    from scripts.local_history.providers import create_transcriber

    audio = store.root / 'audio.raw'
    initial = file_hash(job['path'])
    frozen = {'file': initial, 'backend': identity, 'model_path': str(model)}
    state = store.read('file-state.enc') if store.exists('file-state.enc') else {
        'frozen': frozen, 'rows': [], 'review': {}}
    if state['frozen'] != frozen:
        raise ClientError('录音、模型或 CUDA 环境已变化，恢复已停止。')
    resuming = store.exists('file-state.enc') and ('plan' in state or bool(state.get('rows')))
    _write_resume_state(store.root, resuming)

    progress = StageProgress(store.root)

    deadline = time.monotonic() + 36000

    def remaining():
        if paused() or time.monotonic() >= deadline:
            raise Paused('Local file paused at a checkpoint')
        return deadline - time.monotonic()

    if 'plan' not in state:
        progress.stage('acquisition')
        progress.acquisition('audio_decode', 0)
        remaining()
        cmd = ['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-xerror', '-y', '-i', job['path']]
        cmd += downmix_outputs(str(audio), with_side=True)
        with subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as child:
            try:
                reported = 0.0
                while child.poll() is None:
                    remaining()
                    now = time.monotonic()
                    if now - reported >= 1 and audio.exists():
                        size = audio.stat().st_size
                        progress.acquisition('audio_decode', size)
                        progress.stage('acquisition', decoded_bytes=size)
                        reported = now
                    time.sleep(.2)
            except BaseException:
                child.kill()
                raise
            if child.returncode:
                raise ClientError('FFmpeg 无法解码所选录音。')
        if file_hash(job['path']) != initial:
            raise ClientError('输入文件在解码期间已变化。')
        resolve_channel_phase(str(audio))
        samples, extra = divmod(audio.stat().st_size, 4)
        if not samples or extra:
            raise ClientError('解码后的录音不完整。')
        progress.stage('vad')
        transcriber = create_transcriber('torch_cuda', model, identity=identity)
        state['plan'] = plan_pcm(transcriber, audio, selection={'course_id':'0','sub_id':'0'},
                                 audio_seconds=samples/16000, terms=[], run_id=job['id'],
                                 reference={'kind':'local'}, timeout_remaining=remaining)
        store.save('file-state.enc', state)
    plan = state['plan']
    if pcm_sha256(audio) != plan['audio_sha256']:
        raise ClientError('PCM 指纹与检查点不一致。')

    def save():
        store.save('file-state.enc', state)

    def save_rows(rows):
        state['rows'] = rows
        save()
        progress.blocks(plan, rows)

    progress.stage('gpu_wait')
    with exclusive_gpu(check=remaining):
        progress.begin_asr(plan, state['rows'])
        local_transcriber = create_transcriber('torch_cuda', model, identity=identity)
        try:
            recognize_pcm_blocks(local_transcriber, plan, audio,
                                 state['rows'], save_rows, timeout_remaining=remaining, batch_size=1)
        finally:
            local_transcriber.release_model()
    remaining()
    progress.stage('asr_fallback')
    material = finalize_recognition({'plan': plan, 'media_seconds': plan['audio_seconds'], 'review_scope': 'theory'},
        results_from_rows(plan, state['rows']), audio=str(audio), review=state['review'],
        checkpoint=save, api_key=config.DOUBAO_ASR_API_KEY)
    transcript = material['transcript']
    store.save('note.enc', {'id':'local:'+job['id'], 'title':job['title'], 'course_title':job['course_title'],
        'term_label':'本机导入', 'date':job['date'], 'summary':transcript, 'transcript':transcript,
        'coverage':material['recognition_coverage'], 'source':'local', 'publishable':False})
    audio.unlink(missing_ok=True)
    return {'status':'complete'}


def reprocess_note(root, settings, job):
    from scripts.local_history.storage import Store
    from scripts.local_history.reprocess import reprocess_locked
    if job['kind'] != 'campus' or job['status'] != 'awaiting_content_review' or job.get('approval_sha256'):
        raise ClientError('仅可重新处理待审核的本机课程。')
    configure_ai(settings)
    store = Store(root / 'jobs' / job['id'], settings['local_key'])
    with store.lock():
        manifest = store.read('manifest.enc')
        target = _target(job)
        if (manifest['repository'].lower() != os.environ['GITHUB_REPOSITORY'].lower()
                or not any(all(t[k] == target[k] for k in ('course_id', 'sub_id', 'date'))
                           for t in manifest['targets'])):
            raise ClientError('课次或同步仓库已变化，请核对。')
        os.environ['COURSE_IDS'] = target['course_id']
        os.environ['DATA_DIR'] = str(store.root / 'scratch')
        from src.pipeline.summary_review import SummaryReviewBlocked
        try:
            reprocess_locked(store, manifest, target, job['reprocess_stage'])
        except SummaryReviewBlocked:
            raise ClientError('模型审核受阻或上次请求尚未确认，请先核对调用记录，避免重复计费。') from None
    return {'status': 'awaiting_content_review'}


def run_job(root, settings, job):
    from scripts.local_history.runtime import Paused, PreflightBlocked
    from scripts.local_history.storage import Store, atomic

    store = Store(root / 'jobs' / job['id'], settings['local_key'])
    with store.lock():
        if store.exists('note.enc'):
            return {'status': 'complete' if (_is_personal_workspace(settings) or job['kind'] != 'campus') else 'awaiting_content_review'}
        paused = (store.root / 'pause').is_file
        if paused():
            return {'status':'paused'}
        model, identity = _engine(settings)
        device = {'name': identity['name'], 'uuid': identity.pop('uuid', None)}
        atomic(store.root/'hardware-device.json', json.dumps(device, ensure_ascii=False).encode())
        try:
            run = _campus if job['kind'] == 'campus' else _local_file
            return run(store, settings, job, model, identity, paused)
        except Paused:
            return {'status':'paused'}
        except PreflightBlocked:
            return {'status':'blocked', 'error':'云端课堂任务正在运行。任务结束后可以继续。'}


def main():
    from scripts.local_history.runtime import PreflightBlocked
    from windows_app.cuda import CudaUnavailable
    from windows_app.library import sync
    from windows_app.settings import diagnostic

    try:
        data = json.loads(sys.stdin.buffer.read())
        root = Path(data['root'])
        settings = data['settings']
        command = data['command']
        configure(settings, model_download=command == 'prepare_model', root=root)
        with open(os.devnull, 'w') as sink, redirect_stdout(sink), redirect_stderr(sink):
            if command == 'doctor':
                result = diagnostic(settings['values'], ai=settings.get('ai'), workspace_mode=settings.get('workspace_mode'))
            elif command == 'prepare_model':
                mirror = data.get('mirror')
                if mirror == 'cn':
                    from windows_app.cuda_setup import CN_HF_ENDPOINT
                    os.environ['HF_ENDPOINT'] = CN_HF_ENDPOINT
                elif mirror == 'official':
                    os.environ.pop('HF_ENDPOINT', None)
                result = prepare_model(settings)
            elif command == 'courses':
                result = current_courses(settings)
            elif command == 'scan':
                result = scan(root, settings, data.get('course_ids'))
            elif command == 'sync':
                require_remote(settings)
                from scripts.local_history import annotation_sync, note_cache, title_sync
                from scripts.local_history.storage import Store as AnnotationStore
                notes_store = AnnotationStore(root/'notes-cache', settings['local_key'])
                notes_status = note_cache.sync_notes_status(
                    notes_store, sync_fn=lambda _s: sync(root, settings['local_key']),
                )
                annotations_status = annotation_sync.sync_result(AnnotationStore(root/'annotations', settings['local_key']))
                update_shared = bool(data.get('update_shared_titles', False))
                share_titles = bool(data.get('share_titles', False)) or update_shared
                titles_status = title_sync.sync_result(
                    notes_store, publish=share_titles, update_existing=update_shared,
                )
                result = note_cache.summarize_sync(notes_status, annotations_status, titles_status)
                if not result['ok']:
                    raise ClientError(result['message'])
            elif command == 'reprocess':
                result = reprocess_note(root, settings, data['job'])
            elif command == 'run':
                result = run_job(root, settings, data['job'])
            elif command == 'claim':
                result = claim_job(root, settings, data['job'])
            elif command in ('compare', 'keep_remote', 'publish'):
                from windows_app.publication import perform
                require_remote(settings)
                job = data['job']
                result = perform(root, settings, job, _target(job), command)
            elif command == 'cloud':
                from windows_app.attention import cloud_items
                result = cloud_items(settings)
            else:
                raise ClientError('无法识别任务类型。')
        output = {'ok': True, 'result': result}
    except (ClientError, CudaUnavailable) as error:
        output = {'ok': False, 'message': str(error)}
    except PreflightBlocked:
        output = {'ok': False, 'message': '云端课堂任务正在运行，请稍后重试。'}
    except Exception as error:
        output = {'ok': False, 'message': _error_message(error)}
    sys.stdout.buffer.write(json.dumps(output, ensure_ascii=False, allow_nan=False).encode())


def _error_message(error):
    # Auth imports read the configuration environment. Only import after the worker
    # has applied the settings snapshot, and only for an authentication failure.
    auth = sys.modules.get('src.api.webvpn')
    if auth is None or not isinstance(error, auth.AuthenticationError):
        msg = str(error or '')
        if 'AI output limit reached' in msg:
            return 'AI 输出达到上限（max_tokens）。请在「AI 服务」中调大该服务的输出上限（长课或推理模型建议 16384–32768）后点击继续。'
        if 'Incomplete AI response' in msg:
            return 'AI 返回内容不完整，请重试或检查模型服务状态。'
        return f'任务未完成（{type(error).__name__}）。'
    reasons = {
        'second_factor_required': '复旦 UIS 要求二次验证。请在「识别设置 → 校园账号」配置已绑定验证器的 Base32 密钥。',
        'second_factor_rejected': '复旦 UIS 未接受动态口令。请核对绑定密钥，并在 Windows 设置中同步系统时间。',
        'otp_secret_invalid': '二次验证密钥格式有误。请在「识别设置 → 校园账号」核对 Base32 密钥。',
    }
    return reasons.get(error.reason, '复旦 UIS 登录未完成，请核对账号、密码和校园网络。')


if __name__ == '__main__':
    main()

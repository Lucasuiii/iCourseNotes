"""Sequential local acquisition/ASR/finalization with durable block checkpoints."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import time

from scripts.local_history.storage import atomic, file_hash, private_dir
from scripts.local_history.progress import StageProgress
from src.pipeline import history_refresh as policy
from src.pipeline.pcm_recognition import plan_pcm, recognize_pcm_blocks
from src.pipeline.qwen_plan import fingerprint, incomplete_row


class Paused(RuntimeError):
    pass


class PreflightBlocked(RuntimeError):
    code = 'active_campus_workflows'

    def __init__(self, runs):
        self.runs = sorted(set(runs))
        super().__init__('Campus workflows are active; wait until they finish before local acquisition')


def budget(deadline):
    remaining = deadline-time.monotonic()
    if remaining <= 0:
        raise Paused('Local run reached its time budget; resume with run')
    return remaining


def _only_preflight_failures(error):
    # The top-level flag describes the last attempt only. Never try another
    # route if an earlier attempt reached login or its audit is missing.
    audit = getattr(error, 'auth_failure_diagnostics', None)
    if not isinstance(audit, dict) or audit.get('precredential_failure') is not True:
        return False
    attempts = audit.get('attempt_failures')
    return (isinstance(attempts, list) and len(attempts) > 0
            and len(attempts) == audit.get('auth_attempts')
            and all(isinstance(row, dict) and row.get('precredential_failure') is True
                    for row in attempts))


def choose_access_mode(requested):
    """Use a credential-free campus probe; never fall back after login starts."""
    if requested in ('direct','webvpn'):return requested
    if requested != 'auto':raise ValueError('Invalid local campus access mode')
    from src.api.webvpn import WebVPNSession
    probe=WebVPNSession(access_mode='direct')
    try:
        probe.probe_login_service()
        return 'direct'
    except Exception:
        return 'webvpn'
    finally:
        probe.session.close()


def check_actions(repository, *, allow_active=False, read=None):
    """Read active runs; an explicit per-run override permits concurrent login."""
    if read is None:
        from scripts.production_db import command as read
    active = []
    for status in ('in_progress', 'queued', 'waiting', 'pending', 'requested'):
        pages = json.loads(read(['gh', 'api', '--paginate', '--slurp',
            f'repos/{repository}/actions/runs?status={status}&per_page=100']))
        for run in (run for payload in pages for run in payload['workflow_runs']):
            if run.get('path', '').split('@')[0] in {
                '.github/workflows/check.yml', '.github/workflows/single_run.yml',
                '.github/workflows/history_refresh.yml', '.github/workflows/parallel_pilot.yml',
                '.github/workflows/qwen_production_lecture.yml', '.github/workflows/qwen_production_resources.yml',
                '.github/workflows/qwen_production_stage.yml', '.github/workflows/qwen_production_validation.yml',
                '.github/workflows/qwen_sharded_course.yml', '.github/workflows/qwen_sharded_pilot.yml',
                '.github/workflows/qwen_homework_validation.yml', '.github/workflows/qwen_homework_visual_validation.yml',
                '.github/workflows/qwen_asr_benchmark.yml', '.github/workflows/doubao_asr_smoke.yml'}:
                active.append(str(run['id']))
    if active and not allow_active:
        raise PreflightBlocked(active)
    return sorted(set(active))


def transcribe_pending(transcriber, plan, audio, rows, save, deadline, *, allow_cloud_repair=False,
                       timeout_remaining=None):
    """Use the shared PCM runner under the Mac's deadline and batch schedule."""
    size = getattr(type(transcriber), 'batch_size', 1)
    if type(size) is not int or size not in (1, 2):
        raise ValueError('Unsupported local batch size')
    return recognize_pcm_blocks(transcriber, plan, audio, rows, save,
                                timeout_remaining=timeout_remaining or (lambda: budget(deadline)),
                                batch_size=size, allow_gaps=allow_cloud_repair)


ASR_REUSE_CHECKPOINT = 'prior-transcript.enc'


def reusable_transcript(checkpoint, prior, manifest, target, audio_sha256):
    """Reuse only a finished transcript for the same decoded recording and backend."""
    from src.pipeline.prepared_lecture import finalization_material, results_from_rows

    identity = ('course_id', 'sub_id', 'date')
    settings = ('backend', 'audio_acquisition', 'mlx_batch_size', 'automatic_terms')
    if (checkpoint.get('stage') != 'transcript_ready' or prior.get('transcript_only') is not True
            or not any(all(t.get(k) == target[k] for k in identity) for t in prior['targets'])
            or any(prior.get(k) != manifest.get(k) for k in settings)):
        return None

    spec = checkpoint['spec']
    plan = spec['plan']
    if (plan['audio_sha256'] != audio_sha256 or plan['local_backend'] != manifest['backend']
            or plan['run_id'] != prior['run_id']
            or plan['selection'] != {k: target[k] for k in identity[:2]}):
        return None
    rows = checkpoint['final_rows']
    material = finalization_material(spec, results_from_rows(plan, rows))
    if not material['complete'] or not material['transcript'].strip():
        return None
    reused = {'plan': plan, 'rows': rows, 'baseline_revision': prior['baseline_revision']}
    if manifest.get('automatic_terms'):
        frozen = spec['glossary_snapshot']
        if (any(frozen.get(k) != target[k] for k in identity[:2])
                or frozen.get('lecture_date') != target['date']
                or frozen.get('history_revision') != prior['baseline_revision']
                or frozen.get('terms') != plan['recognition_terms']
                or frozen.get('terms_sha256') != fingerprint(plan['recognition_terms'])):
            return None
        reused['glossary_snapshot'] = frozen
    return reused


def candidate_files(store, target):
    tag = target['course_id']+'-'+target['sub_id']
    state = store.read(tag+'.enc')
    from src.runtime.audio_preparation import validate_prepared_audio
    from src.pipeline.prepared_lecture import assemble_material, results_from_rows
    spec, review = state['spec'], state['review']
    validate_prepared_audio(spec)
    rows = state.get('final_rows', state.get('rows', []))
    results = results_from_rows(spec['plan'], rows)
    material = assemble_material(spec['plan'], results, media_seconds=spec.get('media_seconds'), allow_short_missing=True)
    stored = state.get('recognition_coverage')
    if stored is not None:
        # Recheck under the policy the candidate was produced with; a later
        # policy change must not invalidate (or silently relabel) finished work.
        from src.pipeline.recognition_coverage import recognition_coverage
        actual = recognition_coverage(material['full_chunks'], policy=stored.get('policy'))
        if stored != actual or not actual['accepted']:
            raise ValueError('Candidate recognition coverage changed')
        material['recognition_coverage'] = actual
    if review.get('error_type') or review.get('material', {}).get('uncertain_calls'):
        raise ValueError('Candidate review has an unresolved failure')
    manifest = store.read('manifest.enc')
    scope = manifest.get('review_scope', 'full')
    if (spec.get('review_scope', 'full') != scope or review.get('review_scope', 'full') != scope):
        raise ValueError('Candidate review scope differs from the frozen plan')
    if manifest.get('cloud_review'):
        if (review.get('complete') is not True or review.get('local_policy')
                or spec.get('review_runtime') != manifest.get('review_runtime')):
            raise ValueError('Candidate lacks the frozen full review pipeline')
    if spec.get('requested_audio_acquisition') != manifest.get('audio_acquisition'):
        raise ValueError('Candidate acquisition mode differs from the frozen plan')
    if (manifest['audio_acquisition'] == 'aac_auto' and
            spec['audio_diagnostics'].get('source_transport', {}).get('mode') not in ('aac_ranges', 'aac_mp4_fallback')):
        raise ValueError('Candidate lacks verified AAC acquisition or explicit format fallback evidence')
    if spec.get('plan', {}).get('local_backend') != manifest['backend']:
        raise ValueError('Candidate backend differs from the frozen local plan')
    if spec.get('mlx_batch_size',1)!=manifest.get('mlx_batch_size',1):
        raise ValueError('Candidate batch schedule differs from the frozen local plan')
    if scope == 'full' and any(v.get('status') != 'complete' for v in review.get('homework', {}).get('vision_calls', [])):
        raise ValueError('Candidate vision review has an unresolved call')
    path = store.root/tag/'candidate.db'
    files = {'specification.json': policy.encoded(spec), 'review.json': policy.encoded(review)}
    fresh = policy.validate_candidate(path, files, target, spec['plan']['run_id'])
    import json
    metadata = json.loads(next((r['value'] for r in fresh['meta']
                               if r['key']=='qwen_pipeline:'+target['sub_id']), '{}'))
    recorded = metadata.get('recognition_coverage')
    if (recorded is not None and recorded != material['recognition_coverage']) or (
            not material['complete'] and recorded is None):
        raise ValueError('Candidate coverage differs from the retained ASR rows')
    if manifest.get('automatic_terms'):
        frozen = spec.get('glossary_snapshot', {})
        if (frozen.get('course_id') != target['course_id'] or frozen.get('sub_id') != target['sub_id']
                or frozen.get('lecture_date') != target['date']
                or frozen.get('history_revision') != state.get('asr_baseline_revision', manifest['baseline_revision'])
                or frozen.get('terms') != spec['plan']['recognition_terms']
                or frozen.get('terms_sha256') != fingerprint(spec['plan']['recognition_terms'])):
            raise ValueError('Candidate glossary differs from its frozen historical evidence')
    return path, fresh


def process(store, manifest, target, deadline, *, allow_active_actions=False,
            transcriber_factory=None, pause_requested=None):
    from functools import partial
    from cryptography.exceptions import InvalidTag
    from src.api.auth_recovery import initial_authenticated_session
    from src.api.media_client import create_media_client
    from src.ai.course_glossary import course_terms
    from src.data.database import Database
    from src.pipeline.prepared_lecture import (
        finalization_material, finalize_recognition, require_resolved_recognition, results_from_rows,
    )
    from src.runtime.audio_preparation import completed_decode
    from src.runtime.reporter import Reporter
    from src.runtime.scheduler import Scheduler
    def remaining():
        if pause_requested is not None and pause_requested():
            raise Paused('Local run paused at a checkpoint')
        return budget(deadline)

    course, sub = target['course_id'], target['sub_id']
    transcript_only = manifest.get('transcript_only', False)
    tag = course+'-'+sub
    root = private_dir(store.root/tag)
    state = store.read(tag+'.enc') if store.exists(tag+'.enc') else {'rows': [], 'review': {}}
    progress = StageProgress(store.root) if pause_requested is not None else None
    def save():
        store.save(tag+'.enc', state)
    def stage(value):
        state['stage'] = value; save()
        if progress is not None:
            progress.stage(value)
            return
        # Plain stage name only: lets a pipelined queue start the next lecture safely.
        atomic(store.root/'stage.json', json.dumps({'stage': value, 'time': time.time()}).encode())
    acquisition = {}
    def acquisition_progress(step, decoded_bytes=None):
        now = time.time()
        if acquisition.get('step') != step:
            acquisition.update(step=step, started=now)
        acquisition.update(updated=now, decoded_bytes=decoded_bytes)
        try:
            atomic(store.root/'acquisition-progress.json', json.dumps(acquisition).encode())
        except OSError:
            pass
    audio_sha256 = None
    audio = root/'audio.raw'
    reporter = Reporter()
    scheduler = Scheduler(reporter)
    from src.runtime.audio_preparation import configure_audio_downloader
    configure_audio_downloader(scheduler.audio_downloader, audio_mode=manifest['audio_acquisition'])
    size=manifest.get('mlx_batch_size',1)
    from scripts.local_history.providers import supports_batch
    if not supports_batch(manifest['backend'].get('kind'), size):
        raise ValueError('Unsupported frozen batch size')
    if transcriber_factory is None:
        from scripts.local_history.providers import create_transcriber
        transcriber = create_transcriber(manifest['backend']['kind'], manifest['model_path'], batch_size=size,
                                         identity=manifest['backend'])
    else:
        transcriber = transcriber_factory(manifest['model_path'])
    db = None if transcript_only else Database(str(root/'candidate.db'))
    vpn = client = None
    try:
        # Campus check is intentionally deferred until actual work, never doctor/plan.
        remaining()
        active = [] if manifest['repository'] == 'personal' else check_actions(
            manifest['repository'], allow_active=allow_active_actions)
        state['campus_preflight'] = {'allow_active_actions': allow_active_actions,
                                     'active_actions': active}
        save()
        if active and allow_active_actions:
            print('按本次授权继续本地登录；同时运行的 Actions：'+', '.join(active), flush=True)
        stage('authentication')
        requested_access = manifest.get('campus_access', 'auto')
        mode = state.get('access_mode') if requested_access == 'auto' else requested_access
        if mode not in ('direct', 'webvpn'):
            mode = choose_access_mode(requested_access)
        state['access_mode'] = mode; save()
        from src.api.webvpn import WebVPNSession
        try:
            vpn = initial_authenticated_session(factory=partial(WebVPNSession, access_mode=mode))
        except Exception as exc:
            if requested_access != 'auto' or not _only_preflight_failures(exc):
                raise
            fallback_mode = choose_access_mode('auto')
            if fallback_mode == mode:
                raise
            mode = fallback_mode
            state['access_mode'] = mode; save()
            vpn = initial_authenticated_session(factory=partial(WebVPNSession, access_mode=mode))
        client = create_media_client(vpn, access_mode=mode)
        stage('source_selection')
        detail = client.get_course_detail(course)
        matches = [r for r in detail['lectures'] if str(r['sub_id']) == sub]
        if len(matches) != 1 or matches[0]['date'] != target['date']:
            raise ValueError('Frozen historical recording changed or is unavailable')
        lecture = dict(matches[0], sub_id=sub, _history_refresh=target)
        from src.runtime import config
        from src.runtime.session_rules import lecture_is_selected
        if not lecture_is_selected(course, lecture, config.COURSE_SESSION_RULES,
                config.COURSE_SESSION_OVERRIDE_DATES, exclusions=config.COURSE_SESSION_EXCLUSIONS):
            raise ValueError('Frozen recording is excluded by current session rules')
        if db is not None:
            db.upsert_course(course, detail['title'], detail.get('teacher', ''))
            db.insert_lecture(sub, course, lecture.get('sub_title', ''), target['date'])
            os.chmod(root/'candidate.db', 0o600)
        if manifest.get('automatic_terms') and 'glossary_snapshot' not in state:
            from src.ai.automatic_glossary import AutomaticGlossary
            history_path = root/'glossary-history.db'
            atomic(history_path, store.read_bytes('baseline.db.enc'))
            history = Database(str(history_path))
            try:
                state['glossary_snapshot'] = AutomaticGlossary(history, course).freeze(
                    detail['title'], sub, lecture_date=target['date'])
                state['glossary_snapshot']['history_revision'] = manifest['baseline_revision']
                save()
            finally:
                history.conn.close()
                history_path.unlink(missing_ok=True)
        if 'spec' not in state:
            if shutil.disk_usage(root).free < 4*1024**3:
                raise RuntimeError('Less than 4 GiB free; acquisition paused before download')
            stage('acquisition')
            acquisition_progress('waiting_slot')
            scheduler.audio_downloader.acquisition_progress = acquisition_progress
            scheduler.audio_downloader.schedule(client, course, sub, preserve_timestamps=True)
            handle = scheduler.audio_downloader.get(sub, timeout=min(180, remaining()))
            if handle is None:
                state['acquisition_failure'] = scheduler.audio_downloader.startup_failure(sub)
                save()
                raise RuntimeError('Audio acquisition did not start')
            reader = getattr(handle, 'media_transport', None)
            transport = reader.audit() if reader is not None else {}
            step = {'aac_ranges': 'aac_decode', 'aac_mp4_fallback': 'mp4_fallback',
                    'signed_range_relay': 'mp4_decode'}.get(transport.get('mode'), 'audio_decode')
            last_size, changed = -1, time.monotonic()
            reported = changed
            acquisition_progress(step, 0)
            while handle.process.poll() is None:
                remaining()
                size = Path(handle.path).stat().st_size if Path(handle.path).exists() else 0
                if size != last_size:
                    last_size, changed = size, time.monotonic()
                if size > (acquisition.get('decoded_bytes') or 0) and changed - reported >= 2:
                    acquisition_progress(step, size)
                    reported = changed
                if time.monotonic()-changed > 300:
                    raise TimeoutError('Audio acquisition stopped making progress')
                time.sleep(.5)
            acquisition_progress('audio_validation', Path(handle.path).stat().st_size if Path(handle.path).exists() else 0)
            diagnostics = completed_decode(handle, timeout=remaining(), retained=True)
            if diagnostics['channel_mix'] == 'side':
                print('[Audio] 检测到反相立体声：普通单声道混音会抵消人声，已改用差分声道。', flush=True)
            state['audio_diagnostics'] = diagnostics; save()
            spec = {'mode': 'sharded', 'course_id': course, 'course_title': detail['title'],
                    'campus_access':mode,
                    'requested_audio_acquisition': manifest['audio_acquisition'],
                    'lecture': lecture, 'audio_seconds': diagnostics['audio_seconds'],
                    'media_seconds': diagnostics['media_seconds'], 'audio_diagnostics': diagnostics,
                    'preparation_timing': {'stream_eof': True}}
            shutil.copyfile(handle.path, audio); audio.chmod(0o600)
            scheduler.audio_downloader.release(sub)
            reused = None
            if not transcript_only and store.exists(ASR_REUSE_CHECKPOINT):
                try:
                    seed = store.read(ASR_REUSE_CHECKPOINT)
                    audio_sha256 = file_hash(audio)
                    reused = reusable_transcript(seed['checkpoint'], seed['manifest'], manifest, target, audio_sha256)
                except (InvalidTag, OSError, ValueError, KeyError, TypeError) as error:
                    print(f'[ASR] Saved transcript validation failed: {type(error).__name__}', flush=True)
                if reused is None:
                    print('[ASR] Saved transcript is incompatible with this recording or plan.', flush=True)
            if reused is not None:
                spec['plan'] = reused['plan']
                state.update(rows=reused['rows'], final_rows=reused['rows'],
                             asr_baseline_revision=reused['baseline_revision'])
                if manifest.get('automatic_terms'):
                    state['glossary_snapshot'] = reused['glossary_snapshot']
                    spec['glossary_snapshot'] = state['glossary_snapshot']
                state['spec'] = spec; save()
                print(f"[ASR] Reusing {len(reused['rows'])} validated transcript blocks.", flush=True)
            else:
                stage('vad')
                terms = state['glossary_snapshot']['terms'] if manifest.get('automatic_terms') else course_terms(detail['title'])[:30]
                plan = plan_pcm(
                    transcriber, audio, selection={'course_id': course, 'sub_id': sub}, audio_seconds=diagnostics['audio_seconds'],
                    terms=terms, run_id=manifest['run_id'], reference={'kind': 'local'}, timeout_remaining=remaining,
                    audio_sha256=audio_sha256,
                )
                # This is reference segmentation provenance, not a claim that converted
                # MLX weights equal the production Hugging Face revision.
                plan['local_backend'] = manifest['backend']
                spec['plan'] = plan
                if manifest.get('automatic_terms'):
                    spec['glossary_snapshot'] = state['glossary_snapshot']
                state['spec'] = spec; save()
        spec = state['spec']; plan = spec['plan']
        if spec.get('mlx_batch_size',manifest.get('mlx_batch_size',1))!=manifest.get('mlx_batch_size',1):
            raise ValueError('Saved batch schedule changed')
        spec['mlx_batch_size']=manifest.get('mlx_batch_size',1)
        spec['review_runtime'] = manifest.get('review_runtime')
        spec['review_scope'] = manifest.get('review_scope', 'full')
        if spec.get('requested_audio_acquisition') != manifest['audio_acquisition']:
            raise ValueError('Saved audio acquisition mode differs from the frozen plan')
        if (audio_sha256 or file_hash(audio)) != plan['audio_sha256']:
            raise ValueError('Saved audio changed; resume refused')
        remaining()
        prepared_figures = []
        if db is not None and not state.get('ppt_complete'):
            from src.pipeline.ppt_pipeline import PPTPipeline
            stage('ppt')
            db.retry_failed_ppt_pages(sub)
            ppt = PPTPipeline(db, scheduler, reporter)
            stats = ppt.submit(client, course, sub, defer_ocr=True).drain()
            prepared_figures = ppt.figure_frames(sub)
            if stats.failed or db.conn.execute("SELECT COUNT(*) FROM ppt_pages WHERE ocr_status IN ('failed','pending')").fetchone()[0]:
                raise RuntimeError('PPT material is incomplete; old notes preserved')
            state['ppt_complete'] = True; save()
        def save_rows(rows):
            state['rows'] = rows; save()
            if progress is not None:
                progress.blocks(plan, rows)
        if 'final_rows' not in state:
            from scripts.local_history.gpu_lock import exclusive_gpu
            with exclusive_gpu(lambda: stage('gpu_wait'), check=remaining if pause_requested is not None else None):
                stage('asr')
                if progress is not None:
                    progress.begin_asr(plan, state['rows'])
                remaining()
                state['rows'] = transcribe_pending(transcriber, plan, audio, state['rows'], save_rows, deadline,
                                                  allow_cloud_repair=True, timeout_remaining=remaining)
        else:
            stage('asr')
        if not transcript_only and 'official_support' not in spec:
            try:
                support = (client.get_transcript_segments(sub) or []) if config.USE_OFFICIAL_TRANSCRIPT else []
                spec['official_support'] = support if isinstance(support,list) and len(json.dumps(support,ensure_ascii=False))<=20000 else []
            except Exception:
                spec['official_support'] = []
            save()
        review = state['review']
        api_key = config.DOUBAO_ASR_API_KEY if manifest.get('cloud_review') else ''
        if 'final_rows' in state:
            material = finalization_material(spec, results_from_rows(plan, state['final_rows']), audio_path=str(audio))
            require_resolved_recognition(material, review)
            if state.get('recognition_coverage') != material['recognition_coverage']:
                state['recognition_coverage'] = material['recognition_coverage']
                save()
        else:
            rows = state['rows']
            if any(incomplete_row(row) for row in rows) and (api_key or 'asr_fallback' in review):
                remaining()
                stage('asr_fallback')
            material = finalize_recognition(spec, results_from_rows(plan, rows), audio=str(audio), review=review,
                                            checkpoint=save, api_key=api_key)
            state['final_rows'] = material['full_chunks']
            state['recognition_coverage'] = material['recognition_coverage']
            save()
        remaining()
        if transcript_only:
            if not material['transcript'].strip():
                stage('no_content')
                return 'no_content'
            state['transcript_segments'] = material['segments']
            state['recognition_coverage'] = material['recognition_coverage']
            state.pop('last_error_type', None)
            stage('transcript_ready')
            return 'transcript_ready'
        stage('summary')
        from src.ai.summarizer import Summarizer
        from src.pipeline.lecture_runner import LectureRunner, LectureStatus
        summarizer = Summarizer()
        runner = LectureRunner(client, db, scheduler, transcriber, summarizer, reporter)
        # Reuse the normal material quality, assignment evidence and summary prompt.
        result = runner.run_result(course, spec['course_title'], spec['lecture'], prepared_asr=material,
                                    review_state=review, checkpoint=save, prepared_ppt=True, prepared_figures=prepared_figures)
        if result.status == LectureStatus.NO_CONTENT and target.get('preview_only'):
            stage('no_content')
            return 'no_content'
        if result.error is not None:
            raise result.error
        if not result.summary:
            raise RuntimeError('Lecture finalization did not produce a complete summary')
        row = db.get_lecture(sub)
        db.write_meta('qwen_pipeline:'+sub, json.dumps({'complete': True,
            'plan_hash': fingerprint(plan), 'audio_sha256': plan['audio_sha256'],
            'audio_seconds': plan['audio_seconds'], 'backend': manifest['backend'],
            'mlx_batch_size':manifest.get('mlx_batch_size',1),
            'recognition_coverage': material['recognition_coverage'],
            'review': review, 'transcript_sha256': hashlib.sha256(row['transcript'].encode()).hexdigest()}, ensure_ascii=False))
        save()
        stage('candidate_validation')
        candidate_files(store, target)
        stage('complete')
    except Exception as error:
        from src.pipeline.summary_review import SummaryReviewBlocked, export_draft
        if db is not None and isinstance(error, SummaryReviewBlocked):
            try:
                export_draft(db, sub, root, atomic)
            except Exception as export_error:
                state['draft_export_error_type'] = type(export_error).__name__
        state['last_error_type'] = type(error).__name__
        # Preserve code locations, never exception messages, URLs or locals.
        frames=[];trace=error.__traceback__;repo=Path(__file__).resolve().parents[2]
        while trace is not None:
            try:
                relative=Path(trace.tb_frame.f_code.co_filename).resolve().relative_to(repo)
                frames.append({'file':str(relative),'line':trace.tb_lineno,
                               'function':trace.tb_frame.f_code.co_name})
            except ValueError:pass
            trace=trace.tb_next
        state['last_error_frames']=frames[-6:]
        if isinstance(error,AttributeError) and isinstance(error.name,str) and error.name.isidentifier():
            state['missing_attribute']=error.name
        save()
        raise
    finally:
        transcriber.release_model()
        scheduler.shutdown()
        if db is not None:
            db.conn.close()
        if client is not None:
            client.close_media_session()
        if vpn is not None:
            vpn.session.close()

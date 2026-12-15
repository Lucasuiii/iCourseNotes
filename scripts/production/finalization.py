"""Formal finalization stage for the production pipeline."""
from __future__ import annotations
import hashlib
import json
import os
from datetime import datetime, timezone
from src.pipeline.lecture_result import LectureStatus
from src.pipeline.prepared_lecture import RecognitionCoverageError, RecognitionNeedsReview, finalize_recognition, require_resolved_recognition
from src.pipeline.recognition_coverage import SHORT_GAP_LIMIT_SECONDS

from scripts import production_db
from scripts import sharded_qwen_pilot as shards
from scripts.production import artifacts
from scripts.production import recognition
from scripts.production import recovery as checkpoint_recovery
from scripts.production.diagnostics import failure_code
from src.data import checkpoint_database
from src.pipeline import qwen_plan


def gather():
    slot = int(os.environ['COURSE_SLOT'])
    files = artifacts.read_preparation(); spec = json.loads(files['specification.json'])
    prior = artifacts.root()/'previous'
    restored_current = artifacts.artifact(f'qwen-production-state-{slot}', prior)
    if restored_current:
        saved = artifacts.decode(prior/'state.enc', 'state')
        if saved['specification.json'] != files['specification.json']:
            raise ValueError('Finalization checkpoint belongs to a different prepared lecture')
        checkpoint_recovery.validate_checkpoint_age(saved, os.environ['GITHUB_RUN_ID'], slot, prior_only=True)
        files['database.db'] = saved['database.db']
        review = json.loads(saved['review.json'])
    else:
        if checkpoint_recovery.last_finalization_attempt(os.environ['GITHUB_RUN_ID'], slot, prior_only=True):
            raise ValueError('Prior finalization quota is unknown; fresh review forbidden')
        review = spec.get('review', {})
    from src.ai.qwen_review_ledger import validate_ledger
    from src.runtime import config
    validate_ledger(review)
    (artifacts.root()/'course.db').write_bytes(files['database.db'])
    db = checkpoint_database.CheckpointDatabase(str(artifacts.root()/'course.db'))
    course, lecture = spec['course_id'], spec['lecture']; sub_id = str(lecture['sub_id'])
    material = spec.get('material')
    initial_errors = db.get_lecture(sub_id).get('error_count') or 0
    coverage = material.get('recognition_coverage') if material else None
    missing_intervals = coverage.get('missing_intervals', []) if coverage else []

    def checkpoint():
        from src.engine import artifacts as engine_artifacts
        row = db.get_lecture(sub_id)
        if spec['mode'] == 'sharded' or (material is not None and db.get_lecture(sub_id).get('transcript')):
            raw_rev = db.read_meta('summary_review:' + sub_id)
            identities = None
            if isinstance(raw_rev, str) and raw_rev:
                try:
                    identities = json.loads(raw_rev).get('artifact_identities')
                except ValueError:
                    identities = None
            extra = {'updated_at': datetime.now(timezone.utc).isoformat()}
            if spec['mode'] == 'sharded':
                extra['recovery'] = {'run_id': os.environ['GITHUB_RUN_ID'], 'task_slot': slot,
                                     'plan_hash': qwen_plan.fingerprint(spec['plan'])}
            transcript = db.get_lecture(sub_id).get('transcript') if material is not None else None
            if material is not None and transcript:
                extra['material'] = {k: v for k, v in material.items() if k != 'audio_path'}
            metadata = engine_artifacts.pipeline_metadata(
                review=review,
                transcript=transcript,
                artifact_identities=identities,
                extra=extra,
            )
            if row.get('processed_at'):
                # Completed histories need only audit identity and quota totals,
                # not another copy of the full classroom in the metadata shard.
                metadata.pop('material', None); metadata.pop('recovery', None)
                extra_complete = {}
                if material:
                    cost = checkpoint_recovery.asr_cost(material)
                    if cost:
                        extra_complete['asr_cost'] = cost
                metadata = engine_artifacts.merge_pipeline_metadata(
                    metadata,
                    extra={
                        'complete': True,
                        **({'recognition_coverage': material.get('recognition_coverage'),
                            'audio_sha256': material['audio_sha256'],
                            'plan_hash': material['plan_hash'],
                            'audio_seconds': material['audio_seconds']} if material else {}),
                        **extra_complete,
                    },
                )
            db.write_meta('qwen_pipeline:'+sub_id, json.dumps(metadata, ensure_ascii=False))
        payload = {'specification.json': files['specification.json'], 'review.json': shards.encoded(review),
                   'attempt.json': shards.encoded(int(os.environ.get('GITHUB_RUN_ATTEMPT', '1'))),
                   'database.db': production_db.lecture_snapshot(db, artifacts.root()/'snapshot.db', course, sub_id)}
        artifacts.encode(payload, 'state', artifacts.out('state.enc'))
        if lecture.get('_validation'):
            plan = spec.get('plan', {})
            frozen_terms = plan.get('recognition_terms', spec.get('glossary_snapshot', {}).get('terms', []))
            from src.ai.automatic_glossary import AutomaticGlossary
            stages = AutomaticGlossary(db, course).stages()
            audit = dict(lecture['_validation'], mode=spec['mode'],
                asr_execution=plan.get('execution', 'not_started'),
                automatic_terms=os.environ.get('AUTO_COURSE_TERMS') == 'true',
                frozen_terms_count=len(frozen_terms),
                frozen_terms_sha256=qwen_plan.fingerprint(frozen_terms),
                glossary_saved=bool(db.read_meta('auto_glossary:'+str(course)+':'+sub_id)),
                glossary_candidates=sum(g['stage'] == 'candidate' for g in stages),
                glossary_confirmed=sum(g['stage'] == 'confirmed' for g in stages),
                planned_shards=len(plan.get('shards', [])), planned_blocks=len(plan.get('blocks', [])),
                audio_seconds=plan.get('audio_seconds', spec.get('audio_seconds')), media_seconds=spec.get('media_seconds'),
                audio_diagnostics=spec.get('audio_diagnostics', {}), preparation_error_code=spec.get('error_code'),
                transcript_chars=len(row.get('transcript') or ''), summary_chars=len(row.get('summary') or ''),
                processed=bool(row.get('processed_at')), emailed=bool(row.get('emailed_at')),
                error_stage=row.get('error_stage'), error_count=row.get('error_count') or 0,
                review_seconds=review.get('seconds', 0), review_clips=len(review.get('attempts', [])),
                review_complete=bool(review.get('complete')), review_failed=bool(review.get('failed')),
                review_error_type=review.get('error_type'),
                fallback_configured=bool(config.DOUBAO_ASR_API_KEY),
                fallback_clips=sum(a['interval'].get('kind') == 'missing_asr' for a in review.get('attempts', [])),
                fallback_seconds=sum(a['seconds'] for a in review.get('attempts', []) if a['interval'].get('kind') == 'missing_asr'),
                fallback_completed_clips=sum(a['interval'].get('kind') == 'missing_asr' and a['status'] == 'complete' for a in review.get('attempts', [])),
                fallback_uncertain_clips=sum(a['interval'].get('kind') == 'missing_asr' and a['status'] == 'reserved' for a in review.get('attempts', [])),
                fallback_failed_clips=sum(a['interval'].get('kind') == 'missing_asr' and a['status'] == 'failed' for a in review.get('attempts', [])),
                fallback_no_speech_clips=sum(a['interval'].get('kind') == 'missing_asr' and a['status'] == 'no_speech' for a in review.get('attempts', [])),
                homework_candidates=len(review.get('homework', {}).get('candidates', [])),
                homework_deferred=review.get('homework', {}).get('deferred_count', 0),
                homework_clips=sum(a['interval'].get('kind') == 'homework' for a in review.get('attempts', [])),
                homework_visual_status=review.get('homework', {}).get('visual', {}).get('status'),
                homework_visual_capture_status=review.get('homework', {}).get('visual', {}).get('capture_status'),
                homework_visual_reference_status=review.get('homework', {}).get('visual', {}).get('reference_status'),
                homework_vision_calls=len(review.get('homework', {}).get('vision_calls', [])),
                homework_vision_call_statuses=[c['status'] for c in review.get('homework', {}).get('vision_calls', [])],
                homework_vision_frame_count=sum(len(c.get('images', [])) for c in review.get('homework', {}).get('vision_calls', [])),
                homework_vision_image_count=sum(c.get('image_count', 0) for c in review.get('homework', {}).get('vision_calls', [])),
                missing_intervals=missing_intervals,
                asr_missing_seconds=coverage['missing_seconds'] if coverage else 0,
                asr_missing_limit_seconds=coverage['limit_seconds'] if coverage else SHORT_GAP_LIMIT_SECONDS,
                asr_gap_policy=coverage['policy'] if coverage else None,
                asr_gap_blocks=coverage.get('gap_blocks') if coverage else None,
                asr_integrity_passed=bool(material and (material.get('recognition_coverage') or {}).get('accepted', material.get('complete'))),
                asr_gap_tolerated=bool(material and not material.get('complete') and (material.get('recognition_coverage') or {}).get('accepted')),
                asr_complete=bool(material and material.get('complete') and not missing_intervals))
            artifacts.out('validation-result.json').write_bytes(shards.encoded(audit))
    db.checkpoint = checkpoint
    try:
        checkpoint()
        if spec['mode'] == 'failed': raise ValueError('Preparation failed')
        if spec['mode'] == 'sharded':
            plan = spec['plan']
            if plan.get('execution') == 'shared_queue':
                results = recognition.shared_results(plan, require_complete=False)
            else:
                results = []
                for shard in plan['shards']:
                    path = artifacts.root()/'results'/f'qwen-production-asr-{slot}-{shard["shard_id"]}'/'worker-result.enc'
                    result = json.loads(artifacts.decode(path, f'result-{shard["shard_id"]}')['result.json'])
                    qwen_plan.validate_result(plan, result, shard['shard_id'])
                    results.append(result)
            def record_coverage(report):
                nonlocal coverage, missing_intervals
                coverage = report
                missing_intervals = report['missing_intervals']

            def load_audio():
                if hashlib.sha256(files['lecture.flac']).hexdigest() != plan['audio_sha256']:
                    raise ValueError('Prepared audio hash changed')
                flac = artifacts.root()/'lecture.flac'
                flac.write_bytes(files['lecture.flac'])
                raw = artifacts.root()/'audio.raw'
                shards.command(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(flac), '-f', 'f32le',
                                        '-ac', '1', '-ar', '16000', '-y', str(raw)], timeout=300)
                if abs(raw.stat().st_size/64000-plan['audio_seconds']) > .1:
                    raise ValueError('Decoded finalization audio differs from the immutable plan')
                return str(raw)

            try:
                material = finalize_recognition(spec, results, audio=load_audio, review=review,
                                                checkpoint=checkpoint, api_key=config.DOUBAO_ASR_API_KEY,
                                                report_coverage=record_coverage)
            except RecognitionCoverageError as error:
                from src.ai.qwen_transcriber import IncompleteQwenRecognitionError
                raise IncompleteQwenRecognitionError(error.coverage['missing_intervals']) from error
        elif material and ('review_scope' in material or 'review_scope' in review):
            require_resolved_recognition(material, review)
        row = db.get_lecture(sub_id)
        if spec['mode'] != 'finished' or (row.get('summary') and not row.get('deleted_at')):
            from src.pipeline.lecture_runner import LectureRunner
            from src.ai.summarizer import Summarizer
            from src.runtime.reporter import Reporter
            summarizer = None if row.get('summary') else Summarizer()
            from src.api.auth_recovery import initial_authenticated_session
            runner = LectureRunner(None, db, None, None, summarizer, Reporter(),
                                   media_client_factory=initial_authenticated_session)
            result = runner.run_result(course, spec['course_title'], lecture, prepared_asr=material,
                                       prepared_ppt=True, review_state=review if material else None, checkpoint=checkpoint)
            if result.error is not None:
                raise result.error
            if result.status == LectureStatus.NEEDS_REVIEW:
                raise RecognitionNeedsReview('LectureRunner requires manual review')
            if result.status == LectureStatus.RETRYABLE:
                raise RuntimeError('LectureRunner retained a retryable processing failure')
            row = db.get_lecture(sub_id)
        checkpoint()
        # A legitimate no-content recording may be terminal in production,
        # but it cannot validate ASR and summary integration. Retain its audit
        # and encrypted checkpoint while making the isolated trial fail.
        if lecture.get('_validation') and (
                not (row.get('transcript') or '').strip()
                or not (row.get('summary') or '').strip()):
            raise ValueError('Isolated validation produced no transcript or summary')
    except Exception as error:
        row = db.get_lecture(sub_id)
        # Phase-specific errors already committed by LectureRunner/prepare are
        # counted once. A missing shard or hard failure gets an explicit stage.
        already_counted = (restored_current and row.get('error_stage')) or spec['mode'] == 'failed'
        if not already_counted and (row.get('error_count') or 0) == initial_errors:
            db.update_error(sub_id, 'sharded_finalize', failure_code(error))
        checkpoint()
        raise
    finally:
        db.conn.close()

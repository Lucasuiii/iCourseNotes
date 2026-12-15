"""Rebuild one settled pipeline stage from retained intermediate artifacts.

ASR rows and the recognizer checkpoint are never touched.  Changing the
summary model regenerates only summary, figures and review; changing the
vision/figures configuration keeps the summary draft and rebuilds figures and
review; changing the review model reuses the generated summary and figures.
Work happens inside a private temporary copy so a failed request leaves the
reviewed candidate intact. Encrypted-only stores never publish the temporary
plaintext copy as a permanent candidate.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import shutil
import time

from scripts.validate_db import validate_database
from src.data.database import Database
from src.engine import artifacts
from src.engine.backends import NullScheduler, TranscriptOnlyBackend
from src.pipeline import summary_review
from src.pipeline.prepared_lecture import (
    finalization_material, require_resolved_recognition, results_from_rows, validate_material,
)


def _checkpoint(store, target):
    tag = target['course_id'] + '-' + target['sub_id']
    state = store.read(tag + '.enc')
    spec = state.get('spec')
    rows = state.get('final_rows')
    if not spec or not isinstance(spec.get('plan'), dict) or not isinstance(rows, list):
        raise ValueError('Recognition checkpoint has no finalized transcript')
    if (spec.get('course_id') != target['course_id']
            or str(spec.get('lecture', {}).get('sub_id')) != target['sub_id']
            or spec['lecture'].get('date') != target['date']):
        raise ValueError('Recognition checkpoint belongs to another lecture')
    material = finalization_material(spec, results_from_rows(spec['plan'], rows))
    validate_material(material, target['course_id'], target['sub_id'])
    review = state.get('review')
    if not isinstance(review, dict):
        review = {}
    state['review'] = review
    require_resolved_recognition(material, review)
    return tag, state, spec, rows, material, review


def _ensure_not_published(store, tag):
    if store.exists('publication.enc'):
        pub = store.read('publication.enc')
        if pub.get('status') in ('published', 'push_pending'):
            raise ValueError('Published or pending-push lectures cannot be reprocessed')
    if store.exists('mail-attempt.enc') or (store.root / 'notes-publication.json').exists():
        raise ValueError('Lectures with publication or mail records cannot be reprocessed')
    if store.exists('progress.enc'):
        progress = store.read('progress.enc')
        if progress.get('lectures', {}).get(tag, {}).get('status') == 'published':
            raise ValueError('Published lectures cannot be reprocessed')


def _copy_candidate(store, tag, destination):
    plain = store.root / tag / 'candidate.db'
    encrypted = None
    if store.exists('candidate.db.enc'):
        encrypted = 'candidate.db.enc'
    elif store.exists(tag + '/candidate.db.enc'):
        encrypted = tag + '/candidate.db.enc'
    had_plain = plain.is_file()
    if had_plain:
        shutil.copyfile(plain, destination)
    elif encrypted is not None:
        destination.write_bytes(store.read_bytes(encrypted))
    else:
        raise ValueError('Candidate database is not available for reprocessing')
    destination.chmod(0o600)
    return encrypted, had_plain


def _check_reservation_guard(state, stage, identities, confirm_retry):
    guard = state.get('reprocess_reservations')
    if confirm_retry is not None:
        pending = (guard or {}).get('pending') or {}
        if not confirm_retry or pending.get('id') != confirm_retry or pending.get('stage') != stage:
            raise ValueError('重试编号已失效或阶段不匹配')
        return
    if not isinstance(guard, dict):
        return
    summary_id = identities.get('summary')
    figures_id = identities.get('figures')
    pending = guard.get('pending')
    if pending and (stage != 'summary' or not summary_id or not pending.get('summary_identity')
                    or pending['summary_identity'] == summary_id):
        raise summary_review.SummaryReviewBlocked(
            f"上次 {pending['stage']} 请求结果未确认，已阻止重复调用。请先核对服务端记录，"
            f"如确认需要重新付费调用，在原命令后加 --confirm-retry {pending['id']}")
    fig_guard = guard.get('figures')
    if isinstance(fig_guard, dict):
        if fig_guard.get('summary_identity') == summary_id or (
            figures_id is not None and fig_guard.get('figures_identity') == figures_id
        ):
            raise summary_review.SummaryReviewBlocked('SummaryFigures:' + str(fig_guard.get('status')))
    rev_guard = guard.get('review')
    if isinstance(rev_guard, dict):
        if rev_guard.get('summary_identity') == summary_id and stage in ('summary', 'figures', 'review'):
            raise summary_review.SummaryReviewBlocked('SummaryReview:' + str(rev_guard.get('status')))


def reprocess(store, manifest, target, stage, *, summarizer_factory=None,
              media_client_factory=None, db_factory=Database, reporter_factory=None, confirm_retry=None):
    """Rebuild ``summary``, ``figures`` or ``review`` for one stored lecture.

    ``summarizer_factory``/``media_client_factory`` are injectable for offline
    tests.  The default summarizer reads the current AI configuration, so a
    changed model is visible as a new stage identity.
    """
    with store.lock():
        return reprocess_locked(store, manifest, target, stage, summarizer_factory=summarizer_factory,
                                media_client_factory=media_client_factory, db_factory=db_factory,
                                reporter_factory=reporter_factory, confirm_retry=confirm_retry)


def reprocess_locked(store, manifest, target, stage, *, summarizer_factory=None,
                     media_client_factory=None, db_factory=Database, reporter_factory=None, confirm_retry=None):
    """CLI entry point when the manifest was already read under the run lock."""
    if stage not in ('summary', 'figures', 'review'):
        raise ValueError('Unsupported reprocess stage')
    tag, state, spec, rows, material, review = _checkpoint(store, target)
    _ensure_not_published(store, tag)
    with store.scratch_candidate() as work:
        encrypted, had_plain = _copy_candidate(store, tag, work)
        database = None
        try:
            from src.ai.summarizer import Summarizer
            from src.pipeline.lecture_runner import LectureRunner, LectureStatus
            from src.runtime.reporter import Reporter
            from src.runtime.files import atomic

            summarizer = (summarizer_factory or Summarizer)()
            reporter = (reporter_factory or Reporter)()
            database = db_factory(str(work))
            runner = LectureRunner(None, database, NullScheduler(), TranscriptOnlyBackend(),
                                   summarizer, reporter, media_client_factory=media_client_factory)
            runner._prepared_asr = material
            runner._freeze_summary_prompt(target['course_id'], spec['course_title'])
            identities = runner._artifact_identities(material['transcript'], course_id=target['course_id'])
            _check_reservation_guard(state, stage, identities, confirm_retry)
            # Reserve before dispatch, outside the rollback group. Even a hard
            # stop or a failed commit must not silently replay a paid call.
            state['reprocess_reservations'] = {'pending': {
                'id': secrets.token_hex(8), 'stage': stage, 'summary_identity': identities.get('summary'),
            }}
            store.save(tag + '.enc', state)

            def checkpoint():
                store.save(tag + '.enc', state)

            auto_terms = manifest.get('automatic_terms') if isinstance(manifest, dict) else None
            result = runner.run_result(
                target['course_id'], spec['course_title'], spec['lecture'],
                summary_prompt=runner._summary_prompt,
                prepared_asr=material, review_state=review, checkpoint=checkpoint,
                prepared_ppt=True, reprocess_stage=stage, automatic_terms=auto_terms,
            )
            if result.error is not None:
                raise result.error
            if result.status != LectureStatus.SUMMARY or not result.summary:
                raise RuntimeError('Stage reprocessing produced no accepted summary')
            public_ids = runner._public_identities(runner._last_artifact_identities or identities)
            existing_meta = json.loads(database.read_meta('qwen_pipeline:' + str(target['sub_id'])) or '{}')
            updated_meta = artifacts.merge_pipeline_metadata(
                existing_meta,
                review=review,
                transcript=material['transcript'],
                artifact_identities=public_ids,
            )
            database.write_meta('qwen_pipeline:' + str(target['sub_id']),
                                json.dumps(updated_meta, ensure_ascii=False))
            database.conn.close()
            database = None
            validate_database(str(work))
            data = work.read_bytes()
            # Preserve the original storage mode: encrypted-only workspaces
            # (Windows) must never receive a new plaintext candidate.db.
            plain = store.root / tag / 'candidate.db'
            names = [tag + '.enc', 'note.enc', 'progress.enc', 'approval.enc', 'review.md']
            if had_plain:
                names.append(tag + '/candidate.db')
            if encrypted:
                names.append(encrypted)
            with store.replacing_existing(names):
                if had_plain:
                    atomic(plain, data)
                if encrypted is not None:
                    store.save_bytes(encrypted, data)
                if store.exists('note.enc'):
                    from scripts.local_history.note_cache import note_payload
                    previous = store.read('note.enc')
                    payload = note_payload(work, target['course_id'], target['sub_id'])
                    store.save('note.enc', dict(payload, id=previous.get('id', payload.get('id')),
                                                publishable=previous.get('publishable', True)))
                if store.exists('approval.enc'):
                    (store.root / 'approval.enc').unlink(missing_ok=True)
                    (store.root / 'review.md').unlink(missing_ok=True)
                state.update(stage='complete')
                state['review'] = review
                state.pop('last_error_type', None)
                state.pop('last_error_frames', None)
                state.pop('reprocess_reservations', None)
                record = {
                    'schema': 1, 'stage': stage, 'time': time.time(),
                    'course_id': target['course_id'], 'sub_id': target['sub_id'],
                    'transcript_sha256': hashlib.sha256(material['transcript'].encode()).hexdigest(),
                    'summary_sha256': hashlib.sha256(result.summary.encode()).hexdigest(),
                    'artifact_identities': public_ids,
                }
                history = list(state.get('reprocessed') or [])
                history.append(record)
                state['reprocessed'] = history[-8:]
                store.save(tag + '.enc', state)
                if store.exists('progress.enc'):
                    progress = store.read('progress.enc')
                    previous = progress.setdefault('lectures', {}).get(tag, {})
                    if previous.get('status') not in ('published',):
                        progress['lectures'][tag] = {'status': 'complete'}
                        if progress.get('status') not in ('planned', 'published', 'partially_published'):
                            progress['status'] = 'finished'
                        store.save('progress.enc', progress)
            return record
        finally:
            if database is not None:
                database.conn.close()

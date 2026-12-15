"""Rebuild one settled pipeline stage from retained intermediate artifacts.

ASR rows and the recognizer checkpoint are never touched.  Changing the
summary model regenerates only summary, figures and review; changing the
review model reuses the generated summary and figures.  Work happens on a
private database copy so a failed request leaves the reviewed candidate intact.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import time

from scripts.local_history.storage import atomic
from scripts.validate_db import validate_database
from src.data.database import Database
from src.pipeline.prepared_lecture import (
    finalization_material, require_resolved_recognition, results_from_rows, validate_material,
)


class _TranscriptOnlyBackend:
    """The reprocess path has a verified transcript; it must never load ASR."""

    def __init__(self):
        self.last_chunks = []
        self.last_vad_windows = []
        self._terms = []

    def reset_lecture_state(self):
        self.last_chunks = []
        self.last_vad_windows = []

    def set_terms(self, terms):
        self._terms = list(terms or [])

    def release_model(self):
        return None


class _NoopScheduler:
    def __init__(self):
        from types import SimpleNamespace
        self.audio_downloader = SimpleNamespace(release=lambda *_: None)
        self.image_cache = SimpleNamespace(discard=lambda *_: None)


def _checkpoint(store, target, stage):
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


def _copy_candidate(store, tag, destination):
    plain = store.root / tag / 'candidate.db'
    encrypted = None
    if store.exists('candidate.db.enc'):
        encrypted = 'candidate.db.enc'
    elif store.exists(tag + '/candidate.db.enc'):
        encrypted = tag + '/candidate.db.enc'
    if plain.is_file():
        shutil.copyfile(plain, destination)
    elif encrypted is not None:
        destination.write_bytes(store.read_bytes(encrypted))
    else:
        raise ValueError('Candidate database is not available for reprocessing')
    destination.chmod(0o600)
    return encrypted


def reprocess(store, manifest, target, stage, *, summarizer_factory=None,
              media_client_factory=None, db_factory=Database, reporter_factory=None):
    """Rebuild ``summary`` or ``review`` for one stored lecture.

    ``summarizer_factory``/``media_client_factory`` are injectable for offline
    tests.  The default summarizer reads the current AI configuration, so a
    changed model is visible as a new stage identity.
    """
    if stage not in ('summary', 'review'):
        raise ValueError('Unsupported reprocess stage')
    tag, state, spec, rows, material, review = _checkpoint(store, target, stage)
    work = store.root / ('reprocess-' + tag + '.db')
    encrypted = _copy_candidate(store, tag, work)
    database = None
    try:
        from src.ai.summarizer import Summarizer
        from src.pipeline.lecture_runner import LectureRunner, LectureStatus
        from src.runtime.reporter import Reporter
        summarizer = (summarizer_factory or Summarizer)()
        reporter = (reporter_factory or Reporter)()
        database = db_factory(str(work))
        runner = LectureRunner(None, database, _NoopScheduler(), _TranscriptOnlyBackend(),
                               summarizer, reporter, media_client_factory=media_client_factory)
        def checkpoint():
            store.save(tag + '.enc', state)
        result = runner.run_result(
            target['course_id'], spec['course_title'], spec['lecture'],
            prepared_asr=material, review_state=review, checkpoint=checkpoint,
            prepared_ppt=True, reprocess_stage=stage,
        )
        if result.error is not None:
            raise result.error
        if result.status != LectureStatus.SUMMARY or not result.summary:
            raise RuntimeError('Stage reprocessing produced no accepted summary')
        database.conn.close()
        database = None
        validate_database(str(work))
        data = work.read_bytes()
        # The accepted candidate is replaced only after the new result validates.
        plain = store.root / tag / 'candidate.db'
        atomic(plain, data)
        if encrypted is not None:
            store.save_bytes(encrypted, data)
        if store.exists('note.enc'):
            from scripts.local_history.note_cache import note_payload
            previous = store.read('note.enc')
            payload = note_payload(plain, target['course_id'], target['sub_id'])
            store.save('note.enc', dict(payload, id=previous.get('id', payload.get('id')),
                                        publishable=previous.get('publishable', True)))
        state.update(stage='complete')
        state['review'] = review
        state.pop('last_error_type', None)
        state.pop('last_error_frames', None)
        record = {
            'schema': 1, 'stage': stage, 'time': time.time(),
            'course_id': target['course_id'], 'sub_id': target['sub_id'],
            'transcript_sha256': hashlib.sha256(material['transcript'].encode()).hexdigest(),
            'summary_sha256': hashlib.sha256(result.summary.encode()).hexdigest(),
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
        work.unlink(missing_ok=True)
        for suffix in ('-wal', '-shm'):
            Path(str(work) + suffix).unlink(missing_ok=True)

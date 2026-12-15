"""CPU recognition for the single-run entry, using the shared material contract."""
import hashlib
import json
import os
import time

from src.pipeline.prepared_lecture import (
    RecognitionNeedsReview, cached_material, finalize_recognition,
    require_resolved_recognition, require_review_to_resume, results_from_rows, validate_material,
)
from src.pipeline.pcm_recognition import pcm_sha256, plan_pcm, recognize_pcm_blocks
from src.pipeline.qwen_plan import fingerprint, validate_plan
from src.runtime import config
from src.runtime.audio_preparation import completed_decode


class SerialRecognition:
    def __init__(self, db, transcriber, course, sub, *, date):
        self.db = db
        self.transcriber = transcriber
        self.selection = {'course_id': str(course), 'sub_id': str(sub)}
        self.date = date
        self.key = 'qwen_pipeline:'+str(sub)
        self.metadata = json.loads(db.read_meta(self.key) or '{}')
        self.checkpoint = self.metadata.get('serial')
        self.review = self.metadata.get('review', {})
        self.material = None
        require_review_to_resume(self.review)
        if self.checkpoint is not None:
            plan = self.checkpoint['spec']['plan']
            validate_plan(plan)
            if plan['selection'] != self.selection or self.checkpoint['date'] != self.date:
                raise RecognitionNeedsReview('Recognition checkpoint belongs to a different lecture')
        elif not self.metadata.get('material') and (
                self.metadata.get('recovery') or self.review.get('attempts')):
            raise RecognitionNeedsReview('Recognition checkpoint belongs to another pipeline')

    def cached(self, lecture):
        if self.checkpoint is None:
            cached = cached_material(self.db, lecture) if lecture else None
            if cached:
                self.material, self.review = cached
                require_resolved_recognition(self.material, self.review)
                if not self.review.get('complete'):
                    self.review.setdefault('material', {})['remaining_review_unavailable_without_audio'] = True
                    self.review['complete'] = True
            return self.material
        self.material = self.metadata.get('material')
        if self.material is not None:
            plan = self.checkpoint['spec']['plan']
            validate_material(self.material, **self.selection)
            if (self.material['plan_hash'] != fingerprint(plan)
                    or self.material['audio_sha256'] != plan['audio_sha256']
                    or ((lecture or {}).get('transcript') and self.metadata['transcript_sha256']
                        != hashlib.sha256(lecture['transcript'].encode()).hexdigest())):
                raise RecognitionNeedsReview('Saved recognition material differs from its checkpoint')
            require_resolved_recognition(self.material, self.review)
        return self.material

    def save(self):
        # Other entry points retain their own checkpoints. Cached foreign material
        # is read-only here, and its completed review needs no new paid calls.
        if self.checkpoint is None:
            return
        data = {'serial': self.checkpoint, 'review': self.review}
        if self.material is not None:
            # Phase F may resume from this verified material without the PCM.
            data['material'] = {key: value for key, value in self.material.items() if key != 'audio_path'}
            data['transcript_sha256'] = hashlib.sha256(self.material['transcript'].encode()).hexdigest()
        self.db.write_meta(self.key, json.dumps(data, ensure_ascii=False))

    def finish(self):
        if self.checkpoint is None or self.material is None:
            return
        from src.engine import artifacts
        raw_rev = self.db.read_meta('summary_review:' + str(self.selection['sub_id']))
        identities = None
        if isinstance(raw_rev, str) and raw_rev:
            try:
                identities = json.loads(raw_rev).get('artifact_identities')
            except ValueError:
                identities = None
        meta = artifacts.pipeline_metadata(
            complete=True,
            plan_hash=self.material['plan_hash'],
            audio_sha256=self.material['audio_sha256'],
            audio_seconds=self.material['audio_seconds'],
            recognition_coverage=self.material['recognition_coverage'],
            review=self.review,
            transcript=self.material['transcript'],
            artifact_identities=identities,
        )
        self.db.write_meta(self.key, json.dumps(meta, ensure_ascii=False))

    def prepare(self, handle, terms, official_support, *, timeout=18000):
        deadline = time.monotonic()+timeout

        def remaining():
            available = deadline-time.monotonic()
            if available <= 0:
                raise TimeoutError('Recognition time budget exceeded')
            return available

        diagnostics = completed_decode(handle, timeout=remaining())
        if diagnostics['channel_mix'] == 'side':
            print('[Audio] Recovered polarity-inverted stereo using the side channel.', flush=True)
        audio_hash = pcm_sha256(handle.path)
        if self.checkpoint is None:
            plan = plan_pcm(
                self.transcriber, handle.path, selection=self.selection, audio_seconds=diagnostics['audio_seconds'],
                terms=terms, run_id=os.environ.get('GITHUB_RUN_ID') or time.time_ns(), reference={'kind': 'single_run'},
                timeout_remaining=remaining, audio_sha256=audio_hash,
            )
            specification = {'plan': plan, 'media_seconds': diagnostics['media_seconds'],
                             'review_scope': 'theory', 'official_support': official_support}
            self.checkpoint = {'date': self.date, 'spec': specification, 'rows': []}
            self.save()
        specification = self.checkpoint['spec']
        plan = specification['plan']
        if audio_hash != plan['audio_sha256'] or diagnostics['audio_seconds'] != plan['audio_seconds']:
            raise RecognitionNeedsReview('Decoded audio changed since the recognition checkpoint')

        def save_blocks(rows):
            self.checkpoint['rows'] = rows
            self.save()

        recognize_pcm_blocks(self.transcriber, plan, handle.path, self.checkpoint['rows'],
                             save_blocks, timeout_remaining=remaining)
        results = results_from_rows(plan, self.checkpoint['rows'])
        self.material = finalize_recognition(specification, results, audio=str(handle.path), review=self.review,
                                             checkpoint=self.save, api_key=config.DOUBAO_ASR_API_KEY)
        self.checkpoint.pop('rows')
        self.save()
        return self.material

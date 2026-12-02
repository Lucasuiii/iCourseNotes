"""CPU recognition for the single-run entry, using the shared material contract."""
import hashlib
import json
import os
import time

from src.ai.qwen_review_ledger import validate_ledger
from src.pipeline.prepared_lecture import (
    RecognitionNeedsReview, cached_material, finalize_recognition,
    require_resolved_recognition, validate_material,
)
from src.pipeline.qwen_plan import build_audio_plan, fingerprint, validate_block_row, validate_plan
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
        validate_ledger(self.review)
        if (any(a['status'] == 'reserved' for a in self.review.get('attempts', []))
                or any(call['status'] == 'reserved' for call in self.review.get('homework', {}).get('vision_calls', []))):
            raise RecognitionNeedsReview('Recognition has a pending provider reservation')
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
        self.db.write_meta(self.key, json.dumps({
            'complete': True, 'review': self.review,
            **{key: self.material[key] for key in ('plan_hash', 'audio_sha256', 'audio_seconds', 'recognition_coverage')},
        }, ensure_ascii=False))

    def prepare(self, handle, terms, official_support, *, timeout=18000):
        import numpy as np

        deadline = time.monotonic()+timeout
        diagnostics = completed_decode(handle, timeout=timeout)
        if diagnostics['channel_mix'] == 'side':
            print('[Audio] Recovered polarity-inverted stereo using the side channel.', flush=True)
        with open(handle.path, 'rb') as pcm:
            audio_hash = hashlib.file_digest(pcm, 'sha256').hexdigest()
            pcm.seek(0)
            if self.checkpoint is None:
                chunks = self.transcriber.prepare_pcm_stream(
                    pcm.read, lambda: True, lambda: b'', lambda: 0,
                    audio_path=str(handle.path), timeout=deadline-time.monotonic(),
                )
                plan = build_audio_plan({
                    'selection': self.selection, 'audio_seconds': diagnostics['audio_seconds'],
                    'full_chunks': [dict(start=start, end=end) for start, end in chunks],
                    'recognition_terms': terms, 'vad_windows': self.transcriber.last_vad_windows,
                }, reference={'kind': 'single_run'}, course_slot=0,
                    run_id=os.environ.get('GITHUB_RUN_ID') or time.time_ns(),
                    audio_sha256=audio_hash, production=True)
                specification = {'plan': plan, 'media_seconds': diagnostics['media_seconds'],
                                 'review_scope': 'theory', 'official_support': official_support}
                self.checkpoint = {'date': self.date, 'spec': specification, 'rows': []}
                self.save()
            specification = self.checkpoint['spec']
            plan = specification['plan']
            if audio_hash != plan['audio_sha256'] or diagnostics['audio_seconds'] != plan['audio_seconds']:
                raise RecognitionNeedsReview('Decoded audio changed since the recognition checkpoint')
            self.transcriber.set_terms(plan['recognition_terms'])
            self.transcriber.last_vad_windows = plan['vad_windows']
            rows = {}
            for row in self.checkpoint['rows']:
                index = row['chunk_id']
                if type(index) is not int or not 0 <= index < len(plan['blocks']) or index in rows:
                    raise RecognitionNeedsReview('Invalid saved recognition block')
                validate_block_row(plan['blocks'][index], row)
                rows[index] = row

            def load(block):
                pcm.seek(round(block['start']*16000)*4)
                return np.frombuffer(pcm.read(block['samples']*4), dtype='<f4').copy()

            def save_blocks(results):
                for row in results:
                    index = row['chunk_id']
                    if index not in pending_ids or (index in rows and rows[index] != row):
                        raise ValueError('Recognition changed a saved or unrelated block')
                    validate_block_row(plan['blocks'][index], row)
                    rows[index] = row
                self.checkpoint['rows'] = [rows[index] for index in sorted(rows)]
                self.save()

            pending = [block for block in plan['blocks'] if block['chunk_id'] not in rows]
            if pending:
                pending_ids = {block['chunk_id'] for block in pending}
                self.transcriber.recognize_blocks(pending, load, checkpoint=save_blocks,
                                                  timeout=deadline-time.monotonic())
        self.material = finalize_recognition(specification, self.checkpoint['rows'],
                                             audio_path=str(handle.path), review=self.review,
                                             checkpoint=self.save, api_key=config.DOUBAO_ASR_API_KEY)
        self.checkpoint.pop('rows')
        self.save()
        return self.material

"""Platform-independent block planning and checkpointed recognition for decoded PCM."""
from __future__ import annotations

import hashlib

from src.ai.qwen_model import RATE
from src.pipeline.qwen_plan import build_audio_plan, incomplete_row, validate_block_row, validate_plan


def pcm_sha256(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def plan_pcm(transcriber, path, *, selection, audio_seconds, terms, run_id, reference,
             timeout_remaining, audio_sha256=None):
    """Freeze VAD boundaries and exact input identity for a local decoder."""
    digest = audio_sha256 if audio_sha256 is not None else pcm_sha256(path)
    with open(path, 'rb') as stream:
        chunks = transcriber.prepare_pcm_stream(
            stream.read, lambda: True, lambda: b'', lambda: 0,
            audio_path=str(path), timeout=timeout_remaining(),
        )
    return build_audio_plan({
        'selection': selection, 'audio_seconds': audio_seconds,
        'full_chunks': [dict(start=start, end=end) for start, end in chunks],
        'recognition_terms': terms, 'vad_windows': transcriber.last_vad_windows,
    }, reference=reference, course_slot=0, run_id=run_id, audio_sha256=digest, production=True)


def recognize_pcm_blocks(transcriber, plan, path, saved_rows, checkpoint, *,
                         timeout_remaining, batch_size=None, allow_gaps=True):
    """Verify and reuse saved rows, persisting original blocks as each finishes.

    The caller owns the durable store and deadline. The backend supplies
    `recognize_blocks` and may run its own model on any supported device.
    Passing a batch size controls the group sent to that backend.
    """
    import numpy as np

    validate_plan(plan)
    if batch_size is not None and (type(batch_size) is not int or batch_size <= 0):
        raise ValueError('Invalid recognition batch size')
    blocks = plan['blocks']
    known = {}
    seen = set()
    for row in saved_rows:
        index = row['chunk_id']
        if type(index) is not int or not 0 <= index < len(blocks) or index in seen:
            raise ValueError('Invalid saved block identities')
        seen.add(index)
        validate_block_row(blocks[index], row)
        if allow_gaps or not incomplete_row(row):
            known[index] = row

    transcriber.set_terms(plan['recognition_terms'])
    transcriber.last_vad_windows = plan['vad_windows']
    try:
        pending = [block for block in blocks if block['chunk_id'] not in known]
        size = batch_size or max(1, len(pending))
        with open(path, 'rb') as pcm:
            def load(block):
                pcm.seek(round(block['start']*RATE)*4)
                return np.frombuffer(pcm.read(block['samples']*4), dtype='<f4').copy()

            def decode(group):
                expected = {block['chunk_id'] for block in group}

                def commit(rows):
                    for row in rows:
                        index = row['chunk_id']
                        if type(index) is not int or index not in expected:
                            raise ValueError('Batch returned an unrelated block')
                        validate_block_row(blocks[index], row)
                        if index in known:
                            if known[index] != row:
                                raise ValueError('Batch changed a saved block')
                            continue
                        known[index] = row
                        checkpoint([known[index] for index in sorted(known)])
                        if not allow_gaps and incomplete_row(row):
                            raise RuntimeError('Recognition has unresolved audio gaps; old data is preserved')

                decoded = transcriber.recognize_blocks(group, load, checkpoint=commit,
                                                        timeout=timeout_remaining(), keep_model=True)
                commit(decoded)
                if not expected.issubset(known):
                    raise ValueError('Batch failed to return every pending block')

            for offset in range(0, len(pending), size):
                decode(pending[offset:offset+size])
        return [known[index] for index in sorted(known)]
    finally:
        transcriber.release_model()

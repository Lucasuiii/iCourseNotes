"""Content identities for intermediate artifacts and dependency invalidation.

A downstream artifact is keyed by its own configuration plus the identities of
the artifacts it consumes.  Replacing a summary model therefore changes only
the summary identity (and its dependents); the transcript identity survives
and ASR is not repeated.  Changing a review model changes only the review
identity and keeps the generated summary.
"""
from __future__ import annotations

import hashlib

from src.pipeline.history_refresh import digest
from src.engine.stages import (
    ARTIFACT_DEPENDENCIES, FIGURE, PUBLICATION, REVIEW, SUMMARY, TRANSCRIPT,
    downstream,
)


def transcript_identity(*, plan_hash=None, transcript=''):
    """Identity of the recognized transcript independent of downstream models."""
    if not isinstance(transcript, str):
        raise TypeError('Transcript must be text')
    return digest({
        'artifact': TRANSCRIPT,
        'plan_hash': plan_hash,
        'transcript_sha256': hashlib.sha256(transcript.encode()).hexdigest(),
    })


def material_transcript_identity(material):
    """Identity from the shared prepared-material boundary."""
    return transcript_identity(plan_hash=material.get('plan_hash'),
                               transcript=material.get('transcript', ''))


def stage_identity(stage, *, parents=None, configuration=None):
    if stage not in ARTIFACT_DEPENDENCIES:
        raise ValueError('Unknown pipeline artifact')
    return digest({
        'artifact': stage,
        'parents': dict(parents or {}),
        'configuration': configuration,
    })


def summary_identity(transcript, configuration=None):
    return stage_identity(SUMMARY, parents={TRANSCRIPT: transcript}, configuration=configuration)


def figures_identity(summary, configuration=None):
    return stage_identity(FIGURE, parents={SUMMARY: summary}, configuration=configuration)


def review_identity(summary, configuration=None, *, figures=None):
    parents = {SUMMARY: summary}
    if figures is not None:
        parents[FIGURE] = figures
    return stage_identity(REVIEW, parents=parents, configuration=configuration)


def publication_identity(review, configuration=None, *, figures=None, summary=None):
    parents = {REVIEW: review}
    if summary is not None:
        parents[SUMMARY] = summary
    if figures is not None:
        parents[FIGURE] = figures
    return stage_identity(PUBLICATION, parents=parents, configuration=configuration)


def pipeline_identities(*, transcript, summary_config=None, figures_config=None,
                        review_config=None, publication_config=None, retained=None):
    """Compute the full dependency-ordered artifact identity map for one lecture."""
    retained = retained or {}
    summary_id = retained.get(SUMMARY) or summary_identity(transcript, summary_config)
    figures_id = retained.get(FIGURE) or figures_identity(summary_id, figures_config)
    review_id = review_identity(summary_id, review_config, figures=figures_id)
    publication_id = publication_identity(review_id, publication_config)
    return {
        TRANSCRIPT: transcript,
        SUMMARY: summary_id,
        FIGURE: figures_id,
        REVIEW: review_id,
        PUBLICATION: publication_id,
    }


def pipeline_metadata(*, complete=None, plan_hash=None, audio_sha256=None, audio_seconds=None,
                      recognition_coverage=None, review=None, transcript=None,
                      transcript_sha256=None, artifact_identities=None, extra=None):
    """Build canonical ``qwen_pipeline:<sub_id>`` metadata shared across local & cloud."""
    data = {}
    if complete is not None:
        data['complete'] = bool(complete)
    if plan_hash is not None:
        data['plan_hash'] = plan_hash
    if audio_sha256 is not None:
        data['audio_sha256'] = audio_sha256
    if audio_seconds is not None:
        data['audio_seconds'] = audio_seconds
    if recognition_coverage is not None:
        data['recognition_coverage'] = recognition_coverage
    if review is not None:
        data['review'] = review
    if transcript_sha256 is not None:
        data['transcript_sha256'] = transcript_sha256
    elif isinstance(transcript, str):
        data['transcript_sha256'] = hashlib.sha256(transcript.encode()).hexdigest()
    if artifact_identities is not None:
        data['artifact_identities'] = {k: v for k, v in artifact_identities.items() if v is not None}
    if extra:
        data.update(extra)
    return data


def merge_pipeline_metadata(existing, *, review=None, transcript=None, artifact_identities=None, extra=None):
    """Update settled ``qwen_pipeline:<sub_id>`` metadata without dropping ASR provenance."""
    merged = dict(existing or {})
    if review is not None:
        merged['review'] = review
    if isinstance(transcript, str):
        merged['transcript_sha256'] = hashlib.sha256(transcript.encode()).hexdigest()
    if artifact_identities is not None:
        identities = dict(merged.get('artifact_identities') or {})
        identities.update({k: v for k, v in artifact_identities.items() if v is not None})
        merged['artifact_identities'] = identities
    if extra:
        merged.update(extra)
    return merged


def changed_artifacts(previous, current):
    """Return changed artifact names and all transitively affected dependents."""
    previous, current = previous or {}, current or {}
    changed = {name for name in current if previous.get(name) != current[name]}
    affected = set(changed)
    for name in changed:
        affected.update(downstream(name))
    return changed, affected


def verify_candidate_identities(meta_by_key, sub_id, *, expected_publication=None):
    """Verify stored artifact identities across pipeline/review/figure metadata."""
    import json

    def _load(key):
        raw = meta_by_key.get(key)
        if not raw:
            return None
        if isinstance(raw, dict):
            return raw
        return json.loads(raw)

    sid = str(sub_id)
    pipeline = _load('qwen_pipeline:' + sid)
    review_state = _load('summary_review:' + sid)
    figure_state = _load('summary_figures:' + sid)
    p_ids = pipeline.get('artifact_identities') if isinstance(pipeline, dict) else None
    r_ids = review_state.get('artifact_identities') if isinstance(review_state, dict) else None
    if p_ids is not None and r_ids is not None and p_ids != r_ids:
        raise ValueError('Candidate artifact identities differ between pipeline and review metadata')
    effective = p_ids or r_ids
    if isinstance(figure_state, dict) and figure_state.get('figures_identity') and isinstance(effective, dict):
        if effective.get(FIGURE) and figure_state['figures_identity'] != effective[FIGURE]:
            raise ValueError('Candidate figure identity differs from review metadata')
    if expected_publication is not None:
        if not isinstance(effective, dict) or effective.get(PUBLICATION) != expected_publication:
            raise ValueError('Candidate publication identity changed after approval')
    return effective.get(PUBLICATION) if isinstance(effective, dict) else None

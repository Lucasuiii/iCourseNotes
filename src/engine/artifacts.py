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


def review_identity(summary, configuration=None):
    return stage_identity(REVIEW, parents={SUMMARY: summary}, configuration=configuration)


def publication_identity(review, configuration=None):
    return stage_identity(PUBLICATION, parents={REVIEW: review}, configuration=configuration)


def changed_artifacts(previous, current):
    """Return changed artifact names and all transitively affected dependents."""
    previous, current = previous or {}, current or {}
    changed = {name for name in current if previous.get(name) != current[name]}
    affected = set(changed)
    for name in changed:
        affected.update(downstream(name))
    return changed, affected

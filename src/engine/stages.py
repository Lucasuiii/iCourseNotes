"""The one ordered stage model shared by every recognition entry point.

Stages describe durable checkpoints rather than implementation details.  Mac,
Windows and the cloud worker all report these names, and pause/overlap rules
reference them instead of keeping private copies of the same sets.
"""
from __future__ import annotations

# Outer checkpoint names written to stage.json by the local runtime.
AUTHENTICATION = 'authentication'
SOURCE_SELECTION = 'source_selection'
ACQUISITION = 'acquisition'
VAD = 'vad'
PPT = 'ppt'
GPU_WAIT = 'gpu_wait'
ASR = 'asr'
ASR_FALLBACK = 'asr_fallback'
SUMMARY = 'summary'
CANDIDATE_VALIDATION = 'candidate_validation'
COMPLETE = 'complete'
TRANSCRIPT_READY = 'transcript_ready'
NO_CONTENT = 'no_content'

# Sub-steps reported while audio is being acquired (macOS/Windows cards).
ACQUISITION_STEPS = frozenset({
    'waiting_slot', 'playback_url', 'aac_probe', 'aac_decode', 'mp4_prepare',
    'mp4_fallback', 'mp4_decode', 'audio_decode', 'audio_validation',
})

# Stages that only touch local audio/GPU. Interrupting one of these leaves a
# clean checkpoint; interrupting a cloud request can leave an unknown call.
LOCAL_STAGES = frozenset({AUTHENTICATION, SOURCE_SELECTION, ACQUISITION, VAD, GPU_WAIT, ASR})

# Once a lecture has reached any of these stages, the next lecture may start
# acquisition/ASR while this one continues with OCR, summary and review.
AFTER_ACQUISITION = frozenset({
    VAD, PPT, GPU_WAIT, ASR, ASR_FALLBACK, SUMMARY, CANDIDATE_VALIDATION,
    COMPLETE, TRANSCRIPT_READY,
})

# Queue / execution statuses that mean the lecture still needs an action or
# has already reached a final state.
REVIEW_STAGES = (
    'awaiting_content_review', 'awaiting_review', 'awaiting_publication', 'publishing',
    'publication_failed', 'completed', 'delivered',
)
TERMINAL_STATUSES = frozenset({
    'completed', 'completed_editorial', 'complete', 'delivered', 'published',
    'not_needed', 'no_content', 'superseded', 'superseded_by_remote', 'cancelled',
})

# Pipeline artifacts used by dependency-aware reuse.  Publication is the only
# stage that writes outside the candidate database; its dependency is the
# reviewed note.  The cloud worker has extra action-level stages (plan,
# prepare, gather, deliver), but those compose the same artifacts below.
TRANSCRIPT = 'transcript'
FIGURE = 'figures'
REVIEW = 'review'
PUBLICATION = 'publication'

ARTIFACT_DEPENDENCIES = {
    TRANSCRIPT: (),
    SUMMARY: (TRANSCRIPT,),
    FIGURE: (SUMMARY,),
    REVIEW: (SUMMARY, FIGURE),
    PUBLICATION: (REVIEW,),
}

ARTIFACT_STAGES = tuple(ARTIFACT_DEPENDENCIES)

_ALIASES = {
    'starting': ACQUISITION,
    'post_acquisition': ASR,
}


def normalize_stage(value):
    """Return a canonical stage name, or None for unknown values."""
    if not isinstance(value, str):
        return None
    return _ALIASES.get(value, value)


def safe_to_pause(stage):
    """Whether an interrupt at this stage leaves no ambiguous cloud request."""
    return normalize_stage(stage) in LOCAL_STAGES


def can_overlap_next(stage):
    """Whether the queue may start the next lecture after this stage."""
    return normalize_stage(stage) in AFTER_ACQUISITION


def downstream(stage, dependencies=None):
    """All artifacts transitively rebuilt when ``stage`` changes."""
    dependencies = dependencies or ARTIFACT_DEPENDENCIES
    stage = normalize_stage(stage)
    reached, pending = set(), [stage]
    while pending:
        current = pending.pop()
        for child, parents in dependencies.items():
            if current in parents and child not in reached:
                reached.add(child)
                pending.append(child)
    return tuple(item for item in dependencies if item in reached)


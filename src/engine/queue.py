"""Shared overlap and capacity rules for desktop lecture queues."""
from src.engine.stages import can_overlap_next

MAX_PARALLEL = 2


def capacity(targets):
    """A single model is used when Antigravity summaries are requested."""
    return 1 if any(item.get('agy_model') or item.get('agy_summary_model') for item in targets or ()) else MAX_PARALLEL


def can_launch(active_stages, max_workers):
    """Start another lecture only after every running one left acquisition."""
    stages = list(active_stages)
    return len(stages) < max_workers and all(can_overlap_next(stage) for stage in stages)


def resume_arguments(status, phase, *, retry_failed=False):
    """Canonical CLI resume tuple for a stored lecture status, or None."""
    if status == 'paused':
        return ['--resume']
    if status == 'failed' and retry_failed:
        return ['--resume', '--retry-failed']
    if status == 'transcript_ready' and phase == 'agy_summary':
        return ['--summary-only']
    return None

"""Shared progress snapshots for platform-neutral status display and ETA."""
from collections import deque
import json
from pathlib import Path
import time

from src.ai.qwen_model import RATE
from src.runtime.files import atomic

STAGE_FIELDS = (
    'stage', 'time', 'stage_started_at', 'checkpoint_at', 'progress',
    'saved_blocks', 'planned_blocks', 'eta_seconds', 'decoded_bytes', 'resuming',
)
ACQUISITION_FIELDS = ('step', 'started', 'updated', 'decoded_bytes')


class StageProgress:
    """Atomically write stage.json and estimate ASR progress from real blocks."""

    def __init__(self, root):
        self.path = root / 'stage.json'
        self.root = root
        self.current = None
        self.started = None
        self.points = deque(maxlen=32)
        self._prior_elapsed = 0.0
        self._prior_samples = 0
        self._acquisition = {}

    def stage(self, name, **details):
        now = time.time()
        if name != self.current:
            self.current = name
            self.started = now
        payload = {'stage': name, 'time': now, 'stage_started_at': self.started, **details}
        atomic(self.path, json.dumps(payload, allow_nan=False).encode())

    def acquisition(self, step, decoded_bytes=None):
        """Persist the acquisition sub-step without exposing campus URLs."""
        now = time.time()
        if self._acquisition.get('step') != step:
            self._acquisition = {'step': step, 'started': now}
        self._acquisition.update(updated=now)
        if decoded_bytes is not None:
            self._acquisition['decoded_bytes'] = decoded_bytes
        atomic(self.root / 'acquisition-progress.json',
               json.dumps(self._acquisition, allow_nan=False).encode())

    @property
    def decoded_bytes(self):
        return self._acquisition.get('decoded_bytes')

    def mark_resuming(self, resuming):
        """Persist whether this run resumed an earlier checkpoint."""
        atomic(self.root / 'resume-state.json',
               json.dumps({'resuming': bool(resuming)}, allow_nan=False).encode())

    def begin_asr(self, plan, rows):
        self.points.clear()
        self._prior_elapsed = 0.0
        self._prior_samples = 0
        blocks = plan.get('blocks') or []
        for row in rows:
            cid = row.get('chunk_id')
            dec = row.get('decode_seconds')
            if isinstance(cid, int) and 0 <= cid < len(blocks) and isinstance(dec, (int, float)) and dec > 0:
                self._prior_elapsed += float(dec)
                self._prior_samples += int(blocks[cid].get('samples', 0))
        self.blocks(plan, rows, checkpoint=False)

    def blocks(self, plan, rows, *, checkpoint=True):
        blocks = plan['blocks']
        saved = len(rows)
        details = {'saved_blocks': saved, 'planned_blocks': len(blocks)}
        if blocks:
            details['progress'] = saved / len(blocks)
        if checkpoint:
            details['checkpoint_at'] = time.time()
            self._estimate(blocks, rows, details)
        self.stage('asr', **details)

    def _estimate(self, blocks, rows, details):
        stamp = time.monotonic()
        saved_samples = sum(blocks[row['chunk_id']]['samples'] for row in rows)
        if self.points and self.points[-1][1] == saved_samples:
            return
        self.points.append((stamp, saved_samples))
        while self.points[0][0] < stamp - 900:
            self.points.popleft()
        remaining = sum(block['samples'] for block in blocks) - saved_samples
        if remaining <= 0:
            return
        has_window = len(self.points) >= 3
        window_elapsed = stamp - self.points[0][0] if has_window else 0.0
        window_samples = saved_samples - self.points[0][1] if has_window else 0
        if self._prior_elapsed >= 1.0 and self._prior_samples >= RATE:
            prior_rate = self._prior_elapsed / self._prior_samples
            if has_window and window_samples >= RATE and window_elapsed >= 1.0:
                window_rate = window_elapsed / window_samples
                weight = min(1.0, window_elapsed / 300.0)
                blended_rate = weight * window_rate + (1.0 - weight) * prior_rate
                details['eta_seconds'] = remaining * blended_rate
            else:
                details['eta_seconds'] = remaining * prior_rate
            return
        if not has_window:
            return
        if window_samples >= RATE and window_elapsed >= 1:
            details['eta_seconds'] = window_elapsed * remaining / window_samples


def _read_json(path):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value else None


def read_stage(root):
    """Read the stage snapshot with only the fields the UI is allowed to display."""
    stage = _read_json(root / 'stage.json')
    return {key: stage[key] for key in STAGE_FIELDS if key in stage}


def read_acquisition(root):
    acquisition = _read_json(root / 'acquisition-progress.json')
    return {key: acquisition[key] for key in ACQUISITION_FIELDS if key in acquisition}


def read_acquisition_for_stage(root, phase, execution_started=None, *, allowed_steps=None, now=None):
    """Validate acquisition sub-step against stage.json for Mac/Windows cards."""
    from src.engine.stages import ACQUISITION_STEPS
    root = Path(root)
    stage = read_stage(root)
    if stage.get('stage') != phase or phase not in ('authentication', 'source_selection', 'acquisition'):
        return None
    started = _number(stage.get('time'))
    if started is None or (execution_started and started < execution_started):
        return None
    if phase != 'acquisition':
        return {'step': phase, 'started': started, 'updated': started}
    acquisition = read_acquisition(root)
    step = acquisition.get('step')
    step_started = _number(acquisition.get('started'))
    updated = _number(acquisition.get('updated'))
    steps = allowed_steps if allowed_steps is not None else ACQUISITION_STEPS
    current_time = time.time() if now is None else now
    if step not in steps or step_started is None or updated is None:
        return None
    if not started <= step_started <= updated <= current_time + 5:
        return None
    return {'step': step, 'started': step_started, 'updated': updated,
            'decoded_bytes': _number(acquisition.get('decoded_bytes'))}


def read_snapshot(root):
    """Read one canonical progress snapshot for desktop clients.

    Acquisition details are accepted only when they belong to the current
    acquisition stage, and a stale malformed file never replaces progress.
    """
    root = Path(root)
    state = read_stage(root)
    if isinstance(state.get('resuming'), bool):
        resuming = state['resuming']
    else:
        resume = _read_json(root / 'resume-state.json')
        resuming = resume.get('resuming') if isinstance(resume.get('resuming'), bool) else None
    if resuming is not None and 'resuming' not in state:
        state['resuming'] = resuming
    if state.get('stage') == 'acquisition':
        acquisition = read_acquisition(root)
        updated = _number(acquisition.get('updated'))
        if updated is not None and updated >= (_number(state.get('stage_started_at')) or 0):
            if isinstance(acquisition.get('step'), str):
                state['acquisition_step'] = acquisition['step']
            decoded = _number(acquisition.get('decoded_bytes'))
            if decoded is not None:
                state['decoded_bytes'] = decoded
    return state

"""Atomic, non-sensitive progress snapshots for the Windows desktop queue."""
from collections import deque
import json
import time

from scripts.local_history.storage import atomic
from src.ai.qwen_model import RATE


class StageProgress:
    def __init__(self, root):
        self.path = root / 'stage.json'
        self.current = None
        self.started = None
        self.points = deque(maxlen=32)

    def stage(self, name, **details):
        now = time.time()
        if name != self.current:
            self.current = name
            self.started = now
        payload = {'stage': name, 'time': now, 'stage_started_at': self.started, **details}
        atomic(self.path, json.dumps(payload, allow_nan=False).encode())

    def begin_asr(self, plan, rows):
        self.points.clear()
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
        if len(self.points) < 3:
            return
        first_stamp, first_samples = self.points[0]
        remaining = sum(block['samples'] for block in blocks) - saved_samples
        elapsed = stamp - first_stamp
        samples_done = saved_samples - first_samples
        if remaining > 0 and samples_done >= RATE and elapsed >= 1:
            details['eta_seconds'] = elapsed * remaining / samples_done

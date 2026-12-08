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
        self._prior_elapsed = 0.0
        self._prior_samples = 0

    def stage(self, name, **details):
        now = time.time()
        if name != self.current:
            self.current = name
            self.started = now
        payload = {'stage': name, 'time': now, 'stage_started_at': self.started, **details}
        atomic(self.path, json.dumps(payload, allow_nan=False).encode())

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
                # Blend recent window smoothly into the historical checkpoint baseline so a short
                # burst of silent/break chunks right after resume never collapses the ETA.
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

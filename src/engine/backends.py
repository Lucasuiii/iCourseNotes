"""Model-backend registry for local and cloud recognition adapters.

Core pipeline code depends on backend capabilities (kind, batch widths, model
identity), never on a concrete runtime.  Platform adapters register their
factory once; adding a future recognizer only requires a new registration and
its identity builder.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BackendSpec:
    kind: str
    batch_sizes: tuple
    factory: object
    description: str = ''


_REGISTRY = {}


def register(spec, *, replace=False):
    if not isinstance(spec, BackendSpec):
        raise TypeError('Backend registration needs a BackendSpec')
    if not spec.kind or not isinstance(spec.kind, str):
        raise ValueError('Invalid backend kind')
    if not callable(spec.factory):
        raise ValueError('Invalid backend factory')
    if not spec.batch_sizes or any(type(size) is not int or size < 1 for size in spec.batch_sizes):
        raise ValueError('Invalid backend batch sizes')
    if spec.kind in _REGISTRY and not replace:
        raise ValueError('Backend already registered: ' + spec.kind)
    _REGISTRY[spec.kind] = spec
    return spec


def lookup(kind):
    try:
        return _REGISTRY[kind]
    except KeyError:
        raise ValueError('Unknown recognition backend') from None


def kinds():
    return tuple(sorted(_REGISTRY))


def supports_batch(kind, batch_size):
    if type(batch_size) is not int:
        return False
    spec = _REGISTRY.get(kind)
    return bool(spec and batch_size in spec.batch_sizes)


def create_transcriber(kind, model_path, *, batch_size=1, identity=None):
    spec = lookup(kind)
    if not supports_batch(kind, batch_size):
        raise ValueError('Unsupported batch size for local ASR backend')
    return spec.factory(model_path, batch_size=batch_size, identity=identity)


def _qwen_cpu_factory(model_path, *, batch_size=1, identity=None):
    from src.ai.qwen_transcriber import QwenTranscriber
    return QwenTranscriber()


register(BackendSpec('qwen_cpu', (1,), _qwen_cpu_factory, 'Qwen on CPU (cloud worker)'))


class TranscriptOnlyBackend:
    """Placeholder backend when a verified transcript already exists (no ASR load)."""

    def __init__(self):
        self.last_chunks = []
        self.last_vad_windows = []
        self._terms = []

    def reset_lecture_state(self):
        self.last_chunks = []
        self.last_vad_windows = []

    def set_terms(self, terms):
        self._terms = list(terms or [])

    def release_model(self):
        return None


class NullScheduler:
    """No-op scheduler for prepared/reprocess runs without media prefetch."""

    def __init__(self):
        from types import SimpleNamespace
        self.audio_downloader = SimpleNamespace(release=lambda *_: None)
        self.image_cache = SimpleNamespace(discard=lambda *_: None)
        self.ocr_pool = SimpleNamespace(submit=lambda *a, **kw: None)

    def prefetch_lecture(self, *args, **kwargs):
        return None

    def shutdown(self):
        return None

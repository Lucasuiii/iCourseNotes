"""Recognize on one NVIDIA GPU with the shared Qwen token and recovery policies."""
from contextlib import contextmanager, nullcontext
from functools import partial
import hashlib
import os
import sys
import time

from src.ai.qwen_model import RATE
from src.ai.qwen_quality import bounded_retry, context_echo, generation_audit
from src.ai.qwen_segmentation import split_inference_audio
from src.ai.qwen_transcriber import NORMAL_TOKENS, QwenTranscriber
from src.ai.recognition_policy import clip_token_budget
from windows_app.cuda import CudaUnavailable, cuda_identity, resolve_model


GIB = 1024 ** 3


def select_cuda_batch_size(vram_bytes: int | None, *, low_memory: bool = False) -> int:
    """Choose adaptive CUDA batch width matching MLX parallelism with safe VRAM headroom."""
    if low_memory:
        return 1
    if isinstance(vram_bytes, (int, float)) and vram_bytes > 0:
        if vram_bytes >= 15 * GIB:
            return 8
        if vram_bytes >= 9.5 * GIB:
            return 4
        if vram_bytes >= 5.5 * GIB:
            return 2
        return 1
    return 2


@contextmanager
def _weight_reader():
    """Use bounded reads for the 4.2 GB shard in the isolated Windows worker.

    Transformers 4.57 does not expose safetensors' backend argument. Its
    default mapped storage slice can fault inside torch_cpu.dll on Windows.
    Restore the loader even if the model cannot be initialized.
    """
    if sys.platform != 'win32':
        yield
        return
    from transformers import modeling_utils
    original = modeling_utils.safe_open
    modeling_utils.safe_open = partial(original, backend='pread')
    try:
        yield
    finally:
        modeling_utils.safe_open = original


def _is_cuda_oom(error: BaseException) -> bool:
    name = type(error).__name__
    return 'OutOfMemory' in name or 'out of memory' in str(error).lower()


class TorchCudaTranscriber(QwenTranscriber):
    # Acquire and persist at the same outer block boundaries as Mac, while
    # scaling sub-clip batch width adaptively by VRAM (B1/B2/B4/B8) with
    # automatic halving fallback on OOM and single-lane isolation on anomaly.
    batch_size = 1
    cuda_batch_size = 2

    def __init__(self, model_path, *, identity=None):
        super().__init__()
        self.model_path = resolve_model(model_path)
        self.identity = identity
        self._torch = None
        self._active_cuda_batch = 1 if os.environ.get('ICOURSE_QWEN_LOW_MEMORY') == '1' else self.cuda_batch_size

    def _init(self):
        if self._model is not None:
            return
        import torch
        from qwen_asr import Qwen3ASRModel

        identity = self.identity or cuda_identity()
        self._torch = torch
        low_mem = os.environ.get('ICOURSE_QWEN_LOW_MEMORY') == '1'
        vram_bytes = None
        if hasattr(torch.cuda, 'get_device_properties'):
            try:
                vram_bytes = int(getattr(torch.cuda.get_device_properties(0), 'total_memory', 0) or 0) or None
            except Exception:
                vram_bytes = None
        chosen = select_cuda_batch_size(vram_bytes, low_memory=low_mem)
        self.cuda_batch_size = chosen
        self._active_cuda_batch = chosen
        with _weight_reader():
            model = Qwen3ASRModel.from_pretrained(
                str(self.model_path), device_map=identity['device'], dtype=getattr(torch, identity['dtype']),
                attn_implementation='sdpa', max_inference_batch_size=chosen,
                max_new_tokens=NORMAL_TOKENS, local_files_only=True,
            )
        if not all(parameter.is_cuda for parameter in model.model.parameters()):
            del model
            raise CudaUnavailable('Qwen 未完整加载到 CUDA 显卡。')
        self._model = model

    def _decode_batch(self, group, *, context, phase, deadline):
        """Run one adaptive CUDA batch decode; return None to fall back to smaller width."""
        import torch
        from transformers import StoppingCriteriaList

        max_sec = max(len(clip) for clip, _ in group) / RATE
        step_cap = clip_token_budget(max_sec, max_tokens=NORMAL_TOKENS)
        limit = (bounded_retry(self._model, StoppingCriteriaList,
                    seconds=max(0, deadline - time.monotonic()), tokens=NORMAL_TOKENS,
                    max_step_tokens=step_cap, detect_repetition=True,
                    clock=time.monotonic) if deadline is not None else nullcontext({'timed_out': False, 'repeated': False, 'step_capped': False}))
        try:
            with limit as state, generation_audit(self._model, clock=time.monotonic) as generations, torch.inference_mode():
                results = self._model.transcribe(
                    audio=[(clip, RATE) for clip, _ in group],
                    context=context,
                    language='Chinese',
                )
        except RuntimeError as error:
            if _is_cuda_oom(error):
                self._active_cuda_batch = max(1, len(group) // 2)
                if self._torch is not None:
                    self._torch.cuda.empty_cache()
                return None
            raise

        expired = state['timed_out'] or (deadline is not None and time.monotonic() >= deadline)
        evidence = [dict(item, generation_phase=phase) for item in generations]
        if expired:
            for item in evidence:
                item['stop_reason'] = 'deadline'
            return {'text': '', 'quality_state': 'retry_timeout', 'generation_diagnostics': evidence}

        if state.get('repeated') or state.get('step_capped') or len(results) != len(group):
            return None
        if any(g['generated_tokens'] >= g['token_limit'] for g in generations):
            return None
        for (clip, _), res in zip(group, results):
            tokens = len(self._model.processor.tokenizer.encode(res.text, add_special_tokens=False))
            clip_cap = clip_token_budget(len(clip) / RATE, max_tokens=NORMAL_TOKENS)
            if tokens >= NORMAL_TOKENS - 8 or tokens >= clip_cap:
                return None
        return {
            'texts': [res.text for res in results],
            'generation_diagnostics': evidence,
        }

    def _decode_pair(self, pair, *, context, phase, deadline):
        return self._decode_batch(pair, context=context, phase=phase, deadline=deadline)

    def _decode(self, samples, *, context, phase, deadline):
        import numpy as np

        clips = list(split_inference_audio(samples))
        if self._active_cuda_batch < 2 or len(clips) < 2 or phase != 'normal':
            return super()._decode(samples, context=context, phase=phase, deadline=deadline)

        reference = '术语：' + '、'.join(self._terms) if self._terms else ''
        parts, children, diagnostics = [], [], []

        def record_child(clip, start, text):
            children.append({
                'start_sample': start,
                'end_sample': start + len(clip),
                'sample_sha256': hashlib.sha256(np.asarray(clip, dtype='<f4').tobytes()).hexdigest(),
                'context_echo': bool(reference and context_echo(text, reference)),
                'truncated': False,
            })
            parts.append(text.strip())

        def decode_single(clip, start):
            if deadline is not None and time.monotonic() >= deadline:
                return False
            try:
                row = self._decode_chunk(clip, context=context, phase=phase, deadline=deadline)
            except RuntimeError as error:
                if hasattr(error, 'diagnostic'):
                    error.diagnostic['generation_diagnostics'] = (
                        diagnostics + error.diagnostic.get('generation_diagnostics', [])
                    )
                raise
            diagnostics.extend(row.get('generation_diagnostics', []))
            if row.get('quality_state') == 'retry_timeout':
                return False
            record_child(clip, start, row['text'])
            return True

        idx = 0
        while idx < len(clips):
            if deadline is not None and time.monotonic() >= deadline:
                return {'text': '', 'quality_state': 'retry_timeout', 'generation_diagnostics': diagnostics}
            width = min(self._active_cuda_batch, len(clips) - idx)
            if width >= 2:
                group = clips[idx:idx + width]
                batch_out = self._decode_batch(group, context=context, phase=phase, deadline=deadline)
                if batch_out is not None:
                    diagnostics.extend(batch_out.get('generation_diagnostics', []))
                    if batch_out.get('quality_state') == 'retry_timeout':
                        return {'text': '', 'quality_state': 'retry_timeout', 'generation_diagnostics': diagnostics}
                    for (clip, start), text in zip(group, batch_out['texts']):
                        record_child(clip, start, text)
                    idx += len(group)
                    continue
                # Batch hit OOM, repetition, or token cap: isolate each clip with single-lane B1.
                for clip, start in group:
                    if not decode_single(clip, start):
                        return {'text': '', 'quality_state': 'retry_timeout', 'generation_diagnostics': diagnostics}
                idx += len(group)
                continue

            clip, start = clips[idx]
            if not decode_single(clip, start):
                return {'text': '', 'quality_state': 'retry_timeout', 'generation_diagnostics': diagnostics}
            idx += 1

        return {
            'text': ''.join(parts),
            'quality_state': 'recognized',
            'child_chunks': children,
            'context_echo': any(child['context_echo'] for child in children),
            'generation_diagnostics': diagnostics,
        }

    def release_model(self):
        had_runtime = self._torch is not None
        super().release_model()
        if had_runtime:
            self._torch.cuda.empty_cache()
            if hasattr(self._torch.cuda, 'ipc_collect'):
                self._torch.cuda.ipc_collect()
            self._torch = None

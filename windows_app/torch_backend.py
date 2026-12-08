"""Recognize on one NVIDIA GPU with the shared Qwen token and recovery policies."""
from contextlib import nullcontext
import hashlib
import time

from src.ai.qwen_model import RATE
from src.ai.qwen_quality import bounded_retry, context_echo, generation_audit
from src.ai.qwen_segmentation import split_inference_audio
from src.ai.qwen_transcriber import NORMAL_TOKENS, QwenTranscriber
from windows_app.cuda import CudaUnavailable, cuda_identity, resolve_model


def _is_cuda_oom(error: BaseException) -> bool:
    name = type(error).__name__
    return 'OutOfMemory' in name or 'out of memory' in str(error).lower()


class TorchCudaTranscriber(QwenTranscriber):
    # Acquire and persist at the same outer block boundaries as Mac, while
    # pairing up to 2 native sub-clips per CUDA forward pass (B2) with
    # automatic single-lane fallback on OOM or anomaly.
    batch_size = 1
    cuda_batch_size = 2

    def __init__(self, model_path, *, identity=None):
        super().__init__()
        self.model_path = resolve_model(model_path)
        self.identity = identity
        self._torch = None
        self._active_cuda_batch = self.cuda_batch_size

    def _init(self):
        if self._model is not None:
            return
        import torch
        from qwen_asr import Qwen3ASRModel

        identity = self.identity or cuda_identity()
        self._torch = torch
        self._active_cuda_batch = self.cuda_batch_size
        model = Qwen3ASRModel.from_pretrained(
            str(self.model_path), device_map=identity['device'], dtype=getattr(torch, identity['dtype']),
            attn_implementation='sdpa', max_inference_batch_size=self.cuda_batch_size,
            max_new_tokens=NORMAL_TOKENS, local_files_only=True,
        )
        if not all(parameter.is_cuda for parameter in model.model.parameters()):
            del model
            raise CudaUnavailable('Qwen 未完整加载到 CUDA 显卡。')
        self._model = model

    def _decode_pair(self, pair, *, context, phase, deadline):
        """Run one B2 CUDA decode for 2 clips; return None to fall back to B1."""
        import torch
        from transformers import StoppingCriteriaList

        max_sec = max(len(clip) for clip, _ in pair) / RATE
        step_cap = min(NORMAL_TOKENS, max(256, int(max_sec * 20) + 128)) if max_sec >= 1.0 else None
        limit = (bounded_retry(self._model, StoppingCriteriaList,
                    seconds=max(0, deadline - time.monotonic()), tokens=NORMAL_TOKENS,
                    max_step_tokens=step_cap, detect_repetition=True,
                    clock=time.monotonic) if deadline is not None else nullcontext({'timed_out': False, 'repeated': False}))
        try:
            with limit as state, generation_audit(self._model, clock=time.monotonic) as generations, torch.inference_mode():
                results = self._model.transcribe(
                    audio=[(clip, RATE) for clip, _ in pair],
                    context=context,
                    language='Chinese',
                )
        except RuntimeError as error:
            if _is_cuda_oom(error):
                self._active_cuda_batch = 1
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

        if state.get('repeated') or len(results) != len(pair):
            return None
        if any(g['generated_tokens'] >= g['token_limit'] for g in generations):
            return None
        for res in results:
            tokens = len(self._model.processor.tokenizer.encode(res.text, add_special_tokens=False))
            if tokens >= NORMAL_TOKENS - 8:
                return None
        return {
            'texts': [res.text for res in results],
            'generation_diagnostics': evidence,
        }

    def _decode(self, samples, *, context, phase, deadline):
        import numpy as np

        clips = list(split_inference_audio(samples))
        if self._active_cuda_batch < 2 or len(clips) < 2 or phase != 'normal':
            return super()._decode(samples, context=context, phase=phase, deadline=deadline)

        reference = '术语：' + '、'.join(self._terms) if self._terms else ''
        parts, children, diagnostics = [], [], []
        idx = 0
        while idx < len(clips):
            if deadline is not None and time.monotonic() >= deadline:
                return {'text': '', 'quality_state': 'retry_timeout', 'generation_diagnostics': diagnostics}
            if self._active_cuda_batch >= 2 and idx + 1 < len(clips):
                pair = clips[idx:idx + 2]
                batch_out = self._decode_pair(pair, context=context, phase=phase, deadline=deadline)
                if batch_out is not None:
                    diagnostics.extend(batch_out.get('generation_diagnostics', []))
                    if batch_out.get('quality_state') == 'retry_timeout':
                        return {'text': '', 'quality_state': 'retry_timeout', 'generation_diagnostics': diagnostics}
                    for (clip, start), text in zip(pair, batch_out['texts']):
                        children.append({
                            'start_sample': start,
                            'end_sample': start + len(clip),
                            'sample_sha256': hashlib.sha256(np.asarray(clip, dtype='<f4').tobytes()).hexdigest(),
                            'context_echo': bool(reference and context_echo(text, reference)),
                            'truncated': False,
                        })
                        parts.append(text.strip())
                    idx += 2
                    continue
                # Pair hit OOM or repetition/limit: isolate each clip with single-lane B1.
                for clip, start in pair:
                    if deadline is not None and time.monotonic() >= deadline:
                        return {'text': '', 'quality_state': 'retry_timeout', 'generation_diagnostics': diagnostics}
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
                        return {'text': '', 'quality_state': 'retry_timeout', 'generation_diagnostics': diagnostics}
                    children.append({
                        'start_sample': start,
                        'end_sample': start + len(clip),
                        'sample_sha256': hashlib.sha256(np.asarray(clip, dtype='<f4').tobytes()).hexdigest(),
                        'context_echo': bool(reference and context_echo(row['text'], reference)),
                        'truncated': False,
                    })
                    parts.append(row['text'].strip())
                idx += 2
                continue

            clip, start = clips[idx]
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
                return {'text': '', 'quality_state': 'retry_timeout', 'generation_diagnostics': diagnostics}
            children.append({
                'start_sample': start,
                'end_sample': start + len(clip),
                'sample_sha256': hashlib.sha256(np.asarray(clip, dtype='<f4').tobytes()).hexdigest(),
                'context_echo': bool(reference and context_echo(row['text'], reference)),
                'truncated': False,
            })
            parts.append(row['text'].strip())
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
            self._torch = None

"""Recognize on one NVIDIA GPU with the shared Qwen token and recovery policies."""
from src.ai.qwen_transcriber import NORMAL_TOKENS, QwenTranscriber
from windows_app.cuda import CudaUnavailable, cuda_identity, resolve_model


class TorchCudaTranscriber(QwenTranscriber):
    # Acquire and persist at the same outer block boundaries as Mac.
    batch_size = 1

    def __init__(self, model_path, *, identity=None):
        super().__init__()
        self.model_path = resolve_model(model_path)
        self.identity = identity
        self._torch = None

    def _init(self):
        if self._model is not None:
            return
        import torch
        from qwen_asr import Qwen3ASRModel

        identity = self.identity or cuda_identity()
        self._torch = torch
        model = Qwen3ASRModel.from_pretrained(
            str(self.model_path), device_map=identity['device'], dtype=getattr(torch, identity['dtype']),
            attn_implementation='sdpa', max_inference_batch_size=1, max_new_tokens=NORMAL_TOKENS,
            local_files_only=True,
        )
        if not all(parameter.is_cuda for parameter in model.model.parameters()):
            del model
            raise CudaUnavailable('Qwen 未完整加载到 CUDA 显卡。')
        self._model = model

    def release_model(self):
        had_runtime = self._torch is not None
        super().release_model()
        if had_runtime:
            self._torch.cuda.empty_cache()
            self._torch = None

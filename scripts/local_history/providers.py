"""Local recognizer construction registered in the shared backend registry."""
from src.engine.backends import BackendSpec, create_transcriber as _create
from src.engine.backends import register, supports_batch as _supports


def _mlx_factory(model_path, *, batch_size=1, identity=None):
    from scripts.local_history.backends import MLXTranscriber, MLXBatchTranscriber
    if batch_size == 1:
        return MLXTranscriber(model_path)
    return MLXBatchTranscriber(model_path, decode_width=batch_size)


def _torch_cuda_factory(model_path, *, batch_size=1, identity=None):
    from windows_app.torch_backend import TorchCudaTranscriber
    return TorchCudaTranscriber(model_path, identity=identity)


def _register():
    for kind, widths, factory, description in (
        ('mlx', (1, 2, 8), _mlx_factory, 'Apple GPU MLX'),
        ('torch_cuda', (1,), _torch_cuda_factory, 'NVIDIA CUDA PyTorch'),
    ):
        try:
            register(BackendSpec(kind, widths, factory, description))
        except ValueError:
            pass  # Module reload keeps one registration per process.


_register()


def supports_batch(kind, batch_size):
    return _supports(kind, batch_size)


def create_transcriber(kind, model_path, *, batch_size=1, identity=None):
    return _create(kind, model_path, batch_size=batch_size, identity=identity)

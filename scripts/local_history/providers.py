"""Local recognizer construction. Load only the requested platform's dependencies."""


def supports_batch(kind, batch_size):
    if type(batch_size) is not int:
        return False
    return (kind == 'mlx' and batch_size in (1, 2, 8)) or (kind == 'torch_cuda' and batch_size == 1)


def create_transcriber(kind, model_path, *, batch_size=1, identity=None):
    if not supports_batch(kind, batch_size):
        raise ValueError('Unsupported batch size for local ASR backend')
    if kind == 'mlx':
        from scripts.local_history.backends import MLXTranscriber, MLXBatchTranscriber
        if batch_size == 1:
            return MLXTranscriber(model_path)
        return MLXBatchTranscriber(model_path, decode_width=batch_size)
    from windows_app.torch_backend import TorchCudaTranscriber
    return TorchCudaTranscriber(model_path, identity=identity)

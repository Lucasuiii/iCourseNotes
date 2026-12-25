"""Torch CUDA execution for the shared Qwen block recognizer."""
import json
from pathlib import Path
import re
from uuid import UUID

from src.ai.qwen_model import MODEL, REVISION

MODEL_FILES = ['*.json', '*.safetensors', '*.txt', '*.model']
REQUIRED_MODEL_FILES = ('config.json', 'preprocessor_config.json', 'tokenizer_config.json')


class CudaUnavailable(RuntimeError):
    pass


def cuda_identity():
    try:
        import torch
    except (ImportError, OSError):
        raise CudaUnavailable('无法加载 PyTorch CUDA 运行时。') from None
    if not torch.cuda.is_available():
        raise CudaUnavailable('未检测到可用的 NVIDIA CUDA。请检查显卡驱动和 PyTorch CUDA 安装。')
    try:
        with torch.cuda.device(0):
            dtype = 'bfloat16' if torch.cuda.is_bf16_supported(including_emulation=False) else 'float16'
            # A real CUDA allocation catches unsupported drivers/architectures that is_available() can miss.
            check = torch.ones(1, device='cuda:0')
            if (check + 1).item() != 2:
                raise CudaUnavailable('CUDA 自检失败。')
            result = {'name': torch.cuda.get_device_name(0), 'device': 'cuda:0',
                      'dtype': dtype, 'torch': torch.__version__, 'cuda': torch.version.cuda}
            if hasattr(torch.cuda, 'get_device_properties'):
                uuid = getattr(torch.cuda.get_device_properties(0), 'uuid', None)
                if isinstance(uuid, bytes) and len(uuid) == 16:
                    uuid = UUID(bytes=uuid)
                value = str(uuid or '').lower().removeprefix('gpu-')
                if re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', value):
                    result['uuid'] = value
            return result
    except RuntimeError:
        raise CudaUnavailable('CUDA 自检失败，请检查 NVIDIA 驱动与 PyTorch 版本。') from None


def resolve_model(configured=None):
    if configured:
        path = Path(configured).expanduser()
    else:
        try:
            from huggingface_hub import snapshot_download
            from huggingface_hub.errors import LocalEntryNotFoundError
        except ImportError:
            raise FileNotFoundError('Qwen 权重尚未下载。') from None
        try:
            path = Path(snapshot_download(MODEL, revision=REVISION, local_files_only=True, allow_patterns=MODEL_FILES))
        except (LocalEntryNotFoundError, OSError, ValueError):
            raise FileNotFoundError('Qwen 权重尚未下载。') from None
    missing_required = [name for name in REQUIRED_MODEL_FILES if not (path / name).is_file()]
    if missing_required or not any(path.glob('*.safetensors')):
        detail = f'（缺少 {", ".join(missing_required)}）' if missing_required else ''
        raise FileNotFoundError(f'Qwen 权重目录不完整{detail}，请重新点击下载模型权重以补全文件。')
    index = path/'model.safetensors.index.json'
    if index.is_file():
        try:
            weights = set(json.loads(index.read_text(encoding='utf-8'))['weight_map'].values())
            if not weights or any(w != Path(w).name or not (path/w).is_file() for w in weights):
                raise ValueError('missing weight shard')
        except (ValueError, OSError, TypeError, KeyError, AttributeError):
            raise FileNotFoundError('Qwen 权重目录不完整。') from None
    return path.resolve()

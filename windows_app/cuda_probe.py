"""Probe live and staged CUDA installations in fresh Python processes."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

from windows_app.settings import ClientError, ROOT

PINNED_TORCH_VERSION = '2.11.0'
PINNED_CUDA_TAG = 'cu128'
PINNED_CUDA_VERSION = '12.8'
PINNED_QWEN_ASR_VERSION = '0.0.6'

# Cold imports on Windows can exceed 25 seconds. Stay below the RPC deadline (120 s).
PROBE_TIMEOUT = 75


def probe_environment(site: Path, *, check_gpu: bool, runner=subprocess.run) -> dict:
    """Probe torch, CUDA build, qwen-asr version/import, and GPU inside a fresh subprocess.

    Used for live environment status reporting; avoids stale in-process ``sys.modules`` caches.
    """
    code = (
        'import importlib.metadata, importlib.util, json, sys\n'
        f'site = {str(site)!r}\n'
        f'check_gpu = {bool(check_gpu)!r}\n'
        f'pinned_cuda = {PINNED_CUDA_VERSION!r}\n'
        f'repo_root = {str(ROOT)!r}\n'
        'if repo_root not in sys.path: sys.path.append(repo_root)\n'
        'sys.path[:] = [p for p in sys.path if p != site]\n'
        'sys.path.insert(0, site)\n'
        'torch_ver = None; cuda_ver = None; qwen_ver = None; qwen_import_ok = False\n'
        'gpu_name = None; gpu_error = None\n'
        'if importlib.util.find_spec("torch") is not None:\n'
        '    try:\n'
        '        import torch\n'
        '        torch_ver = str(getattr(torch, "__version__", "") or "") or None\n'
        '        cv = getattr(getattr(torch, "version", None), "cuda", None)\n'
        '        cuda_ver = str(cv) if cv else None\n'
        '    except Exception as e:\n'
        '        gpu_error = str(e)\n'
        'try:\n'
        '    qwen_ver = importlib.metadata.version("qwen-asr")\n'
        'except importlib.metadata.PackageNotFoundError:\n'
        '    if importlib.util.find_spec("qwen_asr") is not None:\n'
        '        qwen_ver = "unknown"\n'
        'if importlib.util.find_spec("qwen_asr") is not None:\n'
        '    try:\n'
        '        import qwen_asr  # noqa: F401\n'
        '        qwen_import_ok = True\n'
        '    except Exception as e:\n'
        '        gpu_error = gpu_error or f"qwen_asr 导入失败: {e}"\n'
        'if check_gpu and cuda_ver and cuda_ver.startswith(pinned_cuda):\n'
        '    try:\n'
        '        from windows_app.cuda import cuda_identity\n'
        '        gpu_name = cuda_identity()["name"]\n'
        '    except Exception as e:\n'
        '        gpu_error = str(e)\n'
        'print(json.dumps({\n'
        '    "torch_version": torch_ver,\n'
        '    "cuda_version": cuda_ver,\n'
        '    "qwen_asr_version": qwen_ver,\n'
        '    "qwen_import_ok": qwen_import_ok,\n'
        '    "gpu_name": gpu_name,\n'
        '    "gpu_error": gpu_error,\n'
        '}))'
    )
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    try:
        res = runner(
            [sys.executable, '-c', code],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding='utf-8',
            errors='replace',
            timeout=PROBE_TIMEOUT,
            creationflags=flags,
        )
    except subprocess.TimeoutExpired:
        return {
            'torch_version': None,
            'cuda_version': None,
            'qwen_asr_version': None,
            'gpu_name': None,
            'gpu_error': f'环境探测超时（{PROBE_TIMEOUT} 秒）。',
        }
    except OSError as err:
        return {
            'torch_version': None,
            'cuda_version': None,
            'qwen_asr_version': None,
            'gpu_name': None,
            'gpu_error': f'无法启动环境探测进程：{err}',
        }

    if res.returncode != 0:
        detail = (res.stderr or res.stdout or '').strip()[-240:]
        return {
            'torch_version': None,
            'cuda_version': None,
            'qwen_asr_version': None,
            'gpu_name': None,
            'gpu_error': f'环境探测失败：{detail}',
        }
    try:
        return json.loads((res.stdout or '').strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {
            'torch_version': None,
            'cuda_version': None,
            'qwen_asr_version': None,
            'gpu_name': None,
            'gpu_error': '环境探测返回格式异常。',
        }


def classify_probe(probe: dict, site: Path) -> dict:
    torch_version = probe.get('torch_version')
    cuda_version = probe.get('cuda_version')
    qwen_version = probe.get('qwen_asr_version')
    gpu_name = probe.get('gpu_name')
    gpu_error = probe.get('gpu_error')

    torch_ok = bool(torch_version and str(torch_version).startswith(PINNED_TORCH_VERSION))
    cuda_build = bool(cuda_version and str(cuda_version).startswith(PINNED_CUDA_VERSION))
    qwen_import_ok = probe.get('qwen_import_ok', True) is not False
    qwen_ok = bool(qwen_version == PINNED_QWEN_ASR_VERSION and qwen_import_ok)
    deps_installed = bool(torch_ok and qwen_ok)
    gpu_available = bool(deps_installed and cuda_build and gpu_name)

    if deps_installed and cuda_build and gpu_available:
        state = 'ready'
        message = f'CUDA 环境已就绪：{gpu_name}（torch {torch_version} / CUDA {cuda_version} / qwen-asr {qwen_version}）。'
    elif torch_version and not cuda_version:
        state = 'cpu_torch_mismatch'
        message = f'检测到非 CUDA 版 PyTorch（{torch_version}），请点击「修复重装」安装 {PINNED_TORCH_VERSION}+{PINNED_CUDA_TAG}。'
    elif deps_installed and cuda_build and not gpu_available:
        state = 'cuda_build_no_gpu'
        message = gpu_error or '已安装指定 CUDA 版 PyTorch 与 Qwen3-ASR，但当前未检测到可用 NVIDIA GPU 或驱动。'
    elif torch_version or qwen_version:
        state = 'incomplete'
        parts = []
        if torch_version and not torch_ok:
            parts.append(f'torch={torch_version}（需要 {PINNED_TORCH_VERSION}）')
        if cuda_version and not cuda_build:
            parts.append(f'CUDA={cuda_version}（需要 {PINNED_CUDA_VERSION}）')
        if qwen_version and not qwen_ok:
            parts.append(f'qwen-asr={qwen_version}（需要 {PINNED_QWEN_ASR_VERSION}）')
        if not torch_version:
            parts.append('缺少 torch')
        if not qwen_version:
            parts.append('缺少 qwen-asr')
        detail = '、'.join(parts) or '依赖版本不匹配'
        message = f'CUDA / Qwen3-ASR 依赖不兼容或不完整：{detail}，建议执行「修复重装」。'
    elif gpu_error:
        state = 'probe_failed'
        message = '未能完成环境检测，请点击「重新检查」。'
    else:
        state = 'not_installed'
        message = '尚未安装 CUDA 版 PyTorch 与 Qwen3-ASR；阅读、同步、批注与 PDF 导出不受影响。'

    return {
        'state': state,
        'deps_installed': deps_installed,
        'cuda_build': cuda_build,
        'gpu_available': gpu_available,
        'torch_version': torch_version,
        'cuda_version': cuda_version,
        'qwen_asr_version': qwen_version,
        'gpu_name': gpu_name,
        'gpu_error': gpu_error,
        'site_dir': str(site),
        'pinned_torch': f'{PINNED_TORCH_VERSION}+{PINNED_CUDA_TAG}',
        'pinned_qwen_asr': PINNED_QWEN_ASR_VERSION,
        'message': message,
    }


def verify_staged_cuda(staging: Path, old_site: Path, *, runner=subprocess.run) -> dict:
    """Strictly verify staged torch and qwen_asr inside a fresh isolated subprocess.

    Excludes ``old_site`` (even when ``sitecustomize.py`` auto-mounts it), imports both
    ``torch`` and ``qwen_asr``, reads ``qwen-asr`` metadata solely from ``staging``,
    and confirms both imported modules physically reside inside ``staging``.
    Does NOT require a live GPU so non-GPU setups or driver updates never block install.
    """
    code = (
        'import importlib.metadata, json, os, re, sys\n'
        'from pathlib import Path\n'
        f'staging = Path({str(staging)!r}).resolve()\n'
        f'old_site = Path({str(old_site)!r}).resolve()\n'
        'def _is_under(raw, root):\n'
        '    if not raw:\n'
        '        return False\n'
        '    try:\n'
        '        return Path(raw).resolve().is_relative_to(root)\n'
        '    except (OSError, ValueError):\n'
        '        return False\n'
        'def _mod_origin(mod):\n'
        '    f = getattr(mod, "__file__", None)\n'
        '    if f:\n'
        '        return f\n'
        '    paths = getattr(mod, "__path__", None)\n'
        '    if paths:\n'
        '        for entry in paths:\n'
        '            if entry:\n'
        '                return entry\n'
        '    return None\n'
        '# Remove old cuda-site (e.g. injected by sitecustomize.py) and drop any preloaded modules.\n'
        'sys.path[:] = [p for p in sys.path if not _is_under(p, old_site)]\n'
        'for name in list(sys.modules):\n'
        '    if name == "torch" or name.startswith("torch.") or name == "qwen_asr" or name.startswith("qwen_asr."):\n'
        '        del sys.modules[name]\n'
        'sys.path.insert(0, str(staging))\n'
        'torch_ver = None; cuda_ver = None; torch_from_staging = False\n'
        'qwen_ver = None; qwen_from_staging = False; qwen_import_ok = False\n'
        'error = None\n'
        'try:\n'
        '    import torch\n'
        '    torch_ver = str(getattr(torch, "__version__", "") or "") or None\n'
        '    cv = getattr(getattr(torch, "version", None), "cuda", None)\n'
        '    cuda_ver = str(cv) if cv else None\n'
        '    torch_from_staging = _is_under(_mod_origin(torch), staging)\n'
        'except Exception as e:\n'
        '    error = f"torch 导入失败: {e}"\n'
        'for dist in importlib.metadata.distributions(path=[str(staging)]):\n'
        '    raw_name = dist.metadata.get("Name") or ""\n'
        '    if re.sub(r"[-_.]+", "-", raw_name).lower() == "qwen-asr":\n'
        '        qwen_ver = dist.version\n'
        '        break\n'
        'if error is None:\n'
        '    try:\n'
        '        import qwen_asr\n'
        '        qwen_import_ok = True\n'
        '        qwen_from_staging = _is_under(_mod_origin(qwen_asr), staging)\n'
        '    except Exception as e:\n'
        '        error = f"qwen_asr 导入失败: {e}"\n'
        'print(json.dumps({\n'
        '    "torch_version": torch_ver,\n'
        '    "cuda_version": cuda_ver,\n'
        '    "torch_from_staging": torch_from_staging,\n'
        '    "qwen_asr_version": qwen_ver,\n'
        '    "qwen_from_staging": qwen_from_staging,\n'
        '    "qwen_import_ok": qwen_import_ok,\n'
        '    "error": error,\n'
        '}))'
    )
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    try:
        res = runner(
            [sys.executable, '-c', code],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding='utf-8',
            errors='replace',
            timeout=30,
            creationflags=flags,
        )
    except subprocess.TimeoutExpired:
        raise ClientError('安装后暂存环境校验超时（30 秒），原有环境已保留。') from None
    except OSError as err:
        raise ClientError(f'无法启动暂存环境校验进程，原有环境已保留：{err}') from None

    if res.returncode != 0:
        detail = (res.stderr or res.stdout or '').strip()[-280:]
        raise ClientError(f'安装后暂存环境校验失败，原有环境已保留：{detail}')

    try:
        probe = json.loads((res.stdout or '').strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise ClientError('安装后暂存环境校验返回格式异常，原有环境已保留。') from None

    if probe.get('error'):
        raise ClientError(f'安装后暂存环境校验未通过（{probe["error"]}），原有环境已保留。')
    if not probe.get('torch_from_staging'):
        raise ClientError('暂存目录中未找到有效的 torch 安装（禁止回退复用旧环境），原有环境已保留。')
    if not probe.get('qwen_from_staging'):
        raise ClientError('暂存目录中未找到有效的 qwen_asr 安装（禁止回退复用旧环境），原有环境已保留。')

    torch_ver = str(probe.get('torch_version') or '')
    cuda_ver = str(probe.get('cuda_version') or '')
    qwen_ver = str(probe.get('qwen_asr_version') or '')
    if not cuda_ver:
        raise ClientError('安装结果是 CPU 版 PyTorch，未包含 CUDA 支持。原有环境已保留。')
    if not torch_ver.startswith(PINNED_TORCH_VERSION) or not cuda_ver.startswith(PINNED_CUDA_VERSION):
        raise ClientError(
            f'安装后校验发现版本不兼容（torch={torch_ver}, CUDA={cuda_ver}），'
            f'需要 {PINNED_TORCH_VERSION}+{PINNED_CUDA_TAG}（CUDA {PINNED_CUDA_VERSION}）。原有环境已保留。'
        )
    if not probe.get('qwen_import_ok') or qwen_ver != PINNED_QWEN_ASR_VERSION:
        raise ClientError(
            f'安装后校验发现 qwen-asr 不可用或版本不匹配（{qwen_ver or "缺失"}），'
            f'需要 {PINNED_QWEN_ASR_VERSION}。原有环境已保留。'
        )
    return probe

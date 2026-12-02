"""System usage and NVIDIA board telemetry for the current Windows job."""
import csv
import math
import os
from pathlib import Path
import shutil
import subprocess
import time

_FIELDS = 'uuid,name,utilization.gpu,power.draw,memory.used,memory.total,temperature.gpu'
_GIB = 1024 ** 3


def _number(text, upper=None):
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value < 0 or (upper is not None and value > upper):
        return None
    return value


def _uuid(value):
    return str(value or '').strip().lower().removeprefix('gpu-')


def _find_gpu(output, name, uuid):
    rows = [[field.strip() for field in row] for row in csv.reader(output.splitlines()) if len(row) == 7]
    if uuid:
        matches = [row for row in rows if _uuid(row[0]) == _uuid(uuid)]
    else:
        matches = [row for row in rows if row[1].casefold() == name.casefold()]
    if len(matches) != 1:
        return None
    _, display_name, usage, power, used, total, temperature = matches[0]
    used, total = _number(used), _number(total)
    return {'gpu_name': display_name, 'gpu_percent': _number(usage, 100), 'gpu_watts': _number(power),
            'vram_used': used / 1024 if used is not None else None,
            'vram_total': total / 1024 if total is not None and total > 0 else None,
            'gpu_temp': _number(temperature)}


def _nvidia_smi():
    path = shutil.which('nvidia-smi')
    if path:
        return path
    if os.name == 'nt':
        candidates = [Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/nvidia-smi.exe',
                      Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'NVIDIA Corporation/NVSMI/nvidia-smi.exe']
        return next((str(path) for path in candidates if path.is_file()), None)
    return None


def _cpu_totals(times):
    counters = times._asdict()
    total = sum(counters.values()) - counters.get('guest', 0) - counters.get('guest_nice', 0)
    return total, counters['idle'] + counters.get('iowait', 0)


class HardwareSampler:
    def __init__(self):
        self._smi = _nvidia_smi()
        self._last_cpu = None
        try:
            import psutil
        except ImportError:
            psutil = None
        self._system = psutil

    def sample(self, gpu):
        result = {'time': time.monotonic(), 'gpu_name': gpu.get('name') if gpu else None, 'gpu_state': 'waiting'}
        if self._system is not None:
            current = _cpu_totals(self._system.cpu_times())
            if self._last_cpu is not None:
                elapsed, idle = (new - old for new, old in zip(current, self._last_cpu))
                if elapsed > 0:
                    result['cpu_percent'] = max(0, min(100, 100 * (1 - idle / elapsed)))
            self._last_cpu = current
            memory = self._system.virtual_memory()
            result.update(ram_used=(memory.total - memory.available) / _GIB, ram_total=memory.total / _GIB)
        if not gpu:
            return result
        if not self._smi:
            result['gpu_state'] = 'missing'
            return result

        options = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {}
        try:
            output = subprocess.run([self._smi, '--query-gpu=' + _FIELDS, '--format=csv,noheader,nounits'],
                                    capture_output=True, text=True, encoding='utf-8', errors='replace',
                                    timeout=1.5, check=True, **options).stdout
        except (OSError, subprocess.SubprocessError):
            result['gpu_state'] = 'unavailable'
            return result

        device = _find_gpu(output, gpu.get('name', ''), gpu.get('uuid'))
        if device is None:
            result['gpu_state'] = 'unmatched'
        else:
            result.update(device, gpu_state='ok')
        return result

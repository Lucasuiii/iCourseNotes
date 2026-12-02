"""One loaded MLX model per machine, across every local recognition process.

A pipelined queue may start the next lecture's acquisition while the previous
lecture is still recognizing; the second process then waits here before it
loads the model. The kernel releases the lock if a holder dies, so a crash can
never leave the GPU claimed.
"""
import contextlib
import errno
import os
import tempfile
import time
from pathlib import Path


def lock_path():
    return Path(os.environ.get('ICOURSE_GPU_LOCK') or Path(tempfile.gettempdir())/'icoursenotes-mlx-gpu.lock')


@contextlib.contextmanager
def exclusive_gpu(on_wait=None, *, poll=2.0, path=None, check=None):
    """Hold the machine-wide GPU slot; `on_wait` runs once if another process has it."""
    target = Path(path) if path else lock_path()
    with open(target, 'a+b') as handle:
        if os.name == 'nt':
            import msvcrt
            def acquire():
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            def unlock():
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            def acquire():
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            def unlock():
                fcntl.flock(handle, fcntl.LOCK_UN)
        waited = False
        while True:
            if check is not None:
                check()
            try:
                acquire()
                break
            except OSError as error:
                if error.errno not in (errno.EAGAIN, errno.EACCES, errno.EDEADLK):
                    raise
                if not waited and on_wait:
                    on_wait()
                waited = True
                # Polling keeps the wait interruptible by the app's pause (SIGINT).
                time.sleep(poll)
        try:
            yield waited
        finally:
            unlock()

"""Private directories, atomic replacement and content fingerprints."""
import hashlib
import os
from pathlib import Path
import tempfile
import time

from src.pipeline.history_refresh import digest


def private_dir(path):
    path = Path(path)
    if path.is_symlink():
        raise ValueError('Private directory must not be a symlink')
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.chmod(0o700)
    return path


def atomic(path, data):
    path = Path(path)
    private_dir(path.parent)
    if path.is_symlink():
        raise ValueError('Checkpoint must not be a symlink')
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.checkpoint-')
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data); stream.flush(); os.fsync(stream.fileno())
        for attempt in range(12):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if os.name != 'nt' or attempt == 11:
                    raise
                time.sleep(min(0.02 * (attempt + 1), 0.2))
    finally:
        Path(tmp).unlink(missing_ok=True)


def file_hash(path):
    h = hashlib.sha256()
    with open(path, 'rb') as stream:
        for part in iter(lambda: stream.read(1024*1024), b''):
            h.update(part)
    return h.hexdigest()


def tree_hash(root, patterns):
    root = Path(root)
    paths = sorted({p for pattern in patterns for p in root.glob(pattern) if p.is_file()})
    if not paths:
        raise ValueError('Fingerprint input is empty')
    return digest([(str(p.relative_to(root)), file_hash(p)) for p in paths])

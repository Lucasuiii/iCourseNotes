"""Private atomic checkpoints, a process lock and immutable provenance."""
from contextlib import contextmanager
import errno
import hashlib
import json
import os
import time

from src.pipeline.history_refresh import encoded
from src.runtime.files import atomic, file_hash, private_dir, tree_hash


class Store:
    def __init__(self, root, password):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        if len(password) < 32:
            raise ValueError('DB_ENCRYPTION_KEY must contain at least 32 characters')
        self.root = private_dir(root)
        self.cipher = AESGCM(hashlib.sha256(('local-history-v1\0'+password).encode()).digest())

    def save_bytes(self, name, data):
        nonce = os.urandom(12)
        atomic(self.root/name, nonce+self.cipher.encrypt(nonce, data, name.encode()))

    def read_bytes(self, name):
        data = (self.root/name).read_bytes()
        return self.cipher.decrypt(data[:12], data[12:], name.encode())

    def save(self, name, value):
        self.save_bytes(name, encoded(value))

    def read(self, name):
        return json.loads(self.read_bytes(name))

    def exists(self, name):
        return (self.root/name).is_file()

    @contextmanager
    def lock(self, *, name='run.lock', wait=False):
        path = self.root / name
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if os.name == 'nt':
                import msvcrt
                while True:
                    try:
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                        break
                    except OSError as exc:
                        if not wait or exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                            raise
                        time.sleep(0.05)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            raise RuntimeError('Another local history command is running') from None
        try:
            yield
        finally:
            os.close(fd)

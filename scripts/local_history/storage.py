"""Private atomic checkpoints, a process lock and immutable provenance."""
from contextlib import contextmanager
import errno
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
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

    def _clear_scratch(self):
        # Only touch the engine's private workspace, never a lecture's
        # candidate.db. A process kill bypasses the context manager below.
        folder = self.root / '.reprocess-scratch'
        if folder.is_symlink():
            raise ValueError('Invalid scratch directory')
        if folder.exists():
            for suffix in ('-wal', '-shm', '-journal', ''):
                (folder / ('candidate.db' + suffix)).unlink(missing_ok=True)
            folder.rmdir()

    @contextmanager
    def scratch_candidate(self):
        """One temporary SQLite copy per task, protected by run.lock."""
        folder = self.root / '.reprocess-scratch'
        folder.mkdir(mode=0o700)
        try:
            yield folder / 'candidate.db'
        finally:
            self._clear_scratch()

    def recover_replacements(self):
        """Undo an interrupted multi-file replacement under the run lock."""
        undo = self.root / '.replace-undo'
        if undo.is_symlink():
            raise ValueError("Invalid rollback directory")
        if not undo.exists():
            return
        # Replacing from a backup consumes it. Repeating recovery after a
        # second interruption therefore only restores the outstanding files.
        for backup in undo.rglob('*'):
            if backup.is_file():
                target = self.root / backup.relative_to(undo)
                if backup.is_symlink() or not target.resolve().is_relative_to(self.root.resolve()):
                    raise ValueError('Invalid rollback path')
                os.replace(backup, target)
        shutil.rmtree(undo)

    @contextmanager
    def replacing_existing(self, names):
        """Group atomic replacements/deletions of existing files, never in-place writes."""
        undo = self.root / '.replace-undo'
        with tempfile.TemporaryDirectory(dir=self.root, prefix='.replace-') as directory:
            snapshots = Path(directory) / 'previous'
            snapshots.mkdir()
            for name in names:
                if Path(name).is_absolute() or '..' in Path(name).parts:
                    raise ValueError('Invalid replacement path')
                source = self.root / name
                if not source.is_file():
                    continue
                if source.is_symlink() or not source.resolve().is_relative_to(self.root.resolve()):
                    raise ValueError('Invalid replacement path')
                backup = snapshots / name
                backup.parent.mkdir(parents=True, exist_ok=True)
                try:
                    os.link(source, backup)
                except OSError:
                    shutil.copyfile(source, backup)
            # The directory rename is the commit boundary. Recovery needs
            # no new data blocks even when a write failed on a full disk.
            snapshots.rename(undo)
            try:
                yield
                undo.rename(snapshots)
            except BaseException:
                self.recover_replacements()
                raise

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
            if name == 'run.lock':
                self._clear_scratch()
                self.recover_replacements()
            yield
        finally:
            os.close(fd)

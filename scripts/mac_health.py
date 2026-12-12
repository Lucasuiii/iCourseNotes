"""Local-only desktop checks. Report counts and flags, never paths or account data."""
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import sys

SOURCE = Path(__file__).resolve().parents[1]
FILES = json.loads((SOURCE/'scripts/local_history/mac_model.json').read_text())
if __name__ == '__main__':
    sys.path.insert(0, str(SOURCE))
from src.runtime.local_setup import LOCAL_RECOGNITION_PACKAGES


def usage(root, *, skip=()):
    """Logical size of regular files. Follow only the project's top-level aliases."""
    if not root.exists():
        return 0
    total = 0
    def fail(error):
        raise error
    try:
        for folder, dirs, files in os.walk(root, onerror=fail):
            if Path(folder) == root:
                dirs[:] = [d for d in dirs if d not in skip]
            for name in files:
                try:
                    info = (Path(folder)/name).lstat()
                except FileNotFoundError:
                    continue
                if stat.S_ISREG(info.st_mode):
                    total += info.st_size
    except OSError:
        return -1
    return total


def partials(folder, *, clear=False):
    """Only our pinned download names, never arbitrary model folders or symlink targets."""
    if not folder.exists() or folder.is_symlink() or folder.parent.is_symlink():
        return 0
    directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if clear:
            lock = os.open('.download.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        else:
            lock = None
        try:
            if lock is not None:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            size = 0
            for name in FILES:
                part = name + '.part'
                try:
                    info = os.stat(part, dir_fd=directory, follow_symlinks=False)
                    if stat.S_ISREG(info.st_mode):
                        size += info.st_size
                        if clear:
                            os.unlink(part, dir_fd=directory)
                except FileNotFoundError:
                    continue
            return size
        finally:
            if lock is not None:
                os.close(lock)
    finally:
        os.close(directory)


def inspect(root, personal, model):
    work = root/'work'
    vad = SOURCE/'assets/models/silero_vad.onnx'
    if not personal:
        config = SOURCE/'.local-history-refresh/settings.json'
        try:
            if config.is_symlink() or config.stat().st_mode & 0o077:
                raise ValueError
            settings = json.loads(config.read_text())
            model = Path(settings.get('model', Path.home()/'Library/Application Support/iCourseQwen/models/qwen3-asr-1.7b-bf16'))
            vad = Path(settings.get('vad_model', SOURCE/'silero_vad.onnx'))
        except (OSError, ValueError, TypeError, AttributeError):
            model = vad = None
    destination = root/'models/qwen3-asr-1.7b-bf16'
    result = dict(free=shutil.disk_usage(root).free, notes=usage(work/'local-app'),
                  tasks=usage(work, skip=('local-app', 'local-runtime', 'qwen-local-asr-test-env')),
                  exports=usage(root/'outputs'), model=usage(model) if model else -1,
                  partial=partials(destination) if personal else 0,
                  writable=all(os.access(p, os.W_OK | os.X_OK) for p in (work, root/'outputs')),
                  missing=[name for name in LOCAL_RECOGNITION_PACKAGES if importlib.util.find_spec(name) is None],
                  media=all(shutil.which(tool) for tool in ('ffmpeg', 'ffprobe')),
                  sync=all(shutil.which(tool) for tool in ('git', 'gh')),
                  vad=bool(vad and vad.is_file()), weights=bool(model and (model/'model.safetensors').is_file()),
                  python=f'{sys.version_info.major}.{sys.version_info.minor}')
    return result


if __name__ == '__main__':
    request = json.load(sys.stdin)
    root = Path.cwd()
    personal = request['personal']
    if request.get('clear'):
        if not personal or root != (Path.home()/'Library/Application Support/iCourseNotes/Personal').resolve():
            raise ValueError('invalid_workspace')
        partials(root/'models/qwen3-asr-1.7b-bf16', clear=True)
    json.dump(inspect(root, personal, Path(request['model'])), sys.stdout)

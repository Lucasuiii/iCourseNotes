"""Pin the exact MLX bf16 snapshot. Keep interrupted downloads out of the live model."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import time

import requests

FILES = json.loads(Path(__file__).with_name('local_history').joinpath('mac_model.json').read_text())
BASE = 'https://huggingface.co/mlx-community/Qwen3-ASR-1.7B-bf16/resolve/e1f6c266914abc5a46e8756e02580f834a6cf8a7/'
TOTAL = sum(size for size, _ in FILES.values())


def emit(status, done=0):
    print(json.dumps(dict(status=status, done=done, total=TOTAL)), flush=True)


def matches(path, size, digest):
    if not path.is_file() or path.stat().st_size != size:
        return False
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest() == digest


def download(folder, name, size, digest, done):
    partial = folder/(name + '.part')
    final = folder/name
    if partial.is_symlink() or final.is_symlink():
        raise ValueError('invalid_target')
    offset = partial.stat().st_size if partial.exists() else 0
    if offset > size:
        partial.unlink()
        offset = 0
    if offset < size:
        emit('connecting', done + offset)
        headers = {'Accept-Encoding': 'identity'}
        if offset:
            headers['Range'] = f'bytes={offset}-'
        with requests.get(BASE + name, stream=True, timeout=(12, 45), headers=headers) as response:
            response.raise_for_status()
            if response.status_code == 200:
                offset = 0
            elif response.status_code != 206 or not response.headers.get('Content-Range', '').startswith(f'bytes {offset}-'):
                raise ValueError('range')
            last = 0
            with partial.open('ab' if offset else 'wb') as stream:
                for chunk in response.iter_content(chunk_size=1024*512):
                    if offset + len(chunk) > size:
                        raise ValueError('size')
                    stream.write(chunk)
                    offset += len(chunk)
                    if time.monotonic() - last > 0.2:
                        emit('downloading', done + offset)
                        last = time.monotonic()
    emit('checking', done + offset)
    if not matches(partial, size, digest):
        if offset >= size:
            partial.unlink(missing_ok=True)
        raise ValueError('checksum')
    partial.replace(final)


def saved_bytes(folder, name, size):
    partial = folder/(name + '.part')
    if partial.is_file() and not partial.is_symlink():
        length = partial.stat().st_size
        if length <= size:
            return length
    return 0


def check(folder):
    done = 0
    valid = True
    for name, (size, digest) in FILES.items():
        if matches(folder/name, size, digest):
            done += size
        else:
            valid = False
            done += saved_bytes(folder, name, size)
    return ('ready' if valid else 'missing'), done


def install(folder):
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    if folder.is_symlink():
        raise ValueError('invalid_target')
    with (folder/'.download.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        missing = []
        done = 0
        for name, (size, digest) in FILES.items():
            if matches(folder/name, size, digest):
                done += size
            else:
                missing.append((name, size, digest))
        needed = sum(size - saved_bytes(folder, n, size) for n, size, _ in missing)
        if needed and shutil.disk_usage(folder).free < needed + 256*1024**2:
            return 'space'
        for name, size, digest in missing:
            download(folder, name, size, digest, done)
            done += size
        return 'ready'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['check', 'download'])
    parser.add_argument('folder', type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    done = 0
    try:
        emit('checking')
        if args.action == 'check':
            state, done = check(args.folder)
        else:
            state = install(args.folder)
    except BlockingIOError:
        state = 'locked'
    except requests.RequestException:
        state = 'network'
    except ValueError:
        state = 'invalid'
    except OSError:
        state = 'disk'
    emit(state, TOTAL if state == 'ready' else done)


if __name__ == '__main__':
    main()

"""Windows release helper. Only the packaged shell supplies the trust anchor and version."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

import requests
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

REPO = 'Lucasuiii/iCourseNotes'
FEED = f'https://api.github.com/repos/{REPO}/releases?per_page=30'
TAG = 'windows-app-v'
VERSION = re.compile(r'[0-9]{1,8}\.[0-9]{1,8}\.[0-9]{1,8}')
MAX_SIZE = 1024 * 1024 * 1024


class UpdateError(Exception):
    pass


def parts(version):
    if not VERSION.fullmatch(version):
        raise UpdateError('版本号无效。')
    return tuple(map(int, version.split('.')))


def installer(version):
    return f'iCourseNotes-Windows-{version}-x64-setup.exe'


def latest(releases, current):
    candidates = []
    for release in releases:
        tag = release['tag_name']
        version = tag.removeprefix(TAG)
        if (not tag.startswith(TAG) or not VERSION.fullmatch(version) or release['draft']
                or release['prerelease'] or parts(version) <= parts(current)):
            continue
        assets = {a['name']: a for a in release['assets']}
        if installer(version) in assets:
            candidates.append((parts(version), version, assets))
    return max(candidates, default=None, key=lambda candidate: candidate[0])


def chunks(url, limit):
    with requests.get(url, stream=True, timeout=(8, 30)) as response:
        response.raise_for_status()
        if urlsplit(response.url).scheme != 'https':
            raise UpdateError('更新地址无效。')
        total = 0
        for chunk in response.iter_content(256 * 1024):
            total += len(chunk)
            if total > limit:
                raise UpdateError('更新文件超出大小限制。')
            yield chunk


def signed_digest(key, name, sums, signature):
    try:
        key.verify(signature, sums)
    except InvalidSignature:
        raise UpdateError('发布者签名校验失败。') from None
    records = [line.split(b'  ', 1)[0] for line in sums.splitlines() if line.endswith(b'  ' + name.encode())]
    if len(records) != 1 or not re.fullmatch(rb'[a-f0-9]{64}', records[0]):
        raise UpdateError('签名清单与更新包不匹配。')
    return records[0].decode()


def valid(path, size, digest):
    if path.is_symlink() or not path.is_file() or path.stat().st_size != size:
        return False
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest() == digest


def launch(path, size, digest):
    import psutil
    import win32file
    import win32con
    # The helper runs outside the RPC job. Other workspaces must be closed first.
    for proc in psutil.process_iter(['name', 'pid']):
        if proc.info['pid'] != os.getppid() and (proc.info['name'] or '').lower() == 'icoursenotes-windows.exe':
            raise UpdateError('请先关闭其他 iCourseNotes 窗口。')
    # Deny writes and replacement from the final verification until CreateProcess.
    handle = win32file.CreateFile(str(path), win32con.GENERIC_READ, win32con.FILE_SHARE_READ,
                                  None, win32con.OPEN_EXISTING, 0, None)
    try:
        if not valid(path, size, digest):
            raise UpdateError('更新包已变化，请重新下载。')
        subprocess.Popen([str(path)], cwd=str(path.parent), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    finally:
        handle.Close()


def update(action, current, requested, key, cache):
    if action not in ('check', 'download', 'install'):
        raise UpdateError('无效的更新请求。')
    release = latest(json.loads(b''.join(chunks(FEED, 4 * 1024 * 1024))), current)
    if action == 'check' and not release:
        return None
    if not release or (action != 'check' and requested != release[1]):
        raise UpdateError('可用版本已变化，请重新检查更新。')
    _, version, assets = release
    name = installer(version)
    size = assets[name]['size']
    if type(size) is not int or not 0 < size <= MAX_SIZE:
        raise UpdateError('安装包大小无效。')
    info = dict(version=version, size=size, verified=False, downloaded=False)
    if 'SHA256SUMS.sig' not in assets or 'SHA256SUMS.txt' not in assets:
        if action == 'check':
            return info
        raise UpdateError('该版本没有发布者签名。')
    base = f'https://github.com/{REPO}/releases/download/{TAG}{version}/'
    sums = b''.join(chunks(base + 'SHA256SUMS.txt', 4096))
    sig = b''.join(chunks(base + 'SHA256SUMS.sig', 64))
    digest = signed_digest(key, name, sums, sig)
    if assets[name].get('digest') != 'sha256:' + digest:
        raise UpdateError('发布页与签名清单不一致。')
    info['verified'] = True
    path = cache / name
    info['downloaded'] = valid(path, size, digest)
    if action == 'install':
        if not info['downloaded']:
            raise UpdateError('更新包已变化，请重新下载。')
        launch(path, size, digest)
        return {'launched': True}
    if action == 'download' and not info['downloaded']:
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            staged = Path(tmp) / name
            with staged.open('xb') as stream:
                for chunk in chunks(base + name, size):
                    stream.write(chunk)
            if not valid(staged, size, digest):
                raise UpdateError('下载不完整或摘要不匹配。')
            os.replace(staged, path)
        info['downloaded'] = True
        for old in cache.glob(installer('*')):
            old_version = old.name.removeprefix('iCourseNotes-Windows-').removesuffix('-x64-setup.exe')
            if VERSION.fullmatch(old_version) and parts(old_version) < parts(version):
                try:
                    old.unlink()
                except OSError:
                    pass
    return info


if __name__ == '__main__':
    try:
        action, current, requested, public = sys.argv[1:]
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(public, validate=True))
        cache = Path(os.environ['LOCALAPPDATA']) / 'iCourseNotes' / 'updates'
        result = update(action, current, requested, key, cache)
        print(json.dumps(result))
    except Exception as exc:
        print(json.dumps({'error': str(exc) if isinstance(exc, UpdateError) else '更新失败，请检查网络和安装包后重试。'}))
        sys.exit(1)

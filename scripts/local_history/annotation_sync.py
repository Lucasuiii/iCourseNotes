"""Publish exactly one authenticated sidecar using GitHub Contents compare-and-swap."""
import base64
import json
import math
import os
import re
import subprocess

from scripts.local_history import annotations as marks
from src.data.crypto_box import encrypt, decrypt

PATH = 'annotations/annotations.enc'
LIMIT = 16 * 1024 * 1024


def _finite_number(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _optional_time(obj, field):
    value = obj.get(field)
    return 0 if value is None else value


def _validate(doc):
    if (not isinstance(doc, dict) or not _finite_number(doc.get('schema'))
            or doc['schema'] != marks.SCHEMA_VERSION or not isinstance(doc.get('items'), dict)):
        raise ValueError('Invalid annotation schema')
    if not _finite_number(_optional_time(doc, 'updated_at')):
        raise ValueError('Invalid annotation time')
    for ident, item in doc['items'].items():
        if (not isinstance(ident, str) or not isinstance(item, dict) or ident != item.get('id')
                or not marks._ID_RE.fullmatch(ident)
                or not isinstance(item.get('lecture_key'), str) or not item['lecture_key']
                or not _finite_number(item.get('updated_at')) or item['updated_at'] <= 0
                or not _finite_number(_optional_time(item, 'created_at'))
                or not _finite_number(_optional_time(item, 'deleted_at'))
                or (not item.get('deleted_at') and (item.get('kind') not in marks.VALID_KINDS
                                                   or not isinstance(item.get('quote'), str)
                                                   or not isinstance(item.get('note', ''), str)
                                                   or len(item.get('note', '')) > marks.MAX_NOTE_LENGTH))):
            raise ValueError('Invalid annotation record')
        marks.validate_metadata(item)
    return doc


def encode(doc, key):
    if not key:
        raise ValueError('Missing database key')
    _validate(doc)
    blob = encrypt(json.dumps(doc, ensure_ascii=False, allow_nan=False).encode(), key, aad=PATH.encode())
    if len(blob) > LIMIT:
        raise ValueError('Annotations too large')
    return blob


def decode(blob, key):
    if not key or len(blob) > LIMIT:
        raise ValueError('Invalid annotation envelope')
    return _validate(json.loads(decrypt(blob, key, aad=PATH.encode(), require_authenticated=True)))


def _token():
    token = os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN')
    if token:
        return token
    try:
        return subprocess.check_output(['gh', 'auth', 'token', '--hostname', 'github.com'],
                                       stderr=subprocess.DEVNULL, text=True, timeout=8).strip()
    except (OSError, subprocess.SubprocessError):
        return ''


class GitHubSidecar:
    def __init__(self, repo, *, path=PATH):
        import requests
        if not re.fullmatch(r'[\w-]+/[\w.-]+', repo, re.ASCII) or repo.split('/')[1] in ('.', '..'):
            raise ValueError('Invalid GitHub repository')
        self.root = 'https://api.github.com/repos/' + repo
        self.url = self.root + '/contents/' + path
        self.message = 'Sync encrypted annotations' if path == PATH else 'Sync encrypted lecture titles'
        self.session = requests.Session()
        token = _token()
        if token:
            self.session.headers['Authorization'] = 'Bearer ' + token

    def read(self):
        res = self.session.get(self.url, params={'ref': 'data'}, timeout=25)
        if res.status_code == 404:
            return None, None
        res.raise_for_status()
        meta = res.json()
        if meta['type'] != 'file' or not 0 < meta['size'] <= LIMIT or not re.fullmatch('[a-f0-9]{40}', meta['sha']):
            raise ValueError('Invalid annotation file')
        if not meta.get('content'):
            res = self.session.get(self.root + '/git/blobs/' + meta['sha'], timeout=25)
            res.raise_for_status()
            content = res.json()['content']
        else:
            content = meta['content']
        return meta['sha'], base64.b64decode(content)

    def write(self, sha, blob):
        payload = dict(message=self.message, branch='data',
                       content=base64.b64encode(blob).decode('ascii'))
        if sha:
            payload['sha'] = sha
        res = self.session.put(self.url, json=payload, timeout=30)
        if res.status_code in (409, 422):
            return False
        res.raise_for_status()
        return True


def sync(store, key, remote):
    # Never hold the local writer lock across the network. Edits made during a
    # push survive locally and are included on the next explicit sync.
    for _ in range(3):
        sha, blob = remote.read()
        cloud = marks.empty_document() if blob is None else decode(blob, key)
        with store.lock(name=marks.LOCK_FILENAME, wait=True):
            local = _validate(marks.load_document(store))
            merged = marks.merge_documents(local, cloud)
            if merged['items'] != local['items']:
                store.save(marks.STORE_FILENAME, merged)
        if merged['items'] == cloud['items']:
            return 'current'
        if remote.write(sha, encode(merged, key)):
            return 'uploaded'
    raise RuntimeError('Concurrent annotation updates')


def sync_result(store):
    try:
        result = sync(store, os.environ['DB_ENCRYPTION_KEY'], GitHubSidecar(os.environ['GITHUB_REPOSITORY']))
        return {
            'ok': True,
            'status': result,
            'message': '批注已加密合并并上传' if result == 'uploaded' else '批注已同步',
        }
    except Exception as exc:
        return {
            'ok': False,
            'status': 'failed',
            'error_type': type(exc).__name__,
            'message': '批注同步未完成，本机修改已保留。请检查网络、仓库写入权限和密钥后重试。',
        }


def sync_message(store):
    return sync_result(store)['message']

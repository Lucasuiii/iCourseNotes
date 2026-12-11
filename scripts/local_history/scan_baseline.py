"""Read the current replay catalog for both desktop clients."""
from contextlib import closing
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
import time
from urllib.parse import quote

import requests
from cryptography.exceptions import InvalidTag

from scripts import production_db
from scripts.local_history.storage import Store
from src.data.crypto_box import GCM_MAGIC
from src.data.replay_catalog import INDEX_KEY, ReplayCatalog, read_catalog
from src.data.sharder import INDEX_FILENAME, decode_index


_CATALOG_FILE = 'catalog-v1.enc'
_MAX_INDEX_BYTES = 8 * 1024 * 1024
_LOG = logging.getLogger(__name__)


class ScanBaselineUnavailable(RuntimeError):
    """A safe message for either desktop client."""


class ScanReadBudget:
    """Bound subprocess time and retries for desktop network reads."""

    def __init__(self, seconds):
        self.deadline = time.monotonic() + seconds

    def read(self, args, *, cwd=None, env=None, timeout=10):
        for attempt in range(2):
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(args[:2], 0)
            child_env = dict(os.environ if env is None else env, GIT_TERMINAL_PROMPT='0',
                             GIT_ASKPASS='', SSH_ASKPASS='', GH_PROMPT_DISABLED='1')
            try:
                return production_db.command(args, cwd=cwd, env=child_env, timeout=min(timeout, remaining))
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                if attempt or self.deadline - time.monotonic() < 2:
                    raise
                time.sleep(1)


def _current_revision(budget):
    try:
        revision = production_db.data_revision(read=budget.read)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise ScanBaselineUnavailable('无法确认 GitHub 笔记库版本，请检查网络后重试。') from None
    if revision is not None and not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', revision):
        raise ScanBaselineUnavailable('GitHub 返回的笔记库版本无效。')
    return revision


def _open_cache(cache_dir):
    try:
        return Store(cache_dir, os.environ['DB_ENCRYPTION_KEY'])
    except (OSError, ValueError):
        return None


def _identity(repository, revision):
    return f'{repository.lower()}:{revision}\n'.encode()


def _read_cached(store, identity):
    if store is None:
        return None
    try:
        encoded = store.read_bytes(_CATALOG_FILE)
    except (OSError, InvalidTag, ValueError):
        return None
    if encoded.startswith(identity):
        return encoded[len(identity):]
    return None


def _save_cached(store, identity, data):
    if store is not None:
        try:
            store.save_bytes(_CATALOG_FILE, identity + json.dumps(data).encode())
        except (OSError, ValueError):
            _LOG.info('Desktop replay catalog cache could not be saved')


def _load_baseline(destination, revision, budget):
    if revision is None:
        production_db.load_data_revision(destination, None)
        return

    # Keep a partial transfer out of the caller's working file.
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.scan-', dir=destination.parent) as temp:
        fresh = Path(temp) / 'baseline.db'

        def fetch(args, **kwargs):
            return budget.read(args, timeout=65, **kwargs)

        try:
            production_db.load_data_revision(fresh, revision, read=fetch)
        except (OSError, subprocess.SubprocessError):
            raise ScanBaselineUnavailable('下载 GitHub 笔记库超时或失败，请检查网络后重试。') from None
        except (InvalidTag, ValueError, sqlite3.DatabaseError):
            raise ScanBaselineUnavailable('无法验证或读取 GitHub 笔记库。') from None
        fresh.replace(destination)


def _fetch_index(repository, revision, budget):
    """Read the index at a fixed commit via GitHub's repository contents API."""
    deadline = min(budget.deadline, time.monotonic() + 8)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return b''
    owner, repo = repository.split('/', 1)
    path = f'{quote(owner, safe="")}/{quote(repo, safe="")}/contents/data/{INDEX_FILENAME}'
    headers = {'Accept': 'application/vnd.github.raw+json'}
    token = os.environ.get('GH_TOKEN')
    if token:
        headers['Authorization'] = f'Bearer {token}'
    try:
        with requests.get(f'https://api.github.com/repos/{path}', params={'ref': revision},
                          headers=headers, timeout=(min(3, remaining), min(5, remaining)),
                          stream=True, allow_redirects=False) as response:
            if response.status_code != 200:
                return b''
            blob = bytearray()
            for chunk in response.iter_content(chunk_size=16 * 1024):
                if time.monotonic() >= deadline or len(blob) + len(chunk) > _MAX_INDEX_BYTES:
                    return b''
                blob.extend(chunk)
            return bytes(blob)
    except requests.RequestException:
        return b''


def load_scan_catalog(destination, cache_dir):
    """Read just the current replay catalog, with an exact-revision SQLite fallback."""
    budget = ScanReadBudget(80)
    revision = _current_revision(budget)
    repository = os.environ['GITHUB_REPOSITORY']
    identity = _identity(repository, revision)
    store = _open_cache(cache_dir)

    if revision is not None:
        cached = _read_cached(store, identity)
        if cached is not None:
            try:
                return revision, ReplayCatalog.from_index(json.loads(cached))
            except ValueError:
                pass

        blob = _fetch_index(repository, revision, budget)
        if blob.startswith(GCM_MAGIC):
            try:
                index = decode_index(blob, os.environ['DB_ENCRYPTION_KEY'])
                if INDEX_KEY in index:
                    data = index[INDEX_KEY]
                    catalog = ReplayCatalog.from_index(data)
                    _save_cached(store, identity, data)
                    return revision, catalog
            except (InvalidTag, ValueError):
                raise ScanBaselineUnavailable('GitHub 回放索引验证失败，请检查数据库密钥后重试。') from None

    destination = Path(destination)
    _load_baseline(destination, revision, budget)
    try:
        with closing(sqlite3.connect(destination.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
            data = read_catalog(conn)
        catalog = ReplayCatalog.from_index(data)
    except (OSError, ValueError, sqlite3.DatabaseError):
        raise ScanBaselineUnavailable('无法读取 GitHub 笔记库的课次状态。') from None
    if revision is not None:
        _save_cached(store, identity, data)
    return revision, catalog

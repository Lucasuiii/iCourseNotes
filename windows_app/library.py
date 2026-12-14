"""Windows entry points for the shared encrypted notes cache."""
from pathlib import Path
import re

from scripts.local_history import note_cache, title_sync
from scripts.local_history.note_cache import note_payload
from scripts.local_history.storage import Store


def _store(root, key):
    return Store(Path(root) / 'notes-cache', key)


def sync(root, local_key):
    try:
        return note_cache.sync(_store(root, local_key))
    except Exception:
        raise RuntimeError('Note synchronization failed; existing offline notes are preserved') from None


def list_remote(root, local_key):
    store = _store(root, local_key)
    with note_cache.snapshot(store) as index:
        titles = title_sync.read_titles(store, 'shared-titles.enc')
        return [title_sync.overlay(row, titles) for row in index['lectures']]


def read_remote(root, local_key, note_id):
    match = re.fullmatch(r'data:([0-9]+)', str(note_id))
    if not match:
        raise ValueError('Invalid note identifier')
    try:
        store = _store(root, local_key)
        return title_sync.overlay(note_cache.read_remote(store, match[1]), title_sync.read_titles(store, 'shared-titles.enc'))
    except FileNotFoundError:
        raise ValueError('Lecture not available') from None


def remote_summaries(root, local_key):
    """Decrypt the catalog only once and keep all rows in one cache generation."""
    store = _store(root, local_key)
    with note_cache.snapshot(store) as index:
        titles = title_sync.read_titles(store, 'shared-titles.enc')
        rows = []
        for row in index['lectures']:
            note = store.read(note_cache.filename(index, row['sub_id']))
            rows.append(dict(title_sync.overlay(row, titles), summary=note['summary']))
        return rows

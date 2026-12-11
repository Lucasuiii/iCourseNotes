"""Windows entry points for the shared encrypted notes cache."""
from pathlib import Path
import re

from scripts.local_history import note_cache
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
    with note_cache.snapshot(_store(root, local_key)) as index:
        return index['lectures']


def read_remote(root, local_key, note_id):
    match = re.fullmatch(r'data:([0-9]+)', str(note_id))
    if not match:
        raise ValueError('Invalid note identifier')
    try:
        return note_cache.read_remote(_store(root, local_key), match[1])
    except FileNotFoundError:
        raise ValueError('Lecture not available') from None

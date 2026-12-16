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


def _effective_titles(store):
    return {**title_sync.read_titles(store, 'shared-titles.enc'), **title_sync.read_titles(store, 'titles.enc')}


def local_title_rows(root, local_key):
    store = _store(root, local_key)
    with note_cache.snapshot(store) as index:
        shared = title_sync.read_titles(store, 'shared-titles.enc')
        local = title_sync.read_titles(store, 'titles.enc')
        rows = []
        for row in index['lectures']:
            sid = str(row['sub_id'])
            if not sid.isdecimal():
                continue
            s_item = shared.get(sid)
            l_item = local.get(sid)
            rows.append({
                'sub_id': sid,
                'course_id': str(row['course_id']),
                'course_title': row.get('course_title') or str(row['course_id']),
                'date': row.get('date') or '',
                'title': row.get('title') or '',
                'shared_topic': s_item['topic'] if title_sync.matches(row, s_item) else '',
                'local_topic': l_item['topic'] if title_sync.matches(row, l_item) else '',
            })
        return rows


def save_local_title(root, local_key, sub_id, topic):
    sid = str(sub_id or '').strip()
    if not sid.isdecimal():
        raise ValueError('仅可为已发布课次设置共享标题')
    cleaned = '' if topic is None else str(topic).strip()
    if cleaned and (not (2 <= len(cleaned) <= 20) or not cleaned.isprintable()):
        raise ValueError('课次标题需为 2 至 20 个可显示字符')
    store = _store(root, local_key)
    with note_cache.snapshot(store) as index:
        row = next((r for r in index['lectures'] if str(r.get('sub_id')) == sid), None)
        if not row:
            raise ValueError('未找到已发布的对应课次')
        items = dict(title_sync.read_titles(store, 'titles.enc'))
        if cleaned:
            items[sid] = {
                'course_id': str(row['course_id']),
                'date': str(row['date']),
                'title': str(row['title']),
                'topic': cleaned,
            }
        else:
            items.pop(sid, None)
        store.save('titles.enc', {'schema': 1, 'items': items})
        return items.get(sid)


def list_remote(root, local_key):
    store = _store(root, local_key)
    with note_cache.snapshot(store) as index:
        titles = _effective_titles(store)
        return [title_sync.overlay(row, titles) for row in index['lectures']]


def read_remote(root, local_key, note_id):
    match = re.fullmatch(r'data:([0-9]+)', str(note_id))
    if not match:
        raise ValueError('Invalid note identifier')
    try:
        store = _store(root, local_key)
        return title_sync.overlay(note_cache.read_remote(store, match[1]), _effective_titles(store))
    except FileNotFoundError:
        raise ValueError('Lecture not available') from None


def remote_summaries(root, local_key):
    """Decrypt the catalog only once and keep all rows in one cache generation."""
    store = _store(root, local_key)
    with note_cache.snapshot(store) as index:
        titles = _effective_titles(store)
        rows = []
        for row in index['lectures']:
            note = store.read(note_cache.filename(index, row['sub_id']))
            rows.append(dict(title_sync.overlay(row, titles), summary=note['summary']))
        return rows

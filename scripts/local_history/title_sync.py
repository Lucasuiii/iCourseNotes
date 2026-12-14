"""Optional published-lecture display titles. Never include archives or local drafts."""
import json
import os

from src.data.crypto_box import decrypt, encrypt
from scripts.local_history.annotation_sync import GitHubSidecar, LIMIT

PATH = 'metadata/titles.enc'
FIELDS = ('course_id', 'date', 'title', 'topic')


def matches(row, item):
    return (isinstance(item, dict)
            and all(isinstance(item.get(k), str) and item[k] == str(row.get(k)) for k in FIELDS[:3])
            and isinstance(item.get('topic'), str) and 2 <= len(item['topic']) <= 20
            and item['topic'].isprintable())


def overlay(row, titles):
    item = titles.get(str(row.get('sub_id', '')))
    return dict(row, title=item['topic']) if matches(row, item) else row


def read_titles(store, filename):
    if not store.exists(filename):
        return {}
    from cryptography.exceptions import InvalidTag
    try:
        doc = store.read(filename)
    except (InvalidTag, OSError, ValueError):
        return {}
    if not isinstance(doc, dict) or doc.get('schema') != 1 or not isinstance(doc.get('items'), dict):
        return {}
    return doc['items']


def sync(store, key, remote, rows, publish=False):
    if not key:
        raise ValueError('Missing database key')
    local = read_titles(store, 'titles.enc') if publish else {}
    for _ in range(3):
        sha, blob = remote.read()
        doc = (json.loads(decrypt(blob, key, aad=PATH.encode(), require_authenticated=True))
               if blob is not None else {'schema': 1, 'items': {}})
        if not isinstance(doc, dict) or doc.get('schema') != 1 or not isinstance(doc.get('items'), dict):
            raise ValueError('Invalid titles')
        items = doc['items']
        changed = False
        for row in rows:
            sid = str(row['sub_id'])
            item = local.get(sid)
            if sid.isdecimal() and matches(row, item) and not matches(row, items.get(sid)):
                items[sid] = {k: item[k] for k in FIELDS}
                changed = True
        if changed:
            encoded = encrypt(json.dumps(doc, ensure_ascii=False).encode(), key, aad=PATH.encode())
            if len(encoded) > LIMIT:
                raise ValueError('Oversized titles')
            if not remote.write(sha, encoded):
                continue
        visible = {str(r['sub_id']): items[str(r['sub_id'])] for r in rows
                   if matches(r, items.get(str(r['sub_id'])))}
        store.save('shared-titles.enc', {'schema': 1, 'items': visible})
        return len(visible)
    raise RuntimeError('Concurrent title updates')


def sync_message(store, publish=False):
    from scripts.local_history.note_cache import snapshot
    try:
        with snapshot(store) as index:
            rows = index['lectures']
        count = sync(store, os.environ['DB_ENCRYPTION_KEY'],
                     GitHubSidecar(os.environ['GITHUB_REPOSITORY'], path=PATH), rows, publish)
        return f'共享标题 {count} 条'
    except Exception:
        return '标题同步未完成，本机标题已保留'

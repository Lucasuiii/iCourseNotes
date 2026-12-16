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


def _format_message(count, *, added=0, updated=0, conflicts=()):
    parts = []
    if updated:
        parts.append(f'更新 {updated} 条')
    if added:
        parts.append(f'新增 {added} 条')
    if conflicts:
        parts.append(f'{len(conflicts)} 条与云端其他设备修改冲突，已保留云端版本')
    suffix = f'（{"，".join(parts)}）' if parts else ''
    return f'共享标题 {count} 条{suffix}'


def sync_titles(store, key, remote, rows, *, publish=False, update_existing=False, sub_ids=None):
    if not key:
        raise ValueError('Missing database key')
    local = read_titles(store, 'titles.enc') if publish else {}
    known_shared = read_titles(store, 'shared-titles.enc') if (publish and update_existing) else {}
    target_ids = {str(s) for s in sub_ids} if sub_ids is not None else None
    for _ in range(3):
        sha, blob = remote.read()
        doc = (json.loads(decrypt(blob, key, aad=PATH.encode(), require_authenticated=True))
               if blob is not None else {'schema': 1, 'items': {}})
        if not isinstance(doc, dict) or doc.get('schema') != 1 or not isinstance(doc.get('items'), dict):
            raise ValueError('Invalid titles')
        items = doc['items']
        changed = False
        added = 0
        updated = 0
        conflicts = []
        for row in rows:
            sid = str(row['sub_id'])
            if target_ids is not None and sid not in target_ids:
                continue
            item = local.get(sid)
            if not (sid.isdecimal() and matches(row, item)):
                continue
            remote_item = items.get(sid)
            if not matches(row, remote_item):
                items[sid] = {k: item[k] for k in FIELDS}
                changed = True
                added += 1
            elif remote_item['topic'] != item['topic'] and update_existing:
                prev = known_shared.get(sid)
                if matches(row, prev) and prev['topic'] == remote_item['topic']:
                    items[sid] = {k: item[k] for k in FIELDS}
                    changed = True
                    updated += 1
                else:
                    conflicts.append(sid)
        if changed:
            encoded = encrypt(json.dumps(doc, ensure_ascii=False).encode(), key, aad=PATH.encode())
            if len(encoded) > LIMIT:
                raise ValueError('Oversized titles')
            if not remote.write(sha, encoded):
                continue
        visible = {str(r['sub_id']): items[str(r['sub_id'])] for r in rows
                   if matches(r, items.get(str(r['sub_id'])))}
        store.save('shared-titles.enc', {'schema': 1, 'items': visible})
        status = 'updated' if updated else ('uploaded' if added else ('conflict' if conflicts else 'synced'))
        return {
            'ok': True,
            'status': status,
            'count': len(visible),
            'added': added,
            'updated': updated,
            'conflicts': conflicts,
            'message': _format_message(len(visible), added=added, updated=updated, conflicts=conflicts),
        }
    raise RuntimeError('Concurrent title updates')


def sync(store, key, remote, rows, publish=False, *, update_existing=False, sub_ids=None):
    return sync_titles(
        store, key, remote, rows,
        publish=publish, update_existing=update_existing, sub_ids=sub_ids,
    )['count']


def sync_result(store, publish=False, *, update_existing=False, sub_ids=None):
    from scripts.local_history.note_cache import snapshot
    try:
        with snapshot(store) as index:
            rows = index['lectures']
        return sync_titles(
            store, os.environ['DB_ENCRYPTION_KEY'],
            GitHubSidecar(os.environ['GITHUB_REPOSITORY'], path=PATH),
            rows, publish=publish, update_existing=update_existing, sub_ids=sub_ids,
        )
    except Exception as exc:
        return {
            'ok': False,
            'status': 'failed',
            'count': 0,
            'added': 0,
            'updated': 0,
            'conflicts': [],
            'error_type': type(exc).__name__,
            'message': '标题同步未完成，本机标题已保留',
        }


def sync_message(store, publish=False, *, update_existing=False):
    return sync_result(store, publish, update_existing=update_existing)['message']

"""Encrypted sidecar store and LWW-tombstone merge for personal note annotations.

Annotations live outside lecture Markdown/SQLite shards (`annotations.enc`), so:
1. Old `archive:*` courses and new `data:*` / `local:*` lectures work identically
   with zero migration or modification to existing encrypted note bundles.
2. Regenerating or revising a lecture summary never overwrites personal marks.
3. Cloud daily GitHub Actions runs never touch `annotations.enc`; sync
   merges envelopes deterministically via per-ID `updated_at` and tombstones.
"""
from __future__ import annotations

from collections import defaultdict
import json
import re
import time
import unicodedata
import uuid

SCHEMA_VERSION = 1
STORE_FILENAME = 'annotations.enc'
LOCK_FILENAME = 'annotations.lock'
MAX_NOTE_LENGTH = 8000

VALID_KINDS = frozenset({'highlight', 'formula'})
VALID_TAGS = frozenset({'', '考试重点', '没看懂', '需要重做', '已掌握', '待复习'})
UNRESOLVED_TAGS = frozenset({'没看懂', '需要重做', '待复习'})

_ID_RE = re.compile(r'^[A-Za-z0-9_-]{4,64}$')


def _norm(value: object) -> str:
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', str(value or '')).casefold()).strip()


def _clip(value: object, limit: int) -> str:
    if value is None:
        return ''
    return str(value).replace('\x00', '').strip()[:limit]


def canonical_lecture_key(*, sub_id: object = None, note_id: object = None) -> str:
    """Resolve a stable lecture key across macOS, Windows, MCP, and local/data transitions."""
    sid = _clip(sub_id, 160)
    if sid:
        return sid
    nid = _clip(note_id, 180)
    if not nid:
        raise ValueError('Missing lecture identifier')
    for prefix in ('data:', 'archive:', 'external:'):
        if nid.startswith(prefix):
            rest = nid[len(prefix):].strip()
            if rest:
                return rest
    m = re.fullmatch(r'mac-local:([0-9]+)', nid)
    if m:
        return m.group(1)
    if nid.startswith('local:'):
        rest = nid[len('local:'):].strip()
        # macOS MCP local control dir: local-latest-<course>-<sub_id>-<stamp>
        m = re.match(r'^local-latest-[0-9]+-([0-9]+)-', rest)
        if m:
            return m.group(1)
        return f'local:{rest}'
    # macOS Swift NoteRow.id prefixes: d<subId>, a<subId>, g<subId>, l<subId>
    if len(nid) > 1 and nid[0] in ('d', 'g', 'l') and nid[1:].isdigit():
        return nid[1:]
    if nid.startswith('aarchive-'):
        return nid[1:]
    return nid


def empty_document() -> dict:
    return {'schema': SCHEMA_VERSION, 'updated_at': 0.0, 'items': {}}


def load_document(store) -> dict:
    if not store.exists(STORE_FILENAME):
        return empty_document()
    raw = store.read(STORE_FILENAME)
    if not isinstance(raw, dict) or raw.get('schema') != SCHEMA_VERSION or not isinstance(raw.get('items'), dict):
        raise ValueError('Invalid annotations document')
    return raw


def save_document(store, doc: dict, *, now: float | None = None) -> dict:
    ts = float(time.time() if now is None else now)
    out = {
        'schema': SCHEMA_VERSION,
        'updated_at': max(ts, float(doc.get('updated_at') or 0.0)),
        'items': doc.get('items') or {},
    }
    store.save(STORE_FILENAME, out)
    return out


def merge_documents(local_doc: dict | None, remote_doc: dict | None) -> dict:
    """Merge by ID without expiring deletions: an offline replica may return at any time."""
    a_items = (local_doc or {}).get('items') or {}
    b_items = (remote_doc or {}).get('items') or {}
    merged: dict[str, dict] = {}
    for ann_id in set(a_items) | set(b_items):
        ra = a_items.get(ann_id)
        rb = b_items.get(ann_id)
        if not isinstance(ra, dict):
            if isinstance(rb, dict):
                merged[ann_id] = dict(rb)
            continue
        if not isinstance(rb, dict):
            merged[ann_id] = dict(ra)
            continue
        key_a = (float(ra.get('updated_at') or 0.0), 1 if ra.get('deleted_at') else 0)
        key_b = (float(rb.get('updated_at') or 0.0), 1 if rb.get('deleted_at') else 0)
        if key_a == key_b:
            # Stable across peers when different edits share a timestamp.
            fields = ('lecture_key', 'kind', 'note', 'tag', 'quote', 'formula_tex', 'heading',
                      'prefix', 'suffix', 'course_id', 'course_title', 'lecture_title', 'date', 'term_label', 'note_id')
            merged[ann_id] = dict(max((ra, rb), key=lambda r: (
                json.dumps([r.get(k, '') for k in fields] + [r.get('priority', ''), r.get('labels', ''), r.get('links', ''),
                    [[p[k] for k in PASSAGE_FIELDS] for p in r.get('passages', [])]], ensure_ascii=False, separators=(',', ':')),
                r.get('created_at') or 0, r.get('deleted_at') or 0)))
        else:
            merged[ann_id] = dict(rb if key_b > key_a else ra)
    latest = max(
        float((local_doc or {}).get('updated_at') or 0.0),
        float((remote_doc or {}).get('updated_at') or 0.0),
        max((float(r.get('updated_at') or 0.0) for r in merged.values()), default=0.0),
    )
    return {
        'schema': SCHEMA_VERSION,
        'updated_at': latest,
        'items': merged,
    }


def priority_of(record):
    return record.get('priority', 1 if record.get('tag') == '考试重点' else 0)


PASSAGE_FIELDS = {'note_id': 180, 'heading': 300, 'anchor': 128, 'caption': 300, 'excerpt': 200}


def validate_metadata(record):
    passages = record.get('passages', [])
    if not isinstance(passages, list) or len(passages) > 12:
        raise ValueError('Invalid paragraph count')
    seen = set()
    for ref in passages:
        if (not isinstance(ref, dict) or ref.keys() != PASSAGE_FIELDS.keys()
                or any(not isinstance(ref[k], str) or len(ref[k]) > limit for k, limit in PASSAGE_FIELDS.items())
                or not ref['note_id'].strip() or not ref['anchor'].strip()):
            raise ValueError('Invalid paragraph reference')
        key = (ref['note_id'], ref['heading'], ref['anchor'])
        if key in seen:
            raise ValueError('Duplicate paragraph reference')
        seen.add(key)

    priority = priority_of(record)
    labels = record.get('labels', [])
    links = record.get('links', [])
    if (not isinstance(links, list) or len(links) > 32
            or any(not isinstance(link, str) or not _ID_RE.fullmatch(link) for link in links)
            or record.get('id') in links or len(set(links)) != len(links)):
        raise ValueError('Invalid annotation links')
    if type(priority) is not int or not 0 <= priority <= 2:
        raise ValueError('Invalid annotation priority')
    if (not isinstance(labels, list) or len(labels) > 5
            or any(not isinstance(label, str) or not re.fullmatch(r'[\w·-]{1,16}', label)
                   for label in labels) or len(set(labels)) != len(labels)):
        raise ValueError('Invalid annotation labels')


def display_tag(record):
    priority = priority_of(record)
    tag = record.get('tag', '')
    status = '待复习' if tag in UNRESOLVED_TAGS else ('已掌握' if tag == '已掌握' else '')
    return ' · '.join(filter(None, (('','★ 重点','★★ 核心')[priority], status,
                                    *('#'+label for label in record.get('labels', [])))))


def sanitize_record(payload: dict, *, existing: dict | None = None, now: float | None = None) -> dict:
    if not isinstance(payload, dict):
        raise ValueError('Annotation payload must be an object')
    ts = float(time.time() if now is None else now)
    raw_id = _clip(payload.get('id') or (existing or {}).get('id'), 64)
    if not raw_id:
        raw_id = 'ann_' + uuid.uuid4().hex[:16]
    if not _ID_RE.fullmatch(raw_id):
        raise ValueError('Invalid annotation id')

    kind = _clip(payload.get('kind', (existing or {}).get('kind', 'highlight')), 16)
    if kind not in VALID_KINDS:
        raise ValueError('Invalid annotation kind')

    tag = _clip(payload.get('tag', (existing or {}).get('tag', '')), 24)
    if tag not in VALID_TAGS:
        raise ValueError('Invalid annotation tag')

    metadata = {**(existing or {}), **payload, 'id': raw_id}
    validate_metadata(metadata)
    lecture_key = canonical_lecture_key(
        sub_id=payload.get('lecture_key') or payload.get('sub_id') or (existing or {}).get('lecture_key'),
        note_id=payload.get('note_id') or (existing or {}).get('note_id'),
    )
    quote = _clip(payload.get('quote', (existing or {}).get('quote', '')), 4000)
    formula_tex = _clip(payload.get('formula_tex', (existing or {}).get('formula_tex', '')), 4000)
    raw_note = payload.get('note', (existing or {}).get('note', ''))
    note_text = '' if raw_note is None else str(raw_note).replace('\x00', '').strip()
    if len(note_text) > MAX_NOTE_LENGTH:
        raise ValueError(f'批注正文不能超过 {MAX_NOTE_LENGTH} 字（当前 {len(note_text)} 字）')

    if not quote and not formula_tex:
        raise ValueError('Annotation requires quote or formula_tex')
    if kind == 'formula' and not quote:
        quote = formula_tex

    created_at = float((existing or {}).get('created_at') or payload.get('created_at') or ts)
    updated_at = max(ts, float((existing or {}).get('updated_at') or 0.0) + 1e-6)

    return {
        'id': raw_id,
        'lecture_key': lecture_key,
        'note_id': _clip(payload.get('note_id', (existing or {}).get('note_id', '')), 180),
        'course_id': _clip(payload.get('course_id', (existing or {}).get('course_id', '')), 120),
        'course_title': _clip(payload.get('course_title', (existing or {}).get('course_title', '')), 240),
        'lecture_title': _clip(payload.get('lecture_title', (existing or {}).get('lecture_title', '')), 300),
        'date': _clip(payload.get('date', (existing or {}).get('date', '')), 32),
        'term_label': _clip(payload.get('term_label', (existing or {}).get('term_label', '')), 80),
        'kind': kind,
        'heading': _clip(payload.get('heading', (existing or {}).get('heading', '')), 500),
        'quote': quote,
        'prefix': _clip(payload.get('prefix', (existing or {}).get('prefix', '')), 120),
        'suffix': _clip(payload.get('suffix', (existing or {}).get('suffix', '')), 120),
        'formula_tex': formula_tex,
        'tag': tag,
        'priority': priority_of(metadata),
        'labels': metadata.get('labels', []),
        'links': metadata.get('links', []),
        'passages': metadata.get('passages', []),
        'note': note_text,
        'created_at': created_at,
        'updated_at': updated_at,
        'deleted_at': None,
    }


def upsert_item(store, payload: dict) -> dict:
    with store.lock(name=LOCK_FILENAME, wait=True):
        doc = load_document(store)
        raw_id = _clip(payload.get('id'), 64)
        existing = doc['items'].get(raw_id) if raw_id else None
        if isinstance(existing, dict) and existing.get('deleted_at'):
            existing = None
        record = sanitize_record(payload, existing=existing)
        doc['items'][record['id']] = record
        save_document(store, doc, now=record['updated_at'])
        return record


def delete_item(store, ann_id: str) -> bool:
    ident = _clip(ann_id, 64)
    if not _ID_RE.fullmatch(ident):
        raise ValueError('Invalid annotation id')
    with store.lock(name=LOCK_FILENAME, wait=True):
        doc = load_document(store)
        existing = doc['items'].get(ident)
        if not isinstance(existing, dict) or existing.get('deleted_at'):
            return False
        now = max(time.time(), float(existing.get('updated_at') or 0.0) + 1e-6)
        doc['items'][ident] = {
            'id': ident,
            'lecture_key': existing.get('lecture_key', ''),
            'created_at': float(existing.get('created_at') or now),
            'updated_at': now,
            'deleted_at': now,
        }
        save_document(store, doc, now=now)
        return True


def _isolated_source(note_id: str) -> str:
    """Same isolated reader IDs as frontend/reader/note-identity.js."""
    if re.fullmatch(r'g[0-9]+', note_id):
        return 'external:' + note_id[1:]
    if note_id.startswith('aarchive-'):
        return 'archive:' + note_id[1:]
    return note_id if note_id.startswith(('external:', 'archive:')) else ''


def resolved_note_id(record: dict, candidate: str | None) -> str:
    """Never relabel an external or archive annotation using a same-numbered catalog entry."""
    stored = str(record.get('note_id') or '').strip()
    isolated = _isolated_source(stored)
    if isolated:
        return isolated
    if stored and candidate and _isolated_source(candidate):
        return stored
    return candidate or stored or record.get('lecture_key') or ''


def list_active(
    store,
    *,
    lecture_key: str | None = None,
    note_id: str | None = None,
    course: str | None = None,
    tag: str | None = None,
    unresolved_only: bool = False,
) -> list[dict]:
    doc = load_document(store)
    target = str(note_id or '').strip()
    source = _isolated_source(target)
    course_needle = _norm(course) if course else ''
    results: list[dict] = []
    for rec in doc['items'].values():
        if not isinstance(rec, dict) or rec.get('deleted_at'):
            continue
        stored = str(rec.get('note_id') or '').strip()
        stored_source = _isolated_source(stored)
        if target and stored and (source or stored_source):
            if stored_source != source:
                continue
        elif lecture_key and rec.get('lecture_key') != lecture_key:
            if not (target.startswith('local:local-latest-') and rec.get('lecture_key') == target):
                continue
        if course_needle:
            cid = _norm(rec.get('course_id'))
            ctitle = _norm(rec.get('course_title'))
            if course_needle != cid and course_needle not in ctitle:
                continue
        rec_tag = rec.get('tag') or ''
        if unresolved_only and rec_tag not in UNRESOLVED_TAGS:
            continue
        if tag and not (rec_tag == tag or (tag == '待复习' and rec_tag in UNRESOLVED_TAGS)
                        or (tag in ('重点', '考试重点') and priority_of(rec) >= 1)
                        or (tag == '核心' and priority_of(rec) == 2)
                        or tag.removeprefix('#') in rec.get('labels', [])):
            continue
        results.append(dict(rec))
    results.sort(key=lambda r: (
        r.get('date') or '',
        r.get('course_title') or '',
        r.get('lecture_key') or '',
        float(r.get('created_at') or 0.0),
    ))
    return results


def append_markdown_annotations(markdown_text: str, items: list[dict]) -> str:
    """Append personal annotations cleanly to an exported lecture Markdown document."""
    active = [r for r in (items or []) if isinstance(r, dict) and not r.get('deleted_at')]
    base = markdown_text.rstrip() + '\n'
    if not active:
        return base
    ordered = sorted(active, key=lambda r: float(r.get('created_at') or 0.0))
    lines = [base.rstrip(), '', '---', '', '### 个人批注与重点标记', '']
    for r in ordered:
        tag = f"[{display_tag(r)}] " if display_tag(r) else ''
        heading = f"（{r['heading']}）" if r.get('heading') else ''
        if r.get('kind') == 'formula':
            tex = (r.get('formula_tex') or r.get('quote') or '').strip()
            quote_part = f'${tex}$'
        else:
            q = (r.get('quote') or '').replace('\n', ' ').strip()
            quote_part = f'「{q}」'
        lines.append(f'- **{tag}{ "公式理解" if r.get("kind") == "formula" else "重点摘录" }**{heading}：{quote_part}')
        if r.get('note'):
            note_lines = str(r['note']).strip().splitlines()
            for nl in note_lines:
                lines.append(f'  > {nl}')
    lines.append('')
    return '\n'.join(lines)


def render_summary_markdown(items: list[dict], *, title: str = '课程标记与疑点汇总') -> str:
    """Render a cross-lecture / per-course review checklist in clean Markdown."""
    active = [r for r in (items or []) if isinstance(r, dict) and not r.get('deleted_at')]
    lines = [f'# {title}', '']
    if not active:
        lines.append('> 当前筛选范围内暂无个人批注或标记。')
        lines.append('')
        return '\n'.join(lines)

    unresolved = sum(1 for r in active if (r.get('tag') or '') in UNRESOLVED_TAGS)
    key_points = sum(1 for r in active if priority_of(r))
    lines.append(f'> 共 **{len(active)}** 条标记 · 待复习**{unresolved}** 条 · 重点（含核心）**{key_points}** 条')
    lines.append('')

    by_course: dict[str, list[dict]] = defaultdict(list)
    for r in active:
        by_course[r.get('course_title') or r.get('course_id') or '未命名课程'].append(r)

    for course_name in sorted(by_course):
        course_items = sorted(
            by_course[course_name],
            key=lambda r: (r.get('date') or '', r.get('lecture_key') or '', float(r.get('created_at') or 0.0)),
        )
        lines.append(f'## {course_name}（{len(course_items)} 条）')
        lines.append('')
        by_lec: dict[str, list[dict]] = defaultdict(list)
        lec_order: list[str] = []
        for r in course_items:
            label = ' · '.join(x for x in (r.get('date'), r.get('lecture_title') or r.get('lecture_key')) if x)
            if label not in by_lec:
                lec_order.append(label)
            by_lec[label].append(r)
        for label in lec_order:
            lines.append(f'### {label}')
            lines.append('')
            for r in by_lec[label]:
                tag = f"**[{display_tag(r)}]** " if display_tag(r) else ''
                sec = f"（{r['heading']}）" if r.get('heading') else ''
                if r.get('kind') == 'formula':
                    tex = (r.get('formula_tex') or r.get('quote') or '').strip()
                    lines.append(f'- {tag}公式{sec}：${tex}$')
                else:
                    q = (r.get('quote') or '').replace('\n', ' ').strip()
                    lines.append(f'- {tag}摘录{sec}：「{q}」')
                if r.get('note'):
                    for nl in str(r['note']).strip().splitlines():
                        lines.append(f'  > {nl}')
            lines.append('')
    return '\n'.join(lines)

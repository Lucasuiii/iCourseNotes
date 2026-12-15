"""Encrypted published-note snapshots shared by the desktop clients."""
from contextlib import closing, contextmanager, redirect_stderr, redirect_stdout
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import time
import uuid


_TERM = re.compile(r'(\d{4})-(\d{4})(1|2|暑期)')
_GENERATION = re.compile(r'[0-9a-f]{32}')
_LECTURE = re.compile(r'(?:[0-9a-f]{32}-)?lecture-\d+\.enc')


def _number(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _code(value):
    return value if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_.:/-]{1,120}', value) else None


def _json(raw):
    try:
        value = json.loads(raw or '{}')
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def figure_payload(raw):
    state = _json(raw)
    figures = []
    items = state.get('figures')
    for item in items if isinstance(items, list) else []:
        if (isinstance(item, dict) and re.fullmatch(r'[0-9a-f]{64}', str(item.get('id')))
                and item.get('mime') == 'image/jpeg'):
            figures.append({'id': item['id'], 'mime': 'image/jpeg', 'data': item.get('data', ''),
                            'caption': item.get('caption'), 'seconds': _number(item.get('seconds'))})
    return {'status': _code(state.get('status')), 'error_type': _code(state.get('error_type')),
            'figures': figures}


def lecture_title(raw, fallback):
    topic = _json(raw).get('lecture_title')
    return topic if isinstance(topic, str) and 2 <= len(topic) <= 20 and topic.isprintable() else fallback


def review_payload(raw):
    review = _json(raw)
    if not review:
        return None
    issues = review.get('issues')
    return {'status': _code(review.get('status')), 'issues': len(issues) if isinstance(issues, list) else 0}


def term_for(course_id, date, known):
    term = known.get(course_id)
    if isinstance(term, str) and _TERM.fullmatch(term):
        return term
    try:
        year, month = int(date[:4]), int(date[5:7])
    except (ValueError, TypeError):
        return 'unknown'
    if month >= 8:
        return f'{year}-{year+1}1'
    if month == 1:
        return f'{year-1}-{year}1'
    return f'{year-1}-{year}2'


def term_label(term):
    match = _TERM.fullmatch(term or '')
    if not match:
        return '其他'
    session = {'1': '秋季学期', '2': '春季学期', '暑期': '暑期'}[match[3]]
    return f'{match[1]}–{match[2]} {session}'


def _payload(row, title, terms, meta, source, revision=None):
    sid, cid = str(row['sub_id']), str(row['course_id'])
    qp = _json(meta.get('qwen_pipeline:' + sid))
    coverage = qp.get('recognition_coverage')
    coverage = coverage if isinstance(coverage, dict) else {}
    term = term_for(cid, row['date'], terms)
    payload = {'sub_id': sid, 'course_id': cid, 'course_title': title or cid,
               'date': row['date'], 'term': term, 'term_label': term_label(term),
               'title': lecture_title(meta.get('summary_review:' + sid), row['sub_title']),
               'summary': row['summary'] or '', 'transcript': row['transcript'] or '',
               'summary_model': row['summary_model'], 'emailed': bool(row['emailed_at']),
               'figures': figure_payload(meta.get('summary_figures:' + sid)),
               'review': review_payload(meta.get('summary_review:' + sid)),
               'coverage': {'missing_seconds': _number(coverage.get('missing_seconds')),
                            'complete': coverage.get('complete')},
               'source': source, 'revision': revision}
    identities = qp.get('artifact_identities')
    if isinstance(identities, dict) and isinstance(identities.get('publication'), str):
        payload['publication_identity'] = identities['publication']
    return payload


def _open(db_path):
    connection = sqlite3.connect(Path(db_path).resolve().as_uri() + '?mode=ro', uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def note_payload(db_path, course_id, sub_id, source='local'):
    with closing(_open(db_path)) as connection:
        row = connection.execute('select * from lectures where course_id=? and sub_id=?',
                                 (str(course_id), str(sub_id))).fetchone()
        if not row or not row['summary'] or row['deleted_at']:
            raise ValueError('Lecture not available')
        course = connection.execute('select title from courses where course_id=?', (str(course_id),)).fetchone()
        keys = tuple(prefix + str(sub_id) for prefix in ('summary_figures:', 'summary_review:', 'qwen_pipeline:'))
        meta = dict(connection.execute('select key,value from meta where key in (?,?,?)', keys))
        return _payload(row, course[0] if course else None, {}, meta, source)


def _index(store):
    return store.read('index.enc') if store.exists('index.enc') else {'lectures': []}


def filename(index, sub_id):
    sid = str(sub_id)
    if not re.fullmatch(r'[0-9]+', sid):
        raise ValueError('Invalid lecture identifier')
    if 'generation' not in index:  # Original macOS cache format.
        return f'lecture-{sid}.enc'
    generation = index['generation']
    if not isinstance(generation, str) or not _GENERATION.fullmatch(generation):
        raise ValueError('Invalid note cache generation')
    return f'{generation}-lecture-{sid}.enc'


@contextmanager
def snapshot(store):
    with store.lock(wait=True):
        yield _index(store)


def read_remote(store, sub_id):
    with snapshot(store) as index:
        if not any(str(item['sub_id']) == str(sub_id) for item in index['lectures']):
            raise FileNotFoundError('Lecture not available')
        return store.read(filename(index, sub_id))


def _prune(store, index):
    keep = {filename(index, item['sub_id']) for item in index['lectures']}
    for path in store.root.iterdir():
        if (_LECTURE.fullmatch(path.name) or path.name.startswith('.checkpoint-')) and path.name not in keep:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                # A later sync retries cleanup without jeopardizing a committed snapshot.
                pass


def _index_entry(payload):
    item = {field: payload[field] for field in
            ('sub_id', 'course_id', 'course_title', 'date', 'title', 'emailed', 'term', 'term_label')}
    item.update(id='data:' + payload['sub_id'], figures=len(payload['figures']['figures']),
                transcript_chars=len(payload['transcript']), summary_chars=len(payload['summary']))
    return item


def save_personal(store, db, course_id, sub_id):
    # Commit the encrypted note before making it visible in the reader index.
    payload = note_payload(db, course_id, sub_id, source='personal')
    with snapshot(store) as index:
        if 'generation' in index:
            raise ValueError('Personal notes cannot replace a synchronized cache')
        name = filename(index, sub_id)
        previous = next((r for r in index['lectures'] if r['sub_id'] == sub_id), None)
        if previous:
            if store.read(name) != payload:
                raise ValueError('Existing personal note differs')
            return
        store.save(name, payload)
        index['lectures'].append(_index_entry(payload))
        store.save('index.enc', index)


def _stage(store, db, revision, generation):
    index = {'generation': generation, 'revision': revision, 'lectures': [], 'course_terms': {}}
    with closing(_open(db)) as connection:
        titles = dict(connection.execute('select course_id,title from courses'))
        terms = index['course_terms']
        for row in connection.execute(
                'select a.course_id,a.term from all_courses a join courses c using(course_id) order by a.last_seen_at'):
            if _TERM.fullmatch(row['term'] or ''):
                terms[str(row['course_id'])] = row['term']
        meta = dict(connection.execute(
            "select key,value from meta where key like 'summary_figures:%' "
            "or key like 'summary_review:%' or key like 'qwen_pipeline:%'"))
        for row in connection.execute(
                'select * from lectures where summary is not null and summary != "" and deleted_at is null order by date desc'):
            payload = _payload(row, titles.get(row['course_id']), terms, meta, 'data', revision)
            sid = payload['sub_id']
            store.save(filename(index, sid), payload)
            index['lectures'].append(_index_entry(payload))
    return index


def sync(store):
    from scripts.production_db import load_remote

    with store.lock(name='notes-sync.lock'):
        with snapshot(store) as current:
            _prune(store, current)
        generation = uuid.uuid4().hex
        scratch = store.root / 'sync-tmp'
        try:
            if scratch.exists():
                shutil.rmtree(scratch)
            scratch.mkdir(mode=0o700)
            try:
                db = scratch / 'remote.db'
                with open(os.devnull, 'w') as sink, redirect_stdout(sink), redirect_stderr(sink):
                    revision = load_remote(db)
                index = _stage(store, db, revision, generation)
            finally:
                shutil.rmtree(scratch)
            index['synced_at'] = time.time()
            with snapshot(store):
                store.save('index.enc', index)
                _prune(store, index)
        except Exception:
            with snapshot(store) as current:
                _prune(store, current)
            raise
    return {'revision': revision, 'lectures': len(index['lectures'])}

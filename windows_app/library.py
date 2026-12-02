"""Encrypted, generation-based offline note cache for the Windows client."""
from contextlib import closing, redirect_stderr, redirect_stdout
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time
import uuid

from scripts.local_history.storage import Store


def _number(value):
    try:
        return float(value) if value is not None else None
    except (ValueError, TypeError):
        return None


def _code(value):
    return value if isinstance(value, str) and re.fullmatch(r'[\w.:-]{1,100}', value) else None


def _json(raw):
    try:
        value = json.loads(raw or '{}')
        return value if isinstance(value, dict) else {}
    except (ValueError, TypeError):
        return {}


def _figures(raw):
    state = _json(raw)
    figs = []
    for f in state.get('figures', []) or []:
        if isinstance(f, dict) and re.fullmatch(r'[0-9a-f]{64}', str(f.get('id'))) and f.get('mime') == 'image/jpeg':
            figs.append({'id': f['id'], 'mime': 'image/jpeg', 'data': f.get('data', ''),
                         'caption': f.get('caption'), 'seconds': _number(f.get('seconds'))})
    return {'status': _code(state.get('status')), 'error_type': _code(state.get('error_type')), 'figures': figs}


def _term(date, known=None):
    if known and re.fullmatch(r'\d{4}-\d{4}(1|2|暑期)', known):
        return known
    try:
        y, m = int(date[:4]), int(date[5:7])
        if m >= 8: return f'{y}-{y+1}1'
        if m == 1: return f'{y-1}-{y}1'
        return f'{y-1}-{y}2'
    except (ValueError, TypeError):
        return 'unknown'


def _label(term):
    m = re.fullmatch(r'(\d{4})-(\d{4})(1|2|暑期)', term)
    return f'{m[1]}–{m[2]} '+{'1': '秋季学期', '2': '春季学期', '暑期': '暑期'}[m[3]] if m else '其他'


def _payload(c, row, source, revision=None, known=None):
    sid, cid = str(row['sub_id']), str(row['course_id'])
    meta = dict(c.execute('select key,value from meta where key in (?,?,?)',
                          ('summary_figures:'+sid, 'summary_review:'+sid, 'qwen_pipeline:'+sid)))
    course = c.execute('select title from courses where course_id=?', (cid,)).fetchone()
    review = _json(meta.get('summary_review:'+sid))
    coverage = _json(meta.get('qwen_pipeline:'+sid)).get('recognition_coverage') or {}
    if not isinstance(coverage, dict): coverage = {}
    term = _term(row['date'], known)
    return {'sub_id': sid, 'course_id': cid, 'course_title': course[0] if course and course[0] else cid,
            'date': row['date'], 'term': term, 'term_label': _label(term), 'title': row['sub_title'],
            'summary': row['summary'] or '', 'transcript': row['transcript'] or '',
            'summary_model': row['summary_model'], 'emailed': bool(row['emailed_at']),
            'figures': _figures(meta.get('summary_figures:'+sid)),
            'review': {'status': _code(review.get('status')), 'issues': len(review.get('issues', []) or [])} if review else None,
            'coverage': {'missing_seconds': _number(coverage.get('missing_seconds')), 'complete': coverage.get('complete')},
            'source': source, 'revision': revision}


def _open(db_path):
    c = sqlite3.connect(Path(db_path).resolve().as_uri()+'?mode=ro', uri=True)
    c.row_factory = sqlite3.Row
    return c


def note_payload(db_path, course_id, sub_id, source='local'):
    with closing(_open(db_path)) as c:
        row = c.execute('select * from lectures where course_id=? and sub_id=?', (str(course_id), str(sub_id))).fetchone()
        if not row or not row['summary'] or row['deleted_at']:
            raise ValueError('Lecture not available')
        return _payload(c, row, source)


def _store(root, key):
    return Store(Path(root)/'notes-cache', key)


def sync(root, local_key):
    from scripts.production_db import load_remote
    store = _store(root, local_key)
    try:
        with tempfile.TemporaryDirectory(prefix='icourse-notes-') as temp:
            db = Path(temp)/'remote.db'
            with open(os.devnull, 'w') as sink, redirect_stdout(sink), redirect_stderr(sink):
                revision = load_remote(db)
            generation = uuid.uuid4().hex
            index = []
            with closing(_open(db)) as c:
                terms = {}
                for r in c.execute('select a.course_id,a.term from all_courses a join courses c using(course_id) order by a.last_seen_at'):
                    if re.fullmatch(r'\d{4}-\d{4}(1|2|暑期)', r['term'] or ''):
                        terms[str(r['course_id'])] = r['term']
                for row in c.execute('select * from lectures where summary is not null and summary != "" and deleted_at is null order by date desc').fetchall():
                    sid = str(row['sub_id'])
                    if not re.fullmatch(r'\d+', sid): raise ValueError('Invalid lecture identifier')
                    payload = _payload(c, row, 'data', revision, terms.get(str(row['course_id'])))
                    store.save(f'{generation}-lecture-{sid}.enc', payload)
                    item = {k: payload[k] for k in ('sub_id', 'course_id', 'course_title', 'date', 'title', 'emailed', 'term', 'term_label')}
                    item.update(id='data:'+sid, figures=len(payload['figures']['figures']),
                                transcript_chars=len(payload['transcript']), summary_chars=len(payload['summary']))
                    index.append(item)
            store.save('index.enc', {'generation': generation, 'revision': revision, 'synced_at': time.time(), 'lectures': index})
            return {'revision': revision, 'lectures': len(index)}
    except Exception:
        raise RuntimeError('Note synchronization failed; existing offline notes are preserved') from None


def _index(store):
    return store.read('index.enc') if store.exists('index.enc') else {'lectures': []}


def list_remote(root, local_key):
    return _index(_store(root, local_key))['lectures']


def read_remote(root, local_key, note_id):
    match = re.fullmatch(r'data:(\d+)', str(note_id))
    if not match: raise ValueError('Invalid note identifier')
    store = _store(root, local_key)
    index = _index(store)
    if not any(str(item['sub_id']) == match[1] for item in index['lectures']):
        raise ValueError('Lecture not available')
    generation = index.get('generation', '')
    if not re.fullmatch(r'[0-9a-f]{32}', generation): raise ValueError('Invalid note index')
    return store.read(f'{generation}-lecture-{match[1]}.enc')

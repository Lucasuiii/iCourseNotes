"""Encrypted published-note snapshots shared by the desktop clients."""
from contextlib import closing, contextmanager, redirect_stderr, redirect_stdout
import hashlib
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
    lecture_generations = index.get('lecture_generations')
    generation = (lecture_generations.get(sid) if isinstance(lecture_generations, dict) else None) or index['generation']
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


def _payload_content_sha256(payload):
    comparable = {k: v for k, v in payload.items() if k != 'revision'}
    raw = json.dumps(comparable, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def _file_cipher_digest(path):
    if not isinstance(path, Path) or not path.is_file():
        return None
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    # AES-256-GCM files in Store are always 12-byte nonce + ciphertext + 16-byte tag (>= 28 bytes).
    if len(raw) < 28:
        return None
    return hashlib.sha256(raw).hexdigest()


def _inspect_cached_files(store, index):
    """Return `(all_valid, valid_sids)` by verifying cached ciphertext integrity."""
    if (not isinstance(index, dict)
            or not _GENERATION.fullmatch(str(index.get('generation') or ''))
            or not isinstance(index.get('lectures'), list)):
        return False, set()

    digests = index.get('file_digests') if isinstance(index.get('file_digests'), dict) else {}
    valid_sids = set()
    all_valid = True
    for item in index['lectures']:
        if not isinstance(item, dict):
            all_valid = False
            continue
        sid = str(item.get('sub_id') or '')
        try:
            fname = filename(index, sid)
        except ValueError:
            all_valid = False
            continue
        actual_digest = _file_cipher_digest(store.root / fname)
        if actual_digest is None:
            all_valid = False
            continue
        expected_digest = digests.get(sid)
        if isinstance(expected_digest, str):
            if actual_digest == expected_digest:
                valid_sids.add(sid)
            else:
                all_valid = False
        else:
            try:
                doc = store.read(fname)
            except Exception:
                all_valid = False
                continue
            if isinstance(doc, dict) and str(doc.get('sub_id') or '') == sid:
                valid_sids.add(sid)
            else:
                all_valid = False
    return all_valid, valid_sids


def _cache_complete(store, index):
    all_valid, _ = _inspect_cached_files(store, index)
    return all_valid


def _safe_snapshot_index(store):
    from cryptography.exceptions import InvalidTag
    try:
        with snapshot(store) as current:
            _prune(store, current)
            return current
    except (InvalidTag, ValueError, OSError):
        return {'lectures': []}


def _index_entry(payload, *, content_sha256=None):
    item = {field: payload[field] for field in
            ('sub_id', 'course_id', 'course_title', 'date', 'title', 'emailed', 'term', 'term_label')}
    item.update(id='data:' + payload['sub_id'], figures=len(payload['figures']['figures']),
                transcript_chars=len(payload['transcript']), summary_chars=len(payload['summary']))
    if content_sha256 is not None:
        item['content_sha256'] = content_sha256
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


def _stage_incremental(store, db, revision, generation, *, previous=None, valid_sids=None, data_tree_sha=None):
    index = {
        'generation': generation,
        'revision': revision,
        'lectures': [],
        'course_terms': {},
        'lecture_generations': {},
        'file_digests': {},
    }
    if data_tree_sha is not None:
        index['data_tree_sha'] = data_tree_sha

    prev_valid = isinstance(previous, dict) and 'generation' in previous and _GENERATION.fullmatch(str(previous.get('generation') or ''))
    prev_by_sid = {str(item['sub_id']): item for item in (previous.get('lectures') or [])} if prev_valid else {}
    prev_gens = previous.get('lecture_generations') if prev_valid and isinstance(previous.get('lecture_generations'), dict) else {}
    if prev_valid and valid_sids is None:
        _, valid_sids = _inspect_cached_files(store, previous)
    reusable_sids = valid_sids or set()

    written = 0
    reused = 0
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
            digest = _payload_content_sha256(payload)
            old_item = prev_by_sid.get(sid)
            old_gen = prev_gens.get(sid) or (previous.get('generation') if prev_valid else None)
            old_name = f'{old_gen}-lecture-{sid}.enc' if isinstance(old_gen, str) and _GENERATION.fullmatch(old_gen) else None
            old_cipher_digest = _file_cipher_digest(store.root / old_name) if old_name else None
            if (old_item and old_item.get('content_sha256') == digest
                    and sid in reusable_sids and old_cipher_digest is not None):
                index['lecture_generations'][sid] = old_gen
                index['file_digests'][sid] = old_cipher_digest
                reused += 1
            else:
                new_name = f'{generation}-lecture-{sid}.enc'
                store.save(new_name, payload)
                index['lecture_generations'][sid] = generation
                new_cipher_digest = _file_cipher_digest(store.root / new_name)
                if new_cipher_digest is not None:
                    index['file_digests'][sid] = new_cipher_digest
                written += 1
            index['lectures'].append(_index_entry(payload, content_sha256=digest))

    removed = len(set(prev_by_sid) - {str(item['sub_id']) for item in index['lectures']})
    if prev_valid and written == 0 and removed == 0:
        index['generation'] = previous['generation']
    stats = {'written': written, 'reused': reused, 'removed': removed}
    return index, stats


def _stage(store, db, revision, generation, *, previous=None):
    index, _ = _stage_incremental(store, db, revision, generation, previous=previous)
    return index


def sync(store):
    from scripts import production_db

    with store.lock(name='notes-sync.lock'):
        current = _safe_snapshot_index(store)
        complete, valid_sids = _inspect_cached_files(store, current)
        generation = uuid.uuid4().hex
        scratch = store.root / 'sync-tmp'
        try:
            if scratch.exists():
                shutil.rmtree(scratch)
            scratch.mkdir(mode=0o700)
            skipped_decrypt = False
            try:
                db = scratch / 'remote.db'
                with open(os.devnull, 'w') as sink, redirect_stdout(sink), redirect_stderr(sink):
                    if production_db.load_remote is getattr(production_db, '_DEFAULT_LOAD_REMOTE', None):
                        state = production_db.load_remote_if_changed(
                            db,
                            current_revision=current.get('revision') if complete else None,
                            current_data_tree=current.get('data_tree_sha') if complete else None,
                        )
                        revision = state['revision']
                        data_tree_sha = state['data_tree']
                        changed = bool(state['changed'])
                    else:
                        revision = production_db.load_remote(db)
                        data_tree_sha = None
                        changed = True
                if not changed and complete:
                    skipped_decrypt = True
                    file_digests = dict(current.get('file_digests') or {})
                    if len(file_digests) != len(current.get('lectures') or []):
                        for item in current.get('lectures') or []:
                            sid = str(item['sub_id'])
                            if sid not in file_digests:
                                d = _file_cipher_digest(store.root / filename(current, sid))
                                if d is not None:
                                    file_digests[sid] = d
                    index = dict(current, revision=revision, data_tree_sha=data_tree_sha, file_digests=file_digests)
                    stats = {'written': 0, 'reused': len(index.get('lectures') or []), 'removed': 0}
                else:
                    index, stats = _stage_incremental(
                        store, db, revision, generation,
                        previous=current if (valid_sids or 'generation' in current) else None,
                        valid_sids=valid_sids,
                        data_tree_sha=data_tree_sha,
                    )
            finally:
                shutil.rmtree(scratch, ignore_errors=True)
            index['synced_at'] = time.time()
            with store.lock(wait=True):
                store.save('index.enc', index)
                _prune(store, index)
        except Exception:
            _safe_snapshot_index(store)
            raise
    unchanged = skipped_decrypt or (stats['written'] == 0 and stats['removed'] == 0 and complete)
    return {
        'revision': revision,
        'lectures': len(index['lectures']),
        'unchanged': unchanged,
        'skipped_decrypt': skipped_decrypt,
        **stats,
    }


def _skipped_status(label):
    return {'ok': True, 'status': 'skipped', 'message': f'{label}未请求同步'}


def sync_notes_status(store, *, sync_fn=None):
    """Run `sync(store)` and return a structured status object without hiding failures."""
    try:
        raw = (sync_fn or sync)(store)
        return {
            'ok': True,
            'status': 'unchanged' if raw.get('unchanged') else 'synced',
            'lectures': raw['lectures'],
            'revision': raw.get('revision'),
            'written': raw.get('written', 0),
            'reused': raw.get('reused', 0),
            'removed': raw.get('removed', 0),
            'skipped_decrypt': raw.get('skipped_decrypt', False),
            'message': (f"笔记已是最新（{raw['lectures']} 堂）" if raw.get('unchanged')
                        else f"已同步 {raw['lectures']} 堂笔记（更新 {raw.get('written', 0)} 堂）"),
        }
    except Exception as exc:
        cached_count = 0
        cached_rev = None
        try:
            with snapshot(store) as current:
                cached_count = len(current.get('lectures') or [])
                cached_rev = current.get('revision')
        except Exception:
            pass
        return {
            'ok': False,
            'status': 'failed',
            'lectures': cached_count,
            'revision': cached_rev,
            'error_type': type(exc).__name__,
            'message': '笔记同步未完成，现有离线笔记已保留',
        }


def summarize_sync(notes_status, annotations_status=None, titles_status=None):
    """Aggregate structured sync outcomes for notes, annotations, and shared titles."""
    requested = [('notes', '笔记', notes_status)]
    if annotations_status is not None and annotations_status.get('status') != 'skipped':
        requested.append(('annotations', '批注', annotations_status))
    if titles_status is not None and titles_status.get('status') != 'skipped':
        requested.append(('titles', '共享标题', titles_status))

    failed_items = [key for key, _, st in requested if not st.get('ok')]
    failed_labels = [label for _, label, st in requested if not st.get('ok')]
    succeeded_count = sum(1 for _, _, st in requested if st.get('ok'))
    all_failed = len(failed_items) == len(requested)
    partial_failure = bool(failed_items) and succeeded_count > 0

    messages = [st.get('message') for _, _, st in requested if st.get('message')]
    if not failed_items:
        summary = ' · '.join(messages)
    elif partial_failure:
        summary = f"部分同步失败（失败项：{'、'.join(failed_labels)}） · " + ' · '.join(messages)
    else:
        summary = f"同步失败（{'、'.join(failed_labels)}）：" + ' · '.join(messages)

    return {
        'ok': not all_failed,
        'partial_failure': partial_failure,
        'failed_items': failed_items,
        'notes': notes_status,
        'annotations': annotations_status if annotations_status is not None else _skipped_status('批注'),
        'titles': titles_status if titles_status is not None else _skipped_status('共享标题'),
        'revision': notes_status.get('revision'),
        'lectures': notes_status.get('lectures', 0),
        'message': summary,
    }

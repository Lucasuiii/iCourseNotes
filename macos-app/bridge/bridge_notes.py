"""Local notes cache, cloud data sync, search corpus, and note overlays."""
import base64
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tempfile
import time


def apply_summary_formatting(b, summary, artifact, course_id, sub_id, date):
    """Apply a separately recorded, reviewed typesetting edit without forging model review."""
    sha = lambda text: hashlib.sha256(text.encode()).hexdigest()
    if (artifact.get('kind') != 'summary_formatting' or artifact.get('schema') != 1
            or (artifact.get('course_id'), artifact.get('sub_id'), artifact.get('date')) != (course_id, sub_id, date)
            or artifact.get('model_calls') != 0 or artifact.get('figures_unchanged') is not True):
        raise b.Refused('公式排版修订的课次或记录不匹配')
    base, final = artifact.get('base_summary'), artifact.get('summary')
    if (not isinstance(base, str) or not isinstance(final, str)
            or sha(base) != artifact.get('base_summary_sha256') or sha(final) != artifact.get('summary_sha256')):
        raise b.Refused('公式排版修订校验失败')
    before, after = base.split('\n\n'), final.split('\n\n')
    protected = lambda text: [line for line in text.splitlines() if line.startswith(('#', '![', '*课堂原图'))]
    if protected(base) != protected(final) or len(before) != len(after):
        raise b.Refused('公式排版修订改变了章节或配图')
    edits = [{'before': a, 'after': b_val} for a, b_val in zip(before, after) if a != b_val]
    if edits != artifact.get('edits') or summary not in (base, final):
        raise b.Refused('笔记内容已变化，请重新核对公式排版修订')
    return final


def apply_editorial_revision(b, summary, figures, artifact, course_id, sub_id, date):
    """Bind an independently checked local correction to exact source text/assets."""
    sha = lambda text: hashlib.sha256(text.encode()).hexdigest()
    display = lambda state: b.figure_payload(json.dumps(state, ensure_ascii=False))['figures']
    fingerprint = lambda value: sha(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')))
    if (artifact.get('schema') != 1 or artifact.get('kind') != 'independent_editorial_revision'
            or (artifact.get('course_id'), artifact.get('sub_id'), artifact.get('date')) != (course_id, sub_id, date)
            or artifact.get('review_status') != 'reviewed_locally' or artifact.get('model_calls') != 0
            or artifact.get('blocking_issues') != [] or len(artifact.get('checks', [])) < 4):
        raise b.Refused('本机修订记录的课次或审核状态不匹配')
    base, final = artifact.get('base_summary'), artifact.get('summary')
    if (not isinstance(base, str) or not isinstance(final, str) or summary != base
            or sha(base) != artifact.get('base_summary_sha256') or sha(final) != artifact.get('summary_sha256')
            or fingerprint(display(figures)) != artifact.get('base_figures_sha256')):
        raise b.Refused('原稿或配图已变化，请重新核对本机修订')
    heading = lambda text: re.findall(r'^#{1,6} .+$', text, re.M)
    if heading(base) != heading(final):
        raise b.Refused('本机修订改变了课程章节范围')
    state = artifact.get('figure_state')
    source = str(b.active_source())
    if source not in sys.path:
        sys.path.insert(0, source)
    from src.pipeline.summary_figures import validate_assets
    try:
        validate_assets(state, sub_id)
    except Exception:
        raise b.Refused('本机修订图片完整性检查失败') from None
    if state.get('course_id') != course_id or state.get('editorial_summary_sha256') != sha(final):
        raise b.Refused('本机修订配图没有绑定最终文稿')
    original = {f['id']: f for f in display(figures)}
    revised = {f['id']: f for f in display(state)}
    if not original.keys() <= revised.keys():
        raise b.Refused('本机修订缺少原配图')
    for ident, previous in original.items():
        if any(previous.get(k) != revised[ident].get(k) for k in ('id', 'data', 'mime', 'seconds')):
            raise b.Refused('本机修订改变了原图像素或时间')
    refs = [m[2] for m in b.FIGURE_REF.finditer(final)]
    if len(refs) != len(revised) or set(refs) != set(revised):
        raise b.Refused('修订稿图片引用与资产不一致')
    additions = set(revised) - set(original)
    witnesses = {x.get('image_id') for x in artifact.get('image_evidence', []) if x.get('visually_checked') is True}
    if not additions <= witnesses:
        raise b.Refused('新增图片缺少目视核对记录')
    return final, state


def term_for(course_id, date, known):
    """Official term code from data (e.g. 2026-20271), else inferred from the lecture date."""
    if known.get(course_id):
        return known[course_id]
    try:
        y, m = int(date[:4]), int(date[5:7])
    except (TypeError, ValueError):
        return 'unknown'
    if m >= 8:
        return f'{y}-{y+1}1'
    if m == 1:
        return f'{y-1}-{y}1'
    return f'{y-1}-{y}2'


def term_label(code):
    m = re.fullmatch(r'(\d{4})-(\d{4})(1|2|暑期)', code or '')
    if not m:
        return '其他'
    part = {'1': '秋季学期', '2': '春季学期', '暑期': '暑期'}[m[3]]
    return f'{m[1]}–{m[2]} {part}'


def known_terms(b):
    s = b.notes_store()
    return (s.read('index.enc').get('course_terms') or {}) if s.exists('index.enc') else {}


def notes_store(b):
    b.STATE.mkdir(mode=0o700, exist_ok=True)
    return b.store(b.STATE / 'notes-cache')


def library_store(b):
    b.STATE.mkdir(mode=0o700, exist_ok=True)
    return b.store(b.STATE / 'imported-notes')


def cmd_notes_import(b, args):
    local_library = b._sibling('local_library')
    result = local_library.import_manifest(b.library_store(), args.manifest, b.term_label)
    b.out({'ok': True, **result})


def figure_payload(b, raw_meta):
    try:
        state = json.loads(raw_meta) if raw_meta else {}
    except ValueError:
        return {'status': 'invalid', 'figures': []}
    figs = []
    for f in state.get('figures', []) or []:
        if isinstance(f, dict) and re.fullmatch(r'[0-9a-f]{64}', str(f.get('id'))) and f.get('mime') == 'image/jpeg':
            figs.append({'id': f['id'], 'mime': 'image/jpeg', 'data': f.get('data', ''), 'caption': f.get('caption'),
                         'seconds': b.number(f.get('seconds'))})
    return {'status': b.safe_code(state.get('status')), 'error_type': b.safe_code(state.get('error_type')), 'figures': figs}


def review_payload(b, raw):
    try:
        audit = json.loads(raw) if raw else None
    except ValueError:
        return None
    if not isinstance(audit, dict):
        return None
    return {'status': b.safe_code(audit.get('status')), 'issues': len(audit.get('issues', []) or [])}


def provider_env(b):
    """Load the configured private env files for GitHub/data access; nothing is printed."""
    source = str(b.active_source())
    if source not in sys.path:
        sys.path.insert(0, source)
    os.chdir(source)
    from scripts.local_history_refresh import load_env
    cfg = json.loads((b.active_source() / '.local-history-refresh/settings.json').read_text())
    with open(os.devnull, 'w') as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        for path in cfg['env_files']:
            load_env(path)
    os.environ.update(GITHUB_REPOSITORY='Lucasuiii/iCourseNotes', DB_ENCRYPTION_KEY=b.key())


def remote_lecture(b, cid, sid):
    """Read one lecture from the current data branch; plaintext is removed before returning."""
    b.provider_env()
    from scripts.production_db import load_remote
    b.STATE.mkdir(mode=0o700, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix='compare-', dir=b.STATE))
    try:
        db = tmp / 'remote.db'
        with open(os.devnull, 'w') as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            revision = load_remote(db)
        with contextlib.closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as c:
            c.row_factory = sqlite3.Row
            r = c.execute('select * from lectures where sub_id=?', (sid,)).fetchone()
            figs = c.execute('select value from meta where key=?', ('summary_figures:' + sid,)).fetchone()
        if not r:
            return revision, None
        if str(r['course_id']) != cid:
            raise b.Refused('云端同编号课次属于其他课程，不能处理')
        summary = r['summary'] or ''
        return revision, {'has_summary': bool(summary), 'deleted': bool(r['deleted_at']), 'emailed': bool(r['emailed_at']),
                          'summary_sha256': hashlib.sha256(summary.encode()).hexdigest() if summary else None,
                          'summary_chars': len(summary), 'transcript_chars': len(r['transcript'] or ''),
                          'summary_model': b.safe_code((r['summary_model'] or '').split(' ')[0]) if r['summary_model'] else None,
                          'processed_at': b.safe_code(r['processed_at']),
                          'figures': len(b.figure_payload(figs[0] if figs else None)['figures'])}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def cmd_notes_sync(b, args):
    b.provider_env()
    from scripts.production_db import load_remote
    b.STATE.mkdir(mode=0o700, exist_ok=True)
    tmp = b.STATE / 'notes-sync-tmp'
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(mode=0o700)
    try:
        db = tmp / 'remote.db'
        with open(os.devnull, 'w') as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            revision = load_remote(db)
        s = b.notes_store()
        index = []
        with contextlib.closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as c:
            c.row_factory = sqlite3.Row
            titles = {r['course_id']: r['title'] for r in c.execute('select course_id,title from courses')}
            terms = {}
            for r in c.execute('select a.course_id, a.term from all_courses a join courses c using(course_id) order by a.last_seen_at'):
                if re.fullmatch(r'\d{4}-\d{4}(1|2|暑期)', r['term'] or ''):
                    terms[str(r['course_id'])] = r['term']
            meta = {r['key']: r['value'] for r in c.execute("select key,value from meta where key like 'summary_figures:%' or key like 'summary_review:%'")}
            for r in c.execute('select * from lectures where summary is not null and summary != "" and deleted_at is null order by date desc'):
                sid = str(r['sub_id'])
                cid = str(r['course_id'])
                figures = b.figure_payload(meta.get('summary_figures:' + sid))
                term = b.term_for(cid, r['date'], terms)
                payload = {'sub_id': sid, 'course_id': cid, 'course_title': titles.get(cid) or cid, 'date': r['date'],
                           'term': term, 'term_label': b.term_label(term),
                           'title': r['sub_title'], 'summary': r['summary'], 'transcript': r['transcript'] or '',
                           'summary_model': r['summary_model'], 'emailed': bool(r['emailed_at']), 'figures': figures,
                           'review': b.review_payload(meta.get('summary_review:' + sid)), 'source': 'data', 'revision': revision}
                s.save('lecture-' + sid + '.enc', payload)
                index.append({k: payload[k] for k in ('sub_id', 'course_id', 'course_title', 'date', 'title', 'emailed', 'term', 'term_label')} |
                             {'figures': len(figures['figures']), 'transcript_chars': len(payload['transcript']),
                              'summary_chars': len(payload['summary'])})
        s.save('index.enc', {'revision': revision, 'synced_at': time.time(), 'lectures': index, 'course_terms': terms})
        keep = {'lecture-' + x['sub_id'] + '.enc' for x in index} | {'index.enc'}
        for p in (b.STATE / 'notes-cache').glob('lecture-*.enc'):
            if p.name not in keep:
                p.unlink()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    b.out({'ok': True, 'revision': revision, 'lectures': len(index)})


def publication_status(b, control):
    status = b.read_json(control / 'app-publication-status.json') or {}
    launch = b.read_json(control / 'app-publication-launch.json') or {}
    pid = status.get('pid') or launch.get('pid')
    if (status.get('status') in ('queued', 'validating', 'publishing', 'mailing', 'cleaning', 'published')
            and pid and not b.pid_alive(pid, 'app_publish.py')):
        status = dict(status, status='failed', error_type='PublisherExited',
                      message='发布进程已退出，检查点与发布记录已保留')
    return status


def local_lectures(b):
    rows = []
    terms = b.known_terms()
    for p in sorted(b.WORK.glob('local-latest-[0-9]*-[0-9]*-*')):
        sel = b.read_json(p / 'selection.json')
        st = b.read_json(p / 'execution-status.json')
        if not sel or not st:
            continue
        status = st.get('status')
        if (p / 'review-ready.json').exists() and status not in ('completed', 'delivered', 'publishing', 'publication_failed'):
            status = 'awaiting_content_review'
        if status not in ('awaiting_content_review', 'awaiting_publication', 'completed', 'delivered', 'publishing', 'publication_failed'):
            continue
        output = b.OUTPUTS / p.name
        has_candidate = (p / ('lecture-' + sel['sub_id']) / (sel['course_id'] + '-' + sel['sub_id']) / 'candidate.db').exists()
        if not has_candidate and not (output / 'summary.md').exists():
            continue
        publication = b.publication_status(p)
        approval = b.read_json(p / 'app-approval.json')
        term = b.term_for(sel['course_id'], sel['date'], terms)
        rows.append({'sub_id': sel['sub_id'], 'course_id': sel['course_id'], 'course_title': sel['course_title'],
                     'date': sel['date'], 'title': sel.get('title'), 'control': str(p), 'status': b.safe_code(status),
                     'term': term, 'term_label': b.term_label(term),
                     'data_commit': b.safe_code(st.get('data_commit')), 'source': 'local',
                     'approved': bool(approval), 'approved_at': approval.get('approved_at') if approval else None,
                     'app_managed': (p / 'app_publish.py').exists(),
                     'publication_status': b.safe_code(publication.get('status')),
                     'publication_error': b.safe_code(publication.get('error_type')),
                     'publication_message': publication.get('message'),
                     'publication_phase': b.safe_code(publication.get('publication_phase')),
                     'publication_retryable': publication.get('status') == 'failed' and not (p / 'notes-publication.json').exists() and not publication.get('mail_reserved'),
                     'publication_conflict': 'already processed' in str(publication.get('detail') or '') or 'changed since comparison' in str(publication.get('detail') or ''),
                     'notes_commit': b.safe_code(publication.get('notes_commit')),
                     'email_status': b.safe_code(publication.get('email_status') or st.get('email_status')),
                     'updated': publication.get('updated') or st.get('updated')})
    return rows


def local_note_editions(b):
    directory = b.STATE / 'note-editions'
    if not (directory / 'revisions.enc').is_file():
        return {}
    data = b.store(directory).read('revisions.enc')
    if data.get('schema') != 1:
        raise b.Refused('本地笔记版本格式无效')
    return data['notes']


def note_with_local_edition(note, editions):
    edition = editions.get(note['sub_id'])
    if (not edition or edition['course_id'] != note['course_id'] or edition['date'] != note['date']
            or edition['base_sha256'] != hashlib.sha256(note['summary'].encode()).hexdigest()
            or edition['figure_ids'] != sorted(f['id'] for f in note['figures']['figures'])):
        return note
    return dict(note, summary=edition['summary'], summary_model=edition['summary_model'],
                review={'status': edition['review_status']}, source='local')


def list_with_local_editions(b, storage, rows):
    editions = b.local_note_editions()
    if not editions:
        return rows
    updated = []
    for row in rows:
        if row['sub_id'] in editions:
            filename = 'lecture-' + row['sub_id'] + '.enc'
            if storage.exists(filename):
                note = b.note_with_local_edition(storage.read(filename), editions)
                row = dict(row, summary_chars=len(note['summary']))
        updated.append(row)
    return updated


def cmd_notes_list(b, args):
    local_library = b._sibling('local_library')
    s = b.notes_store()
    index = s.read('index.enc') if s.exists('index.enc') else {'lectures': [], 'revision': None, 'synced_at': None}
    published = {x['sub_id'] for x in index['lectures']}
    local = [x for x in b.local_lectures() if x['sub_id'] not in published or x['status'] not in ('completed', 'delivered')]
    external = list(b.external_summary_index(b.external_summary_store()).values())
    b.out({'ok': True, 'revision': b.safe_code(index.get('revision')), 'synced_at': index.get('synced_at'),
           'lectures': b.list_with_local_editions(s, index['lectures']) + local_library.lectures(b.library_store()) + external,
           'local': local})


def cmd_notes_search_corpus(b, args):
    """Read the effective summaries once, with no images or transcripts in the search payload."""
    local_library = b._sibling('local_library')
    storage = b.notes_store()
    index = storage.read('index.enc') if storage.exists('index.enc') else {'lectures': []}
    editions = b.local_note_editions()
    entries = []
    omitted = 0

    def append(row_id, note):
        summary = note.get('summary')
        if isinstance(summary, str) and summary.strip():
            entries.append({'id': row_id, 'summary': summary})

    published = {row['sub_id'] for row in index['lectures']}
    for row in index['lectures']:
        sid = row['sub_id']
        try:
            append('d' + sid, b.note_with_local_edition(storage.read('lecture-' + sid + '.enc'), editions))
        except Exception:
            omitted += 1
    external = b.external_summary_store()
    for sid, row in b.external_summary_index(external).items():
        try:
            append('g' + sid, external.read(row['artifact']))
        except Exception:
            omitted += 1
    archive = b.library_store()
    with archive.lock():
        for collection in local_library.read_index(archive)['collections'].values():
            try:
                notes = archive.read(collection['bundle'])['notes']
                for row in collection['lectures']:
                    append('a' + row['sub_id'], notes[row['sub_id']])
            except Exception:
                omitted += 1
    for row in b.local_lectures():
        sid = row['sub_id']
        if sid in published and row['status'] in ('completed', 'delivered'):
            continue
        try:
            append('l' + sid, b.local_note(row['control']))
        except Exception:
            omitted += 1
    b.out({'ok': True, 'entries': entries, 'omitted': omitted})


def local_note(b, control):
    control = Path(control).resolve()
    control.relative_to(b.WORK.resolve())
    sel = b.read_json(control / 'selection.json')
    cid, sid = sel['course_id'], sel['sub_id']
    output = b.OUTPUTS / control.name
    candidate = control / ('lecture-' + sid) / (cid + '-' + sid) / 'candidate.db'
    term = b.term_for(cid, sel['date'], b.known_terms())
    payload = {'sub_id': sid, 'course_id': cid, 'course_title': sel['course_title'], 'date': sel['date'],
               'title': sel.get('title'), 'source': 'local', 'control': str(control), 'term': term, 'term_label': b.term_label(term)}
    pipeline_coverage = None
    if candidate.exists():
        with contextlib.closing(sqlite3.connect(candidate.as_uri() + '?mode=ro', uri=True)) as c:
            row = c.execute('select summary,transcript,summary_model from lectures where sub_id=?', (sid,)).fetchone()
            meta = dict(c.execute('select key,value from meta where key in (?,?,?)',
                                  ('summary_figures:' + sid, 'summary_review:' + sid, 'qwen_pipeline:' + sid)).fetchall())
        payload.update(summary=row[0] or '', transcript=row[1] or '', summary_model=row[2],
                       figures=b.figure_payload(meta.get('summary_figures:' + sid)), review=b.review_payload(meta.get('summary_review:' + sid)))
        try:
            q = json.loads(meta.get('qwen_pipeline:' + sid) or '{}')
            cov = q.get('recognition_coverage') or {}
            if isinstance(cov, dict) and cov:
                pipeline_coverage = cov
            payload['coverage'] = {'missing_seconds': b.number(cov.get('missing_seconds')), 'complete': cov.get('complete')}
        except ValueError:
            pass
        recovery = control / 'recovery' / 'app-figure-recovery.enc'
        if recovery.exists():
            artifact = b.store(control / 'recovery').read('app-figure-recovery.enc')
            if artifact.get('base_summary') == payload['summary']:
                fs = artifact['figure_state']
                payload.update(summary=artifact['summary'], figures=b.figure_payload(json.dumps(fs)),
                               figure_recovery={'figures': len(fs['figures']),
                                                'dropped': len(fs.get('recovery', {}).get('dropped', []))})
        payload['summary_sha256'] = hashlib.sha256(payload['summary'].encode()).hexdigest()
    else:
        text = (output / 'summary.md').read_text()
        figs = []

        def swap(m):
            path = Path(m[2])
            if path.is_file() and path.resolve().is_relative_to(output.resolve()):
                raw = path.read_bytes()
                if hashlib.sha256(raw).hexdigest() == m[3]:
                    figs.append({'id': m[3], 'mime': 'image/jpeg', 'data': base64.b64encode(raw).decode(), 'caption': m[1]})
            return '![%s](#icourse-figure-%s)' % (m[1], m[3])

        text = b.EXPORTED_REF.sub(swap, text)
        payload.update(summary=text, transcript=(output / 'transcript.md').read_text().removeprefix('# 课堂整理转录\n\n') if (output / 'transcript.md').exists() else '',
                       figures={'status': 'complete', 'figures': figs}, review=None, exported_copy=True)
    formatting_store = b.store(control / 'recovery')
    if formatting_store.exists('app-summary-formatting.enc'):
        artifact = formatting_store.read('app-summary-formatting.enc')
        payload['summary'] = b.apply_summary_formatting(payload['summary'], artifact, cid, sid, sel['date'])
        payload['summary_sha256'] = hashlib.sha256(payload['summary'].encode()).hexdigest()
        payload['formatting_revision'] = {'kind': artifact['kind'], 'model_review_of_formatted_text': False}
        payload['review'] = None
    if formatting_store.exists('app-editorial-revision.enc'):
        artifact = formatting_store.read('app-editorial-revision.enc')
        summary, revised_figures = b.apply_editorial_revision(
            payload['summary'], payload['figures'], artifact, cid, sid, sel['date'])
        payload.update(summary=summary, figures=b.figure_payload(json.dumps(revised_figures, ensure_ascii=False)),
                       summary_sha256=hashlib.sha256(summary.encode()).hexdigest(), review=None,
                       editorial_revision={'review_status': 'reviewed_locally', 'model_review_of_final_text': False})
    asr = output / 'asr-transcript.md'
    payload['asr_transcript'] = asr.read_text() if asr.exists() else ''
    status = b.read_json(control / 'execution-status.json') or {}
    payload['status'] = b.safe_code(status.get('status'))
    if (control / 'review-ready.json').exists() and payload['status'] not in ('completed', 'delivered'):
        payload['status'] = 'awaiting_content_review'
    payload['blocks'] = {'saved': b.number(status.get('saved_blocks')), 'planned': b.number(status.get('planned_blocks'))}
    payload['publication'] = b.read_json(control / 'app-publication-status.json')
    approval = b.read_json(control / 'app-approval.json')
    payload['approved'] = bool(approval) and approval.get('summary_sha256') == payload.get('summary_sha256')
    payload['publishable'] = (candidate.exists() and payload['status'] == 'awaiting_content_review'
                              and not (control / 'finalization-started.json').exists()
                              and not (control / 'notes-publication.json').exists()
                              and not (control / 'app-publication-started.json').exists()
                              and not (control / 'app-publication-request.json').exists())
    if payload['publishable']:
        pub_support = b._sibling('templates.publication_support')
        runtime_store = b.store(control / ('lecture-' + sid))
        tag = cid + '-' + sid + '.enc'
        try:
            if not runtime_store.exists(tag):
                raise ValueError('缺少识别检查点')
            checkpoint = runtime_store.read(tag)
            coverage = checkpoint.get('recognition_coverage')
            if coverage is None and isinstance(pipeline_coverage, dict):
                from src.pipeline.recognition_coverage import recognition_coverage
                rows = checkpoint.get('final_rows') or checkpoint.get('rows') or []
                recomputed = recognition_coverage(rows, policy=pipeline_coverage.get('policy'))
                if recomputed == pipeline_coverage:
                    coverage = recomputed
            pub_support.require_disclosed_coverage(checkpoint.get('spec', {}).get('plan'), coverage,
                                                   payload['summary'])
        except ValueError as error:
            payload.update(publishable=False, approved=False, publish_block_reason=str(error))
    if not payload['publishable'] and 'publish_block_reason' not in payload:
        payload['publish_block_reason'] = ('已发布或已开始发布' if (control / 'notes-publication.json').exists() or (control / 'app-publication-started.json').exists()
                                           else '已保留云端版本' if (control / 'app-superseded.json').exists()
                                           else '已由旧流程开始交付' if (control / 'finalization-started.json').exists()
                                           else '候选数据已清理' if not candidate.exists() else '当前状态不可发布')
    return payload


def cmd_note(b, args):
    if args.control:
        b.out({'ok': True, 'note': b.local_note(args.control)})
        return
    if (args.sub_id or '').startswith('archive-'):
        local_library = b._sibling('local_library')
        b.out({'ok': True, 'note': local_library.note(b.library_store(), args.sub_id)})
        return
    if not b.ID.match(args.sub_id or ''):
        raise b.Refused('课次编号无效')
    if getattr(args, 'external', False):
        storage = b.external_summary_store()
        row = b.external_summary_index(storage).get(args.sub_id)
        if row is None:
            raise b.Refused('本机还没有导入这堂课的外部成稿')
        b.out({'ok': True, 'note': storage.read(row['artifact'])})
        return
    s = b.notes_store()
    name = 'lecture-' + args.sub_id + '.enc'
    if not s.exists(name):
        raise b.Refused('本地缓存中没有这堂笔记，请先同步')
    note = b.note_with_local_edition(s.read(name), b.local_note_editions())
    asr = sorted(b.OUTPUTS.glob('local-latest-' + note['course_id'] + '-' + args.sub_id + '-*/asr-transcript.md'))
    note['asr_transcript'] = asr[-1].read_text() if asr else ''
    b.out({'ok': True, 'note': note})

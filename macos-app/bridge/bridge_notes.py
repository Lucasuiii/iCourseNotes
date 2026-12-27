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
import tempfile

import bridge_external
from bridge_runtime import Workspace
import local_library


FIGURE_REF = re.compile(r'!\[([^\]\n]*)\]\(#icourse-figure-([0-9a-f]{64})\)')
EXPORTED_REF = re.compile(r'!\[([^\]\n]*)\]\(([^)\n]*/figures/([0-9a-f]{64})\.jpg)\)')


def apply_summary_formatting(b: Workspace, summary, artifact, course_id, sub_id, date):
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


def apply_editorial_revision(b: Workspace, summary, figures, artifact, course_id, sub_id, date):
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
    b.ensure_active_source()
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
    refs = [m[2] for m in FIGURE_REF.finditer(final)]
    if len(refs) != len(revised) or set(refs) != set(revised):
        raise b.Refused('修订稿图片引用与资产不一致')
    additions = set(revised) - set(original)
    witnesses = {x.get('image_id') for x in artifact.get('image_evidence', []) if x.get('visually_checked') is True}
    if not additions <= witnesses:
        raise b.Refused('新增图片缺少目视核对记录')
    return final, state


def cmd_notes_import(b: Workspace, args):
    result = local_library.import_manifest(b.library_store(), args.manifest, b.term_label)
    b.out({'ok': True, **result})


def remote_lecture(b: Workspace, cid, sid):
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


def cmd_notes_sync(b: Workspace, args):
    b.provider_env()
    cache = b.note_cache_module()
    notes_status = cache.sync_notes_status(b.notes_store())
    annotations_status = None
    titles_status = None
    update_existing = bool(getattr(args, 'update_shared_titles', False))
    share_titles = bool(getattr(args, 'share_titles', False)) or update_existing
    if getattr(args, 'annotations', False) or share_titles:
        b.annotations_module()
        annotations_status = b.annotations_module('annotation_sync').sync_result(b.annotations_store())
        titles_status = b.annotations_module('title_sync').sync_result(
            b.notes_store(),
            publish=share_titles,
            update_existing=update_existing,
        )
    b.out(cache.summarize_sync(notes_status, annotations_status, titles_status))


def publication_status(b: Workspace, control):
    status = b.read_json(control / 'app-publication-status.json') or {}
    launch = b.read_json(control / 'app-publication-launch.json') or {}
    pid = status.get('pid') or launch.get('pid')
    if (status.get('status') in ('queued', 'validating', 'publishing', 'mailing', 'cleaning', 'published')
            and pid and not b.pid_alive(pid, 'app_publish.py')):
        status = dict(status, status='failed', error_type='PublisherExited',
                      message='发布进程已退出，检查点与发布记录已保留')
    return status


def candidate_title(b: Workspace, candidate, selection):
    fallback = selection.get('title')
    if not candidate.is_file():
        return fallback
    try:
        with contextlib.closing(sqlite3.connect(candidate.resolve().as_uri() + '?mode=ro', uri=True, timeout=0.1)) as c:
            row = c.execute('select value from meta where key=?',
                            ('summary_review:' + selection['sub_id'],)).fetchone()
        return b.lecture_title(row[0], fallback) if row else fallback
    except sqlite3.Error:
        return fallback


def local_lectures(b: Workspace):
    rows = []
    terms = b.known_terms()
    for p in sorted(b.WORK.glob('local-latest-[0-9]*-[0-9]*-*')):
        if not b.matches_repository(p):
            continue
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
        candidate = p / ('lecture-' + sel['sub_id']) / (sel['course_id'] + '-' + sel['sub_id']) / 'candidate.db'
        if not candidate.exists() and not (output / 'summary.md').exists():
            continue
        publication = publication_status(b, p)
        approval = b.read_json(p / 'app-approval.json')
        term = b.term_for(sel['course_id'], sel['date'], terms)
        rows.append({'sub_id': sel['sub_id'], 'course_id': sel['course_id'], 'course_title': sel['course_title'],
                     'date': sel['date'], 'title': candidate_title(b, candidate, sel), 'control': str(p), 'status': b.safe_code(status),
                     'term': term, 'term_label': b.term_label(term),
                     'data_commit': b.safe_code(st.get('data_commit')), 'source': 'local',
                     'approved': bool(approval), 'approved_at': approval.get('approved_at') if approval else None,
                     'app_managed': (p / 'app_publish.py').exists(),
                     'publication_status': b.safe_code(publication.get('status')),
                     'publication_error': b.safe_code(publication.get('error_type')),
                     'publication_message': publication.get('message'),
                     'publication_phase': b.safe_code(publication.get('publication_phase')),
                     'publication_retryable': b.publication_retryable(p, publication),
                     'publication_conflict': 'already processed' in str(publication.get('detail') or '') or 'changed since comparison' in str(publication.get('detail') or ''),
                     'notes_commit': b.safe_code(publication.get('notes_commit')),
                     'email_status': b.safe_code(publication.get('email_status') or st.get('email_status')),
                     'updated': publication.get('updated') or st.get('updated')})
    return rows


def local_note_editions(b: Workspace):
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
                handout_citations=edition.get('citations', []),
                handout_edition=edition['review_status'] == 'handout_enhanced',
                handout_undo='original' in edition,
                review={'status': edition['review_status']}, source='local')


def list_with_local_editions(b: Workspace, storage, index):
    rows = index['lectures']
    editions = local_note_editions(b)
    if not editions:
        return rows
    updated = []
    for row in rows:
        if row['sub_id'] in editions:
            filename = b.note_cache_module().filename(index, row['sub_id'])
            if storage.exists(filename):
                note = note_with_local_edition(storage.read(filename), editions)
                row = dict(row, summary_chars=len(note['summary']))
        updated.append(row)
    return updated


def local_titles(b: Workspace):
    """Display-only titles live beside the cache, outside replaceable lecture generations."""
    store = b.notes_store()
    from scripts.local_history.title_sync import read_titles
    return {**read_titles(store, 'shared-titles.enc'), **read_titles(store, 'titles.enc')}


def with_local_title(row, titles):
    from scripts.local_history.title_sync import overlay
    return overlay(row, titles)


def cmd_notes_list(b: Workspace, args):
    s = b.notes_store()
    with b.note_cache_module().snapshot(s) as index:
        rows = list_with_local_editions(b, s, index)
    published = {x['sub_id'] for x in index['lectures']}
    local = [x for x in local_lectures(b) if x['sub_id'] not in published or x['status'] not in ('completed', 'delivered')]
    external = list(bridge_external.external_summary_index(bridge_external.external_summary_store(b)).values())
    titles = local_titles(b)
    lectures = [with_local_title(row, titles) for row in rows + local_library.lectures(b.library_store())]
    b.out({'ok': True, 'revision': b.safe_code(index.get('revision')), 'synced_at': index.get('synced_at'),
           'lectures': lectures + external,
           'local': local})


def cmd_notes_search_corpus(b: Workspace, args):
    """Read the effective summaries once, with no images or transcripts in the search payload."""
    storage = b.notes_store()
    cache = b.note_cache_module()
    editions = local_note_editions(b)
    entries = []
    omitted = 0

    def append(row_id, note):
        summary = note.get('summary')
        if isinstance(summary, str) and summary.strip():
            entries.append({'id': row_id, 'summary': summary})

    with cache.snapshot(storage) as index:
        published = {row['sub_id'] for row in index['lectures']}
        for row in index['lectures']:
            sid = row['sub_id']
            try:
                payload = storage.read(cache.filename(index, sid))
                append('d' + sid, note_with_local_edition(payload, editions))
            except Exception:
                omitted += 1
    external = bridge_external.external_summary_store(b)
    for sid, row in bridge_external.external_summary_index(external).items():
        try:
            append('g' + sid, note_with_local_edition(external.read(row['artifact']), editions))
        except Exception:
            omitted += 1
    archive = b.library_store()
    with archive.lock():
        for collection in local_library.read_index(archive)['collections'].values():
            try:
                notes = archive.read(collection['bundle'])['notes']
                for row in collection['lectures']:
                    append('a' + row['sub_id'], note_with_local_edition(notes[row['sub_id']], editions))
            except Exception:
                omitted += 1
    for row in local_lectures(b):
        sid = row['sub_id']
        if sid in published and row['status'] in ('completed', 'delivered'):
            continue
        try:
            append('l' + sid, note_with_local_edition(local_note(b, row['control']), editions))
        except Exception:
            omitted += 1
    b.out({'ok': True, 'entries': entries, 'omitted': omitted})


def local_note(b: Workspace, control):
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
            if not row:
                raise b.Refused('候选库缺少当前课次')
            meta = dict(c.execute('select key,value from meta where key in (?,?,?)',
                                  ('summary_figures:' + sid, 'summary_review:' + sid, 'qwen_pipeline:' + sid)).fetchall())
        payload.update(title=b.lecture_title(meta.get('summary_review:' + sid), sel.get('title')),
                       summary=row[0] or '', transcript=row[1] or '', summary_model=row[2],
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

        text = EXPORTED_REF.sub(swap, text)
        payload.update(summary=text, transcript=(output / 'transcript.md').read_text().removeprefix('# 课堂整理转录\n\n') if (output / 'transcript.md').exists() else '',
                       figures={'status': 'complete', 'figures': figs}, review=None, exported_copy=True)
    formatting_store = b.store(control / 'recovery')
    if formatting_store.exists('app-summary-formatting.enc'):
        artifact = formatting_store.read('app-summary-formatting.enc')
        payload['summary'] = apply_summary_formatting(b, payload['summary'], artifact, cid, sid, sel['date'])
        payload['summary_sha256'] = hashlib.sha256(payload['summary'].encode()).hexdigest()
        payload['formatting_revision'] = {'kind': artifact['kind'], 'model_review_of_formatted_text': False}
        payload['review'] = None
    if formatting_store.exists('app-editorial-revision.enc'):
        artifact = formatting_store.read('app-editorial-revision.enc')
        summary, revised_figures = apply_editorial_revision(b,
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
        from templates import publication_support as pub_support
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
    if payload['publishable']:
        version = [payload.get(k) for k in ('summary_sha256', 'figures', 'review')]
        payload['review_version'] = hashlib.sha256(json.dumps(version, sort_keys=True).encode()).hexdigest()
        payload['can_reprocess'] = ((control / 'app_publish.py').exists()
                                    and not approval and not payload['publication']
                                    and not any(payload.get(k) for k in ('figure_recovery', 'formatting_revision', 'editorial_revision'))
                                    and isinstance(checkpoint.get('final_rows'), list)
                                    and isinstance(checkpoint.get('spec', {}).get('plan'), dict)
                                    and runtime_store.exists('manifest.enc'))
    return payload


def published_asr(b: Workspace, course_id: str, sub_id: str) -> str:
    """Local ASR is optional and can change independently of the synced note."""
    paths = b.OUTPUTS.glob(f'local-latest-{course_id}-{sub_id}-*/asr-transcript.md')
    for path in sorted(paths, reverse=True):
        if not b.matches_repository(b.WORK / path.parent.name):
            continue
        try:
            return path.read_text(encoding='utf-8')
        except (OSError, UnicodeError):
            # Never substitute another run for an unreadable current transcript.
            return ''
    return ''


def cmd_note(b: Workspace, args):
    def enhanced(note):
        return note_with_local_edition(note, local_note_editions(b))
    if args.control:
        b.out({'ok': True, 'note': enhanced(local_note(b, args.control))})
        return
    if (args.sub_id or '').startswith('archive-'):
        b.out({'ok': True, 'note': with_local_title(enhanced(local_library.note(b.library_store(), args.sub_id)), local_titles(b))})
        return
    if not b.ID.match(args.sub_id or ''):
        raise b.Refused('课次编号无效')
    if getattr(args, 'external', False):
        storage = bridge_external.external_summary_store(b)
        row = bridge_external.external_summary_index(storage).get(args.sub_id)
        if row is None:
            raise b.Refused('本机还没有导入这堂课的外部成稿')
        b.out({'ok': True, 'note': enhanced(storage.read(row['artifact']))})
        return
    try:
        payload = b.note_cache_module().read_remote(b.notes_store(), args.sub_id)
    except FileNotFoundError:
        raise b.Refused('本地缓存中没有这堂笔记，请先同步') from None
    note = note_with_local_edition(payload, local_note_editions(b))
    note['asr_transcript'] = published_asr(b, note['course_id'], args.sub_id)
    b.out({'ok': True, 'note': with_local_title(note, local_titles(b))})

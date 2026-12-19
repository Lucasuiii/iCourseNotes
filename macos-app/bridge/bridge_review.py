"""Version-bound local review. No publication actions are started here."""
import contextlib
import os
import sqlite3

import bridge_notes
from bridge_runtime import Refused


def cmd_review_list(b, args):
    items = []
    for row in bridge_notes.local_lectures(b):
        if (row['status'] != 'awaiting_content_review' or not row['app_managed']
                or row['approved'] or row['publication_status']):
            continue
        try:
            note = bridge_notes.local_note(b, row['control'])
            if note['publishable'] and not note['approved'] and note.get('summary'):
                items.append({k: note[k] for k in ('control', 'course_title', 'date', 'title',
                                                   'summary_sha256', 'review_version')})
        except (OSError, ValueError, sqlite3.Error, Refused):
            continue
    b.out({'ok': True, 'items': items})


def cmd_reprocess(b, args):
    control = b.lecture_control(args.control)
    with b.lecture_lock(control):
        note = bridge_notes.local_note(b, control)
        if not note.get('can_reprocess') or note['review_version'] != args.version:
            raise Refused('笔记或审核状态已变化，请重新打开笔记。')
        sid, cid = note['sub_id'], note['course_id']
        store = b.store(control / ('lecture-' + sid))
        if args.agy_model and not b.AGY_MODEL.fullmatch(args.agy_model):
            raise Refused('请选择有效的 Antigravity 模型')
        with store.lock(), open(os.devnull, 'w') as sink, contextlib.redirect_stdout(sink):
            manifest = store.read('manifest.enc')
            target = next((t for t in manifest['targets'] if str(t['sub_id']) == sid
                           and str(t['course_id']) == cid and t['date'] == note['date']), None)
            if not target or manifest['repository'].lower() != b.CLOUD_REPOSITORY.lower():
                raise Refused('识别任务与当前仓库或课次不匹配')
            b.provider_env()
            for old, new in (('STUID', 'StuId'), ('UISPSW', 'UISPsw')):
                if old in os.environ:
                    os.environ[new] = os.environ[old]
            os.environ.update(AGY_ENABLED='true' if args.agy_model else 'false',
                              AGY_MODEL=args.agy_model or '', SUMMARY_FIGURES='true',
                              COURSE_IDS=cid, SEND_EMAIL='false', PUBLISH_RESULTS='false',
                              DATA_DIR=str(store.root/'scratch'), HF_HUB_OFFLINE='1')
            from agy_worker import prepare_routes, adapter_kinds
            if adapter_kinds(b.ENV.get('ICOURSE_AI_ROUTES')):
                prepare_routes()
            from src.ai import desktop_api
            desktop_api.configure(b.ENV.get('ICOURSE_AI_ROUTES', ''))
            if args.agy_model:
                from agy_worker import require_model
                from src.ai import agy_provider
                require_model(agy_provider, args.agy_model)
            from scripts.local_history.reprocess import reprocess_locked
            from src.pipeline.summary_review import SummaryReviewBlocked
            try:
                reprocess_locked(store, manifest, target, args.stage)
            except SummaryReviewBlocked:
                raise Refused('模型审核受阻或上次请求尚未确认，请先核对调用记录，避免重复计费。') from None
    b.out({'ok': True})

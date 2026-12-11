"""Formal publishing stage for the production pipeline."""
from __future__ import annotations
import json
import os
from pathlib import Path

from scripts import production_db
from scripts import sharded_qwen_pilot as shards
from scripts.parallel_courses import configured_courses
from scripts.production import artifacts
from scripts.production import preparation
from src.data import checkpoint_database
from src.data import database


def publish_result():
    files = artifacts.decode(artifacts.root()/'inbox'/'state.enc', 'state')
    spec = json.loads(files['specification.json'])
    course, sub_id = spec['course_id'], str(spec['lecture']['sub_id'])
    configured = configured_courses(os.environ['COURSE_IDS'])
    if course not in configured: raise ValueError('Publication course is no longer subscribed')
    delta = artifacts.root()/'delta.db'; delta.write_bytes(files['database.db'])
    if os.environ.get('PUBLISH_RESULTS') == 'true':
        production_db.publish(delta, course, sub_id)
        print('Encrypted lecture state published', flush=True)
    else:
        target = artifacts.root()/'isolated.db'
        production_db.load_remote(target)
        production_db.merge_lecture(delta, target, course, sub_id)
        db = database.Database(str(target))
        try: payload = production_db.lecture_snapshot(db, artifacts.root()/'snapshot.db', course, sub_id)
        finally: db.conn.close()
        artifacts.encode({'database.db': payload, 'specification.json': files['specification.json'],
                'review.json': files['review.json']}, 'published', artifacts.out('published.enc'))
        print('Isolated publication merge validated; remote database unchanged', flush=True)


def deliver():
    """One batch mail outbox after durable publication, with saved send receipts."""
    if os.environ.get('PUBLISH_RESULTS') != 'true' or os.environ.get('SEND_EMAIL') != 'true':
        raise ValueError('Email requires explicit publish and send switches')
    from scripts.parallel_courses import deliver as send
    target = Path('data/icourse.db'); target.parent.mkdir(exist_ok=True)
    production_db.load_remote(target)
    queue = artifacts.decode(artifacts.root()/'inbox'/'queue.enc', 'queue')
    tasks = json.loads(queue['queue.json'])
    configured = configured_courses(os.environ['COURSE_IDS'])
    baseline = database.Database(str(target))
    receipts_before = {r['sub_id']: (r['emailed_at'], r['failure_notified_at'])
                       for r in baseline.conn.execute('SELECT * FROM lectures').fetchall()}
    baseline.conn.close()
    if artifacts.artifact('qwen-production-mail-receipts', artifacts.root()/'previous'):
        saved = artifacts.decode(artifacts.root()/'previous'/'receipts.enc', 'mail')
        previous = artifacts.root()/'receipts.db'; previous.write_bytes(saved['database.db'])
        prior = database.Database(str(previous))
        current = database.Database(str(target))
        try:
            for row in prior.conn.execute('SELECT * FROM lectures').fetchall():
                if row['course_id'] in configured and (row['emailed_at'] or row['failure_notified_at']):
                    current.conn.execute('''UPDATE lectures SET emailed_at=COALESCE(emailed_at,?),
                        failure_notified_at=COALESCE(failure_notified_at,?) WHERE sub_id=?''',
                        (row['emailed_at'], row['failure_notified_at'], row['sub_id']))
            current.conn.commit()
        finally:
            prior.conn.close(); current.conn.close()
    def mail_checkpoint(db):
        artifacts.encode({'database.db': production_db.snapshot(db, artifacts.root()/'mail-snapshot.db')}, 'mail', artifacts.out('receipts.enc'))
    def mail_database(path):
        db = checkpoint_database.CheckpointDatabase(str(path))
        db.checkpoint = lambda: mail_checkpoint(db)
        return db
    try:
        send(database_factory=mail_database)
    finally:
        db = database.Database(str(target))
        try:
            mail_checkpoint(db)
            for row in db.conn.execute('SELECT * FROM lectures').fetchall():
                course, sub_id = row['course_id'], row['sub_id']
                if course in configured and (row['emailed_at'], row['failure_notified_at']) != receipts_before.get(sub_id):
                    delta = artifacts.root()/'mail-delta.db'
                    production_db.lecture_snapshot(db, delta, course, sub_id)
                    production_db.publish(delta, course, sub_id)
        finally:
            db.conn.close()


def persist_pool_failures():
    """Keep failed lecture progress without running gather or creating quota state."""
    from scripts.production_pool import read_state, store_for
    store = store_for()
    try: _, state = read_state(store)
    finally: store.close()
    if any(t['status'] != 'completed' for t in state['tickets']):
        raise ValueError('Cannot persist failures while children are active')
    payload = {}
    for raw, course_state in state['courses'].items():
        if course_state['phase'] != 'failed': continue
        slot = int(raw)
        tickets = [t for t in state['tickets'] if t['slot'] == slot]
        phase = tickets[-1]['stage']
        with shards.environment({'COURSE_SLOT': raw}):
            target = artifacts.root()/'failed-input'/raw
            if artifacts.artifact(f'qwen-production-state-{slot}', target):
                files = artifacts.decode(target/'state.enc', 'state')
            elif artifacts.artifact(f'qwen-production-prepare-{slot}', target):
                files = artifacts.decode(target/'prepared.enc', 'prepared')
            else:
                db, course, title, lecture = preparation.task_files()
                try:
                    files = {'database.db': production_db.lecture_snapshot(db, artifacts.root()/'failure-source.db', course, str(lecture['sub_id'])),
                             'specification.json': shards.encoded({'course_id': course, 'lecture': lecture})}
                finally: db.conn.close()
            spec = json.loads(files['specification.json'])
            course, sub_id = spec['course_id'], str(spec['lecture']['sub_id'])
            if course not in configured_courses(os.environ['COURSE_IDS']):
                raise ValueError('Failure publication course is no longer subscribed')
            delta = artifacts.root()/'failure.db'; delta.write_bytes(files['database.db'])
            db = database.Database(str(delta))
            try:
                if not db.get_lecture(sub_id).get('error_stage'):
                    db.update_error(sub_id, 'pool_'+phase, 'stage_failure')
                payload[f'failure-{slot}.db'] = production_db.lecture_snapshot(db, artifacts.root()/'failure-snapshot.db', course, sub_id)
            finally: db.conn.close()
            # No state.enc or review.json is manufactured here. Missing quota
            # checkpoints remain missing and continue to fence future review.
            if os.environ.get('PUBLISH_RESULTS') == 'true':
                production_db.publish(delta, course, sub_id)
            else:
                isolated = artifacts.root()/'failure-isolated.db'
                production_db.load_remote(isolated)
                production_db.merge_lecture(delta, isolated, course, sub_id)
    if payload:
        with shards.environment({'COURSE_SLOT': '0'}):
            artifacts.encode(payload, 'pool-failures', artifacts.out('pool-failures.enc'))


def finalize():
    """Retain the ordinary catalog/subscription sync, including empty lecture queues."""
    if os.environ.get('POOL_ARTIFACTS') == 'true':
        persist_pool_failures()
    queue = artifacts.decode(artifacts.root()/'inbox'/'queue.enc', 'queue')
    delta = artifacts.root()/'catalog.db'; delta.write_bytes(queue['database.db'])
    db = database.Database(str(delta))
    try:
        with db.conn:
            for table in ('ppt_pages', 'lectures', 'courses'):
                db.conn.execute('DELETE FROM '+table)
            db.conn.execute('DELETE FROM meta')
        production_db.snapshot(db, artifacts.root()/'catalog-snapshot.db')
    finally:
        db.conn.close()
    if os.environ.get('PUBLISH_RESULTS') == 'true':
        production_db.publish(artifacts.root()/'catalog-snapshot.db')
        if os.environ.get('SEND_EMAIL') == 'true':
            deliver()
    else:
        artifacts.encode({'database.db': (artifacts.root()/'catalog-snapshot.db').read_bytes()}, 'catalog', artifacts.out('catalog.enc'))
    # Process successfully enumerated courses first, but do not report an
    # incomplete scan as a clean empty/successful run. Old queues stay readable.
    if json.loads(queue.get('enumeration.json', b'{}')).get('failed_course_count', 0):
        from src.runtime.enumeration import CourseEnumerationError
        raise CourseEnumerationError()

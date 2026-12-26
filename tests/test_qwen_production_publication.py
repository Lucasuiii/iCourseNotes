import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from scripts.production_db import lecture_snapshot, merge_lecture
from src.data.database import Database
from recognition_fixtures import database


class ScopedPublicationTests(unittest.TestCase):
    def test_snapshot_includes_wal_and_only_one_lecture(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp);db=database(tmp/'source.db');db.insert_lecture('2','10','另一节','2026-10-04')
            db.write_meta('qwen_pipeline:1','{}');db.write_meta('qwen_pipeline:2','{}')
            data=lecture_snapshot(db,tmp/'delta.db','10','1')
            self.assertTrue(data.startswith(b'SQLite format 3'))
            with sqlite3.connect(tmp/'delta.db') as conn:
                self.assertEqual(conn.execute('SELECT sub_id FROM lectures').fetchall(),[('1',)])
                self.assertEqual(conn.execute('SELECT key FROM meta').fetchall(),[('qwen_pipeline:1',)])
            db.conn.close()

    def test_newer_history_and_tombstones_win_but_matching_mail_receipt_advances(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp);local=database(tmp/'local.db',summary='过时摘要');remote=database(tmp/'remote.db',summary='新的摘要')
            local.conn.close();remote.conn.close()
            merge_lecture(tmp/'local.db',tmp/'remote.db','10','1')
            db=Database(str(tmp/'remote.db'));self.assertEqual(db.get_lecture('1')['summary'],'新的摘要');db.conn.close()
            db=Database(str(tmp/'local.db'));db.mark_emailed('1');db.conn.close()
            merge_lecture(tmp/'local.db',tmp/'remote.db','10','1')
            db=Database(str(tmp/'remote.db'));self.assertIsNotNone(db.get_lecture('1')['emailed_at'])
            db.suppress_lectures('10',['1']);db.conn.close()
            merge_lecture(tmp/'local.db',tmp/'remote.db','10','1')
            db=Database(str(tmp/'remote.db'));self.assertIsNone(db.get_lecture('1')['summary']);self.assertIsNotNone(db.get_lecture('1')['deleted_at']);db.conn.close()

    def test_cross_scope_delta_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp);local=database(tmp/'local.db');remote=database(tmp/'remote.db')
            local.insert_lecture('2','10','另一个课次','2026-10-04');local.conn.close();remote.conn.close()
            with self.assertRaises(ValueError):merge_lecture(tmp/'local.db',tmp/'remote.db','10','1')

    def test_selected_pending_ppt_and_recovery_metadata_progress(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp);local=database(tmp/'local.db');remote=database(tmp/'remote.db')
            for db in (local,remote):db.insert_ppt_pages_pending('1',[{'page_num':1,'created_sec':1}])
            local.update_ppt_page('1',1,'有效OCR','done');local.write_meta('qwen_pipeline:1','{"review":{"seconds":0}}')
            local.conn.close();remote.conn.close();merge_lecture(tmp/'local.db',tmp/'remote.db','10','1')
            db=Database(str(tmp/'remote.db'));self.assertEqual(db.get_done_ppt_pages('1')[0]['text'],'有效OCR')
            self.assertIsNotNone(db.read_meta('qwen_pipeline:1'));db.conn.close()

    def test_real_encrypted_git_publish_conflict_refresh_preserves_both_lessons(self):
        from scripts import production_db as storage
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp);bare=tmp/'remote.git'
            subprocess.run(['git','init','--bare','-q',str(bare)],check=True)
            a=database(tmp/'a.db');a.update_summary('1','第一堂摘要','test');a.mark_processed('1');a.conn.close()
            b=Database(str(tmp/'b.db'));b.upsert_course('20','高代','教师');b.insert_lecture('2','20','课次','2026-10-04')
            b.update_summary('2','第二堂摘要','test');b.mark_processed('2');b.conn.close()
            actual=storage.command;injected=False
            def git(args,**kwargs):
                nonlocal injected
                args=[str(bare) if x=='https://github.com/test/repo.git' else x for x in args]
                if args[:2]==['git','push'] and not injected:
                    injected=True;storage.publish(tmp/'b.db','20','2')
                return actual(args,**kwargs)
            with patch.dict(os.environ,{'GITHUB_REPOSITORY':'test/repo','DB_ENCRYPTION_KEY':'k'*32,'COURSE_IDS':'10,20'}), \
                 patch.object(storage,'command',side_effect=git):
                storage.publish(tmp/'a.db','10','1');storage.load_remote(tmp/'verified.db')
            db=Database(str(tmp/'verified.db'))
            self.assertEqual(db.get_lecture('1')['summary'],'第一堂摘要');self.assertEqual(db.get_lecture('2')['summary'],'第二堂摘要')
            db.conn.close();self.assertTrue(injected)

if __name__=='__main__':unittest.main()

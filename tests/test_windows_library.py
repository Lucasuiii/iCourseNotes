from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from windows_app import library


class LibraryTests(unittest.TestCase):
    def test_atomic_sync_and_offline_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'source.db'
            with closing(sqlite3.connect(source)) as c, c:
                c.executescript('''
                    create table courses(course_id text, title text);
                    create table all_courses(course_id text, term text, last_seen_at text);
                    create table meta(key text, value text);
                    create table lectures(course_id text, sub_id text, date text, sub_title text,
                      summary text, transcript text, summary_model text, emailed_at text, deleted_at text);
                    insert into courses values('1','Course');
                    insert into lectures values('1','2','2026-09-01','Lesson','Summary','Transcript','Qwen',null,null);
                ''')
            def load(dst):
                import shutil
                shutil.copyfile(source, dst)
                return 'revision'
            key = 'a' * 32
            with patch('scripts.production_db.load_remote', side_effect=load):
                self.assertEqual(library.sync(root, key)['lectures'], 1)
            self.assertEqual(library.list_remote(root, key)[0]['id'], 'data:2')
            self.assertEqual(library.read_remote(root, key, 'data:2')['summary'], 'Summary')
            self.assertEqual(library.note_payload(source, '1', '2')['course_title'], 'Course')
            with patch('scripts.production_db.load_remote', side_effect=RuntimeError('secret path')):
                with self.assertRaisesRegex(RuntimeError, 'existing offline notes'):
                    library.sync(root, key)
            self.assertEqual(library.read_remote(root, key, 'data:2')['summary'], 'Summary')
            with self.assertRaises(ValueError):
                library.read_remote(root, key, 'data:../../secret')


if __name__ == '__main__':
    unittest.main()

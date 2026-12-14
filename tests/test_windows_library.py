from contextlib import closing
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.local_history import note_cache
from scripts.local_history.storage import Store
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
                shutil.copyfile(source, dst)
                return 'revision'

            key = 'a' * 32
            cache = Store(root / 'notes-cache', key)
            cache.save('index.enc', {'lectures': [{'sub_id': '2'}]})
            cache.save('lecture-2.enc', {'summary': 'Legacy macOS snapshot'})
            self.assertEqual(note_cache.read_remote(cache, '2')['summary'], 'Legacy macOS snapshot')
            orphan = cache.root / ('a' * 32 + '-lecture-9.enc')
            orphan.write_bytes(b'incomplete')
            scratch = cache.root / 'sync-tmp'
            scratch.mkdir()
            (scratch / 'remote.db').write_bytes(b'interrupted download')
            with patch('scripts.production_db.load_remote', side_effect=load):
                self.assertEqual(library.sync(root, key)['lectures'], 1)
            self.assertFalse(orphan.exists())
            self.assertFalse(scratch.exists())
            self.assertFalse(cache.exists('lecture-2.enc'))
            generation = cache.read('index.enc')['generation']
            self.assertEqual(library.list_remote(root, key)[0]['id'], 'data:2')
            corpus = library.remote_summaries(root, key)
            self.assertEqual(corpus[0]['summary'], 'Summary')
            self.assertNotIn('transcript', corpus[0])
            self.assertEqual(library.read_remote(root, key, 'data:2')['summary'], 'Summary')
            self.assertEqual(library.note_payload(source, '1', '2')['course_title'], 'Course')
            with patch('scripts.production_db.load_remote', side_effect=RuntimeError('secret path')):
                with self.assertRaisesRegex(RuntimeError, 'existing offline notes'):
                    library.sync(root, key)
            self.assertEqual(library.read_remote(root, key, 'data:2')['summary'], 'Summary')
            with self.assertRaises(ValueError):
                library.read_remote(root, key, 'data:../../secret')

            with closing(sqlite3.connect(source)) as c, c:
                c.execute("update lectures set summary='New snapshot'")
            save = Store.save

            def interrupt(store, name, value):
                save(store, name, value)
                if name.endswith('-lecture-2.enc'):
                    self.assertEqual(library.read_remote(root, key, 'data:2')['summary'], 'Summary')
                    raise OSError('interrupted before index commit')

            with patch('scripts.production_db.load_remote', side_effect=load):
                with patch.object(Store, 'save', interrupt):
                    with self.assertRaisesRegex(RuntimeError, 'existing offline notes'):
                        library.sync(root, key)
                self.assertEqual(cache.read('index.enc')['generation'], generation)
                self.assertEqual(len(list(cache.root.glob('*-lecture-*.enc'))), 1)
                library.sync(root, key)

            self.assertEqual(library.read_remote(root, key, 'data:2')['summary'], 'New snapshot')
            self.assertFalse(cache.exists(generation + '-lecture-2.enc'))
            self.assertEqual(len(list(cache.root.glob('*-lecture-*.enc'))), 1)


if __name__ == '__main__':
    unittest.main()

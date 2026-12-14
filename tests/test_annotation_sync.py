"""Local-only replicas, a competing GitHub writer and web-compatible encrypted envelopes."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from scripts.local_history import annotation_sync as cloud, annotations as marks
from scripts.local_history.storage import Store


class Remote:
    def __init__(self):
        self.blob = None
        self.writes = 0

    def read(self):
        return self.writes or None, self.blob

    def write(self, sha, blob):
        if sha != (self.writes or None):
            return False
        self.writes += 1
        self.blob = blob
        return True


class AnnotationSyncTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.key = 'test-only-annotation-cloud-key-' + 'a'*20
        self.mac = Store(Path(tmp.name)/'mac', self.key)
        self.win = Store(Path(tmp.name)/'win', 'windows-local-key-' + 'b'*26)
        self.remote = Remote()
        self.payload = dict(lecture_key='702', quote='独立同分布', course_title='概率论', tag='没看懂')

    def test_share_only_published_titles_on_demand(self):
        import json
        from scripts.local_history import title_sync as titles
        row = dict(course_id='1', date='2026-12-11', title='第2节', sub_id='702')
        item = dict(row, topic='中心极限定理', private='excluded')
        self.mac.save('titles.enc', dict(schema=1, items={'702':item, 'archive-1':item, '703':item}))
        rows = [row]
        self.assertEqual(titles.sync(self.mac, self.key, self.remote, rows), 0)
        self.assertEqual(self.remote.writes, 0)
        self.assertEqual(titles.sync(self.mac, self.key, self.remote, rows, publish=True), 1)
        data = json.loads(titles.decrypt(self.remote.blob, self.key, aad=titles.PATH.encode()))
        self.assertEqual(data['items'], {'702': {k:item[k] for k in titles.FIELDS}})
        self.assertEqual(titles.sync(self.win, self.key, self.remote, rows), 1)
        shared = titles.read_titles(self.win, 'shared-titles.enc')
        self.assertEqual(titles.overlay(row, shared)['title'], item['topic'])
        self.assertEqual(titles.overlay(dict(row,title='新标题'), shared)['title'], '新标题')
        with self.assertRaises(ValueError):
            titles.sync(self.win, self.key+'x', self.remote, rows, publish=True)
        self.assertEqual(titles.read_titles(self.win, 'shared-titles.enc'), shared)
        self.assertEqual(self.remote.writes, 1)

    def test_round_trip_deletion_and_noop(self):
        item = marks.upsert_item(self.mac, self.payload)
        cloud.sync(self.mac, self.key, self.remote)
        self.assertTrue(self.remote.blob.startswith(b'ICSGCM01'))
        self.assertNotIn('概率论'.encode(), self.remote.blob)
        cloud.sync(self.win, self.key, self.remote)
        self.assertEqual(marks.list_active(self.win), [item])
        self.assertEqual(self.remote.writes, 1)
        marks.delete_item(self.win, item['id'])
        cloud.sync(self.win, self.key, self.remote)
        cloud.sync(self.mac, self.key, self.remote)
        self.assertEqual(marks.list_active(self.mac), [])
        self.assertEqual(self.remote.writes, 2)

    def test_retry_race_and_late_local_edit(self):
        marks.upsert_item(self.mac, self.payload)
        write = self.remote.write

        def race(sha, blob):
            if not sha:
                self.remote.write = write
                marks.upsert_item(self.win, self.payload)
                cloud.sync(self.win, self.key, self.remote)
                marks.upsert_item(self.mac, self.payload)
            return write(sha, blob)

        self.remote.write = race
        cloud.sync(self.mac, self.key, self.remote)
        self.assertEqual(len(marks.list_active(self.mac)), 3)
        self.assertEqual(len(cloud.decode(self.remote.blob, self.key)['items']), 3)

    def test_wrong_key_corruption_and_failed_write(self):
        marks.upsert_item(self.win, self.payload)
        cloud.sync(self.win, self.key, self.remote)
        marks.upsert_item(self.mac, self.payload)
        original = self.remote.blob
        for blob in (original, original[:-1], b'{}'):
            self.remote.blob = blob
            with self.assertRaises(ValueError):
                cloud.sync(self.mac, 'wrong' if blob == original else self.key, self.remote)
            self.assertEqual(len(marks.list_active(self.mac)), 1)
        self.remote.blob = original
        self.remote.write = Mock(return_value=False)
        with self.assertRaises(RuntimeError):
            cloud.sync(self.mac, self.key, self.remote)
        self.assertEqual(self.remote.write.call_count, 3)
        self.assertEqual(len(marks.list_active(self.mac)), 2)

    def test_fork_path_and_sha(self):
        with patch.object(cloud, '_token', return_value='fixture'):
            remote = cloud.GitHubSidecar('my-fork/notes')
        remote.session = Mock()
        remote.session.get.return_value.status_code = 404
        self.assertEqual(remote.read(), (None, None))
        remote.session.put.return_value.status_code = 409
        self.assertFalse(remote.write('a'*40, b'cipher'))
        args, kw = remote.session.put.call_args
        self.assertEqual(args[0], 'https://api.github.com/repos/my-fork/notes/contents/annotations/annotations.enc')
        self.assertEqual(kw['json']['branch'], 'data')
        self.assertEqual(kw['json']['sha'], 'a'*40)

    def test_equal_time_independent_of_device_order(self):
        a = marks.upsert_item(self.mac, self.payload)
        b = dict(a, note='新理解')
        left, right = ({'items': {r['id']:r}} for r in (a,b))
        self.assertEqual(marks.merge_documents(left,right), marks.merge_documents(right,left))

    def test_daily_publication_preserves_sibling_in_data_branch(self):
        from contextlib import closing
        import subprocess
        from src.data import sharder
        from src.data.database import Database

        root = self.mac.root.parent
        checkout = root/'checkout'
        checkout.mkdir()

        def git(*args):
            return subprocess.check_output(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                                            *args], cwd=checkout)

        git('init', '-q', '-b', 'data')
        sidecar = checkout / cloud.PATH
        sidecar.parent.mkdir()
        marks.upsert_item(self.mac, self.payload)
        blob = cloud.encode(marks.load_document(self.mac), self.key)
        sidecar.write_bytes(blob)
        git('add', 'annotations')
        git('commit', '-qm', 'Upload marks')
        db = Database(str(root/'fixture.db'))
        with closing(db.conn):
            db.upsert_course('31', 'Example', '')
            db.insert_lecture('702', '31', 'Lesson', '2026-12-11')
            db.update_summary('702', 'Old summary', 'fixture')
        sharder.shard_database(root/'fixture.db', checkout/'data', self.key)
        db = Database(str(root/'fixture.db'))
        with closing(db.conn):
            db.update_summary('702', 'Replacement summary', 'fixture')
        sharder.replace_shards(root/'fixture.db', checkout/'data', self.key)
        git('add', '-A', 'data')
        git('commit', '-qm', 'Daily update')
        self.assertEqual(git('show', 'HEAD:'+cloud.PATH), blob)
        self.assertEqual(sidecar.read_bytes(), blob)

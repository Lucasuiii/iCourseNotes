import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from scripts.local_history.storage import Store, file_hash
from src.pipeline import history_refresh as policy
from src.pipeline.qwen_plan import fingerprint
from test_history_refresh import historical, final_candidate
from recognition_fixtures import fixture


class LocalHistoryTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = Store(self.root/'private', 'k'*64)
        self.remote = self.root/'remote.db'
        db = historical(self.remote)
        self.targets = [policy.baseline_manifest(db.conn, {'course_id': '10', 'lecture_ids': [sid]}, 'a'*40)['targets'][0]
                        for sid in ('1', '2')]
        db.conn.close()
        self.manifest = {'schema': 1, 'targets': self.targets, 'backend': {'kind': 'mlx'},
                         'audio_acquisition': 'mp4',
                         'source': {'sha': 'b'*40}, 'run_id': '99', 'baseline_revision': 'a'*40,
                         'repository': 'owner/repository', 'model_path': '/unused'}
        self.store.save('manifest.enc', self.manifest)
        self.store.save_bytes('baseline.db.enc', self.remote.read_bytes())
        self.store.save('progress.enc', {'status': 'finished', 'lectures': {}})

    def candidate(self, target):
        tag = target['course_id']+'-'+target['sub_id']
        path = self.store.root/tag/'candidate.db'; path.parent.mkdir(mode=0o700)
        files = final_candidate(path, target)
        spec = json.loads(files['specification.json'])
        audio = self.store.root / tag / 'audio.raw'
        audio.write_bytes(b'\x00' * 32)
        spec['requested_audio_acquisition'] = self.manifest['audio_acquisition']
        spec['audio_seconds'] = 600
        spec['audio_diagnostics'] = {'decode_return_code': 0, 'stderr_complete': True,
                                     'pcm_sample_aligned': True, 'decode_error_counts': {}}
        spec['plan']['local_backend'] = self.manifest['backend']
        spec['plan']['audio_sha256'] = file_hash(audio)
        plan, results = fixture(); rows = [r for v in results for r in v['chunks']]
        with sqlite3.connect(path) as conn:
            raw = json.loads(conn.execute('SELECT value FROM meta WHERE key=?', ('qwen_pipeline:'+target['sub_id'],)).fetchone()[0])
            raw['plan_hash'] = fingerprint(spec['plan'])
            raw['audio_sha256'] = spec['plan']['audio_sha256']
            conn.execute('UPDATE meta SET value=? WHERE key=?', (json.dumps(raw), 'qwen_pipeline:'+target['sub_id']))
        self.store.save(tag+'.enc', {'spec': spec, 'review': json.loads(files['review.json']), 'rows': rows})
        progress = self.store.read('progress.enc'); progress['lectures'][tag] = {'status': 'complete'}
        self.store.save('progress.enc', progress)
        return path

"""Round-trip a Gemini-style drop of Markdown and figures through the real bridge."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image
from scripts.local_history.storage import Store


BRIDGE = Path(__file__).resolve().parents[1]/'app_bridge.py'


class ExternalSummaryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        spec = importlib.util.spec_from_file_location('external_summary_bridge', BRIDGE)
        self.bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.bridge)
        self.bridge.WORK = root/'work'
        self.bridge.OUTPUTS = root/'outputs'
        self.bridge.STATE = self.bridge.WORK/'local-app'
        password = 'synthetic-fixture-key-'*3
        self.bridge.store = lambda path: Store(path, password)
        name = 'local-latest-15-123-2026-12-05-000000'
        self.control = self.bridge.WORK/name
        self.output = self.bridge.OUTPUTS/name
        self.control.mkdir(parents=True)
        self.output.mkdir(parents=True)
        self.selection = {'course_id': '15', 'sub_id': '123', 'transcript_only': True,
                          'course_title': '模拟课程', 'date': '2026-12-05', 'title': '第2-3节'}
        self.bridge.write_json(self.control/'selection.json', self.selection)
        self.bridge.write_json(self.control/'execution-status.json', {'status': 'transcript_ready'})
        (self.output/'transcript.md').write_text('## 00:00:01–00:00:04\n老师的例题')
        self.markdown = self.output/'summary.md'
        self.ready = self.output/'summary.ready'

    def call(self, command, **kwargs):
        result = io.StringIO()
        with contextlib.redirect_stdout(result), patch.object(sys, 'path', [str(BRIDGE.parent), *sys.path]):
            command(SimpleNamespace(**kwargs))
        return json.loads(result.getvalue())

    def deliver(self, ready=True):
        return self.call(self.bridge.cmd_import_external_summary, control=str(self.control), ready=ready)

    def test_ready_marker_imports_figures_and_keeps_same_lecture_identity(self):
        official = self.bridge.notes_store()
        published = dict(self.selection, source='data', summary='官方旧笔记')
        official.save('index.enc', {'lectures': [published], 'course_terms': {'15': '2026-20271'}})
        official.save('lecture-123.enc', published)
        (self.output/'figures').mkdir()
        Image.new('RGB', (32, 32), 'white').save(self.output/'figures/board.png')
        self.markdown.write_text(r'### 条件概率 $P(A\mid B)$'+'\n\n![作业板书](figures/board.png)')
        self.assertEqual(self.bridge.external_summary_inbox(), [])
        self.assertFalse(self.deliver()['changed'])
        self.ready.touch()
        self.assertEqual(self.bridge.external_summary_inbox()[0]['control'], str(self.control))
        self.assertTrue(self.deliver()['changed'])
        self.assertFalse(self.ready.exists())
        listed = self.call(self.bridge.cmd_notes_list)['lectures']
        self.assertEqual({row['source'] for row in listed}, {'data', 'external'})
        note = self.call(self.bridge.cmd_note, sub_id='123', external=True, control=None)['note']
        self.assertEqual((note['course_id'], note['date'], note['term']), ('15', '2026-12-05', '2026-20271'))
        self.assertIn('#icourse-figure-', note['summary'])
        self.assertEqual(note['figures']['figures'][0]['mime'], 'image/jpeg')
        self.assertIn('老师的例题', note['transcript'])
        corpus = self.call(self.bridge.cmd_notes_search_corpus)
        self.assertEqual({row['id'] for row in corpus['entries']}, {'d123', 'g123'})
        self.assertEqual(official.read('lecture-123.enc')['summary'], '官方旧笔记')

    def test_redelivery_keeps_previous_version_and_stays_idempotent(self):
        self.markdown.write_text('初版')
        self.assertTrue(self.deliver(ready=False)['changed'])
        self.assertFalse(self.deliver(ready=False)['changed'])
        storage = self.bridge.external_summary_store()
        old = self.bridge.external_summary_index(storage)['123']['artifact']
        self.markdown.write_text('修订稿')
        self.ready.touch()
        self.assertTrue(self.deliver()['changed'])
        self.assertEqual(storage.read(old)['summary'], '初版')
        self.assertEqual(self.call(self.bridge.cmd_note, sub_id='123', external=True, control=None)['note']['summary'], '修订稿')

    def test_relative_image_cannot_read_outside_the_lecture_folder(self):
        self.markdown.write_text('![图](figures/../../elsewhere.png)')
        self.ready.touch()
        with self.assertRaises(self.bridge.Refused):
            self.deliver()
        self.assertTrue(self.ready.exists())
        self.assertEqual(self.bridge.external_summary_index(self.bridge.external_summary_store()), {})

"""Regression tests for full data-branch key rotation including sidecars."""
from pathlib import Path
import tempfile
import unittest

import yaml

from scripts import rotate_sidecars
from scripts.local_history import annotation_sync, annotations, title_sync
from src.data.crypto_box import decrypt, encrypt


class RotateSidecarsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.old_key = 'old-rotation-test-key-' + 'a' * 20
        self.new_key = 'new-rotation-test-key-' + 'b' * 20

    def test_rotates_annotations_and_titles_preserving_aad_and_content(self):
        src = self.root / 'current'
        dst = self.root / 'rotated'
        (src / 'annotations').mkdir(parents=True)
        (src / 'metadata').mkdir(parents=True)

        ann_doc = {
            'schema': 1,
            'updated_at': 123.0,
            'items': {
                'ann_1': {
                    'id': 'ann_1',
                    'lecture_key': '702',
                    'kind': 'highlight',
                    'quote': '独立同分布',
                    'note': '大数定律前提',
                    'created_at': 100.0,
                    'updated_at': 123.0,
                    'deleted_at': None,
                }
            },
        }
        titles_doc = {
            'schema': 1,
            'items': {
                '702': {
                    'course_id': '1',
                    'date': '2026-12-11',
                    'title': '第2节',
                    'topic': '中心极限定理',
                }
            },
        }

        ann_blob = annotation_sync.encode(ann_doc, self.old_key)
        titles_blob = encrypt(
            __import__('json').dumps(titles_doc, ensure_ascii=False).encode('utf-8'),
            self.old_key,
            aad=title_sync.PATH.encode('utf-8'),
        )
        (src / annotation_sync.PATH).write_bytes(ann_blob)
        (src / title_sync.PATH).write_bytes(titles_blob)

        self.assertEqual(
            rotate_sidecars.verify_sidecars(src, self.old_key),
            [annotation_sync.PATH, title_sync.PATH],
        )
        rotated = rotate_sidecars.rotate_sidecars(src, dst, current_key=self.old_key, new_key=self.new_key)
        self.assertEqual(rotated, [annotation_sync.PATH, title_sync.PATH])

        new_ann_blob = (dst / annotation_sync.PATH).read_bytes()
        new_titles_blob = (dst / title_sync.PATH).read_bytes()

        self.assertEqual(annotation_sync.decode(new_ann_blob, self.new_key), ann_doc)
        plain_titles = decrypt(new_titles_blob, self.new_key, aad=title_sync.PATH.encode('utf-8'), require_authenticated=True)
        self.assertEqual(__import__('json').loads(plain_titles), titles_doc)

        with self.assertRaises(ValueError):
            annotation_sync.decode(new_ann_blob, self.old_key)
        with self.assertRaises(ValueError):
            decrypt(new_titles_blob, self.old_key, aad=title_sync.PATH.encode('utf-8'), require_authenticated=True)
        with self.assertRaises(ValueError):
            decrypt(new_ann_blob, self.new_key, aad=b'', require_authenticated=True)

    def test_rotation_rejects_corrupted_or_wrong_key_without_writing_output(self):
        src = self.root / 'current'
        dst = self.root / 'rotated'
        (src / 'annotations').mkdir(parents=True)
        (src / 'metadata').mkdir(parents=True)

        (src / annotation_sync.PATH).write_bytes(
            annotation_sync.encode({'schema': 1, 'updated_at': 1.0, 'items': {}}, self.old_key)
        )
        (src / title_sync.PATH).write_bytes(b'ICSGCM01corrupted-ciphertext')

        with self.assertRaises(ValueError):
            rotate_sidecars.rotate_sidecars(src, dst, current_key=self.old_key, new_key=self.new_key)
        self.assertFalse((dst / title_sync.PATH).exists())

        with self.assertRaises(ValueError):
            rotate_sidecars.verify_sidecars(src, 'wrong-key-' + 'c' * 30)

    def test_missing_sidecars_are_optional(self):
        src = self.root / 'empty-current'
        dst = self.root / 'empty-rotated'
        src.mkdir()
        self.assertEqual(rotate_sidecars.verify_sidecars(src, self.old_key), [])
        self.assertEqual(rotate_sidecars.rotate_sidecars(src, dst, current_key=self.old_key, new_key=self.new_key), [])

    def test_rotate_workflow_includes_sidecars_and_atomic_publish(self):
        wf_path = Path(__file__).resolve().parents[1] / '.github/workflows/rotate-db-key.yml'
        text = wf_path.read_text(encoding='utf-8')
        parsed = yaml.safe_load(text)
        steps = parsed['jobs']['rotate']['steps']
        runs = '\n'.join(step.get('run', '') for step in steps)
        self.assertIn('annotations/annotations.enc', runs)
        self.assertIn('metadata/titles.enc', runs)
        self.assertIn('scripts/rotate_sidecars.py verify-current', runs)
        self.assertIn('scripts/rotate_sidecars.py rotate', runs)
        publish_run = steps[-1]['run']
        self.assertIn('git -C "$deploy_dir" commit', publish_run)
        self.assertIn('git -C "$deploy_dir" add "$sidecar"', publish_run)


if __name__ == '__main__':
    unittest.main()

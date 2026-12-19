"""Offline workbench acceptance with synthetic notes and an actual two-page PDF."""
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from windows_app.ai_services import profiles, routes, task_service
from windows_app.materials import Materials, destination, page_numbers, reference
from windows_app.settings import ClientError


class WorkbenchTests(unittest.TestCase):
    def test_local_service_and_independent_handout(self):
        local = dict(kind='codex', model='model-a', effort='high', id='a', name='local',
                     base='https://unused.invalid', key='discard', maxTokens=8192)
        second = dict(local, kind='deepseek', id='b', base='https://api.deepseek.com/v1', key='fixture')
        data = profiles(dict(primary='a', services=[local, second], tasks={'handout': dict(service='b')}), {})
        self.assertFalse(routes(data)['summary']['key'])
        self.assertFalse(routes(data)['summary']['base'])
        self.assertNotIn('handout', routes(data))
        self.assertEqual(task_service(data, 'handout')['id'], 'b')
        self.assertNotIn('fixture', json.dumps(destination(task_service(data, 'handout'))))
        with self.assertRaises(ClientError):
            profiles(dict(primary='a', services=[dict(local, effort='invalid')]), {})

    def test_ranges(self):
        self.assertEqual(page_numbers('2-4, 3，7'), [2, 3, 4, 7])
        for text in ['1-25', '4-2', '0', '3x', '1-24,26']:
            with self.assertRaises(ClientError):
                page_numbers(text)

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt desktop required')
    def test_pdf_to_reversible_edition(self):
        from PySide6.QtWidgets import QApplication
        from PySide6.QtGui import QPainter, QPdfWriter
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'sample.pdf'
            writer = QPdfWriter(str(path))
            painter = QPainter(writer)
            painter.drawText(500, 500, 'first')
            writer.newPage()
            painter.drawText(500, 500, 'second')
            painter.end()
            del painter, writer
            library = Materials(Path(tmp), 'x'*64)
            ref = reference(path)
            library.save('7', [ref])
            service = dict(id='a', kind='codex', base='', model='model-a')
            note = dict(id='data:7', course_id='7', date='2026-10-10', summary='## Formula\nbase',
                        figures={'figures': []})
            controller = SimpleNamespace(read_note=lambda nid: note,
                work=SimpleNamespace(load=lambda: dict(ai=dict(primary='a', services=[service]))))
            plan = dict(api=destination(service), course='7', file=ref, textOnly=True, instructions='', numbers=[])
            def reply(text):
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])
            block = json.dumps([dict(after=1, pages=[1], body='extra')])
            with patch('windows_app.materials.Client.create', side_effect=[reply('[2]'), reply(block), reply(block)]) as call:
                library.generate(controller, note['id'], plan)
                self.assertIn('second', call.call_args.kwargs['messages'][0]['content'])
                self.assertNotIn('first', call.call_args.kwargs['messages'][0]['content'])
                self.assertIn('第 2 页', library.display(note)['summary'])
                self.assertNotIn('extra', note['summary'])
                self.assertNotIn('extra', library.display(dict(note, summary='changed'))['summary'])
                library.generate(controller, note['id'], dict(plan, numbers=[1], textOnly=False))
                self.assertIn('image_url', call.call_args.kwargs['messages'][0]['content'][-1])
                library.restore(note['id'])
                self.assertEqual(library.display(note), note)
                path.write_bytes(b'changed')
                with self.assertRaises(ClientError):
                    library.generate(controller, note['id'], plan)
                self.assertEqual(call.call_count, 3)
            app.processEvents()

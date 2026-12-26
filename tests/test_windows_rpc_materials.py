import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from windows_app import materials, rpc
from windows_app.settings import ClientError

if __package__:
    from .windows_rpc_support import FakeController, RpcTestCase
else:
    from windows_rpc_support import FakeController, RpcTestCase


class MaterialsRpcTests(RpcTestCase):
    def test_materials_render_page_graceful_error_without_backends(self):
        with patch.dict(sys.modules, {'pypdfium2': None}):
            with self.assertRaises(ClientError) as ctx:
                materials.render_page('/nonexistent.pdf', 1)
            self.assertIn('pypdfium2', str(ctx.exception))

    def test_materials_add_computes_real_digest_and_enriches_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / 'handout.pdf'
            pdf_path.write_bytes(b'%PDF-1.4\n%%EOF\n')
            refs_db: dict[str, list[dict]] = {}

            class MatController(FakeController):
                def __init__(self, ws):
                    super().__init__(ws)
                    self.materials = types.SimpleNamespace(
                        references=lambda: {k: list(v) for k, v in refs_db.items()},
                        save=lambda course, files: refs_db.__setitem__(course, list(files)),
                        generate=lambda *_a: None,
                        restore=lambda *_a: None,
                    )

            server = rpc.RpcServer(MatController, Path(tmp), max_workers=1)
            try:
                added = server.dispatch({
                    'jsonrpc': '2.0', 'id': 1, 'method': 'materials.add',
                    'params': {'course': '101', 'path': str(pdf_path)},
                })['result']
                self.assertTrue(added['added'])
                item = added['references']['101'][0]
                self.assertEqual(item['name'], 'handout.pdf')
                self.assertEqual(item['status'], 'ok')
                self.assertEqual(len(item['digest']), 64)

                # Mutate file on disk -> status reports changed.
                pdf_path.write_bytes(b'%PDF-1.4\n%modified\n%%EOF\n')
                listed = server.dispatch({'jsonrpc': '2.0', 'id': 2, 'method': 'materials.references'})['result']
                self.assertEqual(listed['101'][0]['status'], 'changed')

                # Remove file -> status reports missing.
                pdf_path.unlink()
                listed2 = server.dispatch({'jsonrpc': '2.0', 'id': 3, 'method': 'materials.references'})['result']
                self.assertEqual(listed2['101'][0]['status'], 'missing')
            finally:
                server.close()

    def test_materials_generate_page_range_and_numbers_validation(self):
        with self.assertRaisesRegex(ClientError, '最多 24 页'):
            materials.page_numbers('1-20, 21-25, bad')

        with tempfile.TemporaryDirectory() as tmp:
            server = self._make_server(tmp)
            self.addCleanup(server.close)
            calls = server.controller().calls

            def generate(**plan):
                return server.dispatch({
                    'jsonrpc': '2.0', 'id': 1, 'method': 'materials.generate',
                    'params': {'note_id': 'n1', 'plan': plan},
                })

            self.assertIn('result', generate(page_range='1-3，2–4, 7'))
            self.assertEqual(calls[-1], ('materials.generate', 'n1', {'numbers': [1, 2, 3, 4, 7]}))
            for plan in ({'numbers': []}, {'numbers': [1, 3, 5]}, {'course': '101'}):
                self.assertIn('result', generate(**plan))
                self.assertEqual(calls[-1][2], plan)

            calls.clear()
            invalid = [{'page_range': v} for v in ('', '   ', None, 123, [1], 'abc', '0', '5-2', '1-20,21-25')]
            invalid += [{'numbers': v} for v in ('1-2', None, [True], [False], [0], [-1], ['1'], [1.5], list(range(1, 26)))]
            invalid += [{'page_range': '1-2', 'numbers': v} for v in ([], [1, 2])]
            for plan in invalid:
                with self.subTest(plan=plan):
                    self.assertEqual(generate(**plan)['error']['code'], rpc.APP_ERROR)
            self.assertEqual(calls, [])

    def test_materials_add_to_generate_end_to_end(self):
        """Exercise real Materials.generate reference/digest/model checks with enriched UI refs."""
        from windows_app.materials import Materials, destination

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf_path = root / 'lecture.pdf'
            pdf_path.write_bytes(b'%PDF-1.4\n%%EOF\n')

            class PlainStore:
                def __init__(self, store_root, _key):
                    self.root = Path(store_root)
                    self.root.mkdir(parents=True, exist_ok=True)
                    self._data: dict[str, dict] = {}

                def exists(self, name):
                    return (self.root / name).is_file()

                def read(self, name):
                    return json.loads((self.root / name).read_text(encoding='utf-8'))

                def save(self, name, payload):
                    (self.root / name).write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')

            service = {
                'id': 'srv1',
                'kind': 'openai',
                'base': 'https://api.example.com/v1',
                'model': 'm1',
                'effort': 'medium',
                'maxTokens': 4096,
                'key': 'sk-test',
            }
            base_note = {
                'id': 'local:10',
                'course_id': '101',
                'sub_id': 'sub-10',
                'title': '图论基础',
                'date': '2026-12-22',
                'summary': '# Original',
                'transcript': 'hello',
                'figures': {'figures': []},
                'summary_model': 'm0',
                'status': 'awaiting_content_review',
                'publishable': True,
            }

            class RealMatController(FakeController):
                def __init__(self, ws):
                    super().__init__(ws)
                    with patch('windows_app.materials.Store', PlainStore):
                        self.materials = Materials(ws, 'k' * 64)
                    self.work = types.SimpleNamespace(load=lambda: {
                        'ai': {'primary': 'srv1', 'services': [service], 'tasks': {'handout': {'service': 'srv1'}}}
                    })

                def read_note(self, note_id):
                    return dict(base_note, id=note_id)

                def display_note(self, note_id):
                    return self.materials.display(self.read_note(note_id))

            def fake_supplement(note, plan, _files, _turn):
                from src.ai.handouts import identity
                return dict(
                    identity(note),
                    summary='# Supplemented',
                    summary_model=plan['model'],
                    citations=plan['pages'],
                )

            server = rpc.RpcServer(RealMatController, root, max_workers=1)
            try:
                added = server.dispatch({
                    'jsonrpc': '2.0', 'id': 1, 'method': 'materials.add',
                    'params': {'course': '101', 'path': str(pdf_path)},
                })['result']
                enriched_ref = added['references']['101'][0]
                self.assertIn('name', enriched_ref)
                self.assertIn('status', enriched_ref)

                # Pass enriched UI reference straight back into materials.generate.
                plan = {
                    'course': '101',
                    'file': enriched_ref,
                    'numbers': [1],
                    'textOnly': True,
                    'api': destination(service),
                }
                with patch('windows_app.materials.extract', return_value=([{'id': enriched_ref['id'], 'number': 1, 'digest': enriched_ref['digest']}], {'page-1.txt': b'text'})), \
                     patch('windows_app.materials.supplement', side_effect=fake_supplement):
                    gen = server.dispatch({
                        'jsonrpc': '2.0', 'id': 2, 'method': 'materials.generate',
                        'params': {'note_id': 'local:10', 'plan': plan},
                    })
                self.assertIn('result', gen, f'Expected success, got: {gen}')
                self.assertTrue(gen['result']['note']['handout_edition'])
                self.assertEqual(gen['result']['note']['summary'], '# Supplemented')

                # Restore original note.
                restored = server.dispatch({
                    'jsonrpc': '2.0', 'id': 3, 'method': 'materials.restore',
                    'params': {'note_id': 'local:10'},
                })['result']['note']
                self.assertFalse(restored.get('handout_edition', False))
                self.assertEqual(restored['summary'], '# Original')
            finally:
                server.close()

    def test_materials_generate_uses_handout_task_model_override(self):
        """Verify plan.api built with tasks.handout.model override passes real Materials.generate."""
        from windows_app import ai_services
        from windows_app.materials import Materials, destination

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf_path = root / 'slides.pdf'
            pdf_path.write_bytes(b'%PDF-1.4\n%%EOF\n')

            class PlainStore:
                def __init__(self, store_root, _key):
                    self.root = Path(store_root)
                    self.root.mkdir(parents=True, exist_ok=True)
                def exists(self, name):
                    return (self.root / name).is_file()
                def read(self, name):
                    return json.loads((self.root / name).read_text(encoding='utf-8'))
                def save(self, name, payload):
                    (self.root / name).write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')

            ai_cfg = {
                'primary': 'srv1',
                'services': [{
                    'id': 'srv1',
                    'name': 'DeepSeek',
                    'kind': 'deepseek',
                    'base': 'https://api.deepseek.com/v1',
                    'model': 'deepseek-reasoner',
                    'effort': 'high',
                    'maxTokens': 8192,
                    'key': 'sk-test',
                }],
                'tasks': {'handout': {'service': 'srv1', 'model': 'deepseek-chat'}},
            }
            base_note = {
                'id': 'local:22',
                'course_id': '101',
                'sub_id': 'sub-22',
                'title': '图论',
                'date': '2026-12-22',
                'summary': '# Orig',
                'transcript': 'text',
                'figures': {'figures': []},
                'summary_model': 'm0',
                'status': 'awaiting_content_review',
                'publishable': True,
            }

            class OverrideController(FakeController):
                def __init__(self, ws):
                    super().__init__(ws)
                    with patch('windows_app.materials.Store', PlainStore):
                        self.materials = Materials(ws, 'k' * 64)
                    self.work = types.SimpleNamespace(load=lambda: {'ai': ai_cfg})
                def read_note(self, note_id):
                    return dict(base_note, id=note_id)
                def display_note(self, note_id):
                    return self.materials.display(self.read_note(note_id))

            used_models = []
            def fake_supplement(note, plan, _files, _turn):
                from src.ai.handouts import identity
                used_models.append(plan['model'])
                return dict(identity(note), summary='# With Override', summary_model=plan['model'], citations=plan['pages'])

            server = rpc.RpcServer(OverrideController, root, max_workers=1)
            try:
                added = server.dispatch({
                    'jsonrpc': '2.0', 'id': 1, 'method': 'materials.add',
                    'params': {'course': '101', 'path': str(pdf_path)},
                })['result']
                ref = added['references']['101'][0]
                # Same shape produced by frontend resolveHandoutDestination(ai).
                handout_api = {
                    'id': 'srv1',
                    'kind': 'deepseek',
                    'base': 'https://api.deepseek.com/v1',
                    'model': 'deepseek-chat',
                    'effort': 'high',
                }
                self.assertEqual(handout_api, destination(ai_services.task_service(ai_cfg, 'handout')))
                with patch('windows_app.materials.extract', return_value=([{'id': ref['id'], 'number': 1, 'digest': ref['digest']}], {'page-1.txt': b't'})), \
                     patch('windows_app.materials.supplement', side_effect=fake_supplement):
                    gen = server.dispatch({
                        'jsonrpc': '2.0', 'id': 2, 'method': 'materials.generate',
                        'params': {'note_id': 'local:22', 'plan': {'course': '101', 'file': ref, 'numbers': [1], 'textOnly': True, 'api': handout_api}},
                    })
                self.assertIn('result', gen, f'Expected success, got: {gen}')
                self.assertEqual(used_models, ['deepseek-chat'])
                self.assertEqual(gen['result']['note']['summary_model'], 'deepseek-chat')
            finally:
                server.close()

    def test_materials_generate_does_not_hold_materials_lock(self):
        import threading

        with tempfile.TemporaryDirectory() as tmp:
            entered = threading.Event()
            release = threading.Event()

            class ConcurrentMaterialsController(FakeController):
                def __init__(self, ws):
                    super().__init__(ws)
                    self.materials = types.SimpleNamespace(
                        generate=self._gen,
                        references=lambda: {'101': []},
                    )

                def _gen(self, _ctrl, _note_id, _plan):
                    entered.set()
                    release.wait(timeout=3)

                def display_note(self, note_id):
                    return {'id': note_id, 'title': 'ok', 'course_id': '101', 'date': '2026-12-24'}

            server = rpc.RpcServer(ConcurrentMaterialsController, Path(tmp), max_workers=2)
            try:
                gen_result = {}

                def run_gen():
                    gen_result['res'] = server.dispatch({
                        'jsonrpc': '2.0',
                        'id': 1,
                        'method': 'materials.generate',
                        'params': {'note_id': 'local:1', 'plan': {}},
                    })

                t = threading.Thread(target=run_gen)
                t.start()
                self.assertTrue(entered.wait(timeout=2))

                # Concurrent materials.references must return immediately without waiting for LLM generation.
                refs_res = server.dispatch({'jsonrpc': '2.0', 'id': 2, 'method': 'materials.references'})
                self.assertEqual(refs_res['result'], {'101': []})

                release.set()
                t.join(timeout=2)
                self.assertTrue(gen_result['res']['result']['ok'])
            finally:
                release.set()
                server.close()


if __name__ == '__main__':
    unittest.main()

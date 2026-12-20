import base64
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
import bridge_handouts as h
from src.ai import handouts
from scripts.local_history.storage import Store


class HandoutTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.b = SimpleNamespace(WORK=self.root, STATE=self.root, require_repository=lambda p: None,
                                 store=lambda p: Store(p, 'x'*64), out=lambda v: None)
        self.note = dict(course_id='42', sub_id='123', date='2026-12-04', summary_model='base',
                         summary='### 作业\n\nP12\n\n### 公式\n\n$X$\n\n### 结论\n\n原文',
                         figures={'figures': [{'id': 'abcd'}]})
        self.plan = dict(course='42', model='gemini-4-hydrogen-medium', instructions='', pages=[
            dict(number=n, digest='a'*64, id='12345678-1234-1234-1234-123456789abc', text=False,
                 data=base64.b64encode(b'image').decode()) for n in [125, 127]])
        self.block = dict(after=2, pages=[1, 2], body='**推导**\n\n$$X+1$$')
        self.args = SimpleNamespace(action='generate', control=None, sub_id='123', external=False)
        self.store = self.b.store(self.root/'note-editions')

    def test_deepseek_effort_uses_bundled_adapter(self):
        from agy_worker import adapter_kinds
        service = dict(id='deepseek', kind='deepseek', base='https://api.deepseek.com/v1', model='deepseek-flash')
        self.assertFalse(adapter_kinds(json.dumps(dict(summary=service))))
        service['effort'] = 'low'
        self.assertEqual(adapter_kinds(json.dumps(dict(summary=service))), {'deepseek'})
        self.b.handout_api = dict(service, key='fixture', maxTokens=8192)
        plan = dict(self.plan, model=service['model'], api=service)
        reply = dict(choices=[dict(message=dict(content='ok'), finish_reason='stop')])
        with patch('agy_worker.prepare_routes') as prepare, patch('src.ai.desktop_api.request', return_value=reply) as request:
            h._api_turn(self.b, plan, 'test', {}, 30)
            prepare.assert_called_once()
            self.assertEqual(request.call_args.kwargs['body']['reasoning_effort'], 'low')
            self.b.handout_api['effort'] = 'off'
            with self.assertRaises(h.Refused):
                h._api_turn(self.b, plan, 'test', {}, 30)
            request.assert_called_once()

    def test_deepseek_page_search_and_supplement_respect_output_budget(self):
        api = dict(id='deepseek', kind='deepseek', base='https://api.deepseek.com/v1', model='deepseek-flash')
        self.b.handout_api = dict(api, key='fixture-only', maxTokens=16384)
        plan = dict(self.plan, model=api['model'], api=api)
        reply = dict(choices=[dict(message=dict(content='[1]'), finish_reason='stop')])
        with patch('src.ai.desktop_api.request', return_value=reply) as request, patch('agy_worker.prepare_routes'):
            h._api_turn(self.b, plan, 'test', None, 30)
            body = request.call_args.kwargs['body']
            self.assertEqual(body['thinking']['type'], 'disabled')
            self.assertEqual(body['max_tokens'], 2048)
            self.b.handout_api['effort'] = api['effort'] = 'high'
            h._api_turn(self.b, plan, 'test', None, 30)
            body = request.call_args.kwargs['body']
            self.assertEqual(body['thinking']['type'], 'enabled')
            self.assertEqual(body['max_tokens'], 16384)
            request.return_value = dict(choices=[dict(finish_reason='length')])
            with self.assertRaisesRegex(h.Refused, '自动找页.*上限'):
                h._api_turn(self.b, plan, 'test', None, 30)
            request.side_effect = RuntimeError('HTTP 400')
            with self.assertRaisesRegex(h.Refused, '生成补充.*400.*图片'):
                h._api_turn(self.b, plan, 'test', {'page-1.jpg': b'jpg'}, 30)
            request.side_effect = RuntimeError('fixture-only')
            with self.assertRaises(h.Refused) as failure:
                h._api_turn(self.b, plan, 'test', None, 30)
            self.assertNotIn('fixture-only', str(failure.exception))

    def test_api_override_and_approved_destination(self):
        api = dict(id='demo', kind='anthropic', base='https://example.org/v1', model='default')
        self.b.handout_api = dict(api, key='fixture-only', maxTokens=4096)
        plan = dict(self.plan, model='course/custom', api=api)
        reply = dict(content=[dict(type='text', text=json.dumps([self.block]))], stop_reason='end_turn')
        with patch('src.ai.desktop_api.request', return_value=reply) as request:
            edition = h.generate(self.b, self.note, plan)
            self.assertIn('anthropic/course/custom', edition['summary_model'])
            body = request.call_args.kwargs['body']
            self.assertEqual(body['model'], 'course/custom')
            self.assertEqual(sum(part['type']=='image' for part in body['messages'][0]['content']), 2)
            self.b.handout_api['base'] = 'https://changed.invalid'
            with self.assertRaises(h.Refused):
                h.generate(self.b, self.note, plan)
            self.assertEqual(request.call_count, 1)

    def test_find_then_polish(self):
        plan = dict(self.plan, pages=[], search=dict(scope='a'*64, sources=[dict(id=self.plan['pages'][0]['id'])]))
        candidates = [dict(id=p['id'], number=p['number'], text='讲义摘录') for p in self.plan['pages']]
        with patch.object(h, '_pages', side_effect=[candidates, self.plan['pages']]) as extract, \
                patch.object(h, '_turn', side_effect=['[2,1,2]', json.dumps([self.block])]) as turn:
            edition = h.generate(self.b, self.note, plan)
            self.assertIn('125、127', edition['summary'])
            self.assertEqual([x['number'] for x in extract.call_args.args[1]], [127, 125])
            self.assertIsNone(turn.call_args_list[0].args[3])
            self.assertEqual(set(turn.call_args.args[3]), {'page-1.jpg', 'page-2.jpg'})
        for reply in ('[]', '[true]', '[0]', '[3]', 'bad'):
            with patch.object(h, '_pages', return_value=candidates) as extract, \
                    patch.object(h, '_turn', return_value=reply) as turn:
                with self.assertRaises(h.Refused):
                    h.generate(self.b, self.note, plan)
                self.assertEqual(turn.call_count, 1)
                self.assertEqual(extract.call_count, 1)

    def test_long_index_preserves_real_page_and_rejects_empty_match(self):
        pages = [dict(id=str(i//100), number=i+20, text='通用页眉 ' * 110) for i in range(450)]
        pages[319]['text'] += '紧致算子谱定理'
        note = dict(self.note, summary='### 紧致算子谱定理\n' + '泛函分析' * 6000)
        stats = []

        def select(prompt, files, timeout):
            self.assertLess(len(prompt), 30000)
            self.assertEqual(stats, [(450, 64, len(prompt))])
            index = prompt.split('索引：\n')[-1].splitlines()
            matched = [int(line.split()[0]) for line in index if '谱定理' in line]
            self.assertEqual(len(matched), 1)
            return json.dumps(matched)

        result = handouts.select_pages(note, pages, select, on_index=lambda *args: stats.append(args))
        self.assertEqual(result, [dict(id='3', number=339)])
        with self.assertRaisesRegex(handouts.InvalidHandout, '64 个候选页'):
            handouts.select_pages(note, pages, lambda *_: '[]')
        with self.assertRaisesRegex(handouts.InvalidHandout, '找页结果无效'):
            handouts.select_pages(note, pages, lambda *_: '[65]')

    def test_exhaustive_search_covers_every_page_and_retains_late_matches(self):
        self.b.interactive_handout = True
        pages = [dict(id='private-id', number=i + 1, text='slide-' + str(i)) for i in range(130)]
        plan = dict(self.plan, search=dict(exhaustive=True))
        replies = ['[]', json.dumps(list(range(1, 25))), '[2]']
        with patch('sys.stderr', io.StringIO()) as output, \
                patch.object(h, '_pages', side_effect=[pages, []]) as extract, \
                patch.object(h, '_turn', side_effect=replies) as calls:
            h.suggest(self.b, self.note, plan)
            picked = extract.call_args.args[1]
            self.assertEqual(len(picked), 24)
            self.assertEqual([p['number'] for p in picked[:2]], [65, 130])
            self.assertEqual(calls.call_count, 3)
            prompts = [call.args[2] for call in calls.call_args_list]
            self.assertNotIn('private-id', ''.join(prompts))
            self.assertEqual(sum(prompt.count('slide-') for prompt in prompts), 130)
            self.assertIn('"batch": 3, "batches": 3', output.getvalue())
        with self.assertRaises(handouts.InvalidHandout):
            handouts.select_pages(self.note, pages, lambda *_: json.dumps(list(range(1, 26))),
                                  exhaustive=True, limit=24)

    def test_progress_contains_counts_only(self):
        self.b.interactive_handout = True
        plan = dict(self.plan, pages=[], search=dict(scope='a'*64, sources=[dict(id=self.plan['pages'][0]['id'])]))
        candidates = [dict(id=p['id'], number=p['number'], text='private sample') for p in self.plan['pages']]
        with patch('sys.stderr', io.StringIO()) as output, \
                patch.object(h, '_pages', side_effect=[candidates, self.plan['pages']]), \
                patch.object(h, '_turn', side_effect=['[1,2]', json.dumps([self.block])]):
            h.generate(self.b, self.note, plan)
            self.assertNotIn('private', output.getvalue())
            events = [json.loads(line.removeprefix('ICN_HANDOUT ')) for line in output.getvalue().splitlines()]
            self.assertEqual([e['stage'] for e in events], ['extracting', 'matching', 'reading', 'generating', 'validating'])
            self.assertEqual(events[1]['total'], 2)

    def test_supplements_are_additive_and_reversible(self):
        with patch.object(h, 'read_base', return_value=self.note), patch.object(h, '_provider') as cli:
            cli.return_value._run_agy_turn.return_value = (json.dumps([self.block]), self.plan['model'], {},
                                                            {'page-1.jpg', 'page-2.jpg'})
            for _ in range(2):
                with patch('sys.stdin', io.StringIO(json.dumps(self.plan))):
                    h.cmd_handout(self.b, self.args)
                effective = h.bridge_notes.note_with_local_edition(self.note, self.store.read(h.INDEX)['notes'])
                self.assertEqual(effective['summary'].count('handout-supplement'), 1)
                self.assertIn('125、127', effective['summary'])
                self.assertIn('</div>\n\n### 结论', effective['summary'])
                self.assertEqual(effective['figures'], self.note['figures'])
            self.args.action = 'undo'
            h.cmd_handout(self.b, self.args)
            self.assertEqual(self.store.read(h.INDEX)['notes']['123']['summary'], effective['summary'])
            h.cmd_handout(self.b, self.args)
            self.assertEqual(self.store.read(h.INDEX)['notes'], {})

    def test_preserves_local_corrections_after_repeated_polishing(self):
        corrected = dict(**h.identity(self.note), summary='### 公式\n校订正文', summary_model='local',
                         review_status='reviewed_locally')
        self.store.save(h.INDEX, {'schema': 1, 'notes': {'123': corrected}})
        with patch.object(h, 'read_base', return_value=self.note), patch.object(h, '_provider') as cli:
            cli.return_value._run_agy_turn.return_value = (json.dumps([dict(self.block, after=1)]), self.plan['model'],
                                                            {}, {'page-1.jpg', 'page-2.jpg'})
            for _ in range(2):
                with patch('sys.stdin', io.StringIO(json.dumps(self.plan))):
                    h.cmd_handout(self.b, self.args)
                self.assertTrue(self.store.read(h.INDEX)['notes']['123']['summary'].startswith(corrected['summary']))
            self.args.action = 'undo'
            h.cmd_handout(self.b, self.args)
            h.cmd_handout(self.b, self.args)
            self.assertEqual(self.store.read(h.INDEX)['notes']['123'], corrected)

    def test_invalid_edits_never_enter_original(self):
        for fields in [dict(after=1), dict(after=100), dict(pages=[0]), dict(pages=[3]),
                       dict(body='<script>alert(0)</script>'), dict(body='![图](url)'), dict(body='$x')]:
            with self.subTest(fields=fields), self.assertRaises(handouts.InvalidHandout):
                handouts.assemble(self.note, self.plan, [dict(self.block, **fields)])
        with self.assertRaises(h.Refused):
            h.validate(self.plan, 'different-course')

    def test_automatic_request_consumed_even_when_not_all_pages_read(self):
        self.args.action = 'automatic'
        self.args.control = str(self.root/'lesson')
        staged = self.b.store(self.root/'lesson/handouts')
        staged.save(h.REQUEST, self.plan)
        with patch.object(h, 'read_base', return_value=self.note), patch.object(h, '_provider') as cli:
            cli.return_value._run_agy_turn.return_value = ('[]', self.plan['model'], {}, {'page-1.jpg'})
            with self.assertRaises(h.Refused):
                h.cmd_handout(self.b, self.args)
            self.assertFalse(staged.exists(h.REQUEST))
            self.assertFalse(self.store.exists(h.INDEX))
            with self.assertRaises(FileNotFoundError):
                h.cmd_handout(self.b, self.args)
            cli.return_value._run_agy_turn.assert_called_once()

import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from src.ai import side_question
from src.ai.side_context import Context, ContextFull, model_window
from src.ai.side_question import LoginRequired, event, split_title


def _notes():
    return {
        "data:1": ("c1", "CS1", "AlphaNote", "2026-01-01", "# AlphaHead\nAlphaBody", "TX_SECRET", "ASR_SECRET", "AN_SECRET", "FIG_SECRET"),
        "local:2": ("c1", "CS1", "PeerNote", "2026-01-02", "# PeerHead\nPeerBody", "", "", "", ""),
        "external:3": ("c2", "CS2", "OtherNote", "2026-01-03", "# OtherHead\nOTHER_BODY_SECRET", "", "", "", ""),
        "archive:4": ("c2", "CS2", "ArchiveNote", "2026-01-04", "# ExtraHead\nEXTRA_BODY", "", "", "", ""),
    }


class FakeRepo:
    bridge = SimpleNamespace(Refused=PermissionError)

    @staticmethod
    def reader_id(row):
        source, sid = row['note_id'].split(':', 1)
        return {'data': 'd', 'local': 'l', 'archive': 'a', 'external': 'g'}[source] + str(row.get('sub_id') or sid)

    def __init__(self, summary=None):
        self.data, self.lists, self.calls = _notes(), 0, []
        if summary is not None:
            row = list(self.data["data:1"])
            row[4] = summary
            self.data["data:1"] = tuple(row)

    def list_notes(self):
        self.lists += 1
        return {"notes": [{"note_id": k, "course_id": v[0], "course_title": v[1], "title": v[2], "date": v[3]} for k, v in self.data.items()]}

    def read_note(self, note_id, include_annotations=False, include_transcript=False, include_asr=False):
        self.calls.append((note_id, include_annotations, include_transcript, include_asr))
        v = self.data[note_id]
        return {"summary": v[4], "annotations": [{"quote": "AQ1", "note": v[7]}] if include_annotations and v[7] else [], "transcript": v[5] if include_transcript else "", "asr_transcript": v[6] if include_asr else "", "figures": [{"index": 1, "caption": v[8]}] if v[8] else []}


def _req(scope="library", extras=(), sources=(), question="Q1", transcript=False, annotations=False, figures=False):
    turn = {"question": question, "sources": list(sources), "model": "m", "answer": ""}
    return {"noteID": "d1", "scope": scope, "extras": list(extras), "sources": list(sources), "turns": [turn], "transcript": transcript, "annotations": annotations, "figures": figures, "web": False}


class TestSideContext(unittest.TestCase):
    def test_activity_only_counts_explicit_context_once(self):
        for request, titles in [(_req("selection"), []), (_req("library"), ["AlphaNote"]),
                                (_req("course", extras=["d1", "l2", "l2", "missing"]), ["AlphaNote", "PeerNote"])]:
            with patch.object(side_question, 'generate', return_value='ok'), patch.object(side_question, 'emit') as emit:
                side_question.answer(FakeRepo(), request, {'kind': 'agy'})
                self.assertEqual([c.args[1] for c in emit.call_args_list if c.args[0] == 'context'], titles)
        ctx = Context(FakeRepo(summary="x" * 10000), _req("note"))
        ctx.prompt(2000)
        self.assertEqual(ctx.context_notes, ["AlphaNote（节选）"])

    def test_library_scope_bounds_and_ids(self):
        repo = FakeRepo()
        prompt = Context(repo, _req("library")).prompt()
        self.assertLessEqual(len(prompt), 48000)
        for need in ("AlphaBody", "PeerHead", "OtherNote", "note:d1"):
            self.assertIn(need, prompt)
        for bad in ("PeerBody", "OTHER_BODY_SECRET", "TX_SECRET", "ASR_SECRET", "AN_SECRET", "FIG_SECRET", "data:1", "local:2", "external:3", "archive:4"):
            self.assertNotIn(bad, prompt)
        self.assertFalse({"external:3", "archive:4"} & {c[0] for c in repo.calls})
        self.assertTrue(all(not any(c[1:]) for c in repo.calls))

    def test_course_scope_excludes_other_course(self):
        repo = FakeRepo()
        ctx = Context(repo, _req("course"))
        prompt = ctx.prompt()
        self.assertIn("PeerHead", prompt)
        for bad in ("OtherNote", "OTHER_BODY_SECRET", "ArchiveNote", "EXTRA_BODY"):
            self.assertNotIn(bad, prompt)
        self.assertNotIn("external:3", [c[0] for c in repo.calls])
        with self.assertRaises(ValueError):
            ctx.read({"read": "g3", "kind": "summary", "offset": 0})
        self.assertEqual(ctx.read({"read": "l2", "kind": "summary", "offset": 0})[2], "l2")

    def test_note_scope_only_current_and_extras(self):
        repo = FakeRepo()
        ctx = Context(repo, _req("note", extras=["a4"]))
        prompt = ctx.prompt()
        for need in ("AlphaBody", "EXTRA_BODY"):
            self.assertIn(need, prompt)
        for bad in ("PeerNote", "PeerBody", "OtherNote", "OTHER_BODY_SECRET"):
            self.assertNotIn(bad, prompt)
        self.assertEqual({c[0] for c in repo.calls}, {"data:1", "archive:4"})
        for denied in ("l2", "g3"):
            with self.assertRaises(ValueError):
                ctx.read({"read": denied, "kind": "summary", "offset": 0})
        summary, text, rid = ctx.read({"read": "a4", "kind": "summary", "offset": 0})
        self.assertTrue(summary and "EXTRA_BODY" in text and rid == "a4")

    def test_selection_scope_no_repo_or_anchor_leak(self):
        repo = FakeRepo()
        src = {"noteID": "d1", "title": "AlphaNote", "quote": "SEL_QUOTE", "heading": "H1", "anchor": '{"sec":"ANCHOR_SECRET"}'}
        ctx = Context(repo, _req("selection", extras=["a4"], sources=[src], question="SEL_Q", transcript=True, annotations=True, figures=True))
        prompt = ctx.prompt()
        self.assertTrue("SEL_QUOTE" in prompt and "SEL_Q" in prompt)
        for bad in ("ANCHOR_SECRET", "anchor", "AlphaBody", "EXTRA_BODY", "PeerNote", "OtherNote", "TX_SECRET", "AN_SECRET", "FIG_SECRET"):
            self.assertNotIn(bad, prompt)
        self.assertEqual((repo.lists, repo.calls), (0, []))
        with self.assertRaises(ValueError):
            ctx.read({"read": "d1", "kind": "summary", "offset": 0})

    def test_read_opt_in_flags_and_slice(self):
        denied = Context(FakeRepo(), _req("note"))
        for kind in ("transcript", "annotations", "figures", "unknown"):
            with self.assertRaises(ValueError):
                denied.read({"read": "d1", "kind": kind, "offset": 0})
        allowed = Context(FakeRepo(), _req("note", transcript=True, annotations=True, figures=True))
        for kind, token in (("transcript", "TX_SECRET"), ("annotations", "AN_SECRET"), ("figures", "FIG_SECRET")):
            self.assertIn(token, allowed.read({"read": "d1", "kind": kind, "offset": 0})[1])
        long_ctx = Context(FakeRepo("# H\n" + "X" * 60000), _req("note"))
        self.assertLessEqual(len(long_ctx.prompt()), 48000)
        chunk = long_ctx.read({"read": "d1", "kind": "summary", "offset": 100})[1]
        self.assertTrue(0 < len(chunk) <= 10000)


    def test_stable_note_prefix_before_and_after_first_title_instruction(self):
        marker = "<!--sq-title:"
        first_req = dict(_req("note", extras=["l2"], question="Q1"), suggestTitle=True)
        plain_req = dict(_req("note", extras=["l2"], question="Q1"), suggestTitle=False)
        followup_req = dict(_req("note", extras=["l2"], question="Q2"), suggestTitle=True)
        followup_req["turns"][:0] = [dict(question="Q1", answer="A1")]

        first = Context(FakeRepo(), first_req).prompt()
        plain = Context(FakeRepo(), plain_req).prompt()
        followup = Context(FakeRepo(), followup_req).prompt()

        self.assertIn(marker, first)
        self.assertNotIn(marker, plain)
        self.assertNotIn(marker, followup)

        note_end = first.index("PeerBody") + len("PeerBody")
        self.assertIn("AlphaBody", first[:note_end])
        self.assertGreater(first.index(marker), note_end)
        self.assertEqual(first[:note_end], plain[:note_end])
        self.assertEqual(first[:note_end], followup[:note_end])
        self.assertIn("Q1\n答 A1", followup)
        self.assertTrue(followup.endswith("Q2"))


    def test_long_note_keeps_its_cursor_during_small_followups(self):
        request = dict(_req('note'), suggestTitle=True)
        ctx = Context(FakeRepo('课' * 60000), request)
        ctx.prompt()
        request['turns'][0]['answer'] = 'A1'
        request['turns'].append(dict(question='Q2'))
        follow = Context(FakeRepo('课' * 60000), request)
        follow.prompt()
        self.assertEqual(ctx.prefix, follow.prefix)

    def test_memory_pressure_early_retention(self):
        req = _req("note", extras=["l2"], question="LAST_Q")
        req["turns"][:0] = [
            dict(question="early", answer="EARLY_ANS"),
            dict(question="middle", answer="M" * 160000),
            dict(question="failed", answer="FAILED_SECRET", error="cancelled"),
            dict(question="recent", answer="RECENT_ANS"),
        ]
        base = Context(FakeRepo(), _req("note", extras=["l2"], question="LAST_Q")).prompt(128000)
        prompt = Context(FakeRepo(), req).prompt(128000)

        self.assertLessEqual(len(prompt), 128000)
        note_end = base.index("PeerBody") + len("PeerBody")
        self.assertEqual(prompt[:note_end], base[:note_end])
        self.assertIn("early\n答 EARLY_ANS", prompt)
        self.assertIn("recent\n答 RECENT_ANS", prompt)
        self.assertLess(note_end, prompt.index("early\n答 EARLY_ANS"))
        self.assertLess(prompt.index("early\n答 EARLY_ANS"), prompt.index("recent\n答 RECENT_ANS"))
        self.assertNotIn("M" * 160000, prompt)
        self.assertNotIn("FAILED_SECRET", prompt)
        self.assertTrue(prompt.endswith("LAST_Q"))


class AgentReuseTests(unittest.TestCase):
    def test_live_agent_reuses_only_same_context_and_latest_turn(self):
        import json
        from unittest.mock import Mock, patch
        from src.ai import side_question as sq
        from src.ai import cli_provider
        config = dict(kind='agy', model='fixture')
        req = dict(_req("note", transcript=True), id="chat", suggestTitle=True)
        req['turns'][0]['id'] = 'first'
        live = sq.LiveAgent()
        result = json.dumps(dict(event='result', result=dict(status='SUCCESS', response='ok')))
        process = Mock(stdout=iter([result, result]))
        process.poll.return_value = None
        with patch.object(sq, 'launch', return_value=(process, 'initial')) as launch, \
                patch.object(sq, 'emit') as emit, patch.object(cli_provider, 'stop'):
            try:
                sq.answer(FakeRepo(), req, config, live)
                req['turns'][0]['answer'] = 'ok'
                req['turns'].append(dict(id='second', question='follow-up', sources=[dict(noteID='d1',quote='focus')]))
                sq.answer(FakeRepo(), req, config, live)
                launch.assert_called_once()
                emit.assert_any_call('reused', '1')
                payload = json.loads(process.stdin.write.call_args.args[0])['message']['content']
                self.assertIn('follow-up', payload)
                self.assertIn('focus', payload)
                self.assertNotIn('AlphaBody', payload)
                self.assertNotIn('Q1', payload)
            finally:
                live.close()

    def test_rebuild_guards(self):
        from src.ai import side_question as sq
        from unittest.mock import Mock, patch
        from src.ai import cli_provider
        config = dict(kind='agy', model='fixture')
        for change in ['model', 'scope', 'noteID', 'transcript', 'id', 'extras', 'answer', 'body', 'size', 'exit', 'web']:
            with self.subTest(change=change), patch.object(cli_provider, 'stop') as stop:
                req = dict(_req('library', transcript=True), id='chat')
                live = sq.LiveAgent()
                ctx = Context(FakeRepo(), req)
                live.begin(config, ctx, ctx.prompt(), 10000)
                live.proc = Mock()
                live.proc.poll.return_value = 1 if change == 'exit' else None
                live.last = 'a'
                req['turns'][0].update(id='b' if change == 'answer' else 'a', answer='old')
                req['turns'].append(dict(id='c', question='new'))
                changes = dict(scope='selection', noteID='l2', transcript=False, web=True, id='other', extras=['l2'])
                if change in changes:
                    req[change] = changes[change]
                if change == 'size':
                    live.size = 10000
                ctx = Context(FakeRepo('changed' if change == 'body' else None), req)
                prompt = ctx.prompt()
                cfg = dict(config, model='alt') if change == 'model' else config
                self.assertEqual(live.begin(cfg, ctx, prompt, 10000), prompt)
                stop.assert_called_once()

    def test_lookup_reused_until_read_body_changes(self):
        import json
        from unittest.mock import Mock, patch
        from src.ai import cli_provider
        from src.ai import side_question as sq
        req = dict(_req("course"), id="session")
        req['turns'][0]['id'] = 'turn'
        results = ['{"read":"l2","kind":"summary"}', 'answer', 'next']
        proc = Mock(stdout=iter(json.dumps(dict(event="result", result=dict(status="SUCCESS", response=r)))
                                for r in results))
        proc.poll.return_value = None
        live = sq.LiveAgent()
        with patch.object(sq, "launch", return_value=(proc, "initial")), patch.object(sq, "emit"), \
                patch.object(cli_provider, "stop") as stop:
            sq.answer(FakeRepo(), req, dict(kind="agy", model="fixture"), live)
            payload = json.loads(proc.stdin.write.call_args.args[0])['message']['content']
            self.assertIn("PeerBody", payload)
            self.assertNotIn("AlphaBody", payload)
            req['turns'][0]['answer'] = 'answer'
            req['turns'].append(dict(id='two', question='again', sources=[], answer='next'))
            config = dict(kind="agy", model="fixture")
            sq.answer(FakeRepo(), req, config, live)
            stop.assert_not_called()
            self.assertNotIn("PeerBody", str(proc.stdin.write.call_args))
            req['turns'].append(dict(id='three', question='again', sources=[]))
            repo = FakeRepo()
            row = list(repo.data['local:2'])
            row[4] = '# PeerHead\nupdated'
            repo.data['local:2'] = tuple(row)
            ctx = Context(repo, req)
            prompt = ctx.prompt()
            self.assertEqual(live.begin(config, ctx, prompt, 10000), prompt)
            stop.assert_called_once_with(proc)
            live.close()

    def test_search_is_brokered_once_for_every_provider(self):
        from unittest.mock import patch
        from src.ai import side_question as sq
        for provider in ('agy', 'claude', 'codex', 'deepseek'):
            req = dict(_req(question='搜索 Python asyncio'), web=True)
            query = '{"search":"Python asyncio"}'
            with self.subTest(provider=provider), patch.object(sq, 'emit') as emit, \
                    patch.object(sq, 'generate', side_effect=[query, query, 'answer']) as generate, \
                    patch.object(sq, 'search_web', return_value=('result', ['https://example.org/'])) as search:
                sq.answer(FakeRepo(), req, dict(kind=provider, model='fixture'))
                search.assert_called_once_with('Python asyncio')
                self.assertIn("result", generate.call_args_list[1].args[1])
                emit.assert_any_call('webSource', 'https://example.org/')
                emit.assert_any_call('answer', 'answer')

    def test_codex_search_requires_a_completed_search_and_a_source(self):
        import json
        from src.ai import side_question as sq
        from unittest.mock import Mock, patch
        from src.ai import cli_provider
        def completed(**item):
            return json.dumps(dict(type='item.completed', item=item)).encode()
        answer = completed(type='agent_message', text='[docs](https://example.org/doc)')
        proc = Mock(returncode=0)
        proc.communicate.side_effect = [(answer, None),
                                        (completed(type='web_search') + b'\n' + answer, None)]
        with patch.dict(sq.os.environ, TAVILY_API_KEY=''), patch.object(sq, 'emit') as emit, \
                patch.object(cli_provider, 'launch', return_value=proc) as launch, patch.object(cli_provider, 'stop'):
            self.assertIn('未取得', sq.lookup_web('Python', 'Python 合成问题'))
            sq.lookup_web('Python', 'Python 合成问题')
            emit.assert_called_with('webSource', 'https://example.org/doc')
            args = launch.call_args.args[1]
            self.assertEqual(args[args.index('--web-search') + 1], 'live')
            self.assertNotIn('合成问题', proc.communicate.call_args.args[0].decode())

    def test_denied_search_does_not_send_note_or_credentials(self):
        from unittest.mock import patch
        from src.ai import side_question as sq
        for enabled, term, question in [
            (False, 'Python', 'Python'), (True, 'AlphaBody', 'Python'),
            (True, 'Python', 'Python@example.org'), (True, '12345', '学号12345'),
            (True, 'secret', 'secret'), (True, 'Python', 'https://Python.org'),
            (True, 'AlphaBody', '引用有答案吗')]:
            req = dict(_req(question=question, sources=[dict(noteID='d1', quote='AlphaBody')]), web=enabled)
            with patch.object(sq, 'emit'), patch.object(sq, 'search_web') as search, \
                    patch.object(sq, 'generate', side_effect=['{"search":"' + term + '"}', 'answer']):
                sq.answer(FakeRepo(), req, dict(kind='codex', model='fixture'))
                search.assert_not_called()

    def test_search_failure_does_not_switch_services_or_disclose_error(self):
        from unittest.mock import patch
        from src.ai import side_question as sq
        with patch.dict(sq.os.environ, TAVILY_API_KEY='fixture'), patch.object(sq, 'emit') as emit, \
                patch('src.ai.tavily_enrichment.search_tavily', side_effect=OSError('fixture')), \
                patch.object(sq, 'launch') as launch:
            self.assertNotIn('fixture', sq.lookup_web('Python', 'Python'))
            self.assertNotIn('fixture', str(emit.call_args_list))
            launch.assert_not_called()

    def test_followup_replay_keeps_answer_excerpt_without_old_note_attachments(self):
        req = _req('selection', sources=[dict(noteID='', replyID='r', quote='example math'),
                                         dict(noteID='d1', quote='private note')])
        ctx = Context(None, req)
        self.assertIn('[AI 回答节选] example math', ctx.prompt())
        req['turns'].append(dict(question='again', sources=[]))
        replay = Context(None, req).prompt()
        self.assertIn('[AI 回答节选] example math', replay)
        self.assertNotIn('private note', replay)

    def test_resume_checks_thread_model_permissions_and_content_before_launch(self):
        import json
        from unittest.mock import Mock, patch
        from src.ai import side_question as sq
        from src.ai import cli_provider
        session = '11111111-2222-3333-4444-555555555555'
        cfg = dict(kind='agy', model='fixture')
        req = dict(_req('note', figures=True), id='A')
        req['turns'][0].update(id='first', answer='OK')
        agent = sq.LiveAgent(persistent=True)
        ctx = Context(FakeRepo(), req)
        agent.begin(cfg, ctx, ctx.prompt(), 10000)
        agent.session, agent.last = session, 'first'
        with patch.object(sq, 'emit') as emit:
            agent.checkpoint()
            req['nativeSession'] = emit.call_args.args[1]
        self.assertNotIn('AlphaBody', req['nativeSession'])
        req['turns'].append(dict(id='second', question='follow up'))
        for change in ['same', 'thread', 'model', 'permission', 'body', 'invalid', 'wrong ID']:
            with self.subTest(change=change), patch('select.select', return_value=([1], [], [])), \
                    patch.object(sq, 'launch') as launch, \
                    patch.object(sq, 'emit'), patch.object(cli_provider, 'stop'):
                current = dict(req)
                if change == 'thread':
                    current['id'] = 'B'
                if change == 'permission':
                    current['figures'] = False
                if change == 'invalid':
                    current['nativeSession'] = '{'
                ctx = Context(FakeRepo('updated' if change == 'body' else None), current)
                prompt = ctx.prompt()
                proc = Mock()
                proc.stdout.readline.return_value = json.dumps(dict(
                    event='init', conversation_id='other' if change == 'wrong ID' else session))
                launch.return_value = proc, ''
                live = sq.LiveAgent(persistent=True)
                try:
                    config = dict(cfg, model='alternate') if change == 'model' else cfg
                    outgoing = live.begin(config, ctx, prompt, 10000)
                    self.assertEqual(outgoing, ctx.followup if change == 'same' else prompt)
                    if change in ('same', 'wrong ID'):
                        self.assertEqual(launch.call_args.kwargs['session'], session)
                        proc.stdin.write.assert_not_called()
                    else:
                        launch.assert_not_called()
                finally:
                    live.close()

    def test_agy_board_requires_verified_read_and_always_removes_file(self):
        import json
        from unittest.mock import Mock, patch
        from src.ai import side_question as sq
        from src.ai import cli_provider
        for verified in (True, False):
            req = dict(_req('note', figures=True), id='session')
            req['turns'][0]['id'] = 'first'
            repo = FakeRepo()
            image = dict(data='YQ==', mime='image/png')
            repo.get_note_figure = Mock(return_value=image)
            live = sq.LiveAgent()

            def stream():
                yield json.dumps(dict(event='result', result=dict(
                    status='SUCCESS', response='{"read":"d1","kind":"figures","index":1}')))
                board = Path(live.folder.name) / 'board.png'
                self.assertEqual(board.read_bytes(), b'a')
                if verified:
                    yield json.dumps(dict(event='step_update', step_update=dict(
                        step_type='tool', tool_name='read_file', state='DONE',
                        tool_info=dict(parameters=dict(Path=str(board)))))).encode()
                yield json.dumps(dict(step_update=dict(step_type='agent_response', text_delta='guess')))
                yield json.dumps(dict(event='result', result=dict(status='SUCCESS', response='blue')))

            proc = Mock(stdout=stream())
            with self.subTest(verified=verified), patch.object(sq, 'launch', return_value=(proc, 'initial')) as launch, \
                    patch.object(sq, 'emit') as emit, patch.object(cli_provider, 'stop'):
                try:
                    if verified:
                        sq.answer(repo, req, dict(kind='agy', model='fixture'), live)
                        emit.assert_any_call('answer', 'blue')
                        self.assertTrue(live.unchanged(Context(repo, req)))
                        image['data'] = 'Yg=='
                        self.assertFalse(live.unchanged(Context(repo, req)))
                    else:
                        with self.assertRaises(ValueError):
                            sq.answer(repo, req, dict(kind='agy', model='fixture'), live)
                        self.assertFalse(any(c.args[0] in ('answer', 'partial') for c in emit.call_args_list))
                    launch.assert_called_once()
                    self.assertTrue(launch.call_args.kwargs['allow_read'])
                    self.assertFalse((Path(live.folder.name) / 'board.png').exists())
                    payload = json.loads(proc.stdin.write.call_args.args[0])['message']['content']
                    self.assertIn('board.png', payload)
                    self.assertNotIn('AlphaBody', payload)
                finally:
                    live.close()

    def test_cache_usage_is_reported_only_when_measured(self):
        from src.ai.side_question import event
        self.assertEqual(event('codex', dict(type='turn.completed', usage={'cached_input_tokens': 99})), ('cache', '99'))
        self.assertEqual(event('codex', dict(type='turn.completed', usage={})), ('', ''))
        from src.ai.desktop_api import _cache_usage
        self.assertEqual(_cache_usage('openai', {'prompt_tokens_details': {'cached_tokens': 9}}), (9, None))
        self.assertEqual(_cache_usage('deepseek', {'prompt_cache_hit_tokens': 0, 'prompt_cache_miss_tokens': 5}), (0, 5))
        self.assertEqual(_cache_usage('anthropic', {'cache_read_input_tokens': 42}), (42, None))
        self.assertEqual(_cache_usage('deepseek', {'prompt_cache_hit_tokens': True}), (None, None))


class LongContextTests(unittest.TestCase):
    def test_long_note_keeps_selected_extras_and_continuation_offsets(self):
        import re
        body = "正文😀" * 20000
        repo = FakeRepo(body)
        ctx = Context(repo, _req('note', extras=['a4', 'l2', 'a4'], question='LAST_QUESTION'))
        prompt = ctx.prompt()
        self.assertLessEqual(len(prompt), 48000)
        self.assertIn('EXTRA_BODY', prompt)
        self.assertIn('PeerBody', prompt)
        self.assertEqual(prompt.count('EXTRA_BODY'), 1)
        self.assertTrue(prompt.endswith('LAST_QUESTION'))
        self.assertNotIn('OTHER_BODY_SECRET', prompt)
        cursor = int(re.search(r'offset=(\d+)', prompt)[1])
        self.assertEqual(prompt.count('😀'), body[:cursor].count('😀'))
        self.assertEqual(ctx.read({'read': 'd1', 'kind': 'summary', 'offset': cursor})[1],
                         body[cursor:cursor+10000])

    def test_large_primary_does_not_truncate_short_related_notes(self):
        repo = FakeRepo('x' * 45000)
        prompt = Context(repo, _req('note', extras=['l2'])).prompt()
        self.assertIn('x' * 45000, prompt)
        self.assertIn('PeerBody', prompt)
        self.assertNotIn('offset=', prompt)

    def test_explicit_long_notes_share_space_in_reader_order(self):
        repo = FakeRepo('X' * 60000)
        row = list(repo.data['archive:4'])
        row[4] = 'Z' * 60000
        repo.data['archive:4'] = tuple(row)
        prompt = Context(repo, _req('note', extras=['a4', 'l2'])).prompt()
        self.assertLessEqual(len(prompt), 48000)
        self.assertIn('X' * 20000, prompt)
        self.assertIn('Z' * 20000, prompt)
        self.assertIn('PeerBody', prompt)
        self.assertLess(prompt.index('note:d1'), prompt.index('note:a4'))
        self.assertLess(prompt.index('note:a4'), prompt.index('note:l2'))


class SideTurnTests(unittest.TestCase):
    def test_provider_events_exclude_thinking_and_terminal_errors(self):
        self.assertEqual(event('agy', {'step_update': {'step_type': 'thinking', 'text_delta': 'secret'}}), ('', ''))
        self.assertEqual(event('codex', {'type': 'item.completed', 'item': {
            'type': 'agent_message', 'phase': 'final_answer', 'text': 'ok'}}), ('final', 'ok'))
        self.assertEqual(event('claude', {'type': 'system', 'event': 'init'}), ('', ''))
        with self.assertRaises(LoginRequired):
            event('claude', {'type': 'result', 'is_error': True, 'result': 'Please run /login'})

    def test_search_and_provider_summary_are_separate_from_answers(self):
        item = dict(type='web_search', query='example')
        self.assertEqual(event('codex', dict(type='item.started', item=item)), ('activity', '正在搜索网页'))
        self.assertEqual(event('codex', dict(type='item.completed', item=item)), ('tool', '搜索网页 · example'))
        item = dict(type='reasoning', text='对照定义', encrypted_content='private', raw_content='private')
        self.assertEqual(event('codex', dict(type='item.completed', item=item)), ('summary', '对照定义'))
        del item['text']
        self.assertEqual(event('codex', dict(type='item.completed', item=item)), ('', ''))

    def test_claude_collects_displayable_blocks_without_signature(self):
        from src.ai import cli_provider
        events = [dict(type='stream_event', event=dict(type='content_block_delta', delta=delta))
                  for delta in [dict(type='thinking_delta', thinking='abc'),
                                dict(type='thinking_delta', thinking='def'),
                                dict(type='signature_delta', signature='private')]]
        events.extend([dict(type='stream_event', event=dict(type='content_block_stop')),
                       dict(type='result', subtype='success', result='ok')])
        process = Mock(stdout=[b'\n', *(json.dumps(e).encode('utf-8') for e in events)])
        process.wait.return_value = 0
        with patch.object(side_question, 'launch', return_value=(process, 'test')), \
                patch.object(cli_provider, 'stop'), patch.object(side_question, 'emit') as emit:
            self.assertEqual(side_question.generate(dict(kind='claude', model='default'), 'test', None), 'ok')
        emit.assert_called_once_with('summary', 'abcdef')

    def test_api_reasoning_is_opt_in_and_bounded(self):
        from src.ai import desktop_api
        for kind, result in [
            ('deepseek', dict(choices=[dict(finish_reason='stop', message=dict(
                content='ok', reasoning_content='a' * 9000))])),
            ('anthropic', dict(stop_reason='end_turn', content=[
                dict(type='redacted_thinking', data='private'),
                dict(type='thinking', thinking='a' * 9000), dict(type='text', text='ok')]))
        ]:
            service = dict(kind=kind, maxTokens=1000, model='test')
            with patch.object(desktop_api, 'request', return_value=result), patch.object(side_question, 'emit') as emit:
                default = desktop_api.Client(service).create(model='test', messages=[])
                self.assertFalse(hasattr(default.choices[0].message, 'reasoning_content'))
                self.assertEqual(side_question.generate(service, 'test', None), 'ok')
                emit.assert_called_once_with('summary', 'a' * 8000)

    def test_tool_scope_checked_before_any_read_and_not_forwarded(self):
        repo = FakeRepo()
        repo.bridge = type('Fixture', (), {'Refused': LookupError})
        calls = ['{"read":"g3","kind":"summary"}', '{"read":"d1","kind":"transcript"}',
                 '{"read":"l2","kind":"summary"}', 'Answer [出处](note:l2)']
        with patch.object(side_question, 'generate', side_effect=calls) as model, patch.object(side_question, 'emit') as emit:
            side_question.answer(repo, _req('course'), {'kind': 'agy'})
        last_prompt = model.call_args.args[1]
        self.assertIn('PeerBody', last_prompt)
        self.assertNotIn('OTHER_BODY_SECRET', last_prompt)
        self.assertNotIn('TX_SECRET', last_prompt)
        emit.assert_any_call('activity', '正在查阅笔记')
        emit.assert_any_call('tool', '查阅笔记 · PeerNote')
        emit.assert_any_call('reference', 'l2#PeerHead')
        emit.assert_called_with('answer', calls[-1])

    def test_no_background_tool_loop(self):
        repo = FakeRepo()
        with patch.object(side_question, 'generate', return_value='{"read":"d1","kind":"summary"}') as model, \
                patch.object(side_question, 'emit'), self.assertRaises(ValueError):
            side_question.answer(repo, _req(), {'kind': 'agy'})
        self.assertEqual(model.call_count, 4)

    def test_local_control_id_is_not_a_reader_id(self):
        repo = FakeRepo()
        repo.data['local:control-name'] = repo.data.pop('local:2')
        original = repo.list_notes
        def catalog():
            data = original()
            for item in data['notes']:
                if item['note_id'] == 'local:control-name':
                    item['sub_id'] = '2'
            return data
        repo.list_notes = catalog
        ctx = Context(repo, _req())
        self.assertIn('PeerBody', ctx.read({'read': 'l2', 'kind': 'summary'})[1])
        self.assertNotIn('control-name', ctx.prompt())


class BoardTests(unittest.TestCase):
    def test_one_attachment_per_authorized_lookup(self):
        repo = FakeRepo()
        repo.bridge = SimpleNamespace(Refused=PermissionError)
        repo.get_note_figure = Mock(return_value={'data': 'YQ==', 'mime': 'image/jpeg'})
        calls = ['{"read":"d1","kind":"figures","index":1}',
                 '{"read":"d1","kind":"transcript"}',
                 '{"read":"g3","kind":"figures","index":1}', 'done']
        with patch.object(side_question, 'generate', side_effect=calls) as model, patch.object(side_question, 'emit'):
            side_question.answer(repo, _req('note', figures=True, transcript=True), {'kind': 'agy'})
        self.assertEqual([bool(c.args[2]) for c in model.call_args_list], [False, True, False, False])
        repo.get_note_figure.assert_called_once_with(note_id='data:1', figure_id='#1')

    def test_codex_attachment_preserves_chat_options(self):
        from src.ai import cli_provider
        with patch.object(cli_provider, 'launch', side_effect=InterruptedError) as launch, self.assertRaises(InterruptedError):
            side_question.generate({'kind': 'codex', 'model': 'default'}, 'test',
                                   {'data': 'YQ==', 'mime': 'image/jpeg'})
        args = launch.call_args.args[1]
        self.assertIn('--no-read-memories', args)
        self.assertNotIn('--model', args)
        self.assertEqual(args[args.index('--web-search') + 1], 'disabled')
        self.assertIn('--image', args)

    def test_agy_requires_confirmed_read_before_showing_answer(self):
        from src.ai import agy_provider, cli_provider
        process = Mock(stdout=[
            b'{"step_update":{"step_type":"agent_response","text_delta":"guess"}}',
            b'{"event":"result","result":{"status":"SUCCESS","response":"guess"}}'])
        process.wait.return_value = 0
        with patch.object(agy_provider, 'find_agy_executable', return_value='agy'), \
                patch.object(side_question.subprocess, 'Popen', return_value=process) as launch, \
                patch.object(cli_provider, 'stop'), patch.object(side_question, 'emit') as emit, \
                self.assertRaises(ValueError):
            side_question.generate({'kind': 'agy', 'model': 'fixture'}, 'test',
                                   {'data': 'YQ==', 'mime': 'image/jpeg'})
        emit.assert_not_called()
        args = launch.call_args.args[0]
        self.assertIn('--no-server', args)
        settings = json.loads(args[args.index('--settings') + 1])
        self.assertFalse(settings['allowNonWorkspaceAccess'])
        for tool in ('command', 'write_file', 'mcp', 'search_web', 'web_search'):
            self.assertIn(tool + '(*)', settings['permissions']['deny'])

    def test_claude_inline_image_keeps_tools_disabled(self):
        from src.ai import cli_provider
        image = {'mime': 'image/jpeg', 'data': 'YQ=='}
        with patch.object(cli_provider, 'launch') as launch:
            _, payload = side_question.launch('claude', 'default', None, 'test', False, '.', image, None)
        args = launch.call_args.args[1]
        self.assertIn('--strict-mcp-config', args)
        self.assertEqual(args[args.index('--tools') + 1], '')
        content = json.loads(payload)['message']['content']
        self.assertEqual(content[1]['source']['data'], image['data'])


class CrossPlatformTests(unittest.TestCase):
    def test_agy_windows_spawn_and_case_insensitive_env(self):
        from src.ai import agy_provider
        env = {
            'SystemRoot': r'C:\Windows',
            'Path': r'C:\Windows\System32',
            'UserProfile': r'C:\Users\demo',
            'DB_ENCRYPTION_KEY': 'secret',
            'OPENAI_API_KEY': 'secret',
        }
        with patch.object(agy_provider, 'find_agy_executable', return_value=r'C:\bin\agy.exe'), \
                patch.object(agy_provider, '_is_windows', return_value=True), \
                patch.object(subprocess, 'CREATE_NO_WINDOW', 0x08000000, create=True), \
                patch.object(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0x00000200, create=True), \
                patch.dict(side_question.os.environ, env, clear=True), \
                patch.object(side_question.subprocess, 'Popen') as popen:
            side_question.launch('agy', 'fixture', None, 'hi', False, '.', None, None)
        kwargs = popen.call_args.kwargs
        self.assertNotIn('start_new_session', kwargs)
        self.assertEqual(kwargs['creationflags'], 0x08000200)
        self.assertEqual(kwargs['env']['SystemRoot'], r'C:\Windows')
        self.assertEqual(kwargs['env']['Path'], r'C:\Windows\System32')
        self.assertEqual(kwargs['env']['UserProfile'], r'C:\Users\demo')
        self.assertNotIn('DB_ENCRYPTION_KEY', kwargs['env'])
        self.assertNotIn('OPENAI_API_KEY', kwargs['env'])

    def test_agy_missing_executable_raises_cleanly(self):
        from src.ai import agy_provider
        with patch.object(agy_provider, 'find_agy_executable', return_value=None), \
                self.assertRaises(agy_provider.AgyProviderError):
            side_question.launch('agy', 'fixture', None, 'hi', False, '.', None, None)

class TestLongContext(unittest.TestCase):
    def test_codex_defaults_switching_and_bad_metadata(self):
        rows = [dict(slug='large', context_window=500000, priority=2, visibility='list'),
                dict(slug='base', context_window=272000, max_context_window=872000, priority=1, visibility='list'),
                dict(slug='bad', context_window=True)]
        with patch.object(Path, 'read_text', return_value=json.dumps(dict(models=rows))):
            for model, size in [('default', 272000), ('large', 500000), ('bad', None), ('missing', None)]:
                self.assertEqual(model_window(dict(kind='codex', model=model)), size)

    def test_api_window_and_long_note(self):
        from src.ai import desktop_api
        config = dict(kind='deepseek', base='https://api.deepseek.com/v1', model='deepseek-flash')
        rows = [dict(id='other', context_window=4096), dict(id=config['model'], context_window=1048576)]
        with patch.object(desktop_api, 'request', return_value=dict(data=rows)), \
                patch.object(side_question, 'generate', return_value='answer') as model, \
                patch.object(side_question, 'emit') as emit:
            side_question.answer(FakeRepo('课' * 900000 + 'END_MARK'), _req('note'), config)
            emit.assert_any_call('window', '1048576')
            self.assertIn('END_MARK', model.call_args.args[1])
        with patch.object(desktop_api, 'request', side_effect=RuntimeError):
            self.assertEqual(side_question.model_window(config), 1000000)
            self.assertIsNone(side_question.model_window(dict(config, kind='openai', base='https://example.org')))

    def test_long_reference_is_complete_or_refused_before_generation(self):
        quote = '讲义' * 9000 + 'END'
        request = _req('selection', sources=[dict(noteID='d1', quote=quote)])
        ctx = Context(FakeRepo(), request)
        self.assertIn(quote, ctx.prompt())
        with self.assertRaises(ContextFull):
            ctx.prompt(8192)

    def test_recent_answers_and_selection_privacy(self):
        repo = FakeRepo()
        req = _req("selection")
        req["turns"][:0] = [
            dict(question="older", answer="X" * 160000),
            dict(question="recent", answer="Y" * 9000 + "END"),
            dict(question="failed", answer="SECRET", error="cancelled"),
        ]
        prompt = Context(repo, req).prompt(128000)
        self.assertLessEqual(len(prompt), 128000)
        self.assertIn("recent\n答 " + "Y" * 9000 + "END", prompt)
        self.assertNotIn("SECRET", prompt)
        self.assertEqual(repo.lists, 0)
        self.assertFalse(repo.calls)


class TitleTests(unittest.TestCase):
    def test_first_turn_title_without_second_request(self):
        req = dict(_req('selection'), suggestTitle=True)
        with patch.object(side_question, 'generate', return_value='Answer\n<!--sq-title:独立与不相关-->') as model, \
                patch.object(side_question, 'emit') as emit:
            side_question.answer(FakeRepo(), req, {'kind': 'agy'})
        model.assert_called_once()
        self.assertIn('<!--sq-title:', model.call_args.args[1])
        emit.assert_any_call('title', '独立与不相关')
        emit.assert_called_with('answer', 'Answer')

    def test_no_title_for_examples_or_followups(self):
        for text in ['Answer', 'Example:\n<!--sq-title:Fake-->\nActual ending.',
                     'Example:\n```md\n<!--sq-title:Fake-->\n```']:
            self.assertEqual(split_title(text), (text, None))
        req = dict(_req('selection'), suggestTitle=True)
        req['turns'].append(dict(question='again', answer=''))
        self.assertNotIn('<!--sq-title:', Context(FakeRepo(), req).prompt())

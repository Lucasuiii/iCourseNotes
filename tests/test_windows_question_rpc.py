"""End-to-end synthetic tests for Windows side-question RPC (temp workspace, loopback OpenAI)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json, os, tempfile, threading, time, unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from scripts.local_history import annotations as ann_mod
from scripts.local_history.storage import Store
from windows_app import rpc
from windows_app.settings import Settings

_KEY, _MODEL, _MODEL_ID = 'sk-synth-test-only-0001', 'synth-model', 'service:svc-synth'
_PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII='
_SUM555 = '## 收敛阶\n\nSUMMARY_555_SENTINEL 牛顿法具有局部二阶收敛性。'
_TR555 = 'TRANSCRIPT_555_SENTINEL 老师讲解了牛顿法二阶收敛证明。'
_ANN555 = 'ANNOTATION_555_SENTINEL 考试重点批注'
_OTHER999 = '## 其他课程\n\nOTHER_NOTE_999_SENTINEL 不应被访问。'
_QUOTE = 'SELECTION_QUOTE_SENTINEL 局部二阶收敛性'


def _prompt_parts(body: dict[str, Any]) -> tuple[str, list[str]]:
    texts, imgs = [], []
    for content in (m.get('content') for m in body.get('messages') or []):
        if isinstance(content, str):
            texts.append(content)
        elif isinstance(content, list):
            for it in content:
                if isinstance(it, dict) and it.get('type') == 'text':
                    texts.append(str(it.get('text') or ''))
                elif (
                    isinstance(it, dict)
                    and it.get('type') == 'image_url'
                    and isinstance((u := (it.get('image_url') or {}).get('url')), str)
                ):
                    imgs.append(u)
    return '\n'.join(texts), imgs


def _thread(
    tid: str,
    *,
    note_id: str = 'data:555',
    scope: str = 'selection',
    q: str = '请简要解释。',
    quotes: list[dict[str, Any]] | None = None,
    transcript: bool = False,
    annotations: bool = False,
    figures: bool = False,
    suggest_title: bool = False,
    updated: int | None = None,
) -> dict[str, Any]:
    return {
        'id': tid,
        'noteID': note_id,
        'title': '新对话',
        'archived': False,
        'explicitlyCreated': False,
        'updated': int(time.time() * 1000) if updated is None else updated,
        'draft': '',
        'sources': [],
        'contextID': note_id,
        'scope': scope,
        'extras': [],
        'web': False,
        'transcript': transcript,
        'annotations': annotations,
        'figures': figures,
        'suggestTitle': suggest_title,
        'turns': [
            {
                'id': f'{tid}-turn-1',
                'question': q,
                'sources': list(quotes or []),
                'model': _MODEL,
                'answer': '',
                'tools': [],
                'activity': None,
                'reasoning': None,
                'references': [],
                'favorite': False,
                'error': None,
                'origin': note_id,
            }
        ],
    }


def _seed(ws: Path, base_url: str) -> None:
    s = Settings(ws)
    key = s.load()['local_key']
    s.save(
        {
            'ai_profiles': {
                'primary': 'svc-synth',
                'services': [
                    {
                        'id': 'svc-synth',
                        'name': 'Synthetic',
                        'kind': 'openai',
                        'base': base_url,
                        'key': _KEY,
                        'model': _MODEL,
                        'maxTokens': 2048,
                    },
                ],
            }
        }
    )
    l555 = {
        'id': 'data:555',
        'sub_id': '555',
        'course_id': '101',
        'course_title': '数值分析',
        'date': '2026-12-10',
        'title': '牛顿迭代法',
        'term_label': '2026-2027 秋季学期',
        'source': 'data',
    }
    l999 = {
        'id': 'data:999',
        'sub_id': '999',
        'course_id': '999',
        'course_title': '其他课程',
        'date': '2026-12-11',
        'title': '无关章节',
        'term_label': '2026-2027 秋季学期',
        'source': 'data',
    }
    cache = Store(ws / 'notes-cache', key)
    cache.save(
        'lecture-555.enc',
        {
            **l555,
            'summary': _SUM555,
            'transcript': _TR555,
            'figures': {
                'figures': [
                    {
                        'id': 'figsynth0001',
                        'caption': 'SYNTH_FIG 收敛曲线',
                        'seconds': 60,
                        'mime': 'image/png',
                        'data': _PNG,
                    }
                ]
            },
        },
    )
    cache.save(
        'lecture-999.enc',
        {**l999, 'summary': _OTHER999, 'transcript': 'OTHER_TRANSCRIPT_999', 'figures': {'figures': []}},
    )
    cache.save('index.enc', {'lectures': [{**l555, 'figures': 1}, {**l999, 'figures': 0}]})
    ann_mod.upsert_item(
        Store(ws / 'annotations', key),
        {
            'note_id': 'data:555',
            'sub_id': '555',
            'course_id': '101',
            'course_title': '数值分析',
            'date': '2026-12-10',
            'lecture_title': '牛顿迭代法',
            'kind': 'highlight',
            'tag': '待复习',
            'quote': '局部二阶收敛性',
            'note': _ANN555,
        },
    )


class _SyntheticController:
    def __init__(self, _ws: Path) -> None:
        self._lock, self.paused = threading.Lock(), False
        self.jobs = [{'id': 'job-555', 'status': 'running', 'stage': 'asr', 'title': '牛顿迭代法'}]

    def close(self) -> None:
        return

    def _snap(self) -> dict[str, Any]:
        running = any(j['status'] == 'running' for j in self.jobs)
        return {
            'jobs': [dict(j) for j in self.jobs],
            'running': running,
            'paused': self.paused,
            'active_job': 'job-555' if running else None,
            'ready': [],
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            return self._snap()

    def enqueue(self, lecture_ids: list[str], plans: Any = None) -> dict[str, Any]:
        with self._lock:
            self.jobs.extend({'id': f'job-{lid}', 'status': 'queued', 'stage': 'queued'} for lid in lecture_ids)
            return self._snap()

    def pause(self) -> dict[str, Any]:
        with self._lock:
            self.paused = True
            return self._snap()

    def resume(self, _confirmed: Any = ()) -> dict[str, Any]:
        with self._lock:
            self.paused = False
            return self._snap()


class _LoopbackOpenAI:
    def __init__(self) -> None:
        self._lock, self.steps, self.chats, self.models = threading.Lock(), [], [], []
        self.started, self._release, self.closed = threading.Event(), threading.Event(), False
        self._release.set()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *_a: Any) -> None:
                return

            def _send(self, code: int, payload: dict[str, Any]) -> None:
                raw = json.dumps(payload, ensure_ascii=False).encode('utf-8')
                self.send_response(code)
                for k, v in (
                    ('Content-Type', 'application/json; charset=utf-8'),
                    ('Content-Length', str(len(raw))),
                    ('Connection', 'close'),
                ):
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:  # noqa: N802
                if self.path != '/v1/models':
                    return self._send(404, {'error': 'not found'})
                with outer._lock:
                    outer.models.append(self.headers.get('Authorization', ''))
                self._send(200, {'data': [{'id': _MODEL, 'context_window': 32768}]})

            def do_POST(self) -> None:  # noqa: N802
                if self.path != '/v1/chat/completions':
                    return self._send(404, {'error': 'not found'})
                body = json.loads(
                    self.rfile.read(int(self.headers.get('Content-Length', '0') or '0')).decode('utf-8')
                )
                with outer._lock:
                    outer.chats.append((self.headers.get('Authorization', ''), body))
                    step = outer.steps.pop(0) if outer.steps else {'content': 'DEFAULT_SYNTH_ANSWER'}
                if step.get('hold'):
                    outer.started.set()
                    outer._release.wait(timeout=15.0)
                    if outer.closed:
                        return
                try:
                    self._send(
                        200,
                        {
                            'choices': [
                                {
                                    'finish_reason': 'stop',
                                    'message': {
                                        'content': step['content'],
                                        'reasoning_content': step.get('reasoning', ''),
                                    },
                                }
                            ],
                            'usage': {'prompt_tokens': 42, 'completion_tokens': 24},
                        },
                    )
                except OSError:
                    return

        self._srv = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self._srv.daemon_threads = True
        self.base_url = f'http://127.0.0.1:{self._srv.server_address[1]}/v1'
        self._thr = threading.Thread(target=self._srv.serve_forever, daemon=True)
        self._thr.start()

    def queue(self, *steps: dict[str, Any]) -> None:
        with self._lock:
            self.steps.extend(steps)

    def reset(self, *, hold: bool = False) -> None:
        with self._lock:
            self.steps.clear()
            self.chats.clear()
            self.models.clear()
        self.started.clear()
        self._release.clear() if hold else self._release.set()

    def release(self) -> None:
        self._release.set()

    def close(self) -> None:
        self.closed = True
        self._release.set()
        self._srv.shutdown()
        self._srv.server_close()
        self._thr.join(timeout=3.0)


class WindowsQuestionRpcTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.ws, home, app, ebin = (root / n for n in ('ws', 'home', 'app', 'bin'))
        for d in (self.ws, home, app, ebin):
            d.mkdir()
        safe_path = (
            str(Path(os.environ['SYSTEMROOT']) / 'System32')
            if os.name == 'nt' and os.environ.get('SYSTEMROOT')
            else str(ebin)
        )
        env = {
            'HOME': str(home),
            'USERPROFILE': str(home),
            'LOCALAPPDATA': str(app),
            'APPDATA': str(app),
            'ICOURSE_MCP_HOME': str(home),
            'ICOURSE_MCP_APPDATA': str(app),
            'PATH': safe_path,
            'HTTP_PROXY': '',
            'HTTPS_PROXY': '',
            'ALL_PROXY': '',
            'NO_PROXY': '127.0.0.1,localhost',
        }
        self._patches = [
            patch.dict(os.environ, env, clear=False),
            patch('src.ai.agy_provider.find_agy_executable', return_value=None),
            patch('src.ai.cli_provider.executable', side_effect=RuntimeError('CLI disabled')),
            patch('src.ai.cli_provider.launch', side_effect=AssertionError('CLI forbidden')),
        ]
        for p in self._patches:
            p.start()
        self.http = _LoopbackOpenAI()
        _seed(self.ws, self.http.base_url)
        self.server = rpc.RpcServer(_SyntheticController, self.ws, max_workers=4)

    def tearDown(self) -> None:
        try:
            self.server.close()
        finally:
            try:
                self.http.close()
            finally:
                for p in reversed(self._patches):
                    p.stop()
                self._tmp.cleanup()

    def _call(self, method: str, params: dict[str, Any] | None = None, req_id: int = 1) -> dict[str, Any]:
        return self.server.dispatch(
            {'jsonrpc': '2.0', 'id': req_id, 'method': method, **({'params': params} if params is not None else {})}
        )

    def _load(self) -> tuple[str, list[dict[str, Any]]]:
        res = self._call('question.load', {})['result']
        self.assertTrue(isinstance(res['workspace'], str) and res['workspace'] and isinstance(res['threads'], list))
        return res['workspace'], res['threads']

    def _start(self, tok: str, rid: str, thr: dict[str, Any]) -> None:
        self.assertEqual(
            self._call(
                'question.start',
                {'workspace': tok, 'requestId': rid, 'thread': thr, 'modelId': _MODEL_ID, 'effort': None},
            ).get('result'),
            {},
        )

    def _poll(self, tok: str, rid: str, timeout: float = 20.0) -> list[dict[str, Any]]:
        events, deadline = [], time.monotonic() + timeout
        while time.monotonic() < deadline:
            t0 = time.monotonic()
            res = self._call('question.poll', {'workspace': tok, 'requestId': rid})['result']
            self.assertLess(time.monotonic() - t0, 2.0, 'question.poll must be short-polling')
            events.extend(res['events'])
            if res['done']:
                return events
            time.sleep(0.05)
        self.fail(f'{rid} timed out: {events}')

    def test_token_validation_vault_roundtrip_and_models(self) -> None:
        self.assertEqual(
            self._call('question.save', {'workspace': 'bad', 'threads': []})['error']['code'], rpc.INVALID_PARAMS
        )
        tok, threads = self._load()
        self.assertEqual(threads, [])
        sample = _thread('t-save-1', q='加密保存测试？', updated=1766817600123)
        for m, p in (
            ('question.save', {'threads': []}),
            ('question.save', {'workspace': 'x', 'threads': []}),
            ('question.models', {}),
            ('question.models', {'workspace': 'x'}),
            ('question.start', {'requestId': 'r1', 'thread': sample, 'modelId': _MODEL_ID, 'effort': None}),
            ('question.poll', {'workspace': 'x', 'requestId': 'r1'}),
            ('question.stop', {'requestId': 'r1'}),
        ):
            self.assertEqual(self._call(m, p).get('error', {}).get('code'), rpc.INVALID_PARAMS, m)
        self.assertEqual(
            self._call(
                'question.save',
                {'workspace': tok, 'threads': [sample, {**_thread('t-empty', scope='library'), 'turns': []}]},
            )['result'],
            {},
        )
        raw = (self.ws / 'side-questions' / 'history.enc').read_bytes()
        self.assertNotIn('加密保存测试'.encode('utf-8'), raw)
        self.assertNotIn(_KEY.encode('utf-8'), raw)
        other = rpc.RpcServer(lambda _w: None, self.ws, max_workers=2)
        try:
            got = other.dispatch({'jsonrpc': '2.0', 'id': 2, 'method': 'question.load', 'params': {}})['result'][
                'threads'
            ]
            self.assertEqual(
                [(t['id'], t['updated'], t['turns'][0]['question']) for t in got],
                [('t-save-1', 1766817600123, '加密保存测试？')],
            )
        finally:
            other.close()
        models = self._call('question.models', {'workspace': tok})
        self.assertNotIn(_KEY, json.dumps(models))
        entry = next((m for m in models['result']['models'] if m['id'] == _MODEL_ID), None)
        self.assertIsNotNone(entry)
        self.assertEqual(set(entry), {'id', 'label', 'kind', 'model', 'efforts'})
        self.assertEqual((entry['kind'], entry['model']), ('openai', _MODEL))
        self.assertIsInstance(entry['efforts'], list)

    def test_selection_scope_subprocess_reasoning_and_answer(self) -> None:
        tok, _ = self._load()
        self.http.queue({'reasoning': '先聚焦选区陈述。', 'content': '这是基于选区的合成回答。'})
        self._start(
            tok,
            'sel-1',
            _thread(
                't-sel',
                scope='selection',
                q='概括选区。',
                quotes=[
                    {
                        'id': 'src-1',
                        'noteID': 'data:555',
                        'title': '牛顿迭代法',
                        'quote': _QUOTE,
                        'heading': '收敛阶',
                        'anchor': None,
                    },
                ],
            ),
        )
        events = self._poll(tok, 'sel-1')
        kinds = [e['kind'] for e in events]
        for k in ('window', 'usage', 'summary', 'answer'):
            self.assertIn(k, kinds)
        self.assertNotIn('tool', kinds)
        self.assertNotIn('error', kinds)
        self.assertNotIn(_KEY, json.dumps(events, ensure_ascii=False))
        by_k = {k: [e['text'] for e in events if e['kind'] == k] for k in set(kinds)}
        self.assertEqual(
            (by_k['window'], by_k['summary'], by_k['answer']),
            (['32768'], ['先聚焦选区陈述。'], ['这是基于选区的合成回答。']),
        )
        self.assertEqual(self.http.models, [f'Bearer {_KEY}'])
        self.assertEqual(len(self.http.chats), 1)
        self.assertEqual(self.http.chats[0][0], f'Bearer {_KEY}')
        prompt, _ = _prompt_parts(self.http.chats[0][1])
        self.assertIn(_QUOTE, prompt)
        for s in (
            'SUMMARY_555_SENTINEL',
            'TRANSCRIPT_555_SENTINEL',
            'ANNOTATION_555_SENTINEL',
            'OTHER_NOTE_999_SENTINEL',
        ):
            self.assertNotIn(s, prompt)

    def test_note_scope_tool_calls_figure_refusal_reasoning_and_title(self) -> None:
        tok, _ = self._load()
        self.http.queue(
            {'reasoning': '先查阅本课转写。', 'content': '{"read":"data:555","kind":"transcript","offset":0}'},
            {'content': '{"read":"data:555","kind":"figures","index":1}'},
            {'content': '{"read":"data:999","kind":"summary","offset":0}'},
            {
                'reasoning': '跨课查询被拒，按授权作答。',
                'content': '牛顿法局部二阶收敛。\n<!--sq-title:牛顿收敛性-->',
            },
        )
        self._start(
            tok,
            'tool-1',
            _thread(
                't-note',
                scope='note',
                q='总结收敛性。',
                transcript=True,
                annotations=True,
                figures=True,
                suggest_title=True,
            ),
        )
        events = self._poll(tok, 'tool-1')
        self.assertNotIn(_KEY, json.dumps(events, ensure_ascii=False))
        self.assertFalse(any(e['kind'] == 'error' for e in events), events)
        tools = [e['text'] for e in events if e['kind'] == 'tool']
        self.assertEqual(len(tools), 3)
        self.assertIn('转写', tools[0])
        self.assertIn('图1', tools[1])
        self.assertEqual(tools[2], '未授权或资料不可用')
        refs = [e['text'] for e in events if e['kind'] == 'reference']
        self.assertIn('data:555', refs)
        self.assertFalse(any('data:999' in r for r in refs))
        sums = [e['text'] for e in events if e['kind'] == 'summary']
        self.assertTrue(any('先查阅本课转写' in s for s in sums) and any('跨课查询被拒' in s for s in sums))
        self.assertEqual(
            (
                [e['text'] for e in events if e['kind'] == 'title'],
                [e['text'] for e in events if e['kind'] == 'answer'],
            ),
            (['牛顿收敛性'], ['牛顿法局部二阶收敛。']),
        )
        (p0, _), (p1, _), (p2, imgs2), (p3, _) = (_prompt_parts(b) for _, b in self.http.chats)
        self.assertIn('SUMMARY_555_SENTINEL', p0)
        self.assertNotIn('OTHER_NOTE_999_SENTINEL', p0)
        self.assertIn('TRANSCRIPT_555_SENTINEL', p1)
        self.assertEqual(imgs2, [f'data:image/png;base64,{_PNG}'])
        self.assertNotIn('OTHER_NOTE_999_SENTINEL', p2)
        self.assertIn('本次查询被拒绝', p3)
        self.assertNotIn('OTHER_NOTE_999_SENTINEL', p3)

    def test_stop_cancels_subprocess_and_rpc_stays_healthy(self) -> None:
        tok, _ = self._load()
        self.http.reset(hold=True)
        self.http.queue({'hold': True, 'content': 'SHOULD_NOT_ARRIVE'})
        self._start(tok, 'stop-1', _thread('t-stop', q='慢响应测试'))
        self.assertTrue(self.http.started.wait(timeout=10.0), 'worker did not reach loopback server')
        t0 = time.monotonic()
        self.assertFalse(self._call('question.poll', {'workspace': tok, 'requestId': 'stop-1'})['result']['done'])
        self.assertLess(time.monotonic() - t0, 2.0)

        def rec_ops() -> tuple[dict[str, Any], ...]:
            t = time.monotonic()
            out = (
                self._call('status.get')['result'],
                self._call('queue.enqueue', {'lecture_ids': ['data:556']})['result'],
                self._call('queue.pause')['result'],
                self._call('queue.resume')['result'],
            )
            self.assertLess(time.monotonic() - t, 2.0, 'recognition RPC stalled during stop')
            return out

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_stop = pool.submit(self._call, 'question.stop', {'workspace': tok, 'requestId': 'stop-1'})
            f_rec = pool.submit(rec_ops)
            stop_resp, (st, enq, paused, resumed) = f_stop.result(timeout=5.0), f_rec.result(timeout=5.0)
        self.assertEqual(stop_resp.get('result'), {})
        self.assertTrue(st['running'])
        self.assertEqual(st['active_job'], 'job-555')
        self.assertIn('job-data:556', [j['id'] for j in enq['jobs']])
        self.assertTrue(paused['pausing'])
        self.assertFalse(resumed['paused'])
        self.assertFalse(any(e['text'] == 'SHOULD_NOT_ARRIVE' for e in self._poll(tok, 'stop-1', timeout=5.0)))
        self.http.release()
        self.assertTrue(self._call('rpc.ping')['result']['pong'])
        saved = _thread('t-after-stop', q='停止后仍可保存')
        self.assertEqual(self._call('question.save', {'workspace': tok, 'threads': [saved]})['result'], {})
        self.assertEqual([t['id'] for t in self._load()[1]], ['t-after-stop'])
        self.http.reset()
        self.http.queue({'reasoning': '恢复正常。', 'content': '新提问成功。'})
        self._start(tok, 'after-1', saved)
        after = self._poll(tok, 'after-1')
        self.assertEqual(
            (
                [e['text'] for e in after if e['kind'] == 'answer'],
                [e['text'] for e in after if e['kind'] == 'summary'],
            ),
            (['新提问成功。'], ['恢复正常。']),
        )


if __name__ == '__main__':
    unittest.main()

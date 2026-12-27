"""End-to-end synthetic integration tests for Windows side-question RPC.

Exercises the real RpcServer -> QuestionService -> python -m windows_app.question_worker
subprocess -> QuestionVault/QuestionRepository -> src.ai.side_question pipeline
against a temporary workspace and a loopback-only mock OpenAI HTTP server.
"""
from __future__ import annotations

import ipaddress
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
import unittest
from unittest.mock import patch

from scripts.local_history import annotations as ann_mod
from scripts.local_history.storage import Store
from windows_app import rpc
from windows_app.settings import Settings

_SYNTH_KEY = 'sk-synth-test-only-0001'
_SYNTH_MODEL = 'synth-model'
_SYNTH_MODEL_ID = 'service:svc-synth'
_PNG_1X1_B64 = (
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII='
)
_SUMMARY_555 = '## 收敛阶\n\nSUMMARY_555_SENTINEL 牛顿法具有局部二阶收敛性。'
_TRANSCRIPT_555 = 'TRANSCRIPT_555_SENTINEL 老师讲解了牛顿法二阶收敛证明。'
_ANNOTATION_555 = 'ANNOTATION_555_SENTINEL 考试重点批注'
_OTHER_999 = '## 其他课程\n\nOTHER_NOTE_999_SENTINEL 不应被访问。'
_QUOTE_TEXT = 'SELECTION_QUOTE_SENTINEL 局部二阶收敛性'

_GUARD_SOURCE = """
import ipaddress
import socket

_orig_connect = socket.socket.connect
_orig_connect_ex = socket.socket.connect_ex
_orig_create_connection = socket.create_connection

def _is_loopback_host(host):
    if host is None:
        return True
    if isinstance(host, bytes):
        host = host.decode('ascii', errors='ignore')
    if not isinstance(host, str):
        return False
    low = host.strip().lower().rstrip('.')
    if low == 'localhost':
        return True
    try:
        return ipaddress.ip_address(low).is_loopback
    except ValueError:
        return False

def _check_address(addr):
    if isinstance(addr, tuple) and addr:
        if not _is_loopback_host(addr[0]):
            raise RuntimeError(f'non-loopback blocked: {addr[0]}')

def _guarded_connect(self, address):
    _check_address(address)
    return _orig_connect(self, address)

def _guarded_connect_ex(self, address):
    _check_address(address)
    return _orig_connect_ex(self, address)

def _guarded_create_connection(address, *args, **kwargs):
    _check_address(address)
    return _orig_create_connection(address, *args, **kwargs)

socket.socket.connect = _guarded_connect
socket.socket.connect_ex = _guarded_connect_ex
socket.create_connection = _guarded_create_connection
"""


def _is_loopback_host(host: Any) -> bool:
    if host is None:
        return True
    if isinstance(host, bytes):
        host = host.decode('ascii', errors='ignore')
    if not isinstance(host, str):
        return False
    low = host.strip().lower().rstrip('.')
    if low == 'localhost':
        return True
    try:
        return ipaddress.ip_address(low).is_loopback
    except ValueError:
        return False


def _prompt_text(body: dict[str, Any]) -> str:
    parts: list[str] = []
    for msg in body.get('messages') or []:
        content = msg.get('content')
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get('type') == 'text':
                    parts.append(str(item.get('text') or ''))
    return '\n'.join(parts)


def _prompt_image_urls(body: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    for msg in body.get('messages') or []:
        content = msg.get('content')
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get('type') == 'image_url':
                    url = (item.get('image_url') or {}).get('url')
                    if isinstance(url, str):
                        urls.append(url)
    return urls


def _make_thread(
    thread_id: str,
    *,
    note_id: str = 'data:555',
    scope: str = 'selection',
    question: str = '请简要解释这个结论。',
    quotes: list[dict[str, Any]] | None = None,
    transcript: bool = False,
    annotations: bool = False,
    figures: bool = False,
    web: bool = False,
    suggest_title: bool = False,
    updated_ms: int | None = None,
) -> dict[str, Any]:
    now_ms = int(time.time() * 1000) if updated_ms is None else updated_ms
    sources = list(quotes or [])
    return {
        'id': thread_id,
        'noteID': note_id,
        'title': '新对话',
        'updated': now_ms,
        'archived': False,
        'explicitlyCreated': False,
        'draft': '',
        'sources': [],
        'turns': [{
            'id': f'{thread_id}-turn-1',
            'question': question,
            'sources': sources,
            'model': _SYNTH_MODEL,
            'answer': '',
            'tools': [],
            'activity': None,
            'reasoning': None,
            'references': [],
            'favorite': False,
            'error': None,
            'origin': note_id,
        }],
        'contextID': note_id,
        'scope': scope,
        'extras': [],
        'transcript': transcript,
        'annotations': annotations,
        'figures': figures,
        'web': web,
        'suggestTitle': suggest_title,
    }


def _seed_workspace(ws: Path, base_url: str) -> None:
    settings = Settings(ws)
    key = settings.load()['local_key']
    settings.save({
        'ai_profiles': {
            'primary': 'svc-synth',
            'services': [{
                'id': 'svc-synth',
                'name': 'Synthetic Loopback',
                'kind': 'openai',
                'base': base_url,
                'key': _SYNTH_KEY,
                'model': _SYNTH_MODEL,
                'maxTokens': 2048,
            }],
        },
    })

    cache = Store(ws / 'notes-cache', key)
    cache.save('lecture-555.enc', {
        'id': 'data:555',
        'sub_id': '555',
        'course_id': '101',
        'course_title': '数值分析',
        'date': '2026-12-10',
        'title': '牛顿迭代法',
        'term_label': '2026-2027 秋季学期',
        'source': 'data',
        'summary': _SUMMARY_555,
        'transcript': _TRANSCRIPT_555,
        'figures': {
            'figures': [{
                'id': 'figsynth0001',
                'caption': 'SYNTH_BOARD_FIG 收敛曲线',
                'seconds': 60,
                'mime': 'image/png',
                'data': _PNG_1X1_B64,
            }],
        },
    })
    cache.save('lecture-999.enc', {
        'id': 'data:999',
        'sub_id': '999',
        'course_id': '999',
        'course_title': '其他课程',
        'date': '2026-12-11',
        'title': '无关章节',
        'term_label': '2026-2027 秋季学期',
        'source': 'data',
        'summary': _OTHER_999,
        'transcript': 'OTHER_TRANSCRIPT_999',
        'figures': {'figures': []},
    })
    cache.save('index.enc', {
        'lectures': [
            {
                'id': 'data:555',
                'sub_id': '555',
                'course_id': '101',
                'course_title': '数值分析',
                'date': '2026-12-10',
                'title': '牛顿迭代法',
                'term_label': '2026-2027 秋季学期',
                'source': 'data',
                'figures': 1,
            },
            {
                'id': 'data:999',
                'sub_id': '999',
                'course_id': '999',
                'course_title': '其他课程',
                'date': '2026-12-11',
                'title': '无关章节',
                'term_label': '2026-2027 秋季学期',
                'source': 'data',
                'figures': 0,
            },
        ],
    })
    ann_mod.upsert_item(Store(ws / 'annotations', key), {
        'note_id': 'data:555',
        'sub_id': '555',
        'course_id': '101',
        'course_title': '数值分析',
        'date': '2026-12-10',
        'lecture_title': '牛顿迭代法',
        'kind': 'highlight',
        'tag': '待复习',
        'quote': '局部二阶收敛性',
        'note': _ANNOTATION_555,
    })


class _LoopbackOpenAIServer:
    """Thread-safe loopback-only mock OpenAI server."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.steps: list[dict[str, Any]] = []
        self.chat_requests: list[tuple[str, dict[str, Any]]] = []
        self.model_requests: list[str] = []
        self.request_started = threading.Event()
        self._release = threading.Event()
        self._release.set()
        self.closed = False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, _format: str, *_args: Any) -> None:
                return

            def _send_json(self, code: int, payload: dict[str, Any]) -> None:
                raw = json.dumps(payload, ensure_ascii=False).encode('utf-8')
                self.send_response(code)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(raw)))
                self.send_header('Connection', 'close')
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:  # noqa: N802
                if self.path != '/v1/models':
                    self._send_json(404, {'error': 'not found'})
                    return
                with outer._lock:
                    outer.model_requests.append(self.headers.get('Authorization', ''))
                self._send_json(200, {
                    'data': [{'id': _SYNTH_MODEL, 'context_window': 32768}],
                })

            def do_POST(self) -> None:  # noqa: N802
                if self.path != '/v1/chat/completions':
                    self._send_json(404, {'error': 'not found'})
                    return
                length = int(self.headers.get('Content-Length', '0') or '0')
                body = json.loads(self.rfile.read(length).decode('utf-8'))
                auth = self.headers.get('Authorization', '')
                with outer._lock:
                    outer.chat_requests.append((auth, body))
                    step = outer.steps.pop(0) if outer.steps else {
                        'content': 'DEFAULT_SYNTH_ANSWER',
                        'reasoning': '',
                    }
                    hold = bool(step.get('hold'))
                if hold:
                    outer.request_started.set()
                    outer._release.wait(timeout=15.0)
                    if outer.closed:
                        return
                try:
                    self._send_json(200, {
                        'choices': [{
                            'finish_reason': 'stop',
                            'message': {
                                'content': step['content'],
                                'reasoning_content': step.get('reasoning', ''),
                            },
                        }],
                        'usage': {'prompt_tokens': 42, 'completion_tokens': 24},
                    })
                except OSError:
                    # Expected when the worker is terminated mid-request.
                    return

        self._server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self._server.daemon_threads = True
        port = self._server.server_address[1]
        self.base_url = f'http://127.0.0.1:{port}/v1'
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def queue(self, *steps: dict[str, Any]) -> None:
        with self._lock:
            self.steps.extend(steps)

    def arm_hold(self) -> None:
        self.request_started.clear()
        self._release.clear()

    def release(self) -> None:
        self._release.set()

    def reset_records(self) -> None:
        with self._lock:
            self.steps.clear()
            self.chat_requests.clear()
            self.model_requests.clear()
        self.request_started.clear()
        self._release.set()

    def close(self) -> None:
        self.closed = True
        self._release.set()
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=3.0)


class WindowsQuestionRpcTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.workspace = self.root / 'workspace'
        self.workspace.mkdir()
        self.fake_home = self.root / 'home'
        self.fake_home.mkdir()
        self.fake_appdata = self.root / 'appdata'
        self.fake_appdata.mkdir()
        self.empty_bin = self.root / 'empty-bin'
        self.empty_bin.mkdir()
        self.guard_dir = self.root / 'net-guard'
        self.guard_dir.mkdir()
        (self.guard_dir / 'sitecustomize.py').write_text(_GUARD_SOURCE, encoding='utf-8')

        self.http = _LoopbackOpenAIServer()
        self._patches = []

        orig_connect = socket.socket.connect
        orig_connect_ex = socket.socket.connect_ex
        orig_create_conn = socket.create_connection

        def guard_addr(addr: Any) -> None:
            if isinstance(addr, tuple) and addr and not _is_loopback_host(addr[0]):
                raise RuntimeError(f'non-loopback blocked: {addr[0]}')

        def g_connect(sock: socket.socket, addr: Any) -> Any:
            guard_addr(addr)
            return orig_connect(sock, addr)

        def g_connect_ex(sock: socket.socket, addr: Any) -> Any:
            guard_addr(addr)
            return orig_connect_ex(sock, addr)

        def g_create_conn(addr: Any, *args: Any, **kwargs: Any) -> Any:
            guard_addr(addr)
            return orig_create_conn(addr, *args, **kwargs)

        existing_py_path = os.environ.get('PYTHONPATH', '')
        py_path = (
            f'{self.guard_dir}{os.pathsep}{existing_py_path}'
            if existing_py_path
            else str(self.guard_dir)
        )
        if os.name == 'nt' and os.environ.get('SYSTEMROOT'):
            safe_path = str(Path(os.environ['SYSTEMROOT']) / 'System32')
        else:
            safe_path = str(self.empty_bin)
        env_overrides = {
            'HOME': str(self.fake_home),
            'USERPROFILE': str(self.fake_home),
            'LOCALAPPDATA': str(self.fake_appdata),
            'APPDATA': str(self.fake_appdata),
            'PATH': safe_path,
            'PYTHONPATH': py_path,
            'HTTP_PROXY': '',
            'HTTPS_PROXY': '',
            'ALL_PROXY': '',
            'NO_PROXY': '127.0.0.1,localhost',
            'ICOURSE_MCP_HOME': str(self.fake_home),
            'ICOURSE_MCP_APPDATA': str(self.fake_appdata),
        }

        self._patches = [
            patch.dict(os.environ, env_overrides, clear=False),
            patch('socket.socket.connect', g_connect),
            patch('socket.socket.connect_ex', g_connect_ex),
            patch('socket.create_connection', g_create_conn),
            patch('src.ai.agy_provider.find_agy_executable', return_value=None),
            patch('src.ai.cli_provider.executable', side_effect=RuntimeError('CLI disabled in test')),
            patch('src.ai.cli_provider.launch', side_effect=AssertionError('CLI launch forbidden in test')),
        ]
        for p in self._patches:
            p.start()

        _seed_workspace(self.workspace, self.http.base_url)
        self.server = rpc.RpcServer(lambda _w: None, self.workspace, max_workers=4)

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
        payload: dict[str, Any] = {'jsonrpc': '2.0', 'id': req_id, 'method': method}
        if params is not None:
            payload['params'] = params
        return self.server.dispatch(payload)

    def _load_token(self) -> tuple[str, list[dict[str, Any]]]:
        resp = self._call('question.load', {})
        self.assertIn('result', resp, resp)
        token = resp['result']['workspace']
        threads = resp['result']['threads']
        self.assertIsInstance(token, str)
        self.assertTrue(token)
        self.assertIsInstance(threads, list)
        return token, threads

    def _poll_until_done(
        self,
        token: str,
        request_id: str,
        timeout: float = 20.0,
    ) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            t0 = time.monotonic()
            resp = self._call('question.poll', {'workspace': token, 'requestId': request_id})
            elapsed = time.monotonic() - t0
            self.assertIn('result', resp, resp)
            self.assertLess(elapsed, 2.0, 'question.poll must be short-polling')
            events.extend(resp['result']['events'])
            if resp['result']['done']:
                return events
            time.sleep(0.05)
        self.fail(f'question {request_id} did not finish within {timeout}s; events={events}')

    def test_token_validation_vault_roundtrip_and_models(self) -> None:
        # Reject missing/invalid workspace token before load.
        pre_save = self._call('question.save', {'workspace': 'bad', 'threads': []})
        self.assertEqual(pre_save['error']['code'], rpc.INVALID_PARAMS)

        token, threads = self._load_token()
        self.assertEqual(threads, [])

        # All mutating/query methods require the opaque workspace token.
        sample_thread = _make_thread('t-save-1', question='加密保存测试？', updated_ms=1766817600123)
        for method, params in (
            ('question.save', {'threads': []}),
            ('question.save', {'workspace': 'wrong-token', 'threads': []}),
            ('question.models', {}),
            ('question.models', {'workspace': 'wrong-token'}),
            ('question.start', {'requestId': 'r1', 'thread': sample_thread, 'modelId': _SYNTH_MODEL_ID, 'effort': None}),
            ('question.poll', {'workspace': 'wrong-token', 'requestId': 'r1'}),
            ('question.stop', {'requestId': 'r1'}),
        ):
            err = self._call(method, params)
            self.assertIn('error', err, f'{method} accepted missing/bad token: {err}')
            self.assertEqual(err['error']['code'], rpc.INVALID_PARAMS)

        # Save one real thread plus one empty draft (which QuestionVault must filter out).
        empty_draft = _make_thread('t-empty', note_id='data:555', scope='library')
        empty_draft['turns'] = []
        saved = self._call('question.save', {'workspace': token, 'threads': [sample_thread, empty_draft]})
        self.assertEqual(saved['result'], {})

        enc_path = self.workspace / 'side-questions' / 'history.enc'
        self.assertTrue(enc_path.is_file())
        raw_bytes = enc_path.read_bytes()
        self.assertNotIn('加密保存测试'.encode('utf-8'), raw_bytes)
        self.assertNotIn(_SYNTH_KEY.encode('utf-8'), raw_bytes)

        # Fresh RpcServer instance must decrypt saved threads cleanly with a new token.
        other_server = rpc.RpcServer(lambda _w: None, self.workspace, max_workers=2)
        try:
            reloaded = other_server.dispatch({'jsonrpc': '2.0', 'id': 2, 'method': 'question.load', 'params': {}})
            self.assertIn('result', reloaded, reloaded)
            loaded_threads = reloaded['result']['threads']
            self.assertEqual(len(loaded_threads), 1)
            self.assertEqual(loaded_threads[0]['id'], 't-save-1')
            self.assertEqual(loaded_threads[0]['updated'], 1766817600123)
            self.assertEqual(loaded_threads[0]['turns'][0]['question'], '加密保存测试？')
        finally:
            other_server.close()

        # Models list exposes synthetic loopback service without leaking API key.
        models_resp = self._call('question.models', {'workspace': token})
        self.assertIn('result', models_resp, models_resp)
        models = models_resp['result']['models']
        self.assertNotIn(_SYNTH_KEY, json.dumps(models_resp))
        entry = next((m for m in models if m['id'] == _SYNTH_MODEL_ID), None)
        self.assertIsNotNone(entry, f'missing synthetic model in {models}')
        self.assertEqual(set(entry.keys()), {'id', 'label', 'kind', 'model', 'efforts'})
        self.assertEqual(entry['kind'], 'openai')
        self.assertEqual(entry['model'], _SYNTH_MODEL)
        self.assertIsInstance(entry['efforts'], list)

    def test_selection_scope_subprocess_reasoning_and_answer(self) -> None:
        token, _ = self._load_token()
        self.http.queue({
            'reasoning': '先聚焦选区陈述，不读取任何外部笔记。',
            'content': '这是基于选区的合成回答。',
        })
        thread = _make_thread(
            't-selection',
            note_id='data:555',
            scope='selection',
            question='请用一句话概括这段选区。',
            quotes=[{
                'id': 'src-1',
                'noteID': 'data:555',
                'title': '牛顿迭代法',
                'quote': _QUOTE_TEXT,
                'heading': '收敛阶',
                'anchor': None,
            }],
        )
        start = self._call('question.start', {
            'workspace': token,
            'requestId': 'sel-1',
            'thread': thread,
            'modelId': _SYNTH_MODEL_ID,
            'effort': None,
        })
        self.assertEqual(start.get('result'), {}, start)

        events = self._poll_until_done(token, 'sel-1')
        kinds = [e['kind'] for e in events]
        self.assertIn('window', kinds)
        self.assertIn('usage', kinds)
        self.assertIn('summary', kinds)
        self.assertIn('answer', kinds)
        self.assertNotIn('tool', kinds)
        self.assertNotIn('error', kinds)
        self.assertNotIn(_SYNTH_KEY, json.dumps(events, ensure_ascii=False))

        by_kind = {k: [e['text'] for e in events if e['kind'] == k] for k in set(kinds)}
        self.assertEqual(by_kind['window'], ['32768'])
        self.assertEqual(by_kind['summary'], ['先聚焦选区陈述，不读取任何外部笔记。'])
        self.assertEqual(by_kind['answer'], ['这是基于选区的合成回答。'])

        # Confirm the subprocess queried the loopback /models endpoint and /chat/completions.
        self.assertEqual(len(self.http.model_requests), 1)
        self.assertEqual(self.http.model_requests[0], f'Bearer {_SYNTH_KEY}')
        self.assertEqual(len(self.http.chat_requests), 1)
        auth, body = self.http.chat_requests[0]
        self.assertEqual(auth, f'Bearer {_SYNTH_KEY}')
        prompt = _prompt_text(body)
        self.assertIn(_QUOTE_TEXT, prompt)
        self.assertNotIn('SUMMARY_555_SENTINEL', prompt)
        self.assertNotIn('TRANSCRIPT_555_SENTINEL', prompt)
        self.assertNotIn('ANNOTATION_555_SENTINEL', prompt)
        self.assertNotIn('OTHER_NOTE_999_SENTINEL', prompt)

    def test_note_scope_tool_calls_figure_refusal_reasoning_and_title(self) -> None:
        token, _ = self._load_token()
        self.http.queue(
            {
                'reasoning': '先查阅本课转写确认证明细节。',
                'content': '{"read":"data:555","kind":"transcript","offset":0}',
            },
            {
                'content': '{"read":"data:555","kind":"figures","index":1}',
            },
            {
                'content': '{"read":"data:999","kind":"summary","offset":0}',
            },
            {
                'reasoning': '跨课查询已被拒绝，基于授权资料作答。',
                'content': '牛顿法在单根附近具有局部二阶收敛性。\n<!--sq-title:牛顿收敛性-->',
            },
        )
        thread = _make_thread(
            't-note-tools',
            note_id='data:555',
            scope='note',
            question='结合转写和板书总结收敛性。',
            transcript=True,
            annotations=True,
            figures=True,
            suggest_title=True,
        )
        start = self._call('question.start', {
            'workspace': token,
            'requestId': 'tool-1',
            'thread': thread,
            'modelId': _SYNTH_MODEL_ID,
            'effort': None,
        })
        self.assertEqual(start.get('result'), {}, start)

        events = self._poll_until_done(token, 'tool-1')
        self.assertNotIn(_SYNTH_KEY, json.dumps(events, ensure_ascii=False))
        self.assertFalse(any(e['kind'] == 'error' for e in events), events)

        tools = [e['text'] for e in events if e['kind'] == 'tool']
        self.assertEqual(len(tools), 3, events)
        self.assertIn('转写', tools[0])
        self.assertIn('图1', tools[1])
        self.assertEqual(tools[2], '未授权或资料不可用')

        refs = [e['text'] for e in events if e['kind'] == 'reference']
        self.assertIn('data:555', refs)
        self.assertFalse(any('data:999' in r for r in refs))

        summaries = [e['text'] for e in events if e['kind'] == 'summary']
        self.assertTrue(any('先查阅本课转写' in s for s in summaries))
        self.assertTrue(any('跨课查询已被拒绝' in s for s in summaries))

        titles = [e['text'] for e in events if e['kind'] == 'title']
        self.assertEqual(titles, ['牛顿收敛性'])

        answers = [e['text'] for e in events if e['kind'] == 'answer']
        self.assertEqual(answers, ['牛顿法在单根附近具有局部二阶收敛性。'])

        self.assertEqual(len(self.http.chat_requests), 4)
        p0 = _prompt_text(self.http.chat_requests[0][1])
        p1 = _prompt_text(self.http.chat_requests[1][1])
        p2 = _prompt_text(self.http.chat_requests[2][1])
        p3 = _prompt_text(self.http.chat_requests[3][1])
        self.assertIn('SUMMARY_555_SENTINEL', p0)
        self.assertNotIn('OTHER_NOTE_999_SENTINEL', p0)
        self.assertIn('TRANSCRIPT_555_SENTINEL', p1)
        image_urls = _prompt_image_urls(self.http.chat_requests[2][1])
        self.assertEqual(len(image_urls), 1)
        self.assertEqual(image_urls[0], f'data:image/png;base64,{_PNG_1X1_B64}')
        self.assertNotIn('OTHER_NOTE_999_SENTINEL', p2)
        self.assertIn('本次查询被拒绝', p3)
        self.assertNotIn('OTHER_NOTE_999_SENTINEL', p3)

    def test_stop_cancels_subprocess_and_rpc_stays_healthy(self) -> None:
        token, _ = self._load_token()
        self.http.arm_hold()
        self.http.queue({'hold': True, 'content': 'SHOULD_NOT_ARRIVE'})

        slow_thread = _make_thread('t-stop', note_id='data:555', scope='selection', question='慢响应测试')
        start = self._call('question.start', {
            'workspace': token,
            'requestId': 'stop-1',
            'thread': slow_thread,
            'modelId': _SYNTH_MODEL_ID,
            'effort': None,
        })
        self.assertEqual(start.get('result'), {}, start)

        self.assertTrue(
            self.http.request_started.wait(timeout=10.0),
            'worker subprocess did not reach loopback HTTP server',
        )
        t0 = time.monotonic()
        mid_poll = self._call('question.poll', {'workspace': token, 'requestId': 'stop-1'})
        self.assertLess(time.monotonic() - t0, 2.0)
        self.assertFalse(mid_poll['result']['done'])

        stop_resp = self._call('question.stop', {'workspace': token, 'requestId': 'stop-1'})
        self.assertEqual(stop_resp.get('result'), {}, stop_resp)

        events = self._poll_until_done(token, 'stop-1', timeout=5.0)
        self.assertFalse(any(e['text'] == 'SHOULD_NOT_ARRIVE' for e in events))

        # Unblock the mock server handler and verify RpcServer remains fully usable.
        self.http.release()
        ping = self._call('rpc.ping')
        self.assertTrue(ping['result']['pong'])

        saved_thread = _make_thread('t-after-stop', question='停止后仍可保存')
        self.assertEqual(
            self._call('question.save', {'workspace': token, 'threads': [saved_thread]})['result'],
            {},
        )
        _, reloaded = self._load_token()
        self.assertEqual([t['id'] for t in reloaded], ['t-after-stop'])

        self.http.reset_records()
        self.http.queue({'reasoning': '恢复正常。', 'content': '停止后的新提问成功。'})
        after_start = self._call('question.start', {
            'workspace': token,
            'requestId': 'after-1',
            'thread': saved_thread,
            'modelId': _SYNTH_MODEL_ID,
            'effort': None,
        })
        self.assertEqual(after_start.get('result'), {}, after_start)
        after_events = self._poll_until_done(token, 'after-1')
        self.assertEqual(
            [e['text'] for e in after_events if e['kind'] == 'answer'],
            ['停止后的新提问成功。'],
        )
        self.assertEqual(
            [e['text'] for e in after_events if e['kind'] == 'summary'],
            ['恢复正常。'],
        )


if __name__ == '__main__':
    unittest.main()

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

from windows_app.questions import QUESTION_TIMEOUT_SECONDS, QuestionService
from windows_app.rpc_errors import APP_ERROR, INVALID_PARAMS, RpcError


def _sample_thread(tid: str = 't1', note_id: str = 'n1', updated: int = 1735281707123) -> dict:
    return {
        'id': tid,
        'noteID': note_id,
        'title': '新对话',
        'updated': updated,
        'archived': False,
        'explicitlyCreated': False,
        'draft': '',
        'sources': [],
        'turns': [{
            'id': 'turn-1',
            'question': '什么是二阶收敛？',
            'sources': [],
            'model': 'test-model',
            'answer': '',
            'tools': [],
            'references': [],
            'favorite': False,
        }],
        'scope': 'library',
        'extras': [],
        'transcript': False,
        'annotations': False,
        'figures': False,
        'web': False,
    }


class _FakeVault:
    def __init__(self, initial: list | None = None, *, fail_load: Exception | None = None, fail_save: Exception | None = None):
        self.data = list(initial or [])
        self.fail_load = fail_load
        self.fail_save = fail_save
        self.active_saves = 0
        self.max_active_saves = 0
        self.save_calls = 0
        self._lock = threading.Lock()
        self.save_delay = 0.0

    def load(self) -> list:
        if self.fail_load is not None:
            raise self.fail_load
        return json.loads(json.dumps(self.data))

    def save(self, threads: list) -> None:
        with self._lock:
            self.active_saves += 1
            self.max_active_saves = max(self.max_active_saves, self.active_saves)
            self.save_calls += 1
        try:
            if self.save_delay:
                time.sleep(self.save_delay)
            if self.fail_save is not None:
                raise self.fail_save
            self.data = json.loads(json.dumps(threads))
        finally:
            with self._lock:
                self.active_saves -= 1


class _RecordingStdin:
    def __init__(self, log: list[str]) -> None:
        self.log = log
        self.data = bytearray()
        self.closed = False

    def write(self, chunk: bytes) -> int:
        self.log.append('stdin.write')
        self.data.extend(chunk)
        return len(chunk)

    def flush(self) -> None:
        self.log.append('stdin.flush')

    def close(self) -> None:
        self.log.append('stdin.close')
        self.closed = True


class _RecordingStdout:
    def __init__(self, lines: list[bytes]) -> None:
        self._lines = list(lines)
        self.closed = False

    def readline(self) -> bytes:
        if self._lines:
            return self._lines.pop(0)
        return b''

    def close(self) -> None:
        self.closed = True


class _FakeProc:
    def __init__(self, log: list[str], lines: list[bytes], returncode: int = 0) -> None:
        self.log = log
        self.stdin = _RecordingStdin(log)
        self.stdout = _RecordingStdout(lines)
        self.returncode: int | None = None
        self._final_rc = returncode
        self._handle = 12345
        self.pid = 99999

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.returncode = self._final_rc
        return self.returncode

    def terminate(self):
        self.log.append('proc.terminate')
        self.returncode = -15

    def kill(self):
        self.log.append('proc.kill')
        self.returncode = -9


class _FakeJob:
    def __init__(self, log: list[str], *, fail_assign: bool = False) -> None:
        self.log = log
        self.fail_assign = fail_assign
        self.assigned = []

    def assign(self, proc) -> None:
        self.log.append('job.assign')
        if self.fail_assign:
            raise OSError('assign denied')
        self.assigned.append(proc)

    def terminate(self) -> None:
        self.log.append('job.terminate')

    def close(self) -> None:
        self.log.append('job.close')


def _poll_until_done(handlers: dict, token: str, request_id: str, timeout: float = 10.0) -> list[dict]:
    events: list[dict] = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        res = handlers['question.poll']({'workspace': token, 'requestId': request_id})
        events.extend(res['events'])
        if res['done']:
            return events
        time.sleep(0.01)
    raise AssertionError(f'request {request_id} did not finish within {timeout}s')


class QuestionServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.ws = Path(self._tmp.name)

    def test_load_returns_opaque_token_and_other_methods_require_it(self) -> None:
        vault = _FakeVault([_sample_thread()])
        svc = QuestionService(
            self.ws,
            vault=vault,
            models_fn=lambda _ws: [{'id': 'm1', 'label': 'Model 1', 'kind': 'openai', 'model': 'gpt-x', 'efforts': []}],
        )
        self.addCleanup(svc.close)
        h = svc.handlers()

        loaded = h['question.load']({})
        token = loaded['workspace']
        self.assertIsInstance(token, str)
        self.assertTrue(len(token) >= 16)
        self.assertNotIn(str(self.ws), token)
        self.assertEqual(len(loaded['threads']), 1)

        for method, extra in (
            ('question.save', {'threads': []}),
            ('question.models', {}),
            ('question.start', {'requestId': 'r1', 'thread': _sample_thread(), 'modelId': 'm1', 'effort': None}),
            ('question.poll', {'requestId': 'r1'}),
            ('question.stop', {'requestId': 'r1'}),
        ):
            for bad_token in (None, '', 'wrong-token', 123, str(self.ws)):
                params = dict(extra)
                if bad_token is not None:
                    params['workspace'] = bad_token
                with self.assertRaises(RpcError) as ctx:
                    h[method](params)
                self.assertEqual(ctx.exception.code, INVALID_PARAMS)

    def test_prevent_overwrite_before_or_after_load_failure(self) -> None:
        vault = _FakeVault([_sample_thread()], fail_load=RuntimeError('decrypt secret-key failed'))
        svc = QuestionService(self.ws, vault=vault)
        self.addCleanup(svc.close)
        h = svc.handlers()

        # Load fails -> no internal message leaked.
        with self.assertRaises(RpcError) as ctx:
            h['question.load']({})
        self.assertEqual(ctx.exception.code, APP_ERROR)
        self.assertNotIn('secret-key', ctx.exception.message)

        # Even if token were known, save must be refused while vault is not loaded.
        token = svc._workspace_token
        with self.assertRaises(RpcError) as save_ctx:
            h['question.save']({'workspace': token, 'threads': []})
        self.assertEqual(save_ctx.exception.code, APP_ERROR)
        self.assertEqual(vault.save_calls, 0)

        # Succeeding load enables save; a later failed load blocks save again.
        vault.fail_load = None
        res = h['question.load']({})
        token = res['workspace']
        self.assertEqual(h['question.save']({'workspace': token, 'threads': [_sample_thread('t2')]}), {})
        self.assertEqual(vault.save_calls, 1)

        vault.fail_load = RuntimeError('corrupted')
        with self.assertRaises(RpcError):
            h['question.load']({})
        with self.assertRaises(RpcError):
            h['question.save']({'workspace': token, 'threads': []})
        self.assertEqual(vault.save_calls, 1)

    def test_save_is_serialized_and_validates_threads(self) -> None:
        vault = _FakeVault()
        vault.save_delay = 0.04
        svc = QuestionService(self.ws, vault=vault)
        self.addCleanup(svc.close)
        h = svc.handlers()
        token = h['question.load']({})['workspace']

        def do_save(idx: int):
            return h['question.save']({'workspace': token, 'threads': [_sample_thread(f't{idx}')]})

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(do_save, range(4)))
        self.assertEqual(results, [{}, {}, {}, {}])
        self.assertEqual(vault.max_active_saves, 1)
        self.assertEqual(vault.save_calls, 4)

        for bad_threads in ('not-a-list', [123], [{'id': 1, 'noteID': 'n1', 'updated': 10}], [{'id': 't1', 'noteID': 'n1', 'updated': True}]):
            with self.assertRaises(RpcError) as ctx:
                h['question.save']({'workspace': token, 'threads': bad_threads})
            self.assertEqual(ctx.exception.code, INVALID_PARAMS)

    def test_models_sanitizes_output(self) -> None:
        svc = QuestionService(
            self.ws,
            vault=_FakeVault(),
            models_fn=lambda _ws: [
                {'id': 'agy:default', 'label': 'AGY', 'kind': 'agy', 'model': 'default', 'efforts': ['low', 'high'], 'apiKey': 'should-strip'},
                {'id': '', 'kind': 'openai', 'model': 'bad'},
            ],
        )
        self.addCleanup(svc.close)
        h = svc.handlers()
        token = h['question.load']({})['workspace']
        models = h['question.models']({'workspace': token})['models']
        self.assertEqual(models, [{
            'id': 'agy:default',
            'label': 'AGY',
            'kind': 'agy',
            'model': 'default',
            'efforts': ['low', 'high'],
        }])

    def test_job_assigned_strictly_before_stdin_and_failure_blocks_stdin(self) -> None:
        log: list[str] = []
        created_proc: list[_FakeProc] = []

        def fake_popen(cmd, **kwargs):
            log.append('popen')
            proc = _FakeProc(log, [json.dumps({'kind': 'answer', 'text': 'ok'}).encode('utf-8') + b'\n'])
            created_proc.append(proc)
            return proc

        svc = QuestionService(
            self.ws,
            vault=_FakeVault(),
            popen=fake_popen,
            job_factory=lambda: _FakeJob(log),
            command=['python', '-m', 'windows_app.question_worker'],
        )
        self.addCleanup(svc.close)
        h = svc.handlers()
        token = h['question.load']({})['workspace']

        self.assertEqual(
            h['question.start']({
                'workspace': token,
                'requestId': 'job-order',
                'thread': _sample_thread(),
                'modelId': 'm1',
                'effort': 'high',
            }),
            {},
        )
        events = _poll_until_done(h, token, 'job-order')
        self.assertEqual(events, [{'kind': 'answer', 'text': 'ok'}])

        self.assertLess(log.index('job.assign'), log.index('stdin.write'))
        sent = json.loads(created_proc[0].stdin.data.decode('utf-8').strip())
        self.assertEqual(sent['workspacePath'], str(self.ws))
        self.assertEqual(sent['modelId'], 'm1')
        self.assertEqual(sent['effort'], 'high')
        self.assertEqual(sent['thread']['id'], 't1')

        # If assign fails, stdin must never be written and process must be terminated.
        fail_log: list[str] = []
        svc2 = QuestionService(
            self.ws,
            vault=_FakeVault(),
            popen=lambda cmd, **kwargs: _FakeProc(fail_log, []),
            job_factory=lambda: _FakeJob(fail_log, fail_assign=True),
        )
        self.addCleanup(svc2.close)
        h2 = svc2.handlers()
        token2 = h2['question.load']({})['workspace']
        with self.assertRaises(RpcError) as ctx:
            h2['question.start']({
                'workspace': token2,
                'requestId': 'job-fail',
                'thread': _sample_thread(),
                'modelId': 'm1',
                'effort': None,
            })
        self.assertEqual(ctx.exception.code, APP_ERROR)
        self.assertNotIn('stdin.write', fail_log)
        self.assertIn('job.terminate', fail_log)
        self.assertIn('proc.kill', fail_log)

    def test_isolated_short_polling_with_real_subprocesses(self) -> None:
        script = (
            'import json, sys\n'
            'req = json.loads(sys.stdin.readline())\n'
            'tid = req["thread"]["id"]\n'
            'for i in range(2):\n'
            '    print(json.dumps({"kind": "partial", "text": f"{tid}-{i}"}), flush=True)\n'
            'print(json.dumps({"kind": "answer", "text": f"done-{tid}"}), flush=True)\n'
        )
        svc = QuestionService(
            self.ws,
            vault=_FakeVault(),
            command=[sys.executable, '-c', script],
        )
        self.addCleanup(svc.close)
        h = svc.handlers()
        token = h['question.load']({})['workspace']

        h['question.start']({'workspace': token, 'requestId': 'req-a', 'thread': _sample_thread('A'), 'modelId': 'm', 'effort': None})
        h['question.start']({'workspace': token, 'requestId': 'req-b', 'thread': _sample_thread('B'), 'modelId': 'm', 'effort': None})

        events_a = _poll_until_done(h, token, 'req-a')
        events_b = _poll_until_done(h, token, 'req-b')
        self.assertEqual(events_a[-1], {'kind': 'answer', 'text': 'done-A'})
        self.assertEqual(events_b[-1], {'kind': 'answer', 'text': 'done-B'})
        self.assertTrue(all('A' in e['text'] for e in events_a))
        self.assertTrue(all('B' in e['text'] for e in events_b))

        # Drained / unknown requestId returns empty done result.
        self.assertEqual(h['question.poll']({'workspace': token, 'requestId': 'req-a'}), {'events': [], 'done': True})

    def test_timeout_and_stop_and_close_cleanup(self) -> None:
        self.assertEqual(QUESTION_TIMEOUT_SECONDS, 420.0)
        hang_script = 'import sys, time\nsys.stdin.readline()\ntime.sleep(60)\n'

        # Timeout test (shortened timeout injected)
        svc_timeout = QuestionService(
            self.ws,
            vault=_FakeVault(),
            command=[sys.executable, '-c', hang_script],
            timeout_seconds=0.25,
        )
        self.addCleanup(svc_timeout.close)
        ht = svc_timeout.handlers()
        tok_t = ht['question.load']({})['workspace']
        ht['question.start']({'workspace': tok_t, 'requestId': 'slow-1', 'thread': _sample_thread(), 'modelId': 'm', 'effort': None})
        events = _poll_until_done(ht, tok_t, 'slow-1', timeout=10.0)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['kind'], 'error')
        self.assertIn('超时', events[0]['text'])

        # Explicit stop test + duplicate active requestId rejection
        svc_stop = QuestionService(
            self.ws,
            vault=_FakeVault(),
            command=[sys.executable, '-c', hang_script],
        )
        self.addCleanup(svc_stop.close)
        hs = svc_stop.handlers()
        tok_s = hs['question.load']({})['workspace']
        hs['question.start']({'workspace': tok_s, 'requestId': 'stop-1', 'thread': _sample_thread(), 'modelId': 'm', 'effort': None})
        with self.assertRaises(RpcError) as dup_ctx:
            hs['question.start']({'workspace': tok_s, 'requestId': 'stop-1', 'thread': _sample_thread(), 'modelId': 'm', 'effort': None})
        self.assertEqual(dup_ctx.exception.code, INVALID_PARAMS)

        self.assertEqual(hs['question.stop']({'workspace': tok_s, 'requestId': 'stop-1'}), {})
        self.assertEqual(hs['question.stop']({'workspace': tok_s, 'requestId': 'stop-1'}), {})
        self.assertEqual(hs['question.poll']({'workspace': tok_s, 'requestId': 'stop-1'}), {'events': [], 'done': True})

        # Close terminates active worker and rejects further starts.
        hs['question.start']({'workspace': tok_s, 'requestId': 'close-1', 'thread': _sample_thread(), 'modelId': 'm', 'effort': None})
        started = time.monotonic()
        svc_stop.close()
        self.assertLess(time.monotonic() - started, 5.0)
        with self.assertRaises(RpcError) as closed_ctx:
            hs['question.start']({'workspace': tok_s, 'requestId': 'close-2', 'thread': _sample_thread(), 'modelId': 'm', 'effort': None})
        self.assertEqual(closed_ctx.exception.code, APP_ERROR)

    def test_nonzero_exit_without_answer_emits_safe_error(self) -> None:
        crash_script = 'import sys\nsys.stdin.readline()\nprint("not-json-secret", flush=True)\nsys.exit(2)\n'
        svc = QuestionService(
            self.ws,
            vault=_FakeVault(),
            command=[sys.executable, '-c', crash_script],
        )
        self.addCleanup(svc.close)
        h = svc.handlers()
        token = h['question.load']({})['workspace']
        h['question.start']({'workspace': token, 'requestId': 'crash-1', 'thread': _sample_thread(), 'modelId': 'm', 'effort': None})
        events = _poll_until_done(h, token, 'crash-1')
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['kind'], 'error')
        self.assertNotIn('not-json-secret', events[0]['text'])

    def test_stop_during_launch_kills_process_without_writing_stdin(self) -> None:
        log: list[str] = []
        entered_popen = threading.Event()
        release_popen = threading.Event()

        def slow_popen(cmd, **kwargs):
            entered_popen.set()
            release_popen.wait(timeout=2.0)
            return _FakeProc(log, [])

        svc = QuestionService(
            self.ws,
            vault=_FakeVault(),
            popen=slow_popen,
            job_factory=lambda: _FakeJob(log),
        )
        self.addCleanup(svc.close)
        h = svc.handlers()
        token = h['question.load']({})['workspace']

        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_start = pool.submit(h['question.start'], {
                'workspace': token,
                'requestId': 'race-1',
                'thread': _sample_thread(),
                'modelId': 'm1',
                'effort': None,
            })
            self.assertTrue(entered_popen.wait(timeout=2.0))
            self.assertEqual(h['question.stop']({'workspace': token, 'requestId': 'race-1'}), {})
            release_popen.set()
            self.assertEqual(fut_start.result(timeout=2.0), {})

        self.assertIn('job.assign', log)
        self.assertNotIn('stdin.write', log)
        self.assertIn('job.terminate', log)
        self.assertIn('proc.kill', log)
        self.assertEqual(h['question.poll']({'workspace': token, 'requestId': 'race-1'}), {'events': [], 'done': True})

    def test_single_terminal_event_ignores_trailing_terminal_lines(self) -> None:
        script = (
            'import json, sys\n'
            'sys.stdin.readline()\n'
            'print(json.dumps({"kind": "partial", "text": "thinking"}), flush=True)\n'
            'print(json.dumps({"kind": "answer", "text": "final-answer"}), flush=True)\n'
            'print(json.dumps({"kind": "error", "text": "late-error"}), flush=True)\n'
            'print(json.dumps({"kind": "answer", "text": "second-answer"}), flush=True)\n'
        )
        svc = QuestionService(
            self.ws,
            vault=_FakeVault(),
            command=[sys.executable, '-c', script],
        )
        self.addCleanup(svc.close)
        h = svc.handlers()
        token = h['question.load']({})['workspace']
        h['question.start']({'workspace': token, 'requestId': 'term-1', 'thread': _sample_thread(), 'modelId': 'm', 'effort': None})
        events = _poll_until_done(h, token, 'term-1')
        self.assertEqual(events, [
            {'kind': 'partial', 'text': 'thinking'},
            {'kind': 'answer', 'text': 'final-answer'},
        ])

    def test_timeout_covers_blocking_stdin_write(self) -> None:
        unblock = threading.Event()
        log: list[str] = []

        class _BlockingStdin:
            def __init__(self) -> None:
                self.closed = False

            def write(self, _chunk: bytes) -> int:
                log.append('stdin.write')
                unblock.wait(timeout=5.0)
                if self.closed:
                    raise BrokenPipeError('closed')
                return len(_chunk)

            def flush(self) -> None:
                pass

            def close(self) -> None:
                self.closed = True

        class _BlockingProc(_FakeProc):
            def __init__(self) -> None:
                super().__init__(log, [])
                self.stdin = _BlockingStdin()

            def kill(self) -> None:
                super().kill()
                self.stdin.closed = True
                unblock.set()

            def terminate(self) -> None:
                super().terminate()
                self.stdin.closed = True
                unblock.set()

        svc = QuestionService(
            self.ws,
            vault=_FakeVault(),
            popen=lambda cmd, **kwargs: _BlockingProc(),
            job_factory=lambda: _FakeJob(log),
            timeout_seconds=0.15,
        )
        self.addCleanup(svc.close)
        h = svc.handlers()
        token = h['question.load']({})['workspace']

        started = time.monotonic()
        h['question.start']({'workspace': token, 'requestId': 'stdin-hang', 'thread': _sample_thread(), 'modelId': 'm', 'effort': None})
        self.assertLess(time.monotonic() - started, 1.0)
        events = _poll_until_done(h, token, 'stdin-hang', timeout=5.0)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['kind'], 'error')
        self.assertIn('超时', events[0]['text'])
        self.assertIn('stdin.write', log)
        self.assertIn('job.terminate', log)

    def test_history_size_limit_is_delegated_to_vault(self) -> None:
        vault = _FakeVault()
        svc = QuestionService(self.ws, vault=vault)
        self.addCleanup(svc.close)
        h = svc.handlers()
        token = h['question.load']({})['workspace']

        many_threads = [_sample_thread(f't{i}', updated=1735281707123 + i) for i in range(2100)]
        self.assertEqual(h['question.save']({'workspace': token, 'threads': many_threads}), {})
        self.assertEqual(len(vault.data), 2100)

        vault.fail_save = RuntimeError('vault too large')
        with self.assertRaises(RpcError) as ctx:
            h['question.save']({'workspace': token, 'threads': [_sample_thread('overflow')]})
        self.assertEqual(ctx.exception.code, APP_ERROR)
        self.assertNotIn('vault too large', ctx.exception.message)

    def test_close_racing_with_start_never_joins_unstarted_thread(self) -> None:
        for i in range(20):
            log: list[str] = []
            svc = QuestionService(
                self.ws,
                vault=_FakeVault(),
                popen=lambda cmd, **kwargs: _FakeProc(log, [b'{"kind":"answer","text":"ok"}\n']),
                job_factory=lambda: _FakeJob(log),
            )
            h = svc.handlers()
            token = h['question.load']({})['workspace']
            with ThreadPoolExecutor(max_workers=2) as pool:
                fut_start = pool.submit(h['question.start'], {
                    'workspace': token,
                    'requestId': f'close-race-{i}',
                    'thread': _sample_thread(),
                    'modelId': 'm1',
                    'effort': None,
                })
                fut_close = pool.submit(svc.close)
                fut_close.result(timeout=5.0)
                try:
                    fut_start.result(timeout=5.0)
                except RpcError as exc:
                    self.assertEqual(exc.code, APP_ERROR)

    @unittest.skipUnless(os.name == 'nt', 'Windows Job Object test')
    def test_windows_job_kills_grandchild_on_stop_and_parent_exit(self) -> None:
        import pywintypes
        import win32api
        import win32con
        import win32event

        def open_grandchild(pid: int):
            try:
                return win32api.OpenProcess(win32con.SYNCHRONIZE, False, pid)
            except pywintypes.error as exc:
                if exc.winerror == 87:
                    return None
                raise

        def poll_child_pid(handlers: dict, token: str, request_id: str, timeout: float = 10.0) -> int:
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                res = handlers['question.poll']({'workspace': token, 'requestId': request_id})
                for ev in res['events']:
                    if ev['kind'] == 'status' and ev['text'].startswith('pid:'):
                        return int(ev['text'][4:])
                if res['done']:
                    break
                time.sleep(0.02)
            raise AssertionError(f'grandchild pid not emitted for {request_id}')

        spawn_child = (
            'child = subprocess.Popen('
            '[sys.executable, "-c", "import time; time.sleep(60)"], '
            'stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n'
            'print(json.dumps({"kind": "status", "text": f"pid:{child.pid}"}), flush=True)\n'
        )

        # Case 1: Parent stays alive; explicit stop kills both parent and grandchild.
        stay_script = f'import json, subprocess, sys, time\nsys.stdin.readline()\n{spawn_child}time.sleep(60)\n'
        svc = QuestionService(self.ws, vault=_FakeVault(), command=[sys.executable, '-c', stay_script])
        self.addCleanup(svc.close)
        h = svc.handlers()
        token = h['question.load']({})['workspace']

        h['question.start']({'workspace': token, 'requestId': 'job-stop', 'thread': _sample_thread(), 'modelId': 'm', 'effort': None})
        child_pid = poll_child_pid(h, token, 'job-stop')
        child_handle = open_grandchild(child_pid)
        self.assertIsNotNone(child_handle)
        try:
            self.assertEqual(win32event.WaitForSingleObject(child_handle, 0), win32event.WAIT_TIMEOUT)
            h['question.stop']({'workspace': token, 'requestId': 'job-stop'})
            self.assertEqual(win32event.WaitForSingleObject(child_handle, 5000), win32event.WAIT_OBJECT_0)
        finally:
            child_handle.Close()

        # Case 2: Parent emits answer and exits 0; lingering grandchild is still reaped via job.
        exit_script = f'import json, subprocess, sys, time\nsys.stdin.readline()\n{spawn_child}time.sleep(0.3)\nprint(json.dumps({{"kind": "answer", "text": "ok"}}), flush=True)\n'
        svc2 = QuestionService(self.ws, vault=_FakeVault(), command=[sys.executable, '-c', exit_script])
        self.addCleanup(svc2.close)
        h2 = svc2.handlers()
        token2 = h2['question.load']({})['workspace']

        h2['question.start']({'workspace': token2, 'requestId': 'job-exit', 'thread': _sample_thread(), 'modelId': 'm', 'effort': None})
        child_pid2 = poll_child_pid(h2, token2, 'job-exit')
        child_handle2 = open_grandchild(child_pid2)
        try:
            events = _poll_until_done(h2, token2, 'job-exit', timeout=10.0)
            self.assertEqual(events[-1], {'kind': 'answer', 'text': 'ok'})
            if child_handle2 is not None:
                self.assertEqual(win32event.WaitForSingleObject(child_handle2, 5000), win32event.WAIT_OBJECT_0)
        finally:
            if child_handle2 is not None:
                child_handle2.Close()


if __name__ == '__main__':
    unittest.main()

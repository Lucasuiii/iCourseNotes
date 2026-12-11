import json
import unittest

from scripts.private_action_request import parse_request


REQUEST_ID = "123e4567-e89b-42d3-a456-426614174000"


class PrivateActionRequestTests(unittest.TestCase):
    def _envelope(self, **extra):
        return json.dumps({
            "request_id": REQUEST_ID,
            "course_ids": "course-1,course:2",
            **extra,
        })

    def test_single_run_exports_only_course_selection(self):
        self.assertEqual(
            parse_request("single-run", REQUEST_ID, self._envelope()),
            {"COURSE_IDS": "course-1,course:2"},
        )

    def test_export_and_delete_keep_optional_lecture_selection(self):
        envelope = self._envelope(sub_ids="lecture.1,lecture_2")
        self.assertEqual(
            parse_request("export", REQUEST_ID, envelope),
            {
                "EXPORT_COURSE_ID": "course-1,course:2",
                "EXPORT_SUB_IDS": "lecture.1,lecture_2",
            },
        )
        self.assertEqual(
            parse_request("delete", REQUEST_ID, envelope),
            {
                "COURSE_IDS_INPUT": "course-1,course:2",
                "SUB_IDS_INPUT": "lecture.1,lecture_2",
            },
        )

    def test_rejects_stale_or_mismatched_request(self):
        stale = self._envelope().replace(REQUEST_ID, "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
        with self.assertRaisesRegex(ValueError, "does not match"):
            parse_request("single-run", REQUEST_ID, stale)

    def test_rejects_shell_metacharacters(self):
        with self.assertRaisesRegex(ValueError, "invalid format"):
            parse_request(
                "delete", REQUEST_ID,
                self._envelope(sub_ids="x'; echo leaked"),
            )

    def test_rejects_non_uuid_request_id(self):
        with self.assertRaisesRegex(ValueError, "request ID"):
            parse_request("single-run", "not-a-uuid", self._envelope())


class LedgerFixture:
    """Local atomic Git refs API fixture used by unit and workflow shell tests."""
    def __init__(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        self.receipts = set()
        self.drop_next_claim_response = False
        self.lock = threading.Lock()
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def respond(self, status, body=None):
                self.send_response(status)
                self.end_headers()
                if body is not None:
                    self.wfile.write(json.dumps(body).encode())

            def do_POST(self):
                if not self.path.endswith('/git/refs'):
                    self.respond(404)
                    return
                payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                with fixture.lock:
                    ref = payload['ref']
                    exists = ref in fixture.receipts
                    fixture.receipts.add(ref)
                    drop = fixture.drop_next_claim_response
                    fixture.drop_next_claim_response = False
                if not drop:
                    self.respond(422 if exists else 201)

            def do_GET(self):
                with fixture.lock:
                    receipts = set(fixture.receipts)
                if '/matching-refs/' in self.path:
                    self.respond(200, [{'ref': ref} for ref in sorted(receipts)])
                elif self.path.endswith('/git/ref/heads/main'):
                    self.respond(200, {'object': {'sha': 'a' * 40}})
                else:
                    ref = 'refs/' + self.path.split('/git/ref/', 1)[-1]
                    self.respond(200 if ref in receipts else 404)

            def do_DELETE(self):
                ref = 'refs/' + self.path.split('/git/refs/', 1)[-1]
                with fixture.lock:
                    fixture.receipts.discard(ref)
                self.respond(204)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f'http://127.0.0.1:{self.server.server_port}'

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


class RequestLedgerTests(unittest.TestCase):
    def test_two_concurrent_claims_authorize_one_execution_and_prune_expired_receipt(self):
        from concurrent.futures import ThreadPoolExecutor
        import time
        from scripts.private_action_request import claim_request

        ledger = LedgerFixture()
        self.addCleanup(ledger.close)
        issued_at = int(time.time())
        day = issued_at // 86400
        expired = f'refs/tags/icourse-action-requests/{day-4}/{REQUEST_ID}'
        ledger.receipts.add(expired)

        def claim():
            try:
                claim_request('offline/fixture', REQUEST_ID, issued_at, token='fixture-token',
                              default_branch='main', api_url=ledger.url)
                return 'claimed'
            except ValueError as error:
                return str(error)

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: claim(), range(2)))
        self.assertCountEqual(results, ['claimed', 'private request was already claimed; inspect its previous run'])
        self.assertNotIn(expired, ledger.receipts)
        self.assertEqual(len(ledger.receipts), 1)

    def test_lost_create_response_never_authorizes_execution(self):
        import time
        from scripts.private_action_request import claim_request

        ledger = LedgerFixture()
        self.addCleanup(ledger.close)
        ledger.drop_next_claim_response = True
        now = int(time.time())
        arguments = {'token': 'fixture-token', 'default_branch': 'main', 'api_url': ledger.url}
        with self.assertRaisesRegex(ValueError, 'outcome is unknown'):
            claim_request('offline/fixture', REQUEST_ID, now, **arguments)
        with self.assertRaisesRegex(ValueError, 'already claimed'):
            claim_request('offline/fixture', REQUEST_ID, now, **arguments)

    def test_expiry_and_authenticated_options(self):
        import base64
        from scripts.private_action_request import MAX_AGE_SECONDS, open_request
        from src.data.crypto_box import encrypt

        now = 1800000000
        key = 'offline-test-key-' * 3
        aad = f'actions-request-v2:offline/fixture:export:{REQUEST_ID}:PDF'.encode()

        def ciphertext(issued_at):
            body = json.dumps({'request_id': REQUEST_ID, 'course_ids': '10', 'issued_at': issued_at})
            return base64.b64encode(encrypt(body.encode(), key, aad=aad)).decode()

        value = ciphertext(now)
        self.assertEqual(open_request('export', REQUEST_ID, value, key, 'offline/fixture', 'PDF', now=now),
                         ({'EXPORT_COURSE_ID': '10', 'EXPORT_SUB_IDS': ''}, now))
        with self.assertRaisesRegex(ValueError, 'authentication'):
            open_request('export', REQUEST_ID, value, key, 'offline/fixture', 'Markdown', now=now)
        for invalid in (now - MAX_AGE_SECONDS - 1, now + 301, None, True):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, 'expired|timestamp'):
                open_request('export', REQUEST_ID, ciphertext(invalid), key, 'offline/fixture', 'PDF', now=now)


if __name__ == "__main__":
    unittest.main()

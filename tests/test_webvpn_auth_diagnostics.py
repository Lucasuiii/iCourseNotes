"""Synthetic auth responses only: never access a real account or URL."""
import base64
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock,patch
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
import yaml
from src.api.webvpn import AuthenticationError,WebVPNSession,auth_observation


def response(data=None, *, text='', url='https://private/?lck=private-context', status=200):
    return SimpleNamespace(status_code=status,history=[],text=text,url=url,headers={},json=lambda:data or {})


class AuthDiagnosticTests(unittest.TestCase):
    def test_portal_timeout_does_not_replay_a_consumed_ticket(self):
        import requests
        vpn=WebVPNSession();vpn.session=MagicMock();vpn.session.cookies=[]
        vpn.session.get.side_effect=[response(),requests.exceptions.ReadTimeout('private')]
        with self.assertRaises(requests.exceptions.ReadTimeout):vpn._establish_session('private-ticket')
        self.assertEqual(vpn.session.get.call_count,2)
        self.assertEqual(vpn.auth_diagnostics[-1],{'stage':'webvpn_session_probe','transport_error':'timeout'})
        vpn.session.close()

    def test_ticket_200_and_cookie_after_timeout_do_not_prove_authenticated_session(self):
        import requests
        for first,cookies in [(response(),[]),
                (requests.exceptions.ReadTimeout('private'),[SimpleNamespace(name='wengine_vpn_ticket')])]:
            vpn=WebVPNSession();vpn.session=MagicMock();vpn.session.cookies=cookies
            vpn.session.get.side_effect=[first,response(status=302)]
            with self.assertRaises(AuthenticationError) as error:vpn._establish_session('private-ticket')
            self.assertEqual(error.exception.reason,'cold_session')
            self.assertEqual(vpn.auth_diagnostics[-1]['stage'],'webvpn_session_probe')
            self.assertEqual(vpn.auth_diagnostics[-1]['http_status'],302)
            self.assertNotIn('private',json.dumps(vpn.auth_diagnostics));vpn.session.close()

    def test_ticket_success_requires_portal_200(self):
        vpn=WebVPNSession();vpn.session=MagicMock()
        vpn.session.get.side_effect=[response(),response()]
        vpn._establish_session('private-ticket')
        self.assertEqual(vpn.session.get.call_count,2)
        self.assertEqual(vpn.auth_diagnostics[-1]['stage'],'webvpn_session_probe');vpn.session.close()

    def test_session_ticket_timeout_never_replays_ticket_or_exposes_cookie_or_url(self):
        import requests
        vpn=WebVPNSession();vpn.session=MagicMock();vpn.session.cookies=[]
        vpn.session.get.side_effect=requests.exceptions.ReadTimeout('private-ticket-url')
        with self.assertRaises(requests.exceptions.ReadTimeout):vpn._establish_session('private-ticket-url')
        self.assertEqual(vpn.session.get.call_count,1)
        self.assertEqual(vpn.session.get.call_args.kwargs['timeout'],60)
        self.assertEqual([row['attempt'] for row in vpn.auth_diagnostics],[1])
        self.assertTrue(all(row['transport_error']=='timeout' for row in vpn.auth_diagnostics))
        self.assertNotIn('private',json.dumps(vpn.auth_diagnostics));vpn.session.close()

    def session(self, *, api=None, execute=None, methods=None, cas=None, warmup=None):
        vpn=WebVPNSession();vpn.session=MagicMock();vpn._encrypt_password=MagicMock(return_value='private-encrypted-password')
        vpn.session.get.side_effect=[warmup or response(),cas or response(),response({'data':'private-public-key'}),
                                     response(),api or response({'code':0,'data':{'name':'private-name'}})]
        vpn.session.post.side_effect=[methods or response({'data':[{'moduleCode':'userAndPwd','authChainCode':'private-chain'}]}),
                                     execute or response({'code':200,'loginToken':'private-token'}),
                                     response(text='locationValue="https://private/cas?ticket=private-ticket"')]
        return vpn

    def test_verified_flow_records_presence_only_and_accepts_numeric_string_code(self):
        vpn=self.session(api=response({'code':'0','data':{'name':'private-name'}}))
        self.assertTrue(vpn.authenticate_icourse('private-student','private-password',strict=True))
        self.assertTrue(vpn.auth_diagnostics[-1]['verified'])
        audit=json.dumps(vpn.auth_diagnostics)
        self.assertNotIn('private',audit);self.assertNotIn('ticket=',audit)
        self.assertTrue(any(x.get('login_token_found') for x in vpn.auth_diagnostics))
        vpn.session.close()

    def test_cold_session_and_missing_redirect_context_are_distinct(self):
        for reason,options in [('cold_session',{'warmup':response(status=302)}),
                               ('cas_context_missing',{'cas':response(url='https://private/login',text='captcha form')})]:
            vpn=self.session(**options)
            with self.assertRaises(AuthenticationError) as error:vpn.authenticate_icourse('id','password',strict=True)
            self.assertEqual(error.exception.reason,reason)
            self.assertNotIn('private',json.dumps(vpn.auth_diagnostics));vpn.session.close()

    def test_password_method_and_explicit_challenge_are_distinct(self):
        vpn=self.session(methods=response({'data':[{'moduleCode':'otp'}]}))
        with self.assertRaises(AuthenticationError) as error:vpn.authenticate_icourse('id','password',strict=True)
        self.assertEqual(error.exception.reason,'password_method_missing');vpn.session.close()
        vpn=self.session(execute=response({'code':401,'needVerifyCode':True,'msg':'private-password'}))
        with self.assertRaises(AuthenticationError) as error:vpn.authenticate_icourse('id','password',strict=True)
        self.assertEqual(error.exception.reason,'authentication_rejected')
        self.assertTrue(vpn.auth_diagnostics[-1]['needVerifyCode'])
        self.assertEqual(vpn.auth_diagnostics[-1]['response_code'],401);vpn.session.close()

    def test_diagnostic_strict_mode_refuses_unverified_api_without_changing_default(self):
        for strict in (True,False):
            vpn=self.session(api=response({'code':401}))
            if strict:
                with self.assertRaises(AuthenticationError) as error:vpn.authenticate_icourse('id','password',strict=True)
                self.assertEqual(error.exception.reason,'api_verification_failed')
            else:self.assertTrue(vpn.authenticate_icourse('id','password'))
            self.assertFalse(vpn.auth_diagnostics[-1]['verified']);vpn.session.close()

    def test_safe_observation_does_not_export_provider_text_or_unknown_fields(self):
        row=auth_observation('auth_execute',response(text='验证码 private-student'),
                             {'code':'private-id','needCaptcha':True,'loginToken':'private-token'},
                             secret='private-password',verified=False)
        self.assertTrue(row['captcha_page_hint']);self.assertTrue(row['needCaptcha'])
        self.assertNotIn('response_code',row);self.assertNotIn('private',json.dumps(row))

    def test_auth_only_failure_is_encrypted_and_has_no_media_database_or_model_secrets(self):
        from scripts import production_auth_inspection as inspection
        from scripts.production_result_export import decrypt
        key=X25519PrivateKey.generate();public=key.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)
        private=key.private_bytes(serialization.Encoding.Raw,serialization.PrivateFormat.Raw,serialization.NoEncryption())
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'RUNNER_TEMP':tmp,'SOURCE_RUN_ID':'99',
                'SOURCE_SLOT':'0','RECIPIENT_PUBLIC_KEY':base64.b64encode(public).decode()}):
            vpn=MagicMock();vpn.auth_diagnostics=[{'stage':'cas_context','http_status':200,'context_found':False}]
            vpn.authenticate_icourse.side_effect=AuthenticationError('cas_context_missing')
            with patch.object(inspection,'WebVPNSession',return_value=vpn):
                with self.assertRaises(AuthenticationError):inspection.inspect()
            blob=(Path(tmp)/'qwen-shards/out/auth-inspection.enc').read_bytes()
            audit=json.loads(decrypt(blob,private,'99',0))
            self.assertEqual(audit['failure_reason'],'cas_context_missing')
            self.assertFalse(audit['verified']);self.assertEqual(audit['attempts'],1)
            self.assertEqual(audit['media_requests'],0);self.assertEqual(audit['model_calls'],0)
            vpn.authenticate_icourse.assert_called_once_with(strict=True)
            vpn.session.close.assert_called_once()
        workflow=yaml.safe_load((Path(__file__).resolve().parents[1]/'.github/workflows/qwen_production_validation.yml').read_text())
        job=workflow['jobs']['inspect-authentication']
        self.assertEqual(job['permissions'],{'contents':'read'})
        self.assertEqual({k for k,v in job['env'].items() if 'secrets.' in v},{'StuId','UISPsw','UIS_OTP_SECRET'})
        for name in ('export','inspect-audio','inspect-source-metadata'):
            self.assertIn('!inputs.inspect_authentication',workflow['jobs'][name]['if'])

    def test_select_healthy_route_skips_timeouts_and_keeps_route_cookie(self):
        import requests
        from requests.cookies import RequestsCookieJar

        vpn = WebVPNSession()
        jar = RequestsCookieJar()
        jar.set('route', 'stale-node', domain='webvpn.fudan.edu.cn', path='/')
        calls = []

        def fake_get(url, **kwargs):
            calls.append((url, jar.get('route', domain='webvpn.fudan.edu.cn')))
            if len(calls) == 1:
                raise requests.exceptions.ReadTimeout('dead node')
            jar.set('route', 'healthy-node', domain='webvpn.fudan.edu.cn', path='/')
            return SimpleNamespace(status_code=302, close=MagicMock())

        vpn.session.cookies = jar
        vpn.session.get = fake_get
        try:
            self.assertTrue(vpn.select_healthy_route(attempts=4, probe_timeout=1.0))
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[0][1], None)
            self.assertEqual(calls[1][1], None)
            self.assertEqual(jar.get('route', domain='webvpn.fudan.edu.cn'), 'healthy-node')
        finally:
            vpn.session.close()

    def test_establish_session_pins_healthy_route_before_redeeming_ticket(self):
        from requests.cookies import RequestsCookieJar

        vpn = WebVPNSession()
        vpn.session.cookies = RequestsCookieJar()
        vpn.session.get = MagicMock(return_value=response())
        vpn.select_healthy_route = MagicMock(return_value=True)
        try:
            vpn._establish_session('https://webvpn.fudan.edu.cn/login?ticket=private')
            vpn.select_healthy_route.assert_called_once_with()
            self.assertEqual(vpn.session.get.call_count, 2)
        finally:
            vpn.session.close()

    def test_establish_session_stops_before_spending_ticket_when_all_route_probes_fail(self):
        from requests.cookies import RequestsCookieJar

        vpn = WebVPNSession()
        vpn.session.cookies = RequestsCookieJar()
        vpn.session.get = MagicMock()
        vpn.select_healthy_route = MagicMock(return_value=False)
        try:
            with self.assertRaises(AuthenticationError) as caught:
                vpn._establish_session('https://webvpn.fudan.edu.cn/login?ticket=private')
            self.assertEqual(caught.exception.reason, 'service_unavailable')
            vpn.session.get.assert_not_called()
        finally:
            vpn.session.close()

    def test_get_refreshes_route_once_after_timeout(self):
        import requests

        vpn = WebVPNSession()
        vpn.session = MagicMock()
        ok = response()
        vpn.session.get.side_effect = [requests.exceptions.ReadTimeout('dead node'), ok]
        vpn.select_healthy_route = MagicMock(return_value=True)
        try:
            self.assertIs(vpn.get('https://icourse.fudan.edu.cn/test'), ok)
            vpn.select_healthy_route.assert_called_once_with(attempts=8)
            self.assertEqual(vpn.session.get.call_count, 2)
        finally:
            vpn.session.close()

    def test_select_healthy_route_skips_connection_error_but_not_ssl_error(self):
        import requests
        from requests.cookies import RequestsCookieJar

        vpn = WebVPNSession()
        vpn.session.cookies = RequestsCookieJar()
        vpn.session.get = MagicMock(side_effect=[
            requests.exceptions.ConnectionError('reset by peer'),
            SimpleNamespace(status_code=502, close=MagicMock()),
            SimpleNamespace(status_code=302, close=MagicMock()),
        ])
        try:
            self.assertTrue(vpn.select_healthy_route(attempts=4, probe_timeout=1.0))
            self.assertEqual(vpn.session.get.call_count, 3)
        finally:
            vpn.session.close()

        ssl_vpn = WebVPNSession()
        ssl_vpn.session.cookies = RequestsCookieJar()
        ssl_vpn.session.get = MagicMock(side_effect=requests.exceptions.SSLError('bad cert'))
        try:
            with self.assertRaises(requests.exceptions.SSLError):
                ssl_vpn.select_healthy_route(attempts=4, probe_timeout=1.0)
            self.assertEqual(ssl_vpn.session.get.call_count, 1)
        finally:
            ssl_vpn.session.close()

    def test_concurrent_get_timeouts_refresh_route_only_once_per_epoch(self):
        import concurrent.futures
        import threading
        import requests

        vpn = WebVPNSession()
        ok = response()
        barrier = threading.Barrier(4)
        failed_once = set()
        lock = threading.Lock()

        def fake_get(url, **kwargs):
            tid = threading.get_ident()
            with lock:
                first_call = tid not in failed_once
                failed_once.add(tid)
            if first_call:
                barrier.wait(timeout=2)
                raise requests.exceptions.ReadTimeout('dead node')
            return ok

        vpn.session.get = fake_get
        vpn.select_healthy_route = MagicMock(return_value=True)
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(lambda _: vpn.get('https://icourse.fudan.edu.cn/test'), range(4)))
            self.assertTrue(all(r is ok for r in results))
            vpn.select_healthy_route.assert_called_once_with(attempts=8)
        finally:
            vpn.session.close()

    def test_get_raw_recovers_route_on_connection_error_and_ignores_direct_mode(self):
        import requests

        vpn = WebVPNSession()
        ok = response()
        vpn.session.get = MagicMock(side_effect=[requests.exceptions.ConnectionError('reset'), ok])
        vpn.select_healthy_route = MagicMock(return_value=True)
        try:
            self.assertIs(vpn.get_raw('https://webvpn.fudan.edu.cn/test'), ok)
            vpn.select_healthy_route.assert_called_once_with(attempts=8)
        finally:
            vpn.session.close()

        direct = WebVPNSession(access_mode='direct')
        direct.session.get = MagicMock(side_effect=requests.exceptions.ReadTimeout('direct timeout'))
        direct.select_healthy_route = MagicMock(return_value=True)
        try:
            with self.assertRaises(requests.exceptions.ReadTimeout):
                direct.get('https://icourse.fudan.edu.cn/test')
            direct.select_healthy_route.assert_not_called()
        finally:
            direct.session.close()

    def test_code_4333_raises_captcha_required_and_maps_for_desktop(self):
        from src.runtime.desktop_checks import check_campus

        vpn = self.session(execute=response({'code': 4333, 'message': 'captcha'}))
        with self.assertRaises(AuthenticationError) as error:
            vpn.authenticate_icourse('id', 'password', strict=True)
        self.assertEqual(error.exception.reason, 'captcha_required')
        vpn.session.close()

        with patch('scripts.local_history.runtime.choose_access_mode', return_value='webvpn'), \
             patch('src.api.auth_recovery.authenticated_session', side_effect=AuthenticationError('captcha_required')):
            self.assertEqual(check_campus({'STUID': '2026', 'UISPSW': 'secret'}), 'captcha_required')

    def test_policy_type_with_otp_completes_without_password_submission(self):
        import base64
        seed = base64.b32encode(b'12345678901234567890').decode()
        vpn = WebVPNSession()
        vpn.session = MagicMock()
        vpn.session.get.side_effect = [
            response(),
            response(url='https://private/?lck=private-context'),
            response(),
            response({'code': 0, 'data': {'name': 'private-name'}}),
        ]
        vpn.session.post.side_effect = [
            response({
                'requestType': 'policy_type',
                'requestNumber': 'req-1',
                'userName': 'private-student',
                'data': [{'moduleCodes': ['userAndOtp'], 'authChainCode': 'otp-chain'}],
            }),
            response({'code': 200, 'loginToken': 'private-token'}),
            response(text='locationValue="https://private/cas?ticket=private-ticket"'),
        ]
        with patch('src.runtime.config.UIS_OTP_SECRET', seed), \
             patch('src.api.webvpn.next_totp', return_value='123456'):
            self.assertTrue(vpn.authenticate_icourse('private-student', 'private-password', strict=True))
        self.assertEqual(vpn.session.post.call_count, 3)
        vpn.session.close()

    def test_icourse_reuses_logon_form_ticket_without_resubmitting_password(self):
        vpn = WebVPNSession()
        vpn.session = MagicMock()
        logon_html = (
            '<form id="logon" action="https://icourse.fudan.edu.cn/casapi/index.php" method="GET">'
            '<input type="hidden" name="ticket" value="ST-123">'
            '</form>'
        )
        vpn.session.get.side_effect = [
            response(),
            response(url='https://id.fudan.edu.cn/idp/authCenter/authenticate', text=logon_html),
            response(),
            response({'code': 0, 'data': {'name': 'private-name'}}),
        ]
        self.assertTrue(vpn.authenticate_icourse('private-student', 'private-password', strict=True))
        vpn.session.post.assert_not_called()
        vpn.session.close()

        vpn_bad = WebVPNSession()
        vpn_bad.session = MagicMock()
        bad_html = (
            '<form id="logon" action="https://foreign.invalid/cas" method="GET">'
            '<input type="hidden" name="ticket" value="ST-123">'
            '</form>'
        )
        vpn_bad.session.get.side_effect = [
            response(),
            response(url='https://id.fudan.edu.cn/idp/authCenter/authenticate', text=bad_html),
        ]
        with self.assertRaises(AuthenticationError) as error:
            vpn_bad.authenticate_icourse('private-student', 'private-password', strict=True)
        self.assertEqual(error.exception.reason, 'cas_context_missing')
        vpn_bad.session.close()


if __name__=='__main__':unittest.main()

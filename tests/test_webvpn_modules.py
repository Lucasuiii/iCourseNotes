"""Behavioral regression tests for WebVPN URL codec, transport routing, and auth separation."""
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock

import requests

from src.api.webvpn import (
    AuthenticationError,
    WebVPNSession,
    authentication_failure,
    decrypt_host,
    encrypt_host,
    get_ordinary_url,
    get_vpn_url,
    is_transient_transport_error,
)


class WebVPNModuleTests(unittest.TestCase):
    def test_url_codec_round_trip_preserves_host_port_path_and_query(self):
        urls = [
            'https://icourse.fudan.edu.cn/courseapi/v3/portal/info?page=1&size=20',
            'http://host.example.edu.cn:8080/media/stream.m3u8?token=abc',
        ]
        for url in urls:
            vpn = get_vpn_url(url)
            self.assertNotEqual(vpn, url)
            self.assertEqual(get_ordinary_url(vpn), url)
        self.assertEqual(decrypt_host(encrypt_host('icourse.fudan.edu.cn')), 'icourse.fudan.edu.cn')

    def test_transport_error_classification_excludes_tls_failures(self):
        self.assertTrue(is_transient_transport_error(requests.exceptions.ReadTimeout('t')))
        self.assertTrue(is_transient_transport_error(requests.exceptions.ConnectionError('c')))
        self.assertFalse(is_transient_transport_error(requests.exceptions.SSLError('cert')))

    def test_route_recovery_retries_once_on_transient_timeout(self):
        vpn = WebVPNSession(access_mode='webvpn')
        vpn.session = MagicMock()
        vpn.session.cookies = []
        ok_resp = SimpleNamespace(status_code=200)
        probe_resp = SimpleNamespace(status_code=302, close=MagicMock())
        vpn.session.get.side_effect = [
            requests.exceptions.ReadTimeout('node stalled'),
            probe_resp,
            ok_resp,
        ]
        res = vpn.get('https://icourse.fudan.edu.cn/test')
        self.assertIs(res, ok_resp)
        self.assertEqual(vpn.session.get.call_count, 3)

    def test_direct_mode_never_rewrites_urls_or_allows_webvpn_login(self):
        vpn = WebVPNSession(access_mode='direct')
        self.assertFalse(vpn.requires_webvpn_login)
        url = 'https://icourse.fudan.edu.cn/userapi/v1/infosimple'
        self.assertEqual(vpn.route_url(url), url)
        with self.assertRaises(AuthenticationError) as err:
            vpn.login('id', 'pw')
        self.assertEqual(err.exception.reason, 'direct_mode_requires_icourse_auth')

    def test_authentication_failure_redacts_secrets_from_snapshot(self):
        err = AuthenticationError('authentication_rejected')
        err.auth_failure_diagnostics = {
            'failure_phase': 'webvpn_auth_execute',
            'response': {'http_status': 401, 'body_kind': 'json', 'secret': 'leaked'},
        }
        snap = authentication_failure(err)
        self.assertEqual(snap['failure'], 'authentication_rejected')
        self.assertEqual(snap['failure_phase'], 'webvpn_auth_execute')
        self.assertEqual(snap['response'], {'http_status': 401, 'body_kind': 'json'})


if __name__ == '__main__':
    unittest.main()

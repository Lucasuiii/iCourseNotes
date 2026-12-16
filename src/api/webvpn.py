"""
WebVPN URL encoding and authentication for Fudan University.

Facade composing ``webvpn_codec`` (URL rewriting), ``webvpn_transport``
(route health & transient transport recovery), and ``webvpn_auth`` (CAS/IDP
authentication & diagnostics).
"""

import os
import tempfile
import threading
import time as _time_module

import requests

from src.api import webvpn_auth, webvpn_codec, webvpn_transport
from src.api.webvpn_auth import (
    AUTH_ERROR_TYPES,
    AUTH_FAILURE_CODES,
    AUTH_PHASES,
    AuthenticationError,
    _NoResponse,
    auth_observation,
    authentication_failure,
    safe_auth_response,
    totp,
)
from src.api.webvpn_codec import decrypt_host, encrypt_host, get_ordinary_url, get_vpn_url
from src.api.webvpn_transport import is_transient_transport_error
from src.runtime import config

_OTP_LOCK = threading.Lock()
_OTP_LAST_WINDOW = [None]
_otp_clock, _otp_sleep = _time_module.time, _time_module.sleep
# Pipelined local lectures run in separate processes that may log in at the same time.
_OTP_STATE_PATH = os.environ.get('ICOURSE_OTP_STATE') or os.path.join(tempfile.gettempdir(), 'icoursenotes-otp-window')


def _reserve_otp_window(window):
    return webvpn_auth.reserve_otp_window(window, state_path=_OTP_STATE_PATH)


def _prompt_otp():
    return webvpn_auth.prompt_otp()


def next_totp(secret_b32, *, step=30):
    return webvpn_auth.next_totp_code(
        secret_b32,
        step=step,
        lock=_OTP_LOCK,
        last_window=_OTP_LAST_WINDOW,
        clock_fn=_otp_clock,
        sleep_fn=_otp_sleep,
        reserve_fn=_reserve_otp_window,
        totp_fn=totp,
    )


class WebVPNSession:
    """Manages a WebVPN session with full IDP authentication and transport recovery."""

    def __init__(self, *, access_mode='webvpn'):
        if access_mode not in ('webvpn', 'direct'):
            raise ValueError('Invalid iCourse access mode')
        self.access_mode = access_mode
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": config.USER_AGENT})
        self.logged_in = False
        self.auth_diagnostics = []
        self.auth_phase = 'unknown'
        self._preflight_context = None
        self._route_lock = threading.Lock()
        self._route_epoch = 0

    @property
    def requires_webvpn_login(self):
        return self.access_mode == 'webvpn'

    def route_url(self, url):
        return get_vpn_url(url) if self.requires_webvpn_login else url

    @property
    def portal_url(self):
        return (config.WEBVPN_BASE if self.requires_webvpn_login else config.ICOURSE_BASE) + '/'

    def _record_icourse_auth(self, stage, response, data=None, **flags):
        webvpn_auth.record_icourse_auth(self, stage, response, data, **flags)

    def _auth_json(self, response):
        return webvpn_auth.auth_json(self, response)

    def probe_login_service(self):
        return webvpn_auth.probe_login_service(self)

    def _probe_portal(self):
        return webvpn_auth.probe_portal(self)

    def _probe_sso_context(self):
        return webvpn_auth.probe_sso_context(self)

    def login(self, student_id: str = None, password: str = None) -> bool:
        return webvpn_auth.login_webvpn(self, student_id=student_id, password=password)

    def authenticate_icourse(
        self, student_id: str = None, password: str = None, *, strict: bool = False
    ) -> bool:
        return webvpn_auth.authenticate_icourse(
            self, student_id=student_id, password=password, strict=strict
        )

    def _vpn_host(self) -> str:
        return webvpn_transport.vpn_host()

    def _has_route_cookie(self) -> bool:
        return webvpn_transport.has_route_cookie(self.session)

    def _drop_route_cookie(self) -> None:
        webvpn_transport.drop_route_cookie(self.session)

    def select_healthy_route(self, *, attempts: int = 12, probe_timeout: float = 2.0) -> bool:
        return webvpn_transport.select_healthy_route(
            self.session,
            requires_webvpn_login=self.requires_webvpn_login,
            attempts=attempts,
            probe_timeout=probe_timeout,
        )

    def _refresh_route_if_stale(self, seen_epoch: int, *, attempts: int = 8) -> bool:
        return webvpn_transport.refresh_route_if_stale(self, seen_epoch, attempts=attempts)

    def _get_with_route_recovery(self, url: str, **kwargs) -> requests.Response:
        return webvpn_transport.get_with_route_recovery(self, url, **kwargs)

    def get(self, url: str, **kwargs) -> requests.Response:
        """GET request through WebVPN. Converts URL automatically."""
        vpn_url = self.route_url(url)
        kwargs.setdefault("timeout", 60)
        return self._get_with_route_recovery(vpn_url, **kwargs)

    def post(self, url: str, **kwargs) -> requests.Response:
        """POST request through WebVPN. Converts URL automatically."""
        vpn_url = self.route_url(url)
        kwargs.setdefault("timeout", 60)
        return self.session.post(vpn_url, **kwargs)

    def get_raw(self, url: str, **kwargs) -> requests.Response:
        """GET request without URL conversion (for already-converted URLs)."""
        kwargs.setdefault("timeout", 30)
        return self._get_with_route_recovery(url, **kwargs)

    def post_raw(self, url: str, **kwargs) -> requests.Response:
        """POST request without URL conversion."""
        kwargs.setdefault("timeout", 30)
        return self.session.post(url, **kwargs)

    def _get_auth_context(self) -> tuple[str, str]:
        return webvpn_auth.get_auth_context(self)

    def _resolve_auth_method(self, data: dict) -> tuple[str, object, str]:
        return webvpn_auth.resolve_auth_method(data)

    def _query_auth_methods(self, lck: str, entity_id: str) -> tuple[object, str]:
        return webvpn_auth.query_auth_methods(self, lck, entity_id)

    def _get_public_key(self) -> str:
        return webvpn_auth.get_public_key(self)

    def _encrypt_password(self, password: str, pub_key_b64: str) -> str:
        return webvpn_auth.encrypt_password(password, pub_key_b64)

    def _resolve_login_token(
        self, data: dict, *, url: str, lck: str, entity_id: str,
        request_type: str, student_id: str, phase: str, label: str, headers: dict
    ) -> str:
        return webvpn_auth.resolve_login_token(
            self,
            data,
            url=url,
            lck=lck,
            entity_id=entity_id,
            request_type=request_type,
            student_id=student_id,
            phase=phase,
            label=label,
            headers=headers,
        )

    def _auth_execute(
        self,
        student_id: str,
        encrypted_password: str,
        lck: str,
        entity_id: str,
        auth_chain_code: str,
        request_type: str,
    ) -> str:
        return webvpn_auth.auth_execute(
            self,
            student_id,
            encrypted_password,
            lck,
            entity_id,
            auth_chain_code,
            request_type,
        )

    def _second_factor(
        self, url, first, *, lck, entity_id, request_type, student_id, headers, phase, label
    ):
        return webvpn_auth.second_factor(
            self,
            url,
            first,
            lck=lck,
            entity_id=entity_id,
            request_type=request_type,
            student_id=student_id,
            headers=headers,
            phase=phase,
            label=label,
            prompt_otp_fn=_prompt_otp,
            next_totp_fn=next_totp,
        )

    def _extract_ticket_url(self, html_text: str) -> str | None:
        return webvpn_auth.extract_ticket_url(html_text)

    def _extract_logon_ticket_url(self, html_text: str, *, base_url: str = '') -> str | None:
        return webvpn_auth.extract_logon_ticket_url(html_text, base_url=base_url)

    def _get_cas_ticket(self, login_token: str) -> str:
        return webvpn_auth.get_cas_ticket(self, login_token)

    def _establish_session(self, ticket_url: str):
        return webvpn_auth.establish_session(self, ticket_url)

    def _verify_webvpn_session(self):
        return webvpn_auth.verify_webvpn_session(self)

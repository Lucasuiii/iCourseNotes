"""WebVPN/CAS authentication diagnostics, OTP/TOTP helpers, and IDP/iCourse auth flows."""
from __future__ import annotations

import base64
import hashlib
import hmac
import html as html_mod
import os
import re
import struct
import time as _time
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit

from Crypto.Cipher import PKCS1_v1_5
from Crypto.PublicKey import RSA
import requests

from src.api.webvpn_transport import has_route_cookie, is_transient_transport_error
from src.runtime import config


class AuthenticationError(RuntimeError):
    """Fixed reason code; no credential, response body or ticket in diagnostics."""

    def __init__(self, reason, *, otp_offered=None):
        super().__init__(reason)
        self.reason = reason
        self.otp_offered = otp_offered


AUTH_PHASES = frozenset((
    'login_service_probe', 'credentials', 'webvpn_context',
    'login_sso_probe',
    'webvpn_auth_methods', 'webvpn_public_key', 'webvpn_password_encrypt',
    'webvpn_auth_execute', 'webvpn_ticket', 'webvpn_ticket_follow',
    'webvpn_session_probe', 'icourse_portal_warmup', 'icourse_cas_context',
    'icourse_auth_methods', 'icourse_public_key', 'icourse_password_encrypt',
    'icourse_auth_execute', 'icourse_cas_ticket', 'icourse_ticket_follow',
    'icourse_api_verification', 'fresh_session_factory', 'media_identity_verification',
    'webvpn_second_factor', 'icourse_second_factor',
    'unknown',
))

AUTH_FAILURE_CODES = frozenset((
    'service_unavailable', 'cold_session',
    'cas_context_missing', 'api_verification_failed', 'authentication_rejected',
    'password_method_missing', 'service_redirect_untrusted', 'service_http_rejected',
    'public_key_missing', 'login_token_missing', 'cas_ticket_missing',
    'ticket_destination_untrusted', 'media_auth_cancelled', 'auth_read_timeout',
    'auth_connect_timeout', 'auth_timeout', 'auth_tls_error', 'auth_connection_error',
    'auth_invalid_response', 'auth_invalid_value', 'auth_internal_error',
    'second_factor_required', 'second_factor_rejected', 'otp_secret_invalid', 'otp_cancelled',
    'captcha_required',
))

AUTH_ERROR_TYPES = frozenset((
    'AuthenticationError', 'ReadTimeout', 'ConnectTimeout',
    'Timeout', 'SSLError', 'ConnectionError', 'JSONDecodeError', 'ValueError',
    'TypeError', 'RuntimeError', 'Exception',
))


def safe_auth_response(value):
    """Carry only response shape, never headers, body, URL or auth context."""
    if not isinstance(value, dict):
        return {}
    clean = {}
    status = value.get('http_status')
    if type(status) is int and 100 <= status <= 599:
        clean['http_status'] = status
    kind = value.get('body_kind')
    if isinstance(kind, str) and kind in ('empty', 'html', 'json', 'other'):
        clean['body_kind'] = kind
    for key in ('challenge_hint', 'redirected'):
        if type(value.get(key)) is bool:
            clean[key] = value[key]
    return clean


def authentication_failure(error, phase='unknown', vpn=None):
    """Safe fixed fields, including a request that failed before any response."""
    kinds = (
        (AuthenticationError, 'AuthenticationError', 'auth_internal_error'),
        (requests.exceptions.ReadTimeout, 'ReadTimeout', 'auth_read_timeout'),
        (requests.exceptions.ConnectTimeout, 'ConnectTimeout', 'auth_connect_timeout'),
        (requests.exceptions.Timeout, 'Timeout', 'auth_timeout'),
        (requests.exceptions.SSLError, 'SSLError', 'auth_tls_error'),
        (requests.exceptions.ConnectionError, 'ConnectionError', 'auth_connection_error'),
        (requests.exceptions.JSONDecodeError, 'JSONDecodeError', 'auth_invalid_response'),
        (ValueError, 'ValueError', 'auth_invalid_value'),
        (TypeError, 'TypeError', 'auth_internal_error'),
        (RuntimeError, 'RuntimeError', 'auth_internal_error'),
    )
    error_type, code = 'Exception', 'auth_internal_error'
    for kind, name, reason in kinds:
        if isinstance(error, kind):
            error_type, code = name, reason
            break
    if isinstance(error, AuthenticationError) and isinstance(error.reason, str) and error.reason in AUTH_FAILURE_CODES:
        code = error.reason
    current = getattr(vpn, 'auth_phase', phase) if vpn is not None else phase
    result = {
        'failure_phase': current if isinstance(current, str) and current in AUTH_PHASES else 'unknown',
        'error_type': error_type,
        'failure': code,
    }
    inherited = getattr(error, 'auth_failure_diagnostics', None)
    if isinstance(inherited, dict):
        for key in ('precredential_failure', 'sso_probe_attempted', 'sso_probe_succeeded'):
            if type(inherited.get(key)) is bool:
                result[key] = inherited[key]
        portal_failure = inherited.get('portal_probe_failure')
        if isinstance(portal_failure, str) and portal_failure in AUTH_FAILURE_CODES:
            result['portal_probe_failure'] = portal_failure
        for key, limit in (('preflight_recovery_rounds', 3), ('preflight_recovery_wait_seconds', 90)):
            value = inherited.get(key)
            if type(value) is int and 0 <= value <= limit:
                result[key] = value
        for key, allowed in (
            ('failure_phase', AUTH_PHASES),
            ('error_type', AUTH_ERROR_TYPES),
            ('failure', AUTH_FAILURE_CODES),
        ):
            value = inherited.get(key)
            if isinstance(value, str) and value in allowed:
                result[key] = value
        for key in ('probe_attempts', 'probe_transient_failures'):
            value = inherited.get(key)
            if type(value) is int and 0 <= value <= 3:
                result[key] = value
        response = safe_auth_response(inherited.get('response'))
        if response:
            result['response'] = response
        attempts = inherited.get('auth_attempts')
        if type(attempts) is int and 1 <= attempts <= 10:
            result['auth_attempts'] = attempts
        history = inherited.get('attempt_failures')
        if isinstance(history, list) and len(history) <= 10:
            safe_history = []
            for row in history:
                if not isinstance(row, dict):
                    continue
                clean = {
                    k: row[k]
                    for k, allowed in (
                        ('failure_phase', AUTH_PHASES),
                        ('error_type', AUTH_ERROR_TYPES),
                        ('failure', AUTH_FAILURE_CODES),
                    )
                    if isinstance(row.get(k), str) and row[k] in allowed
                }
                for name in ('probe_attempts', 'probe_transient_failures'):
                    value = row.get(name)
                    if type(value) is int and 0 <= value <= 3:
                        clean[name] = value
                if type(row.get('precredential_failure')) is bool:
                    clean['precredential_failure'] = row['precredential_failure']
                for key in ('sso_probe_attempted', 'sso_probe_succeeded'):
                    if type(row.get(key)) is bool:
                        clean[key] = row[key]
                value = row.get('portal_probe_failure')
                if isinstance(value, str) and value in AUTH_FAILURE_CODES:
                    clean['portal_probe_failure'] = value
                response = safe_auth_response(row.get('response'))
                if response:
                    clean['response'] = response
                safe_history.append(clean)
            result['attempt_failures'] = safe_history
    if vpn is not None:
        for key in ('sso_probe_attempted', 'sso_probe_succeeded'):
            value = getattr(vpn, 'auth_' + key, None)
            if type(value) is bool:
                result[key] = value
        value = getattr(vpn, 'auth_portal_probe_failure', None)
        if isinstance(value, str) and value in AUTH_FAILURE_CODES:
            result['portal_probe_failure'] = value
        for key, attribute in (
            ('probe_attempts', 'auth_probe_attempts'),
            ('probe_transient_failures', 'auth_probe_transient_failures'),
        ):
            value = getattr(vpn, attribute, None)
            if type(value) is int and 0 <= value <= 3:
                result[key] = value
    return result


def auth_observation(stage, response, data=None, **flags):
    """Whitelisted transport/flow evidence, never provider text or URLs."""
    row = {
        'stage': stage,
        'http_status': response.status_code,
        'redirect_count': len(response.history or []),
    }
    text = response.text[:100_000].lower()
    row['captcha_page_hint'] = any(s in text for s in ('captcha', '验证码'))
    row['mfa_page_hint'] = any(s in text for s in ('二次验证', '动态口令', '短信验证码'))
    if isinstance(data, dict):
        value = str(data.get('code', ''))
        if re.fullmatch(r'-?\d{1,6}', value):
            row['response_code'] = int(value)
        for key in ('needVerifyCode', 'needCaptcha', 'needMfa', 'needOtp'):
            if type(data.get(key)) is bool:
                row[key] = data[key]
    allowed = {
        'context_found', 'password_method_found', 'public_key_found',
        'login_token_found', 'ticket_found', 'verified', 'second_factor', 'otp_offered',
    }
    row.update({k: v for k, v in flags.items() if k in allowed and type(v) is bool})
    return row


def reserve_otp_window(window: int, *, state_path: str) -> bool:
    """Claim this window under one file lock shared by local worker processes."""
    try:
        with open(state_path, 'a+') as handle:
            if os.name == 'nt':
                import msvcrt

                handle.seek(1024)
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX)
            handle.seek(0)
            text = handle.read().strip()
            if text.isdigit() and int(text) >= window:
                return False
            handle.seek(0)
            handle.truncate()
            handle.write(str(window))
            handle.flush()
            return True
    except OSError:
        return True


def prompt_otp() -> str:
    """Only a Mac app launch supplies a prompt. Keep the code on a private pipe."""
    import subprocess
    import sys

    helper = os.environ.get('ICOURSE_MAC_OTP_HELPER', '')
    if sys.platform != 'darwin' or not os.path.isabs(helper) or not helper.endswith('/Contents/MacOS/ICourseOTP'):
        raise AuthenticationError('second_factor_required', otp_offered=True)
    try:
        result = subprocess.run(
            [helper],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=95,
            env={'HOME': os.path.expanduser('~')},
        )
    except (OSError, subprocess.TimeoutExpired):
        raise AuthenticationError('otp_cancelled') from None
    if result.returncode or not re.fullmatch(rb'[0-9]{6}', result.stdout):
        raise AuthenticationError('otp_cancelled')
    return result.stdout.decode('ascii')


def totp(secret_b32, *, now=None, step=30, digits=6) -> str:
    """RFC 6238 TOTP (HMAC-SHA1), as generated by common authenticator apps."""
    cleaned = re.sub(r'[\s-]', '', str(secret_b32 or '')).upper()
    try:
        key = base64.b32decode(cleaned + '=' * (-len(cleaned) % 8))
    except (ValueError, TypeError):
        raise AuthenticationError('otp_secret_invalid') from None
    if not key:
        raise AuthenticationError('otp_secret_invalid')
    counter = int((_time.time() if now is None else now) // step)
    digest = hmac.new(key, struct.pack('>Q', counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**digits).zfill(digits)


def next_totp_code(
    secret_b32,
    *,
    step: int = 30,
    lock,
    last_window: list,
    clock_fn,
    sleep_fn,
    reserve_fn,
    totp_fn,
) -> str:
    """A code from a 30-second window no local process has submitted yet."""
    with lock:
        while True:
            now = clock_fn()
            window = int(now // step)
            if last_window[0] is None or window > last_window[0]:
                code = totp_fn(secret_b32, now=now, step=step)
                if reserve_fn(window):
                    last_window[0] = window
                    return code
            sleep_fn((window + 1) * step - now + 0.5)


class _NoResponse:
    """Placeholder for diagnostics recorded without a new HTTP exchange."""

    status_code = 200
    history = ()
    text = ''


def record_icourse_auth(vpn, stage, response, data=None, **flags):
    vpn.auth_diagnostics.append(auth_observation(stage, response, data, **flags))
    vpn.auth_diagnostics = vpn.auth_diagnostics[-32:]


def auth_json(vpn, response):
    try:
        return response.json()
    except requests.exceptions.JSONDecodeError as error:
        text = response.text[:100_000].strip().lower()
        kind = (
            'empty' if not text
            else 'html' if text.startswith('<')
            else 'json' if text.startswith(('{', '['))
            else 'other'
        )
        observed = auth_observation('invalid_json', response)
        challenge = (
            observed['captcha_page_hint']
            or observed['mfa_page_hint']
            or bool(re.search(r'"(?:needverifycode|needmfa|needotp)"\s*:\s*true', text))
            or any(hint in text for hint in ('one-time password', 'two-factor'))
        )
        audit = authentication_failure(error, vpn=vpn)
        audit['response'] = safe_auth_response({
            'http_status': response.status_code,
            'body_kind': kind,
            'challenge_hint': challenge,
            'redirected': bool(response.history),
        })
        error.auth_failure_diagnostics = audit
        raise


def probe_login_service(vpn):
    """A transient homepage failure may use trusted SSO context instead."""
    vpn._preflight_context = None
    for name in ('auth_portal_probe_failure', 'auth_sso_probe_attempted', 'auth_sso_probe_succeeded'):
        vpn.__dict__.pop(name, None)
    try:
        vpn._probe_portal()
    except Exception as error:
        temporary = (
            isinstance(error, AuthenticationError) and error.reason == 'service_unavailable'
            or is_transient_transport_error(error)
        )
        if not temporary or not vpn.requires_webvpn_login:
            raise
        vpn.auth_portal_probe_failure = authentication_failure(error, vpn=vpn)['failure']
        vpn.auth_sso_probe_attempted = True
        vpn.auth_sso_probe_succeeded = False
        context = vpn._probe_sso_context()
        vpn._preflight_context = (vpn.session, *context)
        vpn.auth_sso_probe_succeeded = True
        print('[Auth] Homepage unavailable; trusted SSO context obtained. Continuing login.')


def probe_portal(vpn):
    """Reachability only; HTTP 200 is not login proof."""
    from src.runtime.media_protocol import redirect_kind, redirect_observation

    vpn.auth_phase = 'login_service_probe'
    response = vpn.session.get(vpn.portal_url, allow_redirects=False, timeout=(5, 5))
    try:
        vpn._record_icourse_auth('login_service_probe', response)
        if response.status_code in (408, 429, 500, 502, 503, 504):
            raise AuthenticationError('service_unavailable')
        if response.status_code == 200:
            return
        if response.status_code in (301, 302, 303, 307, 308):
            observed = redirect_observation(response)
            if redirect_kind(response) == 'login' or (
                observed.get('authority') == 'same_origin'
                and observed.get('route') == 'vpn_control'
                and not observed.get('downgrade')
                and not observed.get('credential_authority')
            ):
                return
            raise AuthenticationError('service_redirect_untrusted')
        raise AuthenticationError('service_http_rejected')
    finally:
        response.close()


def probe_sso_context(vpn):
    """Credential-free GETs only; never follow foreign or ticket redirects."""
    vpn.auth_phase = 'login_sso_probe'
    service = config.WEBVPN_BASE + '/login?cas_login=true'
    url = config.IDP_BASE + '/idp/authCenter/authenticate?service=' + quote(service, safe='')
    base = urlsplit(config.IDP_BASE)

    def trusted(target):
        parsed = urlsplit(target)
        try:
            return (
                parsed.scheme == base.scheme
                and parsed.hostname == base.hostname
                and (parsed.port or (443 if parsed.scheme == 'https' else 80))
                == (base.port or (443 if base.scheme == 'https' else 80))
                and not parsed.username
                and not parsed.password
                and (
                    not parsed.fragment
                    or (
                        parsed.path == '/ac/'
                        and parsed.fragment.partition('?')[0] == '/index'
                        and bool(parsed.fragment.partition('?')[2])
                    )
                )
                and (parsed.path.startswith('/ac/') or parsed.path.startswith('/idp/authCenter/'))
            )
        except ValueError:
            return False

    for _ in range(3):
        response = vpn.session.get(url, allow_redirects=False, timeout=(5, 10), stream=True)
        try:
            status = response.status_code
            if status in (408, 429, 500, 502, 503, 504):
                raise AuthenticationError('service_unavailable')
            if status not in (301, 302, 303, 307, 308):
                raise AuthenticationError('cas_context_missing' if status == 200 else 'service_http_rejected')
            location = response.headers.get('Location', '')
            target = urljoin(url, location)
            if not location or not trusted(target):
                raise AuthenticationError('service_redirect_untrusted')
            parsed = urlsplit(target)
            query = parsed.query
            if parsed.fragment:
                query += '&' + parsed.fragment.partition('?')[2]
            parameters = parse_qsl(query, keep_blank_values=True)
            if any(name.lower() == 'ticket' for name, _ in parameters):
                raise AuthenticationError('service_redirect_untrusted')
            contexts = [value for name, value in parameters if name == 'lck']
            if contexts:
                if len(contexts) != 1 or not 0 < len(contexts[0]) <= 4096:
                    raise AuthenticationError('cas_context_missing')
                vpn.auth_diagnostics.append({'stage': 'login_sso_probe', 'http_status': status, 'context_found': True})
                return contexts[0], config.WEBVPN_BASE
            url = target
        finally:
            response.close()
    raise AuthenticationError('cas_context_missing')


def login_webvpn(vpn, student_id: str | None = None, password: str | None = None) -> bool:
    """Execute the full 7-step IDP authentication flow."""
    if not vpn.requires_webvpn_login:
        raise AuthenticationError('direct_mode_requires_icourse_auth')
    vpn.auth_phase = 'credentials'
    student_id = student_id or config.STUDENT_ID
    password = password or config.PASSWORD

    if not student_id or not password:
        raise ValueError(
            "Student ID and password are required. "
            "Set STUID and UISPsw environment variables."
        )

    print("[1/7] Getting authentication context...")
    lck, entity_id = vpn._get_auth_context()

    print("[2/7] Querying authentication methods...")
    auth_chain_code, request_type = vpn._query_auth_methods(lck, entity_id)

    if isinstance(auth_chain_code, dict):
        print("[3-5/7] Completing policy-based second factor...")
        login_token = vpn._second_factor(
            f"{config.IDP_BASE}/idp/authn/authExecute",
            auth_chain_code,
            lck=lck,
            entity_id=entity_id,
            request_type=request_type,
            student_id=student_id,
            phase='webvpn_second_factor',
            label='webvpn_auth_execute',
            headers={
                "Content-Type": "application/json",
                "Referer": f"{config.IDP_BASE}/ac/",
                "Origin": config.IDP_BASE,
            },
        )
    else:
        print("[3/7] Getting RSA public key...")
        pub_key_pem = vpn._get_public_key()

        print("[4/7] Encrypting password...")
        vpn.auth_phase = 'webvpn_password_encrypt'
        encrypted_password = vpn._encrypt_password(password, pub_key_pem)

        print("[5/7] Executing authentication...")
        login_token = vpn._auth_execute(
            student_id, encrypted_password, lck, entity_id, auth_chain_code, request_type
        )

    print("[6/7] Getting CAS ticket...")
    ticket_url = vpn._get_cas_ticket(login_token)

    print("[7/7] Establishing WebVPN session...")
    vpn._establish_session(ticket_url)

    vpn.logged_in = True
    print("[*] WebVPN login successful!")
    return True


def authenticate_icourse(
    vpn, student_id: str | None = None, password: str | None = None, *, strict: bool = False
) -> bool:
    """Authenticate to iCourse via CAS/IDP through WebVPN."""
    student_id = student_id or config.STUDENT_ID
    password = password or config.PASSWORD

    route_label = "WebVPN" if vpn.requires_webvpn_login else "direct campus access"
    print(f"[*] Starting iCourse CAS authentication ({route_label})...")

    vpn.auth_phase = 'icourse_portal_warmup'
    warmup = vpn.session.get(vpn.portal_url, allow_redirects=False, timeout=5)
    vpn._record_icourse_auth('portal_warmup', warmup)
    if warmup.status_code != 200:
        raise AuthenticationError('cold_session')

    idp_vpn_base = vpn.route_url(config.IDP_BASE)

    print("[1/7] Initiating CAS login via casapi...")
    casapi_url = (
        f"{config.ICOURSE_BASE}/casapi/index.php"
        f"?r=auth/login&school_login=1"
        f"&tenant_code={config.TENANT_CODE}"
        f"&forward={quote(config.ICOURSE_BASE + '/', safe='')}"
    )
    vpn_url = vpn.route_url(casapi_url)

    vpn.auth_phase = 'icourse_cas_context'
    resp = vpn.session.get(vpn_url, allow_redirects=True, timeout=60)
    lck = None
    for source in [resp.url] + [h.headers.get("Location", "") for h in (resp.history or [])]:
        m = re.search(r'lck=([^&#"]+)', source)
        if m:
            lck = m.group(1)
            break
    if not lck:
        m = re.search(r'lck=([^&#"]+)', resp.text[:5000])
        if m:
            lck = m.group(1)
    ticket_url = None
    if not lck:
        ticket_url = vpn._extract_logon_ticket_url(resp.text, base_url=resp.url)
    if not lck and not ticket_url:
        vpn._record_icourse_auth('cas_context', resp, context_found=False)
        raise AuthenticationError('cas_context_missing')
    vpn._record_icourse_auth('cas_context', resp, context_found=True)

    entity_id = config.ICOURSE_BASE
    if ticket_url:
        print("    Reusing existing SSO ticket.")
    else:
        print("    lck: OK")

        print(f"[2/7] Querying auth methods ({route_label})...")
        url = vpn.route_url(f"{config.IDP_BASE}/idp/authn/queryAuthMethods")
        vpn.auth_phase = 'icourse_auth_methods'
        idp_headers = {
            "Content-Type": "application/json",
            "Referer": f"{idp_vpn_base}/ac/",
            "Origin": config.WEBVPN_BASE if vpn.requires_webvpn_login else config.IDP_BASE,
        }
        resp = vpn.session.post(
            url, json={"lck": lck, "entityId": entity_id}, headers=idp_headers, timeout=60
        )
        vpn._record_icourse_auth('auth_methods_http', resp)
        data = vpn._auth_json(resp)
        try:
            method_kind, auth_data, request_type = vpn._resolve_auth_method(data)
        except AuthenticationError:
            vpn._record_icourse_auth('auth_methods', resp, data, password_method_found=False)
            raise
        vpn._record_icourse_auth('auth_methods', resp, data, password_method_found=(method_kind == 'password'))

        execute_url = vpn.route_url(f"{config.IDP_BASE}/idp/authn/authExecute")
        if method_kind == 'otp_policy':
            print(f"[3-5/7] Completing policy-based second factor ({route_label})...")
            login_token = vpn._second_factor(
                execute_url,
                auth_data,
                lck=lck,
                entity_id=entity_id,
                request_type=request_type,
                student_id=student_id,
                phase='icourse_second_factor',
                label='auth_execute',
                headers=idp_headers,
            )
        else:
            print("    authChainCode: OK")
            print(f"[3/7] Getting RSA public key ({route_label})...")
            url = vpn.route_url(f"{config.IDP_BASE}/idp/authn/getJsPublicKey")
            vpn.auth_phase = 'icourse_public_key'
            resp = vpn.session.get(url, headers={"Referer": f"{idp_vpn_base}/ac/"}, timeout=60)
            vpn._record_icourse_auth('public_key_http', resp)
            data = vpn._auth_json(resp)
            pub_key_b64 = data.get("data", "")
            if not pub_key_b64:
                vpn._record_icourse_auth('public_key', resp, data, public_key_found=False)
                raise AuthenticationError('public_key_missing')
            vpn._record_icourse_auth('public_key', resp, data, public_key_found=True)
            print("    Got RSA public key")

            print("[4/7] Encrypting password...")
            vpn.auth_phase = 'icourse_password_encrypt'
            encrypted_password = vpn._encrypt_password(password, pub_key_b64)

            print(f"[5/7] Executing authentication ({route_label})...")
            vpn.auth_phase = 'icourse_auth_execute'
            payload = {
                "authModuleCode": "userAndPwd",
                "authChainCode": auth_data,
                "entityId": entity_id,
                "requestType": request_type,
                "lck": lck,
                "authPara": {
                    "loginName": student_id,
                    "password": encrypted_password,
                    "verifyCode": "",
                },
            }
            resp = vpn.session.post(execute_url, json=payload, headers=idp_headers, timeout=60)
            vpn._record_icourse_auth('auth_execute_http', resp)
            data = vpn._auth_json(resp)
            vpn._record_icourse_auth('auth_execute', resp, data, login_token_found=bool(data.get('loginToken')))
            login_token = vpn._resolve_login_token(
                data,
                url=execute_url,
                lck=lck,
                entity_id=entity_id,
                request_type=request_type,
                student_id=student_id,
                phase='icourse_second_factor',
                label='auth_execute',
                headers=idp_headers,
            )
        print("    loginToken: OK")

        print(f"[6/7] Getting CAS ticket ({route_label})...")
        url = vpn.route_url(f"{config.IDP_BASE}/idp/authCenter/authnEngine")
        vpn.auth_phase = 'icourse_cas_ticket'
        resp = vpn.session.post(
            url,
            data={"loginToken": login_token},
            headers={
                "Referer": f"{idp_vpn_base}/ac/",
                "Origin": config.WEBVPN_BASE if vpn.requires_webvpn_login else config.IDP_BASE,
            },
            timeout=60,
        )
        ticket_url = vpn._extract_ticket_url(resp.text)
        if not ticket_url:
            vpn._record_icourse_auth('cas_ticket', resp, ticket_found=False)
            raise AuthenticationError('cas_ticket_missing')
        vpn._record_icourse_auth('cas_ticket', resp, ticket_found=True)
        print("    Ticket extracted.")

    if not vpn.requires_webvpn_login:
        target, expected = urlsplit(ticket_url), urlsplit(config.ICOURSE_BASE)
        if (
            target.username
            or target.password
            or (target.scheme, target.netloc) != (expected.scheme, expected.netloc)
        ):
            raise AuthenticationError('ticket_destination_untrusted')

    print(f"[7/7] Following ticket to iCourse ({route_label})...")
    if vpn.requires_webvpn_login and not ticket_url.startswith(config.WEBVPN_BASE):
        ticket_url = vpn.route_url(ticket_url)

    vpn.auth_phase = 'icourse_ticket_follow'
    resp = vpn.session.get(ticket_url, allow_redirects=True, timeout=90)
    vpn._record_icourse_auth('ticket_follow', resp)
    print(f"    Status: {resp.status_code}")

    test_url = vpn.route_url(f"{config.ICOURSE_BASE}/userapi/v1/infosimple")
    vpn.auth_phase = 'icourse_api_verification'
    resp = vpn.session.get(test_url, timeout=60)
    vpn._record_icourse_auth('api_verification_http', resp)
    if resp.status_code == 200:
        try:
            user_data = resp.json()
            verified = str(user_data.get('code')) in ('0', '200')
            vpn._record_icourse_auth('api_verification', resp, user_data, verified=verified)
            if verified:
                vpn.logged_in = True
                print("    Verified: login OK")
                print("[*] iCourse authentication successful!")
                return True
        except Exception:
            pass

    if strict:
        raise AuthenticationError('api_verification_failed')
    print("    Could not verify iCourse auth via API, proceeding...")
    return True


def get_auth_context(vpn) -> tuple[str, str]:
    vpn.auth_phase = 'webvpn_context'
    context, vpn._preflight_context = vpn._preflight_context, None
    if context is not None and context[0] is vpn.session:
        return context[1], context[2]
    service_url = f"{config.WEBVPN_BASE}/login?cas_login=true"
    url = f"{config.IDP_BASE}/idp/authCenter/authenticate?service={quote(service_url, safe='')}"
    resp = vpn.session.get(url, allow_redirects=False, timeout=60)

    location = resp.headers.get("Location", "")
    while resp.status_code in (301, 302) and "lck=" not in location:
        resp = vpn.session.get(location, allow_redirects=False, timeout=60)
        location = resp.headers.get("Location", "")

    if resp.status_code in (301, 302):
        location = resp.headers.get("Location", "")

    lck_match = re.search(r"[?&]lck=([^&]+)", location)
    vpn._record_icourse_auth('webvpn_context', resp, context_found=bool(lck_match))
    if not lck_match:
        raise AuthenticationError('cas_context_missing')

    lck = lck_match.group(1)
    entity_id = config.WEBVPN_BASE
    print("    lck: OK")
    return lck, entity_id


def resolve_auth_method(data: dict) -> tuple[str, object, str]:
    auth_method_list = data.get("data") or []
    request_type = data.get("requestType", "chain_type")

    for method in auth_method_list:
        if method.get("moduleCode") == "userAndPwd":
            auth_chain_code = method.get("authChainCode", "")
            if auth_chain_code:
                return 'password', auth_chain_code, request_type

    if request_type in ('policy_type', 'supplement_type') and data.get('requestNumber'):
        for item in auth_method_list:
            codes = item.get('moduleCodes') or []
            chain = item.get('authChainCode', '')
            if 'userAndOtp' in codes and chain:
                policy_payload = dict(data)
                policy_payload['moduleCodes'] = list(codes)
                policy_payload['authChainCode'] = chain
                return 'otp_policy', policy_payload, request_type

    raise AuthenticationError('password_method_missing')


def query_auth_methods(vpn, lck: str, entity_id: str) -> tuple[object, str]:
    vpn.auth_phase = 'webvpn_auth_methods'
    url = f"{config.IDP_BASE}/idp/authn/queryAuthMethods"
    resp = vpn.session.post(
        url,
        json={"lck": lck, "entityId": entity_id},
        headers={
            "Content-Type": "application/json",
            "Referer": f"{config.IDP_BASE}/ac/",
            "Origin": config.IDP_BASE,
        },
        timeout=60,
    )
    vpn._record_icourse_auth('webvpn_auth_methods_http', resp)
    data = vpn._auth_json(resp)
    try:
        kind, auth_data, request_type = vpn._resolve_auth_method(data)
    except AuthenticationError:
        vpn._record_icourse_auth('webvpn_auth_methods', resp, data, password_method_found=False)
        raise
    vpn._record_icourse_auth('webvpn_auth_methods', resp, data, password_method_found=(kind == 'password'))
    print("    authChainCode: OK")
    return auth_data, request_type


def get_public_key(vpn) -> str:
    vpn.auth_phase = 'webvpn_public_key'
    url = f"{config.IDP_BASE}/idp/authn/getJsPublicKey"
    resp = vpn.session.get(url, headers={"Referer": f"{config.IDP_BASE}/ac/"}, timeout=60)
    data = vpn._auth_json(resp)
    pub_key_b64 = data.get("data", "")
    vpn._record_icourse_auth('webvpn_public_key', resp, data, public_key_found=bool(pub_key_b64))
    if not pub_key_b64:
        raise AuthenticationError('public_key_missing')
    print("    Got RSA public key")
    return pub_key_b64


def encrypt_password(password: str, pub_key_b64: str) -> str:
    pem = (
        "-----BEGIN PUBLIC KEY-----\n"
        + pub_key_b64
        + "\n-----END PUBLIC KEY-----"
    )
    rsa_key = RSA.import_key(pem)
    cipher = PKCS1_v1_5.new(rsa_key)
    encrypted = cipher.encrypt(password.encode("utf-8"))
    return base64.b64encode(encrypted).decode("ascii")


def resolve_login_token(
    vpn, data: dict, *, url: str, lck: str, entity_id: str,
    request_type: str, student_id: str, phase: str, label: str, headers: dict
) -> str:
    code = str(data.get("code"))
    if code == "4333":
        raise AuthenticationError('captcha_required')
    if code != "200":
        raise AuthenticationError('authentication_rejected')
    login_token = data.get("loginToken", "")
    if not login_token and data.get("second"):
        login_token = vpn._second_factor(
            url, data, lck=lck, entity_id=entity_id, request_type=request_type,
            student_id=student_id, phase=phase, label=label, headers=headers,
        )
    if not login_token:
        raise AuthenticationError('login_token_missing')
    return login_token


def auth_execute(
    vpn,
    student_id: str,
    encrypted_password: str,
    lck: str,
    entity_id: str,
    auth_chain_code: str,
    request_type: str,
) -> str:
    vpn.auth_phase = 'webvpn_auth_execute'
    url = f"{config.IDP_BASE}/idp/authn/authExecute"
    payload = {
        "authModuleCode": "userAndPwd",
        "authChainCode": auth_chain_code,
        "entityId": entity_id,
        "requestType": request_type,
        "lck": lck,
        "authPara": {
            "loginName": student_id,
            "password": encrypted_password,
            "verifyCode": "",
        },
    }
    headers = {
        "Content-Type": "application/json",
        "Referer": f"{config.IDP_BASE}/ac/",
        "Origin": config.IDP_BASE,
    }
    resp = vpn.session.post(url, json=payload, headers=headers, timeout=60)
    data = vpn._auth_json(resp)
    vpn._record_icourse_auth('webvpn_auth_execute', resp, data, login_token_found=bool(data.get('loginToken')))
    login_token = vpn._resolve_login_token(
        data, url=url, lck=lck, entity_id=entity_id, request_type=request_type,
        student_id=student_id, phase='webvpn_second_factor', label='webvpn_auth_execute', headers=headers,
    )
    print("    loginToken: OK")
    return login_token


def second_factor(
    vpn,
    url,
    first,
    *,
    lck,
    entity_id,
    request_type,
    student_id,
    headers,
    phase,
    label,
    prompt_otp_fn,
    next_totp_fn,
):
    level = first
    for _ in range(2):
        modules = level.get('moduleCodes') or []
        offered = 'userAndOtp' in modules
        vpn._record_icourse_auth(label + '_second', _NoResponse(), level, second_factor=True, otp_offered=offered)
        if not offered:
            raise AuthenticationError('second_factor_required', otp_offered=offered)
        vpn.auth_phase = phase
        page = level
        manual = not config.UIS_OTP_SECRET
        for submit in range(2):
            print("    Second factor: submitting authenticator code")
            payload = {
                "authModuleCode": "userAndOtp",
                "authChainCode": page.get("authChainCode", ""),
                "entityId": entity_id,
                "requestNumber": page.get("requestNumber", ""),
                "requestType": request_type,
                "lck": lck,
                "authPara": {
                    "loginName": page.get("userName") or student_id,
                    "otpCode": prompt_otp_fn() if manual else next_totp_fn(config.UIS_OTP_SECRET),
                },
            }
            resp = vpn.session.post(url, json=payload, headers=headers, timeout=60)
            level = vpn._auth_json(resp)
            vpn._record_icourse_auth(label + '_otp', resp, level, login_token_found=bool(level.get('loginToken')))
            if str(level.get("code")) == "200":
                break
            if manual or submit == 1:
                raise AuthenticationError('second_factor_rejected')
            print("    Second factor: code not accepted; retrying once with the next code")
        if level.get("loginToken"):
            return level["loginToken"]
        if not level.get("second"):
            break
    raise AuthenticationError('login_token_missing')


def extract_ticket_url(html_text: str) -> str | None:
    ticket_match = re.search(r'locationValue\s*=\s*"([^"]*ticket=[^"]*)"', html_text)
    if not ticket_match:
        ticket_match = re.search(r'(https?://[^\s"\'<>]*ticket=[^\s"\'<>]*)', html_text)
    if not ticket_match:
        return None
    return html_mod.unescape(ticket_match.group(1))


def extract_logon_ticket_url(html_text: str, *, base_url: str = '') -> str | None:
    form_match = re.search(
        r'<form\b[^>]*\bid=["\']logon["\'][^>]*>(.*?)</form>',
        html_text,
        re.IGNORECASE | re.DOTALL,
    )
    if not form_match:
        return None
    tag_end = html_text.find('>', form_match.start())
    form_tag = html_text[form_match.start():tag_end + 1]
    action_match = re.search(r'\baction=["\']([^"\']+)["\']', form_tag, re.IGNORECASE)
    if not action_match:
        return None
    method_match = re.search(r'\bmethod=["\']([^"\']+)["\']', form_tag, re.IGNORECASE)
    if method_match and method_match.group(1).strip().lower() != 'get':
        return None
    fields = {}
    for input_tag in re.findall(r'<input\b[^>]*>', form_match.group(1), re.IGNORECASE):
        name_m = re.search(r'\bname=["\']([^"\']+)["\']', input_tag, re.IGNORECASE)
        if not name_m:
            continue
        val_m = re.search(r'\bvalue=["\']([^"\']*)["\']', input_tag, re.IGNORECASE)
        fields[html_mod.unescape(name_m.group(1))] = html_mod.unescape(val_m.group(1)) if val_m else ''
    action = urljoin(base_url or config.IDP_BASE, html_mod.unescape(action_match.group(1)))
    parsed = urlsplit(action)
    allowed_hosts = {urlsplit(config.ICOURSE_BASE).netloc, urlsplit(config.WEBVPN_BASE).netloc}
    if parsed.scheme != 'https' or parsed.username or parsed.password or parsed.netloc not in allowed_hosts:
        return None
    if 'ticket' in fields and fields['ticket']:
        sep = '&' if '?' in action else '?'
        return action + sep + urlencode(fields)
    if 'ticket=' in action:
        return action
    return None


def get_cas_ticket(vpn, login_token: str) -> str:
    vpn.auth_phase = 'webvpn_ticket'
    url = f"{config.IDP_BASE}/idp/authCenter/authnEngine"
    resp = vpn.session.post(
        url,
        data={"loginToken": login_token},
        headers={"Referer": f"{config.IDP_BASE}/ac/", "Origin": config.IDP_BASE},
        timeout=60,
    )
    ticket_url = vpn._extract_ticket_url(resp.text)
    vpn._record_icourse_auth('webvpn_ticket', resp, ticket_found=bool(ticket_url))
    if not ticket_url:
        raise AuthenticationError('cas_ticket_missing')
    print("    Ticket extracted.")
    return ticket_url


def establish_session(vpn, ticket_url: str):
    if (
        vpn.requires_webvpn_login
        and isinstance(vpn.session, requests.Session)
        and not has_route_cookie(vpn.session)
    ):
        vpn.auth_phase = 'login_service_probe'
        if not vpn.select_healthy_route():
            raise AuthenticationError('service_unavailable')
    vpn.auth_phase = 'webvpn_ticket_follow'
    try:
        resp = vpn.session.get(ticket_url, allow_redirects=True, timeout=60)
    except requests.exceptions.Timeout:
        has_ticket = any("wengine_vpn_ticket" in c.name for c in vpn.session.cookies)
        vpn.auth_diagnostics.append({
            'stage': 'webvpn_ticket_follow',
            'transport_error': 'timeout',
            'attempt': 1,
            'session_cookie_present': has_ticket,
        })
        vpn.auth_diagnostics = vpn.auth_diagnostics[-32:]
        if has_ticket:
            vpn._verify_webvpn_session()
            print("    Session verified despite ticket request timeout.")
            return
        raise
    vpn._record_icourse_auth('webvpn_ticket_follow', resp)
    if resp.status_code == 200:
        vpn._verify_webvpn_session()
        print("    Session established.")
        return
    raise AuthenticationError('cold_session')


def verify_webvpn_session(vpn):
    vpn.auth_phase = 'webvpn_session_probe'
    try:
        resp = vpn.session.get(config.WEBVPN_BASE + '/', allow_redirects=False, timeout=5)
    except requests.exceptions.Timeout:
        vpn.auth_diagnostics.append({'stage': 'webvpn_session_probe', 'transport_error': 'timeout'})
        vpn.auth_diagnostics = vpn.auth_diagnostics[-32:]
        raise
    vpn._record_icourse_auth('webvpn_session_probe', resp)
    if resp.status_code != 200:
        raise AuthenticationError('cold_session')

"""Desktop connectivity probes. Only stable status codes cross the UI boundary."""
from functools import partial
import requests


def check_deepseek(key):
    if not key.strip():
        return 'missing'
    try:
        response = requests.get('https://api.deepseek.com/v1/models',
                                headers={'Authorization': 'Bearer ' + key.strip()},
                                timeout=(5, 12), allow_redirects=False)
        if response.status_code == 200:
            models = response.json().get('data')
            if isinstance(models, list) and any(isinstance(m, dict) and m.get('id') for m in models):
                return 'connected'
        return {401: 'rejected', 403: 'denied', 402: 'balance', 429: 'limited'}.get(
            response.status_code, 'unavailable')
    except (requests.RequestException, ValueError, AttributeError):
        return 'network'


def check_campus(values, *, on_verified=None):
    if not values.get('STUID') or not values.get('UISPSW'):
        return 'missing'
    from scripts.local_history.runtime import choose_access_mode
    from src.api.auth_recovery import authenticated_session
    from src.api.webvpn import AuthenticationError, WebVPNSession
    from src.runtime import config
    previous = config.UIS_OTP_SECRET
    try:
        config.UIS_OTP_SECRET = values.get('UIS_OTP_SECRET', '')
        mode = choose_access_mode('auto')
        vpn = authenticated_session(max_attempts=1, student_id=values['STUID'], password=values['UISPSW'],
                                    factory=partial(WebVPNSession, access_mode=mode))
        try:
            if on_verified:
                on_verified(vpn)
            return mode
        finally:
            vpn.session.close()
    except AuthenticationError as error:
        if error.reason == 'second_factor_required':
            return 'otp_required' if error.otp_offered else 'otp_unavailable'
        return {'authentication_rejected': 'rejected', 'otp_secret_invalid': 'otp_invalid',
                'otp_cancelled': 'otp_cancelled',
                'captcha_required': 'captcha_required',
                'second_factor_rejected': 'otp_rejected'}.get(error.reason, 'unavailable')
    except requests.RequestException:
        return 'network'
    finally:
        config.UIS_OTP_SECRET = previous

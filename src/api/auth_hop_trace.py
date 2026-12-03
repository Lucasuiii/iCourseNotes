"""Opt-in transport observations for the auth-only cloud probe."""
from contextlib import ExitStack, contextmanager
from time import monotonic
from urllib.parse import urljoin, urlsplit

from requests import Request
from requests.cookies import get_cookie_header

from src.runtime import config


_TICKET_COOKIE = 'wengine_vpn_ticket'
_HOSTS = {'webvpn.fudan.edu.cn': 'webvpn', 'icourse.fudan.edu.cn': 'icourse',
          'id.fudan.edu.cn': 'uis'}
_PATHS = {'/': 'home', '/login': 'login', '/casapi/index.php': 'cas',
          '/idp/authcenter/authenticate': 'authenticate', '/ac': 'authenticate',
          '/userapi/v1/infosimple': 'protected_identity'}


class AuthHopTrace:
    def __init__(self, session):
        from src.api.webvpn import get_vpn_url

        self.session = session
        self.rows = []
        self._webvpn_home = Request('GET', config.WEBVPN_BASE + '/').prepare()
        self._proxy_paths = {
            urlsplit(get_vpn_url(base)).path: category
            for base, category in ((config.ICOURSE_BASE, 'icourse'), (config.IDP_BASE, 'uis'))
        }

    def _target(self, url):
        try:
            parsed = urlsplit(url)
            host = _HOSTS.get(parsed.hostname, 'other')
        except ValueError:
            return {'host': 'other', 'path_type': 'other'}
        path = parsed.path
        if host == 'webvpn':
            for prefix, category in self._proxy_paths.items():
                if path == prefix or path.startswith(prefix + '/'):
                    host, path = 'webvpn_to_' + category, path[len(prefix):]
                    break
        return {'host': host, 'path_type': _PATHS.get(path.rstrip('/').lower() or '/', 'other')
                if host != 'other' else 'other'}

    def _has_webvpn_ticket(self):
        # Ask the same cookie policy used by Requests without mutating the live jar.
        cookie = get_cookie_header(self.session.cookies.copy(), self._webvpn_home) or ''
        return any(name.strip() == _TICKET_COOKIE and bool(value.strip())
                   for name, _, value in (item.partition('=') for item in cookie.split(';')))

    @contextmanager
    def capture(self, stage):
        """Observe the original adapter calls, including Requests' own redirects."""
        pending = None
        hop = 0

        def finish():
            if pending is not None:
                pending['webvpn_cookie_after'] = self._has_webvpn_ticket()
                self.rows.append(pending)

        def observe(send):
            def traced(request, **options):
                nonlocal pending, hop
                # The session persists the previous response's cookies before sending
                # the next request. The last response is sampled when get() returns.
                finish()
                hop += 1
                pending = {'stage': stage, 'hop': hop, 'request': self._target(request.url),
                           'redirect': None, 'http_status': None, 'response_headers_received': False,
                           'sets_webvpn_cookie': False, 'sets_other_cookie': False,
                           'webvpn_cookie_before': self._has_webvpn_ticket()}
                began = monotonic()
                try:
                    response = send(request, **options)
                finally:
                    pending['elapsed_ms'] = round((monotonic() - began) * 1_000)
                pending.update(http_status=response.status_code, response_headers_received=True)
                location = response.headers.get('Location')
                if location:
                    try:
                        pending['redirect'] = self._target(urljoin(request.url, location))
                    except ValueError:
                        pending['redirect'] = {'host': 'other', 'path_type': 'other'}
                names = {value.partition('=')[0].strip()
                         for value in response.raw.headers.getlist('Set-Cookie') if '=' in value}
                pending['sets_webvpn_cookie'] = _TICKET_COOKIE in names
                pending['sets_other_cookie'] = bool(names - {_TICKET_COOKIE})
                return response
            return traced

        with ExitStack() as cleanup:
            for adapter in self.session.adapters.values():
                saved = adapter.send
                adapter.send = observe(saved)
                cleanup.callback(setattr, adapter, 'send', saved)
            try:
                yield
            finally:
                finish()

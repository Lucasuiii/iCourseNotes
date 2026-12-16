"""WebVPN transport error classification, route health probing, and request recovery."""
from __future__ import annotations

from urllib.parse import urlsplit

import requests

from src.runtime import config


def is_transient_transport_error(error) -> bool:
    """Return True for retryable network/timeout errors, never TLS failures."""
    return (
        isinstance(error, (requests.exceptions.Timeout, requests.exceptions.ConnectionError))
        and not isinstance(error, requests.exceptions.SSLError)
    )


def vpn_host() -> str:
    return urlsplit(config.WEBVPN_BASE).hostname or 'webvpn.fudan.edu.cn'


def has_route_cookie(session) -> bool:
    cookies = getattr(session, 'cookies', None)
    if cookies is None:
        return False
    host = vpn_host()
    try:
        return any(
            getattr(cookie, 'name', None) == 'route'
            and (not getattr(cookie, 'domain', '') or cookie.domain.lstrip('.').lower() == host)
            for cookie in cookies
        )
    except TypeError:
        return False


def drop_route_cookie(session) -> None:
    cookies = getattr(session, 'cookies', None)
    if cookies is None:
        return
    host = vpn_host()
    clear = getattr(cookies, 'clear', None)
    if callable(clear):
        for cookie in list(cookies):
            if getattr(cookie, 'name', None) == 'route' and (
                not getattr(cookie, 'domain', '') or cookie.domain.lstrip('.').lower() == host
            ):
                try:
                    cookies.clear(cookie.domain, cookie.path, cookie.name)
                except Exception:
                    pass


def select_healthy_route(session, *, requires_webvpn_login: bool, attempts: int = 12, probe_timeout: float = 2.0) -> bool:
    """Probe WebVPN login until the load balancer assigns a responsive backend node."""
    if not requires_webvpn_login:
        return True
    probe_url = f"{config.WEBVPN_BASE}/login?cas_login=true"
    for _ in range(attempts):
        drop_route_cookie(session)
        try:
            resp = session.get(
                probe_url,
                allow_redirects=False,
                timeout=(probe_timeout, probe_timeout),
                stream=True,
            )
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as error:
            if not is_transient_transport_error(error):
                raise
            continue
        try:
            if resp.status_code < 400:
                return True
        finally:
            close = getattr(resp, 'close', None)
            if callable(close):
                close()
    return False


def refresh_route_if_stale(owner, seen_epoch: int, *, attempts: int = 8) -> bool:
    """Serialize concurrent route refreshes so one worker does not drop another's fix."""
    lock = getattr(owner, '_route_lock', None)
    if lock is None:
        return owner.select_healthy_route(attempts=attempts)
    with lock:
        epoch = getattr(owner, '_route_epoch', 0)
        if epoch != seen_epoch:
            return True
        if not owner.select_healthy_route(attempts=attempts):
            return False
        owner._route_epoch = epoch + 1
        return True


def get_with_route_recovery(owner, url: str, **kwargs) -> requests.Response:
    seen_epoch = getattr(owner, '_route_epoch', 0)
    try:
        return owner.session.get(url, **kwargs)
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as error:
        if (
            not is_transient_transport_error(error)
            or not owner.requires_webvpn_login
            or not owner._refresh_route_if_stale(seen_epoch, attempts=8)
        ):
            raise
        return owner.session.get(url, **kwargs)

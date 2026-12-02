"""Common media-session recovery configuration for local and cloud entry points."""
from contextlib import contextmanager
from functools import partial


def create_media_client(vpn, *, access_mode='webvpn'):
    """Use fresh authenticated sessions with bounded, progress-aware recovery."""
    from src.api.auth_recovery import fresh_media_session
    from src.api.icourse import ICourseClient
    if access_mode not in ('direct', 'webvpn'):
        raise ValueError('Invalid media access mode')
    client = ICourseClient(vpn, media_reauth_factory=partial(fresh_media_session,
        read_timeout=60, max_attempts=2, access_mode=access_mode))
    client._media_reauth_timeout = 180
    client._media_max_fresh_sessions = 3
    client._media_max_total_fresh_sessions = 8
    return client


@contextmanager
def media_client_context(client=None, *, factory=None):
    """Borrow an existing client or open one scoped to the current operation."""
    if client is not None:
        yield client
        return
    if factory is None:
        from src.api.auth_recovery import initial_authenticated_session
        factory = initial_authenticated_session
    vpn = factory()
    try:
        client = create_media_client(vpn)
        try:
            yield client
        finally:
            client.close_media_session()
    finally:
        vpn.session.close()

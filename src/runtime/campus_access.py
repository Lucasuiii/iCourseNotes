"""Credential-free campus probe shared by desktop and cloud entry points."""


def choose_access_mode(requested):
    """Use a credential-free campus probe; never fall back after login starts."""
    if requested in ('direct', 'webvpn'):
        return requested
    if requested != 'auto':
        raise ValueError('Invalid local campus access mode')
    from src.api.webvpn import WebVPNSession
    probe = WebVPNSession(access_mode='direct')
    try:
        probe.probe_login_service()
        return 'direct'
    except Exception:
        return 'webvpn'
    finally:
        probe.session.close()

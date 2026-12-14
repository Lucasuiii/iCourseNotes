"""Safe decoder diagnostics and the audio completeness gate, independent of ASR."""
from __future__ import annotations

import math
from pathlib import Path
import re
import subprocess

PCM_RATE = 16000
PCM_SAMPLE_BYTES = 4
PCM_BYTES_PER_SECOND = PCM_RATE*PCM_SAMPLE_BYTES
PREPARE_STREAM_TIMEOUT = 90*60
PREPARE_IDLE_TIMEOUT = 5*60
ERROR_PATTERNS = {
    'premature_eof': (b'stream ends prematurely', b'partial file'),
    'input_read_error': (b'input/output error', b'error during demuxing',
                         b'error opening input', b'connection timed out',
                         b'connection reset by peer'),
    'decode_error': (b'error while decoding', b'error decoding',
                     b'corrupt input packet', b'packet corrupt'),
}


class AudioPreparationError(ValueError):
    """A finished or timed-out decode cannot supply reliable audio for ASR."""


# Some classroom recorders store the same signal on both stereo channels with
# inverted polarity. A plain (L+R)/2 downmix then cancels the lecture almost
# completely (about -38 dB), which recognition sees as silence. Decoders may
# therefore write the side signal (L-R)/2 next to the usual mid signal; the
# side file is used only when it is clearly louder than the mid signal.
SIDE_SUFFIX = '.side'
PHASE_FLIP_MARGIN_DB = 12.0
PHASE_MIN_SIDE_DBFS = -55.0


def configure_audio_downloader(downloader, *, audio_mode=None):
    """Apply one acquisition/recovery policy, retaining a frozen transport choice."""
    from src.runtime import config
    mode = config.AUDIO_ACQUISITION if audio_mode is None else audio_mode
    if mode not in ('aac_auto', 'mp4'):
        raise ValueError('Invalid audio acquisition mode')
    downloader.audio_mode = mode
    downloader.allow_fresh_session_escalation = True
    downloader.write_side_channel = True


def side_path(path):
    return str(path)+SIDE_SUFFIX


def downmix_outputs(path, *, prefix_filters='', with_side=False):
    """FFmpeg arguments that write mono 16 kHz float PCM, optionally plus the side signal."""
    tail = ['-ar', str(PCM_RATE), '-f', 'f32le']
    if not with_side:
        return [*(['-af', prefix_filters.rstrip(',')] if prefix_filters else []),
                '-ac', '1', *tail, str(path)]
    graph = (f'[0:a:0]{prefix_filters}aformat=channel_layouts=stereo,asplit=2[mix][dif];'
             '[mix]pan=mono|c0=0.5*c0+0.5*c1[mid];[dif]pan=mono|c0=0.5*c0-0.5*c1[side]')
    return ['-filter_complex', graph, '-map', '[mid]', *tail, str(path),
            '-map', '[side]', *tail, side_path(path)]


def _mean_power(path, *, chunk_samples=PCM_RATE*60):
    import numpy as np
    total, count = 0.0, 0
    with open(path, 'rb') as stream:
        while True:
            block = stream.read(chunk_samples*PCM_SAMPLE_BYTES)
            if not block: break
            samples = np.frombuffer(block[:len(block)//PCM_SAMPLE_BYTES*PCM_SAMPLE_BYTES], dtype='<f4')
            samples = samples[np.isfinite(samples)].astype(np.float64)
            total += float(np.dot(samples, samples)); count += samples.size
    return total/count if count else 0.0


def resolve_channel_phase(path):
    """Keep the mid downmix unless the side signal shows polarity-inverted stereo.

    Returns public diagnostics (levels only). The side file is always removed.
    """
    side = Path(side_path(path))
    if not side.exists():
        return {'channel_mix': 'mono_downmix'}
    try:
        pcm = Path(path)
        if not pcm.exists() or side.stat().st_size != pcm.stat().st_size:
            return {'channel_mix': 'mid', 'side_check': 'size_mismatch'}
        mid_power, side_power = _mean_power(pcm), _mean_power(side)
        level = lambda power: round(10*math.log10(power), 1) if power > 0 else -200.0
        mid_db, side_db = level(mid_power), level(side_power)
        inverted = side_db >= PHASE_MIN_SIDE_DBFS and side_db-mid_db >= PHASE_FLIP_MARGIN_DB
        if inverted:
            side.replace(pcm)
        return {'channel_mix': 'side' if inverted else 'mid', 'mid_dbfs': mid_db, 'side_dbfs': side_db}
    finally:
        side.unlink(missing_ok=True)


def record_decode_errors(chunk, counts):
    text = chunk.lower()
    for code, needles in ERROR_PATTERNS.items():
        if any(needle in text for needle in needles):
            counts[code] = min(1_000_000, counts.get(code, 0)+1)


class DecodeErrorScanner:
    """Count fixed error categories even across reads or a rotated stderr tail."""
    def __init__(self, counts):
        self.counts = counts
        self._tail = b''
        self._overlap = max(len(n) for needles in ERROR_PATTERNS.values() for n in needles)-1

    def feed(self, chunk):
        text = self._tail+chunk.lower()
        boundary = len(self._tail)
        for code, needles in ERROR_PATTERNS.items():
            found = False
            for needle in needles:
                position = text.find(needle)
                while position >= 0:
                    if position+len(needle) > boundary:
                        found = True; break
                    position = text.find(needle, position+1)
                if found: break
            if found:
                self.counts[code] = min(1_000_000, self.counts.get(code, 0)+1)
        self._tail = text[-self._overlap:]


def collect_decode_diagnostics(handle, *, media_seconds=None, interrupted=False, retained=False):
    done = getattr(handle, 'stderr_done', None)
    complete = done is None or done.wait(timeout=5)
    pcm = Path(handle.path)
    size = pcm.stat().st_size if pcm.exists() else 0
    if media_seconds is None:
        transport = getattr(handle, 'media_transport', None)
        source = transport.audit() if transport is not None else {}
        if source.get('mode') == 'aac_ranges':
            media_seconds = source.get('aac_media_seconds')
    if media_seconds is None:
        stderr = b''.join(handle.stderr_chunks).decode(errors='replace')
        match = re.search(r'Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)', stderr)
        if match:
            media_seconds = int(match[1])*3600+int(match[2])*60+float(match[3])
    duration = size/PCM_BYTES_PER_SECOND
    diagnostics = {'pcm_bytes': size, 'pcm_sample_aligned': size % PCM_SAMPLE_BYTES == 0,
        'audio_seconds': duration, 'media_seconds': media_seconds,
        'duration_gap_seconds': max(0, media_seconds-duration) if media_seconds else None,
        'decode_return_code': handle.process.returncode, 'decode_interrupted': interrupted,
        'timeline_preserved': bool(getattr(handle, 'timeline_preserved', False)),
        'stderr_complete': complete,
        'decode_error_counts': {code: count for code, count in getattr(handle, 'decode_error_counts', {}).copy().items()
            if code in {*ERROR_PATTERNS, 'stderr_read_error'} and type(count) is int and 0 < count <= 1_000_000},
        'audio_retained': retained}
    transport = getattr(handle, 'media_transport', None)
    if transport is not None: diagnostics['source_transport'] = transport.audit()
    return diagnostics


def completed_decode(handle, *, timeout, retained=False):
    """Verify a finished decode and select the PCM that VAD and ASR will read."""
    from src.ai.transcriber import NoAudioStreamError

    if handle.process.poll() is None:
        try:
            handle.process.wait(timeout=min(timeout, PREPARE_STREAM_TIMEOUT))
        except subprocess.TimeoutExpired as error:
            raise AudioPreparationError('Audio acquisition timed out') from error
    diagnostics = collect_decode_diagnostics(handle, retained=retained)
    stderr = b''.join(getattr(handle, 'stderr_chunks', ()))
    if b'does not contain any stream' in stderr or b'matches no streams' in stderr:
        raise NoAudioStreamError('No audio stream')
    try:
        validate_prepared_audio(dict(audio_diagnostics=diagnostics, audio_seconds=diagnostics['audio_seconds'],
                                     media_seconds=diagnostics['media_seconds'], preparation_timing={'stream_eof': True}))
    except ValueError as error:
        raise AudioPreparationError(str(error)) from error
    diagnostics.update(resolve_channel_phase(handle.path))
    return diagnostics


def validate_prepared_audio(specification):
    """Decoder exit zero alone is never evidence of complete input."""
    diagnostics = specification['audio_diagnostics']
    source = diagnostics.get('source_transport', {})
    if source.get('mode') == 'aac_ranges':
        expected, actual = source.get('aac_expected_samples'), source.get('aac_verified_samples')
        if (type(expected) is not int or expected <= 0 or type(actual) is not int
                or actual != expected or source.get('aac_full_packet_coverage') is not True
                or source.get('aac_timeline_complete') is not True):
            raise ValueError('Production AAC packet coverage is incomplete')
        duration = specification['audio_seconds']
        endpoint = source.get('aac_media_seconds')
        if (type(duration) not in (int, float) or not math.isfinite(duration)
                or type(endpoint) not in (int, float) or not math.isfinite(endpoint)
                or abs(duration-endpoint) > .001):
            raise ValueError('Production AAC timeline is incomplete')
    if not diagnostics.get('stderr_complete', True):
        raise ValueError('Production audio diagnostics are incomplete')
    if (diagnostics.get('decode_error_counts') or diagnostics.get('decode_return_code') != 0
            or diagnostics.get('decode_interrupted')
            or diagnostics.get('source_transport', {}).get('terminal_error_code')):
        raise ValueError('Production audio has read or decode errors')
    duration, media = specification['audio_seconds'], specification.get('media_seconds')
    timing = specification.get('preparation_timing', {})
    if media is None and timing and timing.get('stream_eof') is not True:
        raise ValueError('Production audio diagnostics are incomplete')
    if (type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0
            or media is not None and (type(media) not in (int, float) or not math.isfinite(media) or media <= 0)
            or diagnostics.get('pcm_sample_aligned') is False):
        raise ValueError('Production audio has invalid sample metadata')
    if media and duration < media-max(120, media*.05):
        raise ValueError('Production audio is incomplete')


STARTUP_ERROR_CODES = frozenset({
    'source_changed', 'source_validator_missing', 'invalid_content_length',
    'invalid_content_range', 'invalid_read_length', 'media_redirect_untrusted',
    'media_session_unavailable', 'media_session_refresh_needed', 'range_not_honored',
    'upstream_timeout', 'upstream_connection_error', 'upstream_premature_eof', 'upstream_tls_error',
    'upstream_retries_exhausted', 'encoded_range',
    'upstream_http_rejected', 'upstream_retryable_http', 'transport_internal_error',
    'transport_failed', 'diagnostic_byte_limit', 'stopped', 'service_unavailable',
    'cold_session', 'cas_context_missing', 'api_verification_failed',
    'authentication_rejected', 'password_method_missing', 'service_redirect_untrusted',
    'service_http_rejected', 'public_key_missing', 'login_token_missing',
    'cas_ticket_missing', 'ticket_destination_untrusted', 'media_auth_cancelled',
    'captcha_required', 'aac_deadline', 'request_limit', 'index_byte_limit', 'index_memory_limit',
    'full_track_payload_limit', 'packet_coverage_incomplete', 'aac_decoder_failed',
    'aac_pcm_endpoint_mismatch', 'aac_producer_failed', 'multipart_unsupported',
    'missing_or_extra_part', 'unexpected_or_duplicate_part', 'invalid_multipart_boundary'})


def safe_transport_diagnostics(value):
    """Public failure evidence excludes URLs, cookies, validators and source identity."""
    if type(value) is not dict: return {}
    clean = {}
    from src.runtime.aac_audio import FALLBACK_CODES
    if value.get('mode') in ('aac_ranges', 'aac_mp4_fallback', 'signed_range_relay'):
        clean['mode'] = value['mode']
    if isinstance(value.get('aac_fallback_reason'), str) and value['aac_fallback_reason'] in FALLBACK_CODES:
        clean['aac_fallback_reason'] = value['aac_fallback_reason']
    for key in ('aac_expected_samples', 'aac_verified_samples', 'aac_payload_bytes',
                'multipart_requests', 'upstream_bytes'):
        number = value.get(key)
        if type(number) is int and 0 <= number <= 1_000_000_000: clean[key] = number
    for key in ('aac_full_packet_coverage', 'aac_timeline_complete'):
        if type(value.get(key)) is bool: clean[key] = value[key]
    seconds = value.get('aac_media_seconds')
    if type(seconds) in (int, float) and math.isfinite(seconds) and 0 <= seconds <= 1_000_000:
        clean['aac_media_seconds'] = seconds
    code = value.get('terminal_error_code')
    if isinstance(code, str) and code in STARTUP_ERROR_CODES: clean['terminal_error_code'] = code
    for key in ('range_requests', 'range_verified', 'retries', 'range_rejections',
                'session_refresh_attempts', 'session_identity_verifications',
                'session_resume_attempts', 'session_refresh_successes', 'fresh_session_attempts',
                'session_budget_refunds'):
        count = value.get(key)
        if type(count) is int and 0 <= count <= 1_000_000: clean[key] = count
    statuses = value.get('upstream_status_counts')
    if type(statuses) is dict:
        clean['upstream_status_counts'] = {key:count for key, count in statuses.items()
            if type(key) is str and re.fullmatch(r'[1-5][0-9]{2}', key)
            and type(count) is int and 0 <= count <= 1_000_000}
    events = value.get('session_recovery_events')
    if type(events) is list and len(events) <= 24:
        clean['session_recovery_events'] = []
        for row in events:
            if type(row) is not dict: continue
            event, elapsed = row.get('event'), row.get('elapsed_seconds')
            if (type(event) is str and event in ('login_redirect', 'authentication_started',
                    'identity_verified', 'media_resumed', 'media_resume_failed')
                    and type(elapsed) in (int, float) and math.isfinite(elapsed) and 0 <= elapsed <= 1_000_000):
                clean['session_recovery_events'].append({'event':event, 'elapsed_seconds':elapsed})
    auth = value.get('media_auth')
    if type(auth) is dict:
        from src.api.webvpn import (AUTH_PHASES, AUTH_ERROR_TYPES, AUTH_FAILURE_CODES,
                                    authentication_failure)
        if all(isinstance(auth.get(key), str) and auth[key] in allowed
               for key, allowed in (('failure_phase', AUTH_PHASES),
                                    ('error_type', AUTH_ERROR_TYPES),
                                    ('failure', AUTH_FAILURE_CODES))):
            error = RuntimeError()
            error.auth_failure_diagnostics = auth
            clean['media_authentication'] = authentication_failure(error)
    return clean


def startup_diagnostics(phase, error=None, transport=None):
    """Keep pre-PCM failures without storing exception text or a traceback."""
    from src.runtime.media_protocol import MediaTransportError
    from src.api.webvpn import AuthenticationError
    code = (error.code if isinstance(error, MediaTransportError) else
            error.reason if isinstance(error, AuthenticationError) else None)
    value = {'phase': phase, 'error_type': type(error).__name__ if error is not None else 'NoPlayableURL',
             'error_code': code if code in STARTUP_ERROR_CODES else
                'media_url_unavailable' if error is None else 'audio_startup_exception'}
    if phase == 'authentication' and error is not None:
        from src.api.webvpn import authentication_failure
        value['authentication_failure'] = authentication_failure(error)
    if transport is not None: value['source_transport'] = transport.audit()
    return value

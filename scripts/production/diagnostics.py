"""Redact stage failures into stable, public error codes."""


def failure_code(error):
    # Whitelisted internal reasons only; provider/media exceptions may contain
    # private URLs or credentials and must never be printed verbatim.
    from scripts.coordination_transport import CoordinationError
    from src.pipeline.prepared_lecture import RecognitionNeedsReview
    if isinstance(error, RecognitionNeedsReview): return 'recognition_review_required'
    if isinstance(error, CoordinationError): return 'coordination_failure'
    reasons = {
        'Qwen chunk reached its token budget': 'qwen_token_budget',
        'Qwen recognition incomplete; missing audio intervals': 'qwen_missing_intervals',
        'Incomplete Qwen audio block': 'qwen_incomplete_block',
        'Shared worker time budget reached': 'worker_deadline',
        'Qwen shard timeout': 'worker_deadline',
        'Queue conflict retry budget exhausted': 'queue_conflicts',
        'A later finalization lost its quota checkpoint; automatic refund forbidden': 'quota_checkpoint_lost',
        'Prior finalization has no quota checkpoint; fresh review forbidden': 'quota_checkpoint_missing',
        'Prior finalization quota is unknown; fresh review forbidden': 'quota_checkpoint_missing',
        'Recovery artifact is expired or ambiguous': 'recovery_expired',
        'Required recovery artifact is absent': 'recovery_missing',
        'No playable production audio': 'audio_startup_failed',
        'Production audio is incomplete': 'incomplete_audio',
        'Production AAC packet coverage is incomplete': 'incomplete_audio',
        'Production AAC timeline is incomplete': 'incomplete_audio',
        'Production audio has read or decode errors': 'audio_decode_errors',
        'Production audio diagnostics are incomplete': 'audio_diagnostics_incomplete',
        'Production audio has invalid sample metadata': 'audio_sample_metadata_invalid',
        'Subscribed course enumeration incomplete': 'course_enumeration_failed',
        'Audio preparation deadline exceeded': 'preparation_deadline',
        'Audio preparation stalled': 'preparation_stalled',
        'Encrypted bundle too large': 'bundle_size_limit',
        'Prepared bundle exceeds total size limit': 'bundle_size_limit',
        'Prepared bundle has too many files': 'bundle_file_limit',
        'Retained preparation failed; explicit repair required': 'retained_preparation_failed',
        'Isolated validation produced no transcript or summary': 'validation_empty_output',
        'All planned ASR shards must finish before finalization': 'incomplete_shards',
        'Shard incomplete; summary forbidden': 'incomplete_shards',
        'Publication conflict retry budget exhausted; encrypted delta retained': 'publication_conflicts',
    }
    return reasons.get(str(error), 'missing_stage_input' if isinstance(error, FileNotFoundError) else 'stage_failure')

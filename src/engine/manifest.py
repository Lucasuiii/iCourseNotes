"""Frozen job manifests, checkpoint migration and parameter identity.

Manifests freeze the expensive decisions (recording, audio acquisition, model
weights, decoding policy).  Code updates and summary-provider changes can be
recorded explicitly while an input is still in progress; once a reviewed note
exists, frozen settings fail closed instead of silently changing the work.
"""
from __future__ import annotations

from datetime import datetime, timezone
import re

from src.pipeline.history_refresh import numeric

CHECKPOINT_COMPAT_VERSION = 1
REFERENCE_SCHEMA = 1

LOCAL_FROZEN_FIELDS = (
    'run_id', 'model_path', 'backend', 'schema', 'targets', 'repository',
    'campus_access', 'mlx_batch_size', 'audio_acquisition', 'review_scope',
    'review_runtime', 'cloud_review', 'automatic_terms', 'session_rules',
)


def lecture_target(course_id, sub_id, date, *, slot=0, preview_only=False, before_hash=None):
    """One canonical lecture task used by CLI plans and desktop jobs."""
    course, sub = numeric(str(course_id)), numeric(str(sub_id))
    if not isinstance(date, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', date):
        raise ValueError('Invalid lecture date')
    target = {'slot': slot, 'course_id': course, 'sub_id': sub,
              'date': date, 'before_hash': before_hash}
    if preview_only:
        target['preview_only'] = True
    return target


def frozen_job(*, run_id, model_path, backend, targets, repository, campus_access='auto',
               mlx_batch_size=1, audio_acquisition='aac_auto', review_scope='theory',
               review_runtime=None, cloud_review=False, automatic_terms=True,
               session_rules=None, schema=REFERENCE_SCHEMA):
    """Build the invariant parameter block for a local recognition job."""
    if schema != REFERENCE_SCHEMA:
        raise ValueError('Unsupported job schema')
    if not isinstance(targets, list) or not targets:
        raise ValueError('A job needs at least one target')
    if campus_access not in ('auto', 'direct', 'webvpn'):
        raise ValueError('Invalid campus access mode')
    if audio_acquisition not in ('aac_auto', 'mp4'):
        raise ValueError('Invalid audio acquisition mode')
    if review_scope not in ('theory', 'full'):
        raise ValueError('Invalid review scope')
    if type(mlx_batch_size) is not int or mlx_batch_size < 1:
        raise ValueError('Invalid batch size')
    return {
        'run_id': str(run_id), 'model_path': str(model_path), 'backend': backend,
        'schema': schema, 'targets': targets, 'repository': repository,
        'campus_access': campus_access, 'mlx_batch_size': mlx_batch_size,
        'audio_acquisition': audio_acquisition, 'review_scope': review_scope,
        'review_runtime': review_runtime, 'cloud_review': bool(cloud_review),
        'automatic_terms': bool(automatic_terms),
        'session_rules': dict(session_rules or {}),
    }


def reconcile_checkpoint(manifest, *, frozen, source_hash, has_finalized_output=False,
                         summary_provider=None, compat_version=CHECKPOINT_COMPAT_VERSION):
    """Validate frozen invariants and record compatible in-progress migrations.

    Frozen settings (model, GPU/VAD identity, target, schema, session rules)
    must match strictly.  When only client code or a pre-finalization summary
    provider changed within a compatible checkpoint version, an explicit audit
    migration is recorded rather than silently bypassing source hashes.
    """
    if any(manifest.get(name) != value for name, value in frozen.items()):
        raise ValueError('模型、课程或设置与原任务不一致。请恢复原设置再继续。')
    manifest_compat = manifest.get('checkpoint_compat_version', 1)
    if type(manifest_compat) is not int or manifest_compat < 1:
        raise ValueError('检查点版本元数据无效，无法继续恢复。')
    if manifest_compat > compat_version:
        raise ValueError('检查点版本高于当前客户端，请升级后再继续。')
    old_hash = manifest.get('source_sha256', source_hash)
    old_provider = manifest.get('summary_provider')
    provider_changed = summary_provider is not None and old_provider is not None and old_provider != summary_provider
    provider_backfill = summary_provider is not None and old_provider is None and not has_finalized_output
    if (
        old_hash == source_hash
        and manifest.get('checkpoint_compat_version') == compat_version
        and not provider_changed
        and not provider_backfill
    ):
        return manifest, False
    if has_finalized_output and (old_hash != source_hash or provider_changed):
        raise ValueError('任务已完成识别或已进入审阅，客户端代码或摘要提供方已更新，无法自动迁移检查点。')
    migrated = dict(manifest)
    now_iso = datetime.now(timezone.utc).isoformat()
    if old_hash != source_hash:
        migrated.setdefault('initial_source_sha256', old_hash)
        history = list(migrated.get('source_migrations') or [])
        history.append({
            'from_source_sha256': old_hash,
            'to_source_sha256': source_hash,
            'from_compat_version': manifest_compat,
            'to_compat_version': compat_version,
            'migrated_at': now_iso,
        })
        migrated['source_migrations'] = history
        migrated['source_sha256'] = source_hash
    if provider_changed:
        migrated.setdefault('initial_summary_provider', old_provider)
        prov_history = list(migrated.get('summary_provider_migrations') or [])
        prov_history.append({
            'from_summary_provider': old_provider,
            'to_summary_provider': summary_provider,
            'migrated_at': now_iso,
        })
        migrated['summary_provider_migrations'] = prov_history
        migrated['summary_provider'] = summary_provider
    elif provider_backfill:
        migrated.setdefault('initial_summary_provider', summary_provider)
        migrated['summary_provider'] = summary_provider
    migrated['checkpoint_compat_version'] = compat_version
    return migrated, True


def provider_configuration(*, routes=None, agy_enabled=False, agy_model=None, providers=None):
    """Stable, secret-free summary provider identity recorded with a job.

    ``routes`` is the per-task desktop configuration (Mac/Windows); ``providers``
    is the fallback cloud provider list.  API keys and service names never
    enter this structure, so rotating a key does not look like a model change.
    """
    def clean_service(service):
        if not isinstance(service, dict):
            return None
        keep = ('kind', 'base', 'model', 'effort', 'maxTokens', 'completionTokens', 'jsonMode')
        return {key: service[key] for key in keep if key in service}

    cleaned_routes = None
    if isinstance(routes, dict) and routes:
        cleaned_routes = {task: clean_service(service) for task, service in sorted(routes.items())}
    cleaned_providers = None
    if isinstance(providers, (list, tuple)):
        cleaned_providers = [
            {'name': item.get('name'), 'base_url': item.get('base_url'),
             'models': list(item.get('models') or [])}
            for item in providers if isinstance(item, dict)
        ]
    return {
        'agy_enabled': bool(agy_enabled),
        'agy_model': agy_model if agy_enabled else None,
        'routes': cleaned_routes,
        'providers': cleaned_providers,
    }


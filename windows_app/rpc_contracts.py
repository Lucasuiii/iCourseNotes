"""Map Windows controller data to and from the Tauri wire format without transport or storage access."""
from __future__ import annotations

import math
import time
from typing import Any

from src.engine.stages import TERMINAL_STATUSES, normalize_stage


def _normalize_note_status(raw_status: Any, approved: bool, source: Any, publishable: bool) -> str:
    s = str(raw_status or '')
    if source == 'remote' or s in ('published', 'superseded'):
        return 'published'
    if s == 'awaiting_publication' or (approved and publishable):
        return 'approved'
    if s in ('failed', 'blocked'):
        return 'failed'
    if s in ('queued', 'running', 'paused'):
        return 'running'
    if s in ('awaiting_content_review', 'awaiting_review'):
        return 'awaiting_review'
    if s == 'complete' and not publishable:
        return 'local_only'
    # Never coerce unknown/unpublishable local states into awaiting_review.
    return 'local_only'


_CAMPUS_STEPS = ('acquisition', 'vad', 'ppt', 'asr', 'summary', 'candidate_validation', 'review')
_FILE_STEPS = ('acquisition', 'vad', 'asr', 'candidate_validation')
_STEP_ALIASES = {
    'starting': 'acquisition',
    'queued': 'acquisition',
    'authentication': 'acquisition',
    'source_selection': 'acquisition',
    'gpu_wait': 'asr',
    'asr_fallback': 'asr',
    'transcript_ready': 'asr',
    'awaiting_content_review': 'review',
    'awaiting_review': 'review',
    'awaiting_publication': 'review',
    **dict.fromkeys(TERMINAL_STATUSES, 'review'),
}
_STAGE_LABELS = {
    'queued': '等待识别',
    'starting': '正在准备',
    'authentication': '登录校园',
    'source_selection': '核对回放',
    'acquisition': '获取音频',
    'vad': '切分音频',
    'ppt': '读取课件',
    'gpu_wait': '等待 GPU',
    'asr': '本机识别',
    'asr_fallback': '检查识别缺口',
    'summary': '生成笔记',
    'candidate_validation': '验证结果',
    'transcript_ready': '整理转录',
    'review': '待审核',
    'awaiting_content_review': '待审核',
    'awaiting_publication': '待推送',
    'complete': '已完成',
    'completed': '已完成',
    'completed_editorial': '已完成',
    'delivered': '已交付',
    'not_needed': '无需处理',
    'cancelled': '已取消',
    'superseded_by_remote': '已保留云端',
    'published': '已推送',
    'superseded': '已保留云端',
    'no_content': '无有效内容',
    'paused': '已暂停',
    'blocked': '等待云端任务',
    'failed': '未完成',
}
_ACQUISITION_STEP_LABELS = {
    'waiting_slot': '等待音频下载',
    'playback_url': '获取回放地址',
    'aac_probe': '检测音频流',
    'aac_decode': '正在解码 AAC 音频',
    'mp4_prepare': '准备回放音频',
    'mp4_fallback': '正在解码回放音频',
    'mp4_decode': '正在解码回放音频',
    'audio_decode': '正在解码音频',
    'audio_validation': '正在校验音频完整性',
}
_RESUMING_STAGES = frozenset({
    'starting', 'authentication', 'source_selection', 'acquisition', 'vad', 'ppt',
})
_DEFAULT_ASR_MODEL = 'Qwen3-ASR-1.7B · CUDA'


def finite_nonneg(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    if not math.isfinite(f) or f < 0:
        return None
    return f


def _nonneg_int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value if value >= 0 else 0
    if isinstance(value, float) and math.isfinite(value) and value >= 0:
        return int(value)
    return 0


def _term_label_from_date(course_id: str, lecture_date: str) -> str:
    if not lecture_date:
        return ''
    try:
        from scripts.local_history import note_cache
        return note_cache.term_label(note_cache.term_for(course_id, lecture_date, {}))
    except Exception:
        return ''


def current_term_label() -> str:
    try:
        from scripts.local_history import note_cache
        from src.api.personal_courses import terms
        year, season = terms()[0]
        code = f'{year}-{year + 1}1' if season == 'fall' else f'{year - 1}-{year}2'
        return note_cache.term_label(code)
    except Exception:
        return ''


def normalize_ready_lecture(row: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(row, dict):
        return {}
    rid = str(row.get('id') or row.get('sub_id') or '')
    sub_id = str(row.get('sub_id') or rid)
    course_id = str(row.get('course_id') or '')
    lecture_date = str(row.get('lecture_date') or row.get('date') or '')
    term = str(row.get('term_label') or row.get('term') or _term_label_from_date(course_id, lecture_date))
    out: dict[str, Any] = {
        'id': rid,
        'sub_id': sub_id,
        'course_id': course_id,
        'course_title': str(row.get('course_title') or course_id or '未命名课程'),
        'title': str(row.get('title') or ''),
        'lecture_date': lecture_date,
        'date': lecture_date,
        'term': term,
    }
    if row.get('duration_min') is not None:
        out['duration_min'] = row['duration_min']
    if row.get('source') is not None:
        out['source'] = str(row['source'])
    return out


def _normalize_job_status(raw_status: str) -> str:
    if raw_status in ('queued', 'pending'):
        return 'queued'
    if raw_status == 'running':
        return 'running'
    if raw_status == 'paused':
        return 'paused'
    if raw_status == 'blocked':
        return 'blocked'
    if raw_status == 'failed':
        return 'failed'
    if raw_status in ('awaiting_content_review', 'awaiting_review'):
        return 'awaiting_review'
    if raw_status == 'awaiting_publication':
        return 'awaiting_publication'
    if raw_status in TERMINAL_STATUSES:
        return 'completed'
    return 'queued'


def normalize_job(
    row: dict[str, Any],
    *,
    now: float | None = None,
    default_model: str = _DEFAULT_ASR_MODEL,
) -> dict[str, Any]:
    if not isinstance(row, dict):
        return {}

    job_id = str(row.get('id') or '')
    kind = 'file' if row.get('kind') == 'file' else 'campus'
    raw_status = str(row.get('raw_status') or row.get('status') or 'queued')
    status = _normalize_job_status(raw_status)
    steps = _FILE_STEPS if kind == 'file' else _CAMPUS_STEPS
    stage_total = len(steps)

    raw_stage_val = row.get('stage_key') or row.get('stage')
    stage_key = normalize_stage(raw_stage_val) if isinstance(raw_stage_val, str) else None
    if not stage_key:
        if status == 'queued':
            stage_key = 'queued'
        elif status == 'running':
            stage_key = 'starting'
        elif status in ('awaiting_review', 'awaiting_publication', 'completed'):
            stage_key = 'candidate_validation' if kind == 'file' else raw_status
        else:
            stage_key = raw_status

    mapped_step = _STEP_ALIASES.get(stage_key, stage_key)
    if kind == 'file' and mapped_step == 'review':
        stage_index = stage_total - 1
    elif mapped_step in steps:
        stage_index = steps.index(mapped_step)
    elif status in ('awaiting_review', 'awaiting_publication', 'completed'):
        stage_index = stage_total - 1
    else:
        raw_idx = row.get('stage_index')
        if isinstance(raw_idx, int) and not isinstance(raw_idx, bool) and 0 <= raw_idx < stage_total:
            stage_index = raw_idx
        else:
            stage_index = 0

    acq_step = row.get('acquisition_step')
    acq_label = _ACQUISITION_STEP_LABELS.get(acq_step) if isinstance(acq_step, str) else None
    resuming = bool(row.get('resuming')) and status == 'running' and stage_key in _RESUMING_STAGES
    stage_label = acq_label or _STAGE_LABELS.get(stage_key) or _STAGE_LABELS.get(raw_status) or str(stage_key)

    if status == 'queued':
        status_label = '排队中'
    elif status == 'running':
        if resuming:
            status_label = '断点恢复中'
        elif stage_label.startswith('正在'):
            status_label = stage_label
        else:
            status_label = f'正在{stage_label}'
    elif status == 'paused':
        status_label = '已暂停'
    elif status == 'blocked':
        status_label = '等待云端任务'
    elif status == 'failed':
        status_label = '需处理'
    elif status == 'awaiting_review':
        status_label = '待审核'
    elif status == 'awaiting_publication':
        status_label = '待推送'
    else:
        # The Tauri completed group includes all settled jobs, not just successful ones.
        status_label = _STAGE_LABELS[raw_status]

    done_blocks = _nonneg_int(row.get('saved_blocks') if 'saved_blocks' in row else row.get('done_blocks'))
    total_blocks = _nonneg_int(row.get('planned_blocks') if 'planned_blocks' in row else row.get('total_blocks'))
    if total_blocks > 0:
        progress: float | None = min(1.0, done_blocks / total_blocks)
    else:
        raw_prog = finite_nonneg(row.get('progress'))
        if raw_prog is not None:
            progress = min(1.0, raw_prog)
        elif raw_status in ('cancelled', 'not_needed'):
            progress = None
        elif status in ('awaiting_review', 'awaiting_publication', 'completed'):
            progress = 1.0
        else:
            progress = None

    elapsed_raw = finite_nonneg(row.get('elapsed_seconds') if 'elapsed_seconds' in row else row.get('elapsed_s'))
    elapsed_s = round(elapsed_raw, 1) if elapsed_raw is not None else None

    eta_raw = finite_nonneg(row.get('eta_seconds') if 'eta_seconds' in row else row.get('eta_s'))
    eta_s = round(eta_raw, 1) if eta_raw is not None and eta_raw > 0 else None

    checkpoint_at = finite_nonneg(row.get('checkpoint_at'))
    if checkpoint_at is not None:
        current_ts = time.time() if now is None else now
        checkpoint_age_s: float | None = round(max(0.0, current_ts - checkpoint_at), 1)
    else:
        cp_age = finite_nonneg(row.get('checkpoint_age_s'))
        checkpoint_age_s = round(cp_age, 1) if cp_age is not None else None

    error = str(row['error']) if row.get('error') else None
    review_blocked = bool(raw_status == 'failed' and 'SummaryReviewBlocked' in str(error or ''))

    raw_note_id = row.get('note_id')
    if raw_note_id:
        note_id: str | None = str(raw_note_id)
    elif job_id and (status in ('awaiting_review', 'awaiting_publication')
                     or raw_status in ('complete', 'completed', 'published', 'superseded')):
        note_id = f'local:{job_id}'
    else:
        note_id = None

    lecture_date = str(row.get('lecture_date') or row.get('date') or '')

    return {
        'id': job_id,
        'kind': kind,
        'title': str(row.get('title') or ''),
        'course_title': str(row.get('course_title') or '本机识别'),
        'lecture_date': lecture_date,
        'status': status,
        'raw_status': raw_status,
        'status_label': status_label,
        'stage_key': stage_key,
        'stage': stage_label,
        'stage_index': stage_index,
        'stage_total': stage_total,
        'done_blocks': done_blocks,
        'total_blocks': total_blocks,
        'progress': progress,
        'elapsed_s': elapsed_s,
        'eta_s': eta_s,
        'checkpoint_age_s': checkpoint_age_s,
        'resuming': resuming,
        'model': str(row.get('model') or default_model),
        'error': error,
        'review_blocked': review_blocked,
        'note_id': note_id,
        'claim': row.get('claim'),
    }


def normalize_local_title(row: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(row, dict):
        return {}
    lecture_date = str(row.get('lecture_date') or row.get('date') or '')
    return {
        'sub_id': str(row.get('sub_id') or ''),
        'course_id': str(row.get('course_id') or ''),
        'course_title': str(row.get('course_title') or ''),
        'lecture_date': lecture_date,
        'date': lecture_date,
        'title': str(row.get('title') or ''),
        'shared_topic': str(row.get('shared_topic') or ''),
        'local_topic': str(row.get('local_topic') or ''),
    }


def normalize_course(row: dict[str, Any], *, default_term: str | None = None) -> dict[str, Any]:
    if not isinstance(row, dict):
        return {}
    fallback_term = current_term_label() if default_term is None else default_term
    out: dict[str, Any] = {
        'id': str(row.get('id') or ''),
        'title': str(row.get('title') or ''),
        'teacher': str(row.get('teacher') or ''),
        'term': str(row.get('term_label') or row.get('term') or fallback_term),
    }
    count = row.get('count')
    if isinstance(count, int) and not isinstance(count, bool):
        out['count'] = count
    return out


def normalize_note(row: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(row, dict):
        return {}
    out = dict(row)
    note_id = str(out.get('id') or '')
    source = 'local' if note_id.startswith('local:') or out.get('source') == 'local' else 'remote'
    publishable = bool(out.get('publishable'))
    approved = bool(out.get('approved'))
    raw_status = str(out.get('status') or '')
    out['source'] = source
    out['raw_status'] = raw_status
    out['publishable'] = publishable
    out['can_reprocess'] = bool(out.get('can_reprocess'))
    out['approved'] = approved
    out['lecture_date'] = str(out.get('lecture_date') or out.get('date') or '')
    out['term'] = str(out.get('term_label') or out.get('term') or '')
    out['version'] = out.get('version') or out.get('review_version') or ''
    out['status'] = _normalize_note_status(raw_status, approved, source, publishable)
    raw_figs = out.get('figures')
    if isinstance(raw_figs, dict) and isinstance(raw_figs.get('figures'), list):
        out['figures'] = raw_figs['figures']
    elif not isinstance(raw_figs, list):
        out['figures'] = []
    return out


def normalize_hardware(sample: dict[str, Any] | None) -> dict[str, Any] | None:
    if not sample or not isinstance(sample, dict):
        return None
    if 'gpu_util' in sample:
        return sample
    return {
        'ts': sample.get('time', time.time()),
        'gpu_util': round(float(sample.get('gpu_percent') or 0)),
        'gpu_power_w': round(float(sample.get('gpu_watts') or 0), 1),
        'vram_used_gb': round(float(sample.get('vram_used') or 0), 1),
        'vram_total_gb': round(float(sample.get('vram_total') or 0), 1),
        'ram_used_gb': round(float(sample.get('ram_used') or 0), 1),
        'ram_total_gb': round(float(sample.get('ram_total') or 0), 1),
        'cpu_util': round(float(sample.get('cpu_percent') or 0)),
        'temp_c': round(float(sample.get('gpu_temp') or 0)),
        'gpu_name': sample.get('gpu_name'),
        'gpu_state': sample.get('gpu_state'),
    }


def normalize_attention(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        raw_kind = str(item.get('kind') or 'review')
        if 'target_section' in item:
            normalized.append(item)
            continue
        if raw_kind == 'publication':
            kind, target_section, target_tab = 'push', 'workbench', 'sync'
        elif raw_kind == 'recognition':
            kind, target_section, target_tab = 'failed', 'workbench', 'recognize'
        elif raw_kind == 'sync':
            kind, target_section, target_tab = 'cloud', 'workbench', 'sync'
        else:
            kind, target_section, target_tab = 'review', 'notes', None
        normalized.append({
            'id': item.get('id', ''),
            'kind': kind,
            'title': item.get('title', ''),
            'subtitle': item.get('subtitle') or item.get('detail') or '',
            'target_section': target_section,
            'target_tab': target_tab,
            'note_id': item.get('note_id'),
            'created_at': item.get('created_at') or '',
        })
    return normalized


PERSISTED_MATERIAL_KEYS = ('path', 'id', 'digest')


def canonical_material_ref(item: dict[str, Any]) -> dict[str, Any]:
    """Strip UI-only display fields so references match Materials.generate's stored schema."""
    return {k: item[k] for k in PERSISTED_MATERIAL_KEYS if k in item}


def normalize_prompts(snap: dict[str, Any]) -> dict[str, Any]:
    if 'active_profile_id' in snap and 'courses' in snap:
        return snap
    raw_profiles = snap.get('profiles') or []
    default_text = str(snap.get('default_profile') or snap.get('effective_profile') or '')
    profiles: list[dict[str, Any]] = []
    seen_default = False
    if isinstance(raw_profiles, list):
        for p in raw_profiles:
            if not isinstance(p, dict):
                continue
            pid = str(p.get('id') or 'default')
            is_default = pid == 'default' or bool(p.get('builtin'))
            if is_default:
                seen_default = True
            profiles.append({
                'id': pid,
                'name': str(p.get('name') or ('默认笔记' if is_default else '未命名')),
                'instructions': str(p.get('instructions') if 'instructions' in p else (p.get('content') or (default_text if is_default else ''))),
                'builtin': is_default,
            })
    if not seen_default:
        profiles.insert(0, {
            'id': 'default',
            'name': '默认笔记',
            'instructions': default_text,
            'builtin': True,
        })
    courses: dict[str, str] = {}
    course_meta: dict[str, dict[str, str]] = {}
    for cid, entry in (snap.get('course_instructions') or {}).items():
        key = str(cid)
        if isinstance(entry, dict):
            courses[key] = str(entry.get('instructions') or '')
            meta: dict[str, str] = {}
            if entry.get('course_title'):
                meta['course_title'] = str(entry['course_title'])
            if entry.get('term_label'):
                meta['term_label'] = str(entry['term_label'])
            if meta:
                course_meta[key] = meta
        elif isinstance(entry, str):
            courses[key] = entry
    active_id = str(snap.get('active_profile') or 'default')
    if not any(p['id'] == active_id for p in profiles):
        active_id = 'default'
    out: dict[str, Any] = {
        'active_profile_id': active_id,
        'profiles': profiles,
        'courses': courses,
    }
    if course_meta:
        out['course_meta'] = course_meta
    return out


def denormalize_prompts_to_backend(
    payload: dict[str, Any],
    existing_course_instructions: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Convert UI SummaryPromptsSnapshot into src.ai.summary_prompts.normalize_config shape."""
    if 'course_instructions' in payload and 'active_profile' in payload:
        return payload
    active_id = str(payload.get('active_profile_id') or payload.get('active_profile') or 'default')
    custom_profiles: list[dict[str, str]] = []
    for p in (payload.get('profiles') or []):
        if not isinstance(p, dict):
            continue
        pid = str(p.get('id') or '').strip()
        if not pid or pid == 'default' or p.get('builtin'):
            continue
        custom_profiles.append({
            'id': pid,
            'name': str(p.get('name') or '').strip(),
            'content': str(p.get('content') if 'content' in p else p.get('instructions') or ''),
        })
    incoming_meta = payload.get('course_meta') if isinstance(payload.get('course_meta'), dict) else {}
    existing_ci = existing_course_instructions if isinstance(existing_course_instructions, dict) else {}
    course_instructions: dict[str, Any] = {}
    for cid, text in (payload.get('courses') or {}).items():
        if not isinstance(text, str) or not text.strip():
            continue
        key = str(cid)
        meta_in = incoming_meta.get(key) if isinstance(incoming_meta.get(key), dict) else {}
        prev_in = existing_ci.get(key) if isinstance(existing_ci.get(key), dict) else {}
        course_title = str(meta_in.get('course_title') or prev_in.get('course_title') or '').strip()
        term_label = str(meta_in.get('term_label') or prev_in.get('term_label') or '').strip()
        if course_title or term_label:
            entry: dict[str, str] = {'instructions': text}
            if course_title:
                entry['course_title'] = course_title
            if term_label:
                entry['term_label'] = term_label
            course_instructions[key] = entry
        else:
            course_instructions[key] = text
    return {
        'active_profile': active_id,
        'profiles': custom_profiles,
        'course_instructions': course_instructions,
    }


def normalize_model_catalog(raw: Any) -> list[dict[str, str]]:
    """Normalize dict/list model catalogs from ai_services.available_models into [{id, label}]."""
    items: list[dict[str, str]] = []
    seen: set[str] = set()
    if isinstance(raw, dict):
        for mid, label in raw.items():
            clean_id = str(mid or '').strip()
            if not clean_id or clean_id in seen:
                continue
            seen.add(clean_id)
            clean_label = str(label or '').strip() or clean_id
            items.append({'id': clean_id, 'label': clean_label})
    elif isinstance(raw, (list, tuple)):
        for entry in raw:
            if isinstance(entry, dict):
                clean_id = str(entry.get('id') or '').strip()
                clean_label = str(entry.get('label') or entry.get('name') or '').strip() or clean_id
            else:
                clean_id = str(entry or '').strip()
                clean_label = clean_id
            if not clean_id or clean_id in seen:
                continue
            seen.add(clean_id)
            items.append({'id': clean_id, 'label': clean_label})
    return items


def _normalize_ai_tasks(ai: dict[str, Any]) -> dict[str, dict[str, str]]:
    tasks: dict[str, dict[str, str]] = {}
    for task, choice in (ai.get('tasks') or {}).items():
        if isinstance(choice, dict):
            entry: dict[str, str] = {}
            if choice.get('service'):
                entry['service'] = str(choice['service'])
            if choice.get('model'):
                entry['model'] = str(choice['model'])
            if entry:
                tasks[str(task)] = entry
    return tasks


def sanitize_ai_public(ai: dict[str, Any] | None) -> dict[str, Any]:
    """Single authoritative AI config sanitizer matching windows_app.ai_services.

    Strips every service's raw ``key`` while preserving ``has_key``, ``maxTokens``,
    ``effort``, extra persisted fields, and per-task ``model`` overrides in ``tasks``.
    """
    ai = ai or {}
    services: list[dict[str, Any]] = []
    for raw in (ai.get('services') or []):
        if not isinstance(raw, dict):
            continue
        clean = {k: v for k, v in raw.items() if k not in ('key', 'max_tokens')}
        if 'maxTokens' not in clean and 'max_tokens' in raw:
            clean['maxTokens'] = raw['max_tokens']
        clean['has_key'] = bool(raw.get('key') or raw.get('has_key'))
        services.append(clean)

    return {
        'primary': str(ai.get('primary') or ''),
        'tasks': _normalize_ai_tasks(ai),
        'services': services,
    }


def denormalize_ai_to_backend(ai: dict[str, Any]) -> dict[str, Any]:
    """Prepare UI AI config for windows_app.ai_services.profiles() without losing fields."""
    out = {k: v for k, v in ai.items() if k not in ('routes', 'services', 'tasks')}
    services: list[dict[str, Any]] = []
    for raw in (ai.get('services') or []):
        if not isinstance(raw, dict):
            continue
        clean = {k: v for k, v in raw.items() if k not in ('has_key', 'max_tokens')}
        if 'maxTokens' not in clean and 'max_tokens' in raw:
            clean['maxTokens'] = int(raw['max_tokens'])
        services.append(clean)
    out['services'] = services
    out['primary'] = str(ai.get('primary') or '') or None
    tasks = _normalize_ai_tasks(ai)
    # Fold legacy routes-only payloads if a caller still passes them.
    if isinstance(ai.get('routes'), dict):
        for task, sid in ai['routes'].items():
            key = str(task)
            if not sid:
                tasks.pop(key, None)
            elif key in tasks:
                tasks[key]['service'] = str(sid)
            else:
                tasks[key] = {'service': str(sid)}
    out['tasks'] = tasks
    return out


def normalize_compare_remote(note_id: str, raw: dict[str, Any] | None) -> dict[str, Any]:
    if not raw or not isinstance(raw, dict):
        return {}
    if 'local_sha' in raw and 'local' not in raw:
        return raw
    local = raw.get('local') or {}
    remote = raw.get('remote') or {}
    local_figs = local.get('figures')
    remote_figs = remote.get('figures')
    count_figs = lambda f: len(f.get('figures', [])) if isinstance(f, dict) else len(f) if isinstance(f, list) else 0
    local_sum = str(local.get('summary') or '')
    remote_sum = str(remote.get('summary') or '')
    title = ' · '.join(p for p in (local.get('course_title'), local.get('title')) if p) or note_id
    return {
        'note_id': note_id,
        'title': title,
        'conflict': bool(raw.get('conflict')),
        'remote_deleted': bool(raw.get('blocked')),
        'remote_sha': str(raw.get('remote_sha256') or ''),
        'local_sha': str(raw.get('local_sha256') or ''),
        'remote_chars': len(remote_sum),
        'local_chars': len(local_sum),
        'remote_figures': count_figs(remote_figs),
        'local_figures': count_figs(local_figs),
        'remote_model': str(remote.get('summary_model') or '无'),
        'local_model': str(local.get('summary_model') or '本机'),
        'remote_excerpt': remote_sum[:600],
        'local_excerpt': local_sum[:600],
    }

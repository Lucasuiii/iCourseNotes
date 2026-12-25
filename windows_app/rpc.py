"""Pure-Python JSON-RPC 2.0 over stdio server for the Tauri 2 Windows host.

Protocol:
  - One JSON object per line on stdin (JSON-RPC 2.0 request).
  - One JSON object per line on stdout (JSON-RPC 2.0 response).
  - Native OS fd 1 is redirected to fd 2 at startup so accidental C/DLL output
    never corrupts JSON-RPC framing.
  - This module is the single normalization boundary between existing
    ``windows_app`` Python return shapes and the Tauri frontend contract.
"""
from __future__ import annotations

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor, wait as wait_futures
import inspect
import json
import math
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Callable, TextIO
import urllib.request
from uuid import uuid4

from windows_app import cuda_setup, mcp_config, note_features
from windows_app.settings import ClientError, default_workspace, resolve_workspace_mode

PROTOCOL_VERSION = '1.1'

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
APP_ERROR = -32000
REVIEW_BLOCKED = -32010

MAX_STATE_ENTRIES = 2000

DEFAULT_UI_PREFERENCES: dict[str, Any] = {
    'appearance': 'system',
    'surface': 'paper',
    'accent': 'clay',
    'scale': 1.0,
    'export_annotations': True,
    'material': 'mica',
    'low_memory_asr': False,
}

DEFAULT_READER_STATE: dict[str, Any] = {
    'last_note': '',
    'positions': {},
    'course_order': {},
    'setup_seen': False,
}


def _atomic_write_json(path: Path, data: Any) -> None:
    from src.runtime.files import atomic
    raw = json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8')
    atomic(path, raw)


def _read_json(path: Path, fallback: Any) -> Any:
    if not path.is_file():
        return fallback
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return fallback


def _github_profile() -> dict[str, Any] | None:
    gh = shutil.which('gh')
    if not gh:
        return None
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    try:
        result = subprocess.run(
            [gh, 'api', '--hostname', 'github.com', 'user', '--jq', '{login, name, id}'],
            creationflags=flags,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=6,
        )
        if result.returncode != 0:
            return None
        user = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    name = (user.get('name') or '').strip() or user.get('login') or ''
    login = user.get('login') or ''
    avatar_data_url = ''
    try:
        user_id = int(user['id'])
        url = f'https://avatars.githubusercontent.com/u/{user_id}?s=64'
        with urllib.request.urlopen(url, timeout=5) as response:
            raw = response.read(256 * 1024)
            if raw:
                mime = response.headers.get_content_type() or 'image/png'
                avatar_data_url = f'data:{mime};base64,' + base64.b64encode(raw).decode('ascii')
    except (KeyError, ValueError, OSError):
        pass
    return {'name': name, 'login': login, 'avatar_data_url': avatar_data_url}


def _params_dict(params: Any) -> dict[str, Any]:
    if params is None:
        return {}
    if isinstance(params, dict):
        return params
    raise _RpcError(INVALID_PARAMS, '请求参数必须为 JSON 对象。')


class _RpcError(Exception):
    def __init__(self, code: int, message: str, data: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


# --- Schema normalizers (single source of truth between Python core & Tauri UI) ---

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
    'complete': 'review',
    'completed': 'review',
    'published': 'review',
    'superseded': 'review',
    'no_content': 'review',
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


def _finite_nonneg(value: Any) -> float | None:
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


def _current_term_label() -> str:
    try:
        from scripts.local_history import note_cache
        from src.api.personal_courses import terms
        year, season = terms()[0]
        code = f'{year}-{year + 1}1' if season == 'fall' else f'{year - 1}-{year}2'
        return note_cache.term_label(code)
    except Exception:
        return ''


def _read_local_sync_meta(ctrl: Any) -> tuple[str | None, float | None]:
    workspace = getattr(ctrl, 'workspace', None)
    key = getattr(ctrl, '_key', None)
    if not workspace or not key:
        return None, None
    cache_dir = Path(workspace) / 'notes-cache'
    if not (cache_dir / 'index.enc').is_file():
        return None, None
    try:
        from scripts.local_history.storage import Store
        index = Store(cache_dir, key).read('index.enc')
        if not isinstance(index, dict):
            return None, None
        rev = index.get('revision')
        rev_str = rev.strip() if isinstance(rev, str) and rev.strip() else None
        synced_at = _finite_nonneg(index.get('synced_at'))
        return rev_str, synced_at
    except Exception:
        return None, None


def _normalize_ready_lecture(row: dict[str, Any]) -> dict[str, Any]:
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
    if raw_status in ('complete', 'completed', 'published', 'superseded', 'no_content'):
        return 'completed'
    return 'queued'


def _normalize_job(
    row: dict[str, Any],
    *,
    now: float | None = None,
    default_model: str = _DEFAULT_ASR_MODEL,
) -> dict[str, Any]:
    if not isinstance(row, dict):
        return {}
    from src.engine.stages import normalize_stage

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
        if raw_status == 'published':
            status_label = '已推送'
        elif raw_status == 'superseded':
            status_label = '已保留云端'
        elif raw_status == 'no_content':
            status_label = '无有效内容'
        else:
            status_label = '已完成'

    done_blocks = _nonneg_int(row.get('saved_blocks') if 'saved_blocks' in row else row.get('done_blocks'))
    total_blocks = _nonneg_int(row.get('planned_blocks') if 'planned_blocks' in row else row.get('total_blocks'))
    if total_blocks > 0:
        progress: float | None = min(1.0, done_blocks / total_blocks)
    else:
        raw_prog = _finite_nonneg(row.get('progress'))
        if raw_prog is not None:
            progress = min(1.0, raw_prog)
        elif status in ('awaiting_review', 'awaiting_publication', 'completed'):
            progress = 1.0
        else:
            progress = None

    elapsed_raw = _finite_nonneg(row.get('elapsed_seconds') if 'elapsed_seconds' in row else row.get('elapsed_s'))
    elapsed_s = round(elapsed_raw, 1) if elapsed_raw is not None else None

    eta_raw = _finite_nonneg(row.get('eta_seconds') if 'eta_seconds' in row else row.get('eta_s'))
    eta_s = round(eta_raw, 1) if eta_raw is not None and eta_raw > 0 else None

    checkpoint_at = _finite_nonneg(row.get('checkpoint_at'))
    if checkpoint_at is not None:
        current_ts = time.time() if now is None else now
        checkpoint_age_s: float | None = round(max(0.0, current_ts - checkpoint_at), 1)
    else:
        cp_age = _finite_nonneg(row.get('checkpoint_age_s'))
        checkpoint_age_s = round(cp_age, 1) if cp_age is not None else None

    error = str(row['error']) if row.get('error') else None
    review_blocked = bool(raw_status == 'failed' and 'SummaryReviewBlocked' in str(error or ''))

    raw_note_id = row.get('note_id')
    if raw_note_id:
        note_id: str | None = str(raw_note_id)
    elif status in ('awaiting_review', 'awaiting_publication', 'completed') and raw_status != 'no_content' and job_id:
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


def _normalize_local_title(row: dict[str, Any]) -> dict[str, Any]:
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


def _normalize_course(row: dict[str, Any], *, default_term: str | None = None) -> dict[str, Any]:
    if not isinstance(row, dict):
        return {}
    fallback_term = _current_term_label() if default_term is None else default_term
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


def _normalize_note(row: dict[str, Any]) -> dict[str, Any]:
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


def _normalize_hardware(sample: dict[str, Any] | None) -> dict[str, Any] | None:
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


def _normalize_attention(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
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


def _canonical_material_ref(item: dict[str, Any]) -> dict[str, Any]:
    """Strip UI-only display fields so references match Materials.generate's stored schema."""
    return {k: item[k] for k in PERSISTED_MATERIAL_KEYS if k in item}


def _normalize_prompts(snap: dict[str, Any]) -> dict[str, Any]:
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


def _denormalize_prompts_to_backend(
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


def _enrich_material_references(refs: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    """Decorate stored PDF references with basename, page count, and SHA-256 status."""
    from windows_app.materials import digest as file_digest
    enriched: dict[str, list[dict[str, Any]]] = {}
    for course, items in (refs or {}).items():
        out_items: list[dict[str, Any]] = []
        for item in (items or []):
            if not isinstance(item, dict):
                continue
            row = dict(item)
            raw_path = str(row.get('path') or '')
            p = Path(raw_path) if raw_path else None
            row['name'] = row.get('name') or (p.name if p else raw_path)
            if p is None or not p.is_file():
                row['status'] = 'missing'
            else:
                try:
                    actual = file_digest(p)
                    row['status'] = 'ok' if (not row.get('digest') or actual == row['digest']) else 'changed'
                except OSError:
                    row['status'] = 'missing'
                if 'pages' not in row:
                    try:
                        from pypdf import PdfReader
                        with open(p, 'rb') as stream:
                            row['pages'] = len(PdfReader(stream).pages)
                    except Exception:
                        row['pages'] = None
            out_items.append(row)
        enriched[str(course)] = out_items
    return enriched


def _normalize_model_catalog(raw: Any) -> list[dict[str, str]]:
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


def _load_raw_ai(ctrl: Any, fallback: dict[str, Any] | None = None) -> dict[str, Any]:
    """Read raw AI config (including stored keys) from the authoritative workspace store when available."""
    work = getattr(ctrl, 'work', None)
    loader = getattr(work, 'load', None)
    if callable(loader):
        try:
            loaded = loader()
            if isinstance(loaded, dict) and isinstance(loaded.get('ai'), dict):
                return loaded['ai']
        except Exception:
            pass
    return fallback if isinstance(fallback, dict) else {}


def _sanitize_ai_public(ai: dict[str, Any] | None) -> dict[str, Any]:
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


def _denormalize_ai_to_backend(ai: dict[str, Any]) -> dict[str, Any]:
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


def _normalize_compare_remote(note_id: str, raw: dict[str, Any] | None) -> dict[str, Any]:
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


def _discover_legacy_accounts(root: Path) -> dict[str, str]:
    """Read legacy QSettings('iCourseNotes', 'LocalAccounts') and Accounts/ dirs without Qt."""
    found: dict[str, str] = {}

    if sys.platform == 'win32':
        try:
            import winreg  # type: ignore
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\iCourseNotes\LocalAccounts') as key:
                idx = 0
                while True:
                    try:
                        name, value, _ = winreg.EnumValue(key, idx)
                        idx += 1
                    except OSError:
                        break
                    if isinstance(name, str) and re.fullmatch(r'[0-9a-f]{32}', name):
                        found[name] = str(value or f'账号 · {name[:6]}')[:60]
        except OSError:
            pass
    elif sys.platform == 'darwin':
        plist = Path.home() / 'Library/Preferences/com.icoursenotes.LocalAccounts.plist'
        if plist.is_file():
            try:
                data = plistlib.loads(plist.read_bytes())
                if isinstance(data, dict):
                    for uid, val in data.items():
                        if isinstance(uid, str) and re.fullmatch(r'[0-9a-f]{32}', uid):
                            found[uid] = str(val or f'账号 · {uid[:6]}')[:60]
            except (OSError, ValueError, plistlib.InvalidFileException):
                pass

    accounts_dir = root / 'Accounts'
    if accounts_dir.is_dir():
        try:
            for entry in accounts_dir.iterdir():
                if entry.is_dir() and re.fullmatch(r'[0-9a-f]{32}', entry.name):
                    found.setdefault(entry.name, f'账号 · {entry.name[:6]}')
        except OSError:
            pass
    return found


class RpcServer:
    """Thread-safe JSON-RPC 2.0 dispatcher wrapping Controller and workspace helpers."""

    def __init__(self, controller_factory: Callable[[Path], Any], workspace: Path, *, max_workers: int = 6):
        cuda_setup.ensure_managed_paths()
        self._controller_factory = controller_factory
        self.workspace = Path(workspace)
        self._controller: Any | None = None
        self._controller_lock = threading.Lock()
        self._materials_lock = threading.Lock()
        self._shutdown_event = threading.Event()
        self._closed = False
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix='icn-rpc')
        self._enrollment_lock = threading.Lock()
        self._enrollment: Any | None = None
        self._pending_otp_secret: str | None = None
        self._state_lock = threading.Lock()
        self._last_ready: list[dict[str, Any]] = []
        self._last_scan: str = ''
        self._last_sync_remote_sha: str | None = None
        self._last_sync_local_sha: str | None = None
        self._handlers: dict[str, Callable[[dict[str, Any]], Any]] = self._build_handlers()

    def controller(self) -> Any:
        with self._controller_lock:
            if self._closed:
                raise ClientError('服务正在关闭。')
            if self._controller is None:
                self._controller = self._controller_factory(self.workspace)
            return self._controller

    def close(self) -> None:
        self._shutdown_event.set()
        self._executor.shutdown(wait=False, cancel_futures=True)
        with self._enrollment_lock:
            self._close_enrollment_locked(clear_secret=True)
        with self._controller_lock:
            self._closed = True
            if self._controller is not None:
                try:
                    self._controller.close()
                finally:
                    self._controller = None

    def _close_enrollment_locked(self, *, clear_secret: bool = True) -> None:
        if clear_secret:
            self._pending_otp_secret = None
        if self._enrollment is not None:
            session = getattr(self._enrollment, 'session', None)
            close = getattr(session, 'close', None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass
            self._enrollment = None

    def _build_handlers(self) -> dict[str, Callable[[dict[str, Any]], Any]]:
        return {
            # Lifecycle
            'rpc.ping': lambda _p: {'pong': True, 'ts': time.time()},
            'rpc.info': lambda _p: {
                'protocol': PROTOCOL_VERSION,
                'workspace': str(self.workspace),
                'platform': sys.platform,
                'python': sys.version.split()[0],
                'pid': os.getpid(),
            },
            'rpc.shutdown': self._handle_shutdown,

            # Status & Telemetry
            'status.get': self._handle_status,
            'hardware.sample': lambda _p: _normalize_hardware(self.controller().hardware_sample()),
            'attention.list': lambda _p: _normalize_attention(self.controller().attention()),
            'attention.acknowledge': lambda p: self.controller().acknowledge_attention(list(p.get('ids') or [])),

            # Notes & Reader
            'notes.list': lambda _p: [_normalize_note(n) for n in (self.controller().list_notes() or [])],
            'notes.read': lambda p: _normalize_note(self.controller().read_note(str(p['note_id']))),
            'notes.display': lambda p: _normalize_note(self.controller().display_note(str(p['note_id']))),
            'notes.related_corpus': self._handle_notes_related_corpus,
            'notes.search': self._handle_notes_search,
            'notes.approve': lambda p: self.controller().approve(str(p['note_id']), p.get('version')),
            'notes.approve_many': lambda p: self.controller().approve_many(dict(p.get('versions') or {})),
            'notes.reprocess': lambda p: self.controller().reprocess(
                str(p['note_id']), str(p['stage']), p.get('version')
            ),
            'notes.export_payload': self._handle_export_payload,
            'notes.plan_export_paths': self._handle_plan_export_paths,
            'notes.export_markdown': self._handle_export_markdown,
            'notes.export_markdown_batch': self._handle_export_markdown_batch,
            'notes.merge_pdf': self._handle_merge_pdf,

            # Annotations
            'annotations.list': lambda _p: self.controller().list_annotations(),
            'annotations.for_note': lambda p: self.controller().annotations_for_note(
                str(p['note_id']), p.get('note')
            ),
            'annotations.upsert': self._handle_annotation_upsert,
            'annotations.delete': self._handle_annotation_delete,
            'annotations.export_markdown': self._handle_export_annotations_markdown,

            # Recognition & Queue
            'courses.list': self._handle_courses_list,
            'queue.scan': self._handle_scan,
            'queue.enqueue': self._handle_enqueue,
            'queue.enqueue_file': self._handle_enqueue_file,
            'queue.pause': self._handle_pause,
            'queue.resume': self._handle_resume,

            # Sync & Publication
            'sync.notes': self._handle_sync_notes,
            'sync.compare_remote': lambda p: _normalize_compare_remote(
                str(p['note_id']), self.controller().compare_remote(str(p['note_id']))
            ),
            'sync.keep_remote': self._handle_keep_remote,
            'sync.publish': self._handle_publish,
            'sync.publish_many': self._handle_publish_many,
            'sync.local_titles': self._handle_local_titles,
            'sync.save_local_title': lambda p: self.controller().save_local_title(
                str(p['sub_id']), str(p.get('topic', ''))
            ),

            # Course Materials
            'materials.references': self._handle_materials_references,
            'materials.add': self._handle_materials_add,
            'materials.save': self._handle_materials_save,
            'materials.generate': self._handle_materials_generate,
            'materials.restore': self._handle_materials_restore,

            # Settings, AI & Prompts
            'settings.get': self._handle_settings_get,
            'settings.save': self._handle_settings_save,
            'settings.import_project': self._handle_settings_import_project,
            'settings.update_cloud': lambda p: self.controller().update_cloud(str(p['repo']), str(p.get('ids', ''))),
            'ai.list_models': self._handle_ai_list_models,
            'prompts.get': lambda _p: _normalize_prompts(self.controller().summary_prompts()),
            'prompts.save': self._handle_prompts_save,
            'env.prepare_model': self._handle_prepare_model,
            'env.install_cuda': self._handle_install_cuda,
            'env.install_ffmpeg': self._handle_install_ffmpeg,
            'env.progress': lambda _p: cuda_setup.read_env_progress(),
            'env.doctor': self._handle_env_doctor,

            # Read-only MCP agent integration (does not acquire controller lock)
            'mcp.status': lambda _p: mcp_config.mcp_status_payload(self.workspace),
            'mcp.install': lambda p: mcp_config.install_mcp(self.workspace, p.get('agent')),
            'mcp.uninstall': lambda p: mcp_config.uninstall_mcp(self.workspace, p.get('agent')),

            # Profile, UI preferences, Reader state, Accounts
            'profile.github': lambda _p: _github_profile(),
            'ui.get_preferences': self._handle_get_preferences,
            'ui.save_preferences': self._handle_save_preferences,
            'ui.get_reader_state': self._handle_get_reader_state,
            'ui.save_reader_state': self._handle_save_reader_state,
            'accounts.list': self._handle_accounts_list,
            'accounts.create': self._handle_accounts_create,

            # Campus TOTP Enrollment (maps to scripts.mac_otp_enrollment.Enrollment.step)
            'enrollment.start': self._handle_enrollment_start,
            'enrollment.step': self._handle_enrollment_step,
            'enrollment.cancel': self._handle_enrollment_cancel,
        }

    # --- Handlers ---

    def _handle_shutdown(self, _params: dict[str, Any]) -> dict[str, Any]:
        self._shutdown_event.set()
        return {'ok': True}

    def _normalize_queue_status(self, raw: Any) -> dict[str, Any]:
        ctrl = self.controller()
        payload = raw if isinstance(raw, dict) else {}
        now = time.time()
        jobs = [_normalize_job(j, now=now) for j in (payload.get('jobs') or []) if isinstance(j, dict)]
        running = bool(payload.get('running')) or any(j['status'] == 'running' for j in jobs)
        paused = bool(payload.get('paused'))
        with self._state_lock:
            cached_ready = list(self._last_ready)
            cached_scan = self._last_scan
            cached_local_sha = self._last_sync_local_sha
            cached_remote_sha = self._last_sync_remote_sha
        if 'ready' in payload and isinstance(payload.get('ready'), list):
            ready = [_normalize_ready_lecture(r) for r in payload['ready'] if isinstance(r, dict)]
        else:
            ready = cached_ready
        local_meta_sha, synced_at = _read_local_sync_meta(ctrl)
        raw_local_sha = payload.get('sync_local_sha')
        raw_remote_sha = payload.get('sync_remote_sha')
        local_sha = (
            (raw_local_sha.strip() if isinstance(raw_local_sha, str) and raw_local_sha.strip() else None)
            or local_meta_sha
            or cached_local_sha
        )
        remote_sha = (
            (raw_remote_sha.strip() if isinstance(raw_remote_sha, str) and raw_remote_sha.strip() else None)
            or cached_remote_sha
        )
        if local_sha and remote_sha:
            sync_state = 'up_to_date' if local_sha == remote_sha else 'outdated'
        else:
            sync_state = 'unknown'
        return {
            'jobs': jobs,
            'running': running,
            'busy': bool(payload.get('busy')) or running,
            'paused': paused,
            'pausing': bool(running and paused),
            'active_job': str(payload['active_job']) if payload.get('active_job') is not None else None,
            'active_jobs': [str(x) for x in (payload.get('active_jobs') or [])],
            'ready': ready,
            'last_scan': str(payload.get('last_scan') or cached_scan or ''),
            'sync_state': sync_state,
            'sync_local_sha': local_sha,
            'sync_remote_sha': remote_sha,
            'sync_synced_at': synced_at,
        }

    def _handle_status(self, _params: dict[str, Any]) -> dict[str, Any]:
        return self._normalize_queue_status(self.controller().status())

    def _handle_courses_list(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        rows = self.controller().courses(params.get('campus')) or []
        default_term = _current_term_label()
        return [_normalize_course(r, default_term=default_term) for r in rows if isinstance(r, dict)]

    def _handle_local_titles(self, _params: dict[str, Any]) -> list[dict[str, Any]]:
        rows = self.controller().local_title_candidates() or []
        return [_normalize_local_title(r) for r in rows if isinstance(r, dict)]

    def _handle_sync_notes(self, params: dict[str, Any]) -> Any:
        try:
            result = self.controller().sync_notes(
                share_titles=bool(params.get('share_titles', False)),
                update_shared_titles=bool(params.get('update_shared_titles', False)),
            )
        except Exception:
            with self._state_lock:
                self._last_sync_remote_sha = None
            raise
        if isinstance(result, dict):
            notes_res = result.get('notes')
            notes_ok = (notes_res.get('ok') is True) if isinstance(notes_res, dict) else bool(result.get('ok', True))
            rev = result.get('revision') or (notes_res.get('revision') if isinstance(notes_res, dict) else None)
            with self._state_lock:
                if notes_ok and isinstance(rev, str) and rev.strip():
                    clean_rev = rev.strip()
                    self._last_sync_local_sha = clean_rev
                    self._last_sync_remote_sha = clean_rev
                elif not notes_ok:
                    self._last_sync_remote_sha = None
        return result

    def _handle_keep_remote(self, params: dict[str, Any]) -> Any:
        result = self.controller().keep_remote(
            str(params['note_id']),
            remote_sha256=str(params['remote_sha256']),
        )
        with self._state_lock:
            self._last_sync_remote_sha = None
        return result

    def _handle_publish(self, params: dict[str, Any]) -> Any:
        dry_run = bool(params.get('dry_run', False))
        result = self.controller().publish(
            str(params['note_id']),
            overwrite_sha256=params.get('overwrite_sha256'),
            expected_sha256=params.get('expected_sha256'),
            email=False,
            dry_run=dry_run,
        )
        if not dry_run and isinstance(result, dict) and result.get('status') == 'published':
            with self._state_lock:
                self._last_sync_remote_sha = None
        return result

    def _handle_publish_many(self, params: dict[str, Any]) -> Any:
        dry_run = bool(params.get('dry_run', False))
        result = self.controller().publish_many(
            list(params.get('requests') or []),
            email=False,
            dry_run=dry_run,
        )
        if not dry_run and isinstance(result, dict):
            rows = result.get('results') or []
            if any(isinstance(r, dict) and r.get('status') == 'published' for r in rows):
                with self._state_lock:
                    self._last_sync_remote_sha = None
        return result

    def _handle_scan(self, params: dict[str, Any]) -> dict[str, Any]:
        rows = self.controller().scan(params.get('course_ids')) or []
        normalized = [_normalize_ready_lecture(r) for r in rows if isinstance(r, dict)]
        scan_time = time.strftime('%H:%M:%S')
        with self._state_lock:
            self._last_ready = list(normalized)
            self._last_scan = scan_time
        return {'found': list(normalized), 'last_scan': scan_time}

    def _handle_enqueue(self, params: dict[str, Any]) -> Any:
        lecture_ids = list(params.get('lecture_ids') or [])
        plans = params.get('plans')
        result = self.controller().enqueue(lecture_ids, plans=plans)
        chosen = {str(x) for x in lecture_ids}
        with self._state_lock:
            self._last_ready = [r for r in self._last_ready if str(r.get('id')) not in chosen]
        if isinstance(result, dict) and 'jobs' in result:
            return self._normalize_queue_status(result)
        return result

    def _handle_enqueue_file(self, params: dict[str, Any]) -> Any:
        result = self.controller().enqueue_file(
            str(params['path']),
            params.get('title', ''),
            params.get('course_title', ''),
        )
        if isinstance(result, dict) and 'jobs' in result:
            return self._normalize_queue_status(result)
        return result

    def _handle_pause(self, _params: dict[str, Any]) -> Any:
        result = self.controller().pause()
        if isinstance(result, dict) and 'jobs' in result:
            return self._normalize_queue_status(result)
        return result

    def _handle_resume(self, params: dict[str, Any]) -> Any:
        result = self.controller().resume(params.get('confirmed_review_ids') or ())
        if isinstance(result, dict) and 'jobs' in result:
            return self._normalize_queue_status(result)
        return result

    def _handle_notes_search(self, params: dict[str, Any]) -> dict[str, Any]:
        query = str(params.get('query') or '')
        items = params.get('items')
        ctrl = self.controller()
        if items is None:
            items = ctrl.list_notes()
        raw = note_features.search_notes(ctrl, items, query)
        if isinstance(raw, tuple) and len(raw) == 2:
            found, omitted = raw
            return {'ids': [row[0] for row in found], 'matches': found, 'unreadable': omitted}
        if isinstance(raw, dict):
            return raw
        return {'ids': [], 'matches': [], 'unreadable': 0}

    def _handle_plan_export_paths(self, params: dict[str, Any]) -> dict[str, Any]:
        directory = Path(str(params['directory']))
        notes = list(params.get('notes') or [])
        suffix = str(params.get('suffix') or '.pdf')
        if not suffix.startswith('.'):
            suffix = '.' + suffix
        used: set[str] = set()
        paths = [
            str(note_features.unique_path(directory, dict(note or {}), suffix, used))
            for note in notes
        ]
        return {'paths': paths}

    def _handle_export_markdown(self, params: dict[str, Any]) -> dict[str, Any]:
        self.controller().export_markdown(
            str(params['note_id']),
            str(params['path']),
            include_annotations=bool(params.get('include_annotations', True)),
            handouts=bool(params.get('handouts', True)),
            images=bool(params.get('images', True)),
            transcript=bool(params.get('transcript', False)),
        )
        return {'ok': True, 'path': str(params['path'])}

    def _handle_export_markdown_batch(self, params: dict[str, Any]) -> dict[str, Any]:
        note_ids = list(params.get('note_ids') or [])
        out_dir = Path(str(params['directory']))
        exported = note_features.export_markdown_batch(
            self.controller(),
            note_ids,
            out_dir,
            include_annotations=bool(params.get('include_annotations', True)),
            handouts=bool(params.get('handouts', True)),
            images=bool(params.get('images', True)),
            transcript=bool(params.get('transcript', False)),
        )
        return {'ok': True, 'count': len(exported), 'paths': exported}

    def _handle_export_payload(self, params: dict[str, Any]) -> dict[str, Any]:
        note_id = str(params['note_id'])
        handouts = bool(params.get('handouts', True))
        images = bool(params.get('images', True))
        transcript = bool(params.get('transcript', False))
        include_annotations = bool(params.get('include_annotations', True))
        ctrl = self.controller()
        note = dict(note_features.export_payload(ctrl, note_id, handouts=handouts, images=images, transcript=transcript))
        if isinstance(note.get('figures'), list):
            note['figures'] = {'figures': note['figures']}
        elif 'figures' not in note and not images:
            note['figures'] = {'figures': []}
        anns = ctrl.annotations_for_note(note_id, note) if include_annotations else []
        stem = f"{note.get('course_title', 'note')}-{note.get('lecture_date') or note.get('date') or ''}-{note.get('title', note_id)}"
        safe_stem = re.sub(r'[\\/:*?"<>|]+', '_', stem).strip(' _') or note_id
        return {
            'note': note,
            'annotations': anns if isinstance(anns, list) else [],
            'stem': safe_stem,
        }

    def _handle_merge_pdf(self, params: dict[str, Any]) -> dict[str, Any]:
        raw_items = list(params.get('items') or [])
        entries: list[tuple[dict[str, Any], str]] = []
        for item in raw_items:
            if isinstance(item, dict) and 'path' in item:
                entries.append((dict(item.get('note') or {}), str(item['path'])))
            elif isinstance(item, (list, tuple)) and len(item) == 2:
                entries.append((dict(item[0] or {}), str(item[1])))
            else:
                raise _RpcError(INVALID_PARAMS, 'merge_pdf items 格式无效。')
        output = str(params['output_path'])
        Path(output).parent.mkdir(parents=True, exist_ok=True)
        note_features.merge_pdf(entries, output)
        return {'ok': True, 'path': output}

    def _handle_notes_related_corpus(self, params: dict[str, Any]) -> Any:
        ctrl = self.controller()
        raw_catalog = params.get('catalog')
        if raw_catalog is None:
            raw_catalog = ctrl.list_notes() or []
        elif not isinstance(raw_catalog, list):
            raise _RpcError(INVALID_PARAMS, 'catalog 必须为列表。')
        catalog: list[dict[str, Any]] = []
        for entry in raw_catalog:
            if not isinstance(entry, dict):
                continue
            row = dict(entry)
            if not row.get('date') and row.get('lecture_date'):
                row['date'] = row['lecture_date']
            if not row.get('term_label') and row.get('term'):
                row['term_label'] = row['term']
            catalog.append(row)
        return ctrl.related_corpus(catalog)

    def _handle_annotation_upsert(self, params: dict[str, Any]) -> Any:
        payload = params['payload'] if 'payload' in params else params
        if not isinstance(payload, dict):
            raise _RpcError(INVALID_PARAMS, 'annotation payload 必须为对象。')
        try:
            return self.controller().upsert_annotation(dict(payload))
        except ValueError as err:
            raise _RpcError(INVALID_PARAMS, str(err)) from None

    def _handle_annotation_delete(self, params: dict[str, Any]) -> Any:
        try:
            return self.controller().delete_annotation(str(params['id']))
        except ValueError as err:
            raise _RpcError(INVALID_PARAMS, str(err)) from None

    def _handle_export_annotations_markdown(self, params: dict[str, Any]) -> dict[str, Any]:
        path = str(params['path'])
        items = params.get('items')
        if items is not None and not isinstance(items, list):
            raise _RpcError(INVALID_PARAMS, 'items 必须为列表。')
        title = str(params.get('title') or '课程标记与疑点汇总')
        self.controller().export_annotations_markdown(path, items=items, title=title)
        return {'ok': True, 'path': path}

    def _handle_materials_references(self, _params: dict[str, Any]) -> Any:
        with self._materials_lock:
            return _enrich_material_references(self.controller().materials.references())

    def _handle_materials_add(self, params: dict[str, Any]) -> dict[str, Any]:
        from windows_app.materials import reference as build_reference
        course = str(params['course'])
        path = str(params['path'])
        ref = build_reference(path)
        with self._materials_lock:
            ctrl = self.controller()
            refs = ctrl.materials.references()
            existing = list(refs.get(course) or [])
            if any(item.get('digest') == ref['digest'] for item in existing if isinstance(item, dict)):
                return {'ok': True, 'references': _enrich_material_references(refs), 'added': False}
            existing.append(ref)
            ctrl.materials.save(course, existing)
            return {'ok': True, 'references': _enrich_material_references(ctrl.materials.references()), 'added': True}

    def _handle_materials_save(self, params: dict[str, Any]) -> dict[str, Any]:
        course = str(params['course'])
        files = [
            _canonical_material_ref(item)
            for item in (params.get('files') or [])
            if isinstance(item, dict)
        ]
        with self._materials_lock:
            ctrl = self.controller()
            ctrl.materials.save(course, files)
            return {'ok': True, 'references': _enrich_material_references(ctrl.materials.references())}

    def _handle_materials_generate(self, params: dict[str, Any]) -> dict[str, Any]:
        from src.ai.handouts import InvalidHandout
        note_id = str(params['note_id'])
        plan = dict(params['plan'])
        if isinstance(plan.get('file'), dict):
            plan['file'] = _canonical_material_ref(plan['file'])
        ctrl = self.controller()
        # Do not hold `_materials_lock` across multi-minute PDF rendering and LLM calls;
        # `Materials.generate` verifies base note identity before saving atomically.
        try:
            ctrl.materials.generate(ctrl, note_id, plan)
        except InvalidHandout as err:
            raise _RpcError(APP_ERROR, str(err), {'error_type': 'InvalidHandout'}) from None
        return {'ok': True, 'note': _normalize_note(ctrl.display_note(note_id))}

    def _handle_prompts_save(self, params: dict[str, Any]) -> dict[str, Any]:
        payload = dict(params.get('payload') or {})
        ctrl = self.controller()
        existing_ci: dict[str, Any] | None = None
        try:
            current = ctrl.summary_prompts()
            if isinstance(current, dict) and isinstance(current.get('course_instructions'), dict):
                existing_ci = current['course_instructions']
        except Exception:
            existing_ci = None
        backend_payload = _denormalize_prompts_to_backend(payload, existing_course_instructions=existing_ci)
        try:
            saved = ctrl.save_summary_prompts(backend_payload)
        except ValueError as err:
            raise _RpcError(INVALID_PARAMS, str(err), {'error_type': 'ValueError'}) from None
        return _normalize_prompts(saved)

    def _handle_materials_restore(self, params: dict[str, Any]) -> dict[str, Any]:
        note_id = str(params['note_id'])
        with self._materials_lock:
            ctrl = self.controller()
            ctrl.materials.restore(note_id)
            return {'ok': True, 'note': _normalize_note(ctrl.display_note(note_id))}

    def _handle_ai_list_models(self, params: dict[str, Any]) -> list[dict[str, str]]:
        raw_service = dict(params.get('service') or {})
        clean_service = {k: v for k, v in raw_service.items() if k not in ('has_key', 'max_tokens')}
        if 'maxTokens' not in clean_service and 'max_tokens' in raw_service:
            clean_service['maxTokens'] = int(raw_service['max_tokens'])
        raw = self.controller().list_models(clean_service)
        return _normalize_model_catalog(raw)

    def _enrich_settings_snapshot(
        self,
        ctrl: Any,
        status: dict[str, Any],
        current: dict[str, Any] | None = None,
        *,
        cuda_env: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        out = dict(status or {})
        if current is None:
            work = getattr(ctrl, 'work', None)
            loader = getattr(work, 'load', None)
            if callable(loader):
                try:
                    loaded = loader()
                    if isinstance(loaded, dict):
                        current = loaded
                except Exception:
                    current = None
        if isinstance(current, dict):
            out.setdefault('local_course_mode', current.get('local_course_mode', 'follow'))
            out.setdefault('workspace_mode', resolve_workspace_mode(current))
            repo = out.get('repository')
            if 'cloud_courses' not in out:
                out['cloud_courses'] = (current.get('cloud_courses') or {}).get(repo, '')
        out['ai'] = _sanitize_ai_public(_load_raw_ai(ctrl, out.get('ai')))
        out['cuda_env'] = cuda_env if cuda_env is not None else cuda_setup.cuda_status(check_gpu=True)
        out['ffmpeg_path'] = shutil.which('ffmpeg') or ''
        out['local_cli_agents'] = _detect_local_cli_agents()
        return out

    def _handle_settings_get(self, _params: dict[str, Any]) -> dict[str, Any]:
        ctrl = self.controller()
        return self._enrich_settings_snapshot(ctrl, dict(ctrl.settings() or {}))

    def _handle_settings_import_project(self, params: dict[str, Any]) -> dict[str, Any]:
        ctrl = self.controller()
        result = ctrl.import_project(str(params['path']))
        with self._state_lock:
            self._last_ready = []
        if isinstance(result, dict):
            return self._enrich_settings_snapshot(ctrl, result)
        return {'ok': True}

    def _handle_settings_save(self, params: dict[str, Any]) -> dict[str, Any]:
        payload = dict(params.get('payload') or {})
        if isinstance(payload.get('ai_profiles'), dict):
            payload['ai_profiles'] = _denormalize_ai_to_backend(payload['ai_profiles'])
        ctrl = self.controller()
        result = ctrl.save_settings(payload)
        with self._state_lock:
            self._last_ready = []
        if isinstance(result, dict):
            out = dict(result)
            if 'ai' in out:
                out['ai'] = _sanitize_ai_public(_load_raw_ai(ctrl, out.get('ai')))
            return out
        return {'ok': True}

    def _handle_prepare_model(self, params: dict[str, Any]) -> Any:
        mirror = str(params.get('mirror') or 'official')
        if mirror not in ('cn', 'official'):
            raise _RpcError(INVALID_PARAMS, '不支持的镜像源选项。')
        fn = self.controller().prepare_model
        try:
            sig = inspect.signature(fn)
            accepts_mirror = (
                'mirror' in sig.parameters
                or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
            )
        except (TypeError, ValueError):
            accepts_mirror = False
        if accepts_mirror:
            return fn(mirror=mirror)
        return fn()

    def _handle_install_cuda(self, params: dict[str, Any]) -> dict[str, Any]:
        mirror = str(params.get('mirror') or 'cn')
        repair = bool(params.get('repair', False))
        ctrl = self.controller()
        has_active = getattr(ctrl, 'has_active_jobs', None)
        if callable(has_active) and has_active():
            raise ClientError('请等当前识别任务完成或暂停后再安装 CUDA 依赖。')
        return cuda_setup.install_cuda(mirror=mirror, repair=repair)

    def _handle_install_ffmpeg(self, params: dict[str, Any]) -> dict[str, Any]:
        mirror = str(params.get('mirror') or 'cn')
        return cuda_setup.install_ffmpeg(mirror=mirror)

    def _handle_env_doctor(self, _params: dict[str, Any]) -> dict[str, Any]:
        from windows_app.settings import diagnostic
        cuda_setup.ensure_managed_paths()
        ctrl = self.controller()
        current = ctrl.work.load()
        ws_mode = resolve_workspace_mode(current)
        # Probe torch/CUDA/qwen_asr exclusively in a fresh subprocess so the
        # long-lived RPC process never loads cuda-site DLLs or caches stale modules.
        cuda_env = cuda_setup.cuda_status(check_gpu=True)
        try:
            sig = inspect.signature(diagnostic)
            accepts_ws = 'workspace_mode' in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            )
        except (TypeError, ValueError):
            accepts_ws = False
        diag_kwargs: dict[str, Any] = {'check_gpu': False, 'ai': current.get('ai')}
        if accepts_ws:
            diag_kwargs['workspace_mode'] = ws_mode
        status = dict(diagnostic(current.get('values', {}), **diag_kwargs) or {})
        status.setdefault('workspace_mode', ws_mode)
        missing = list(status.get('missing') or [])
        rec_missing = list(status.get('recognition_missing') or [])

        if cuda_env.get('gpu_available'):
            status['gpu'] = cuda_env.get('gpu_name')
            missing = [m for m in missing if m != 'cuda']
            rec_missing = [m for m in rec_missing if m != 'cuda']
        else:
            status['gpu'] = None
            if 'cuda' not in missing:
                missing.append('cuda')
            if 'cuda' not in rec_missing:
                rec_missing.append('cuda')

        if cuda_env.get('deps_installed'):
            missing = [m for m in missing if m != 'qwen_asr']
            rec_missing = [m for m in rec_missing if m != 'qwen_asr']
        else:
            if 'qwen_asr' not in missing:
                missing.append('qwen_asr')
            if 'qwen_asr' not in rec_missing:
                rec_missing.append('qwen_asr')

        status['missing'] = missing
        status['recognition_missing'] = rec_missing
        return self._enrich_settings_snapshot(ctrl, status, current=current, cuda_env=cuda_env)

    def _prefs_path(self) -> Path:
        return self.workspace / 'ui-preferences.json'

    def _reader_state_path(self) -> Path:
        return self.workspace / 'reader-state.json'

    def _accounts_path(self) -> Path:
        return default_workspace() / 'accounts.json'

    def _handle_get_preferences(self, _params: dict[str, Any]) -> dict[str, Any]:
        with self._state_lock:
            saved = _read_json(self._prefs_path(), {})
            merged = dict(DEFAULT_UI_PREFERENCES)
            if isinstance(saved, dict):
                merged.update(saved)
            return merged

    def _handle_save_preferences(self, params: dict[str, Any]) -> dict[str, Any]:
        updates = params['preferences'] if 'preferences' in params else params
        if not isinstance(updates, dict):
            raise _RpcError(INVALID_PARAMS, 'preferences 必须为对象。')
        with self._state_lock:
            current = dict(DEFAULT_UI_PREFERENCES)
            saved = _read_json(self._prefs_path(), {})
            if isinstance(saved, dict):
                current.update(saved)
            allowed = set(DEFAULT_UI_PREFERENCES.keys())
            for key, value in updates.items():
                if key in allowed:
                    current[key] = value
            _atomic_write_json(self._prefs_path(), current)
            return current

    def _handle_get_reader_state(self, _params: dict[str, Any]) -> dict[str, Any]:
        with self._state_lock:
            saved = _read_json(self._reader_state_path(), {})
            state = dict(DEFAULT_READER_STATE)
            if isinstance(saved, dict):
                state.update(saved)
            return state

    def _handle_save_reader_state(self, params: dict[str, Any]) -> dict[str, Any]:
        updates = params['state'] if 'state' in params else params
        if not isinstance(updates, dict):
            raise _RpcError(INVALID_PARAMS, 'state 必须为对象。')
        with self._state_lock:
            current = dict(DEFAULT_READER_STATE)
            saved = _read_json(self._reader_state_path(), {})
            if isinstance(saved, dict):
                current.update(saved)
            if 'last_note' in updates and isinstance(updates['last_note'], str):
                current['last_note'] = updates['last_note'][:256]
            if 'setup_seen' in updates:
                current['setup_seen'] = bool(updates['setup_seen'])
            if isinstance(updates.get('positions'), dict):
                positions = dict(current.get('positions') or {})
                for k, v in updates['positions'].items():
                    if isinstance(k, str) and len(positions) < MAX_STATE_ENTRIES:
                        positions[k[:256]] = v
                current['positions'] = positions
            if isinstance(updates.get('course_order'), dict):
                order = dict(current.get('course_order') or {})
                for k, v in updates['course_order'].items():
                    if isinstance(k, str) and isinstance(v, list) and len(order) < MAX_STATE_ENTRIES:
                        order[k[:128]] = [str(x)[:128] for x in v[:200]]
                current['course_order'] = order
            _atomic_write_json(self._reader_state_path(), current)
            return current

    def _handle_accounts_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        root = default_workspace()
        with self._state_lock:
            raw = _read_json(self._accounts_path(), {})
            if not isinstance(raw, dict):
                raw = {}
            legacy = _discover_legacy_accounts(root)
            migrated = False
            for uid, name in legacy.items():
                if uid not in raw:
                    raw[uid] = name
                    migrated = True
            if migrated:
                _atomic_write_json(self._accounts_path(), raw)
        items = [{'id': 'default', 'name': '默认账号', 'path': str(root)}]
        for uid, name in raw.items():
            if isinstance(uid, str) and re.fullmatch(r'[0-9a-f]{32}', uid):
                items.append({'id': uid, 'name': str(name)[:60], 'path': str(root / 'Accounts' / uid)})
        return {'accounts': items, 'current': str(self.workspace), 'legacy_migrated': migrated}

    def _handle_accounts_create(self, params: dict[str, Any]) -> dict[str, Any]:
        name = str(params.get('name') or '').strip()[:60]
        if not name:
            raise _RpcError(INVALID_PARAMS, '请输入账号显示名称。')
        uid = uuid4().hex
        root = default_workspace()
        path = root / 'Accounts' / uid
        with self._state_lock:
            raw = _read_json(self._accounts_path(), {})
            if not isinstance(raw, dict):
                raw = {}
            raw[uid] = name
            _atomic_write_json(self._accounts_path(), raw)
        return {'id': uid, 'name': name, 'path': str(path)}

    def _handle_enrollment_start(self, params: dict[str, Any]) -> dict[str, Any]:
        from scripts.mac_otp_enrollment import Enrollment, EnrollmentError
        stuid = str(params.get('stuid') or '').strip()
        password = str(params.get('password') or '')
        if not stuid or not password:
            raise _RpcError(INVALID_PARAMS, '请填写学号和密码。')
        with self._enrollment_lock:
            self._close_enrollment_locked()
            self._enrollment = Enrollment()
            try:
                result = self._enrollment.step('login', {'student': stuid, 'password': password})
            except EnrollmentError as err:
                raise _RpcError(APP_ERROR, str(err), {'error_type': 'EnrollmentError'}) from None
            return dict(result) if isinstance(result, dict) else {'stage': 'unknown'}

    def _handle_enrollment_step(self, params: dict[str, Any]) -> dict[str, Any]:
        action = str(params.get('action') or '').strip()
        value = params.get('value', '')
        with self._enrollment_lock:
            if self._pending_otp_secret and action in ('bind', 'save'):
                secret = self._pending_otp_secret
                self.controller().save_settings({'UIS_OTP_SECRET': secret})
                with self._state_lock:
                    self._last_ready = []
                self._close_enrollment_locked(clear_secret=True)
                return {'stage': 'done', 'bound': True}
            if self._enrollment is None:
                raise _RpcError(APP_ERROR, '绑定流程尚未开始。')
            try:
                result = self._enrollment.step(action, value)
            except Exception as err:
                if type(err).__name__ == 'EnrollmentError' and type(err).__module__ == 'scripts.mac_otp_enrollment':
                    raise _RpcError(APP_ERROR, str(err), {'error_type': 'EnrollmentError'}) from None
                raise
            if not isinstance(result, dict):
                return {'stage': 'unknown'}
            secret = result.get('secret')
            if secret:
                self._pending_otp_secret = str(secret)
                self.controller().save_settings({'UIS_OTP_SECRET': self._pending_otp_secret})
                with self._state_lock:
                    self._last_ready = []
                self._close_enrollment_locked(clear_secret=True)
                # Never send raw OTP secret back over IPC once persisted.
                sanitized = {k: v for k, v in result.items() if k != 'secret'}
                sanitized['stage'] = 'done'
                sanitized['bound'] = True
                return sanitized
            return result

    def _handle_enrollment_cancel(self, _params: dict[str, Any]) -> dict[str, Any]:
        with self._enrollment_lock:
            self._close_enrollment_locked()
        return {'ok': True}

    # --- Dispatch ---

    def dispatch(self, request: Any) -> dict[str, Any] | None:
        if not isinstance(request, dict) or request.get('jsonrpc') != '2.0':
            return _error_response(None, INVALID_REQUEST, '无效的 JSON-RPC 2.0 请求。')
        req_id = request.get('id')
        is_notification = 'id' not in request
        method = request.get('method')
        if not isinstance(method, str) or not method:
            return None if is_notification else _error_response(req_id, INVALID_REQUEST, '缺少 method 字段。')
        handler = self._handlers.get(method)
        if handler is None:
            return None if is_notification else _error_response(req_id, METHOD_NOT_FOUND, f'未知方法: {method}')
        try:
            params = _params_dict(request.get('params'))
            result = handler(params)
            if is_notification:
                return None
            return {'jsonrpc': '2.0', 'id': req_id, 'result': result}
        except _RpcError as err:
            if is_notification:
                return None
            return _error_response(req_id, err.code, err.message, err.data)
        except ClientError as err:
            if is_notification:
                return None
            text = str(err)
            code = REVIEW_BLOCKED if 'SummaryReviewBlocked' in text else APP_ERROR
            return _error_response(req_id, code, text, {'error_type': type(err).__name__})
        except KeyError:
            if is_notification:
                return None
            return _error_response(req_id, INVALID_PARAMS, '缺少必要参数。')
        except Exception as err:
            # Never leak internal exception bodies, secrets, or URLs.
            if is_notification:
                return None
            return _error_response(
                req_id,
                APP_ERROR,
                '后端处理失败，请查看运行日志或重试。',
                {'error_type': type(err).__name__},
            )

    def serve(self, inp: TextIO, out: TextIO) -> None:
        write_lock = threading.Lock()
        futures = []

        def emit(payload: dict[str, Any]) -> None:
            line = json.dumps(payload, ensure_ascii=False, separators=(',', ':')) + '\n'
            with write_lock:
                out.write(line)
                out.flush()

        def handle_line(raw_line: str) -> None:
            try:
                request = json.loads(raw_line)
            except ValueError:
                emit(_error_response(None, PARSE_ERROR, 'JSON 解析失败。'))
                return
            response = self.dispatch(request)
            if response is not None:
                emit(response)

        try:
            for raw in inp:
                if self._shutdown_event.is_set():
                    break
                line = raw.strip()
                if not line:
                    continue
                try:
                    preview = json.loads(line)
                    if isinstance(preview, dict) and preview.get('method') == 'rpc.shutdown':
                        response = self.dispatch(preview)
                        if response is not None:
                            emit(response)
                        break
                except ValueError:
                    emit(_error_response(None, PARSE_ERROR, 'JSON 解析失败。'))
                    continue
                futures.append(self._executor.submit(handle_line, line))
                futures = [f for f in futures if not f.done()]
        finally:
            if futures:
                wait_futures(futures, timeout=5)
            self.close()


def _detect_local_cli_agents() -> dict[str, dict[str, Any]]:
    from src.ai.agy_provider import find_agy_executable
    from src.ai.cli_provider import executable as find_cli_executable

    results: dict[str, dict[str, Any]] = {}
    try:
        agy_path = find_agy_executable()
        results['antigravity'] = {
            'available': bool(agy_path),
            'path': str(agy_path) if agy_path else '',
            'label': 'Antigravity',
        }
    except Exception:
        results['antigravity'] = {'available': False, 'path': '', 'label': 'Antigravity'}

    for kind, label in (('claude', 'Claude Code'), ('codex', 'Codex')):
        try:
            exe = find_cli_executable(kind)
            results[kind] = {'available': bool(exe), 'path': str(exe) if exe else '', 'label': label}
        except Exception:
            results[kind] = {'available': False, 'path': '', 'label': label}
    return results


def _error_response(req_id: Any, code: int, message: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
    error: dict[str, Any] = {'code': code, 'message': message}
    if data:
        error['data'] = data
    return {'jsonrpc': '2.0', 'id': req_id, 'error': error}


def _default_controller_factory(workspace: Path) -> Any:
    from windows_app.controller import Controller
    return Controller(workspace)


def _redirect_native_stdout_to_stderr() -> TextIO:
    """Duplicate OS fd 1 for JSON-RPC and point native fd 1 to stderr (fd 2)."""
    proto_fd = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    return os.fdopen(proto_fd, 'w', encoding='utf-8', buffering=1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='iCourseNotes JSON-RPC 2.0 stdio bridge')
    parser.add_argument('--workspace', type=Path, default=default_workspace())
    args = parser.parse_args(argv)

    if hasattr(sys.stdin, 'reconfigure'):
        sys.stdin.reconfigure(encoding='utf-8')
    if hasattr(sys.stderr, 'reconfigure'):
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')

    protocol_out = _redirect_native_stdout_to_stderr()

    workspace = args.workspace.resolve()
    if workspace.parent.name == 'Accounts' and re.fullmatch(r'[0-9a-f]{32}', workspace.name):
        os.environ['ICOURSE_SUMMARY_PROMPTS_FILE'] = str(workspace / 'summary-prompts.json')

    server = RpcServer(_default_controller_factory, workspace)
    try:
        server.serve(sys.stdin, protocol_out)
    except KeyboardInterrupt:
        server.close()
    finally:
        try:
            protocol_out.close()
        except OSError:
            pass
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

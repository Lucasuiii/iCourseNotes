"""Read-only Model Context Protocol (MCP) stdio server for Windows iCourseNotes.

Exposes progressive, read-only tools matching the macOS bridge (`notes_mcp.py`)
so AI agents can browse, search, read decrypted lecture notes, and fetch
classroom figures on demand as native MCP ImageContent without flooding context
or writing plaintext caches.

Strictly read-only: NEVER instantiates Controller or acquires queue/run.lock,
so agents can query notes concurrently while the desktop app is open.
"""
from __future__ import annotations

import argparse
from collections import OrderedDict
import contextlib
import hashlib
import json
from pathlib import Path
import re
import sys
import unicodedata

if __name__ == '__main__':
    sys.dont_write_bytecode = True

from windows_app.settings import ClientError, Settings, default_workspace

SUPPORTED_PROTOCOL_VERSIONS = (
    '2025-06-18',
    '2025-03-26',
    '2024-11-05',
)
DEFAULT_PROTOCOL_VERSION = '2025-03-26'
SERVER_INFO = {
    'name': 'icoursenotes-local',
    'version': '1.0.0',
}

READ_ONLY_ANNOTATIONS = {
    'readOnlyHint': True,
    'destructiveHint': False,
    'idempotentHint': True,
    'openWorldHint': False,
}

TOOLS = [
    {
        'name': 'list_notes',
        'description': (
            'List local iCourseNotes lectures (metadata only, no markdown body or images). '
            'Use this first to browse courses, dates, terms, and figure counts before reading a note.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'course': {'type': 'string', 'description': 'Optional course title substring or course_id filter.'},
                'term': {'type': 'string', 'description': 'Optional term code or label filter (e.g. 秋季).'},
                'source': {
                    'type': 'string',
                    'enum': ['all', 'data', 'local'],
                    'description': 'Optional source filter (default all).',
                },
            },
            'additionalProperties': False,
        },
        'annotations': READ_ONLY_ANNOTATIONS,
    },
    {
        'name': 'search_notes',
        'description': (
            'Search across decrypted local iCourseNotes markdown summaries (and optionally transcripts) '
            'without loading images. Returns matching note_ids, headings, and text excerpts.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'query': {'type': 'string', 'description': 'Search keywords or phrase (supports space-separated terms).'},
                'course': {'type': 'string', 'description': 'Optional course title substring or course_id filter.'},
                'term': {'type': 'string', 'description': 'Optional term filter.'},
                'include_transcript': {
                    'type': 'boolean',
                    'description': 'Also search oral lecture transcripts (default false).',
                },
                'limit': {'type': 'integer', 'description': 'Max results to return (1-40, default 12).'},
            },
            'required': ['query'],
            'additionalProperties': False,
        },
        'annotations': READ_ONLY_ANNOTATIONS,
    },
    {
        'name': 'read_note',
        'description': (
            'Read the full Markdown summary of a single lecture note by note_id (or sub_id). '
            'Returns text and a figure index list (figure_id, caption, timestamp) WITHOUT base64 image data; '
            'call get_note_figure afterwards only for specific figures you need to inspect visually.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'note_id': {'type': 'string', 'description': 'Canonical note_id (e.g. data:722397 or local:123) or sub_id.'},
                'include_transcript': {
                    'type': 'boolean',
                    'description': 'Include full cleaned classroom transcript text (default false to save context).',
                },
                'include_asr': {
                    'type': 'boolean',
                    'description': 'Include raw timestamped ASR blocks if available locally (default false).',
                },
                'include_annotations': {
                    'type': 'boolean',
                    'description': 'Include personal highlights, tags, and formula understandings on this lecture (default true).',
                },
            },
            'required': ['note_id'],
            'additionalProperties': False,
        },
        'annotations': READ_ONLY_ANNOTATIONS,
    },
    {
        'name': 'list_annotations',
        'description': (
            'List personal highlights, formula understandings, and study tags (重点, 核心, 待复习, 已掌握, custom labels) '
            'across courses or for a single lecture. Use unresolved_only=true to review open questions before exams.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'course': {'type': 'string', 'description': 'Optional course title substring or course_id filter.'},
                'tag': {
                    'type': 'string',
                    'description': 'Filter by 待复习, 已掌握, 重点 (including 核心), 核心 or #custom label.',
                },
                'unresolved_only': {
                    'type': 'boolean',
                    'description': 'Only return items pending review, including legacy tags (default false).',
                },
                'note_id': {
                    'type': 'string',
                    'description': 'Optional note_id (e.g. data:727709) or sub_id to restrict to one lecture.',
                },
            },
            'additionalProperties': False,
        },
        'annotations': READ_ONLY_ANNOTATIONS,
    },
    {
        'name': 'get_note_figure',
        'description': (
            'Lazy-load a single classroom figure image from a lecture note as native MCP ImageContent. '
            'Pass note_id and the figure_id (full sha256, prefix, or 1-based index from read_note).'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'note_id': {'type': 'string', 'description': 'Canonical note_id (e.g. data:722397) or sub_id.'},
                'figure_id': {'type': 'string', 'description': 'Figure sha256 id, hex prefix, or 1-based index (e.g. "1").'},
            },
            'required': ['note_id', 'figure_id'],
            'additionalProperties': False,
        },
        'annotations': READ_ONLY_ANNOTATIONS,
    },
]


class Refused(RuntimeError):
    """User-facing validation or read-only refusal error."""


def _normalize(text: object) -> str:
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', str(text or '')).lower()).strip()


def _format_clock(seconds: object) -> str:
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or seconds < 0:
        return ''
    total = int(seconds)
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f'{h}:{m:02d}:{s:02d}' if h else f'{m:02d}:{s:02d}'


def _clean_line(raw: str) -> tuple[bool, str]:
    source = raw.strip()
    if not source or source.startswith('<') or source.startswith('!['):
        return False, ''
    is_heading = bool(re.match(r'^#{1,6}\s+', source))
    text = re.sub(r'^(?:#{1,6}|>|[-+]|\d+\.)\s+', '', source)
    text = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', text)
    text = text.replace('**', '').replace('`', '').replace('$', '')
    text = re.sub(r'\s+', ' ', text).strip()
    return is_heading, text


def _build_search_lines(text: str) -> list[tuple[bool, str, str, str]]:
    heading = ''
    headings: list[tuple[bool, str, str, str]] = []
    body: list[tuple[bool, str, str, str]] = []
    for raw in str(text or '').splitlines():
        is_heading, cleaned = _clean_line(raw)
        if not cleaned:
            continue
        if is_heading:
            heading = cleaned
            headings.append((True, heading, cleaned, _normalize(cleaned)))
        else:
            body.append((False, heading, cleaned, _normalize(cleaned)))
    return headings + body


def _make_excerpt(text: str, needle: str, radius: int = 75) -> str:
    if not needle:
        return text[: radius * 2] + ('…' if len(text) > radius * 2 else '')
    lower = unicodedata.normalize('NFKC', text).lower()
    idx = lower.find(needle)
    if idx < 0:
        return text[: radius * 2] + ('…' if len(text) > radius * 2 else '')
    start = max(0, idx - radius // 2)
    end = min(len(text), idx + len(needle) + radius)
    prefix = '…' if start > 0 else ''
    suffix = '…' if end < len(text) else ''
    return prefix + text[start:end] + suffix


def _extract_figures(payload: dict) -> list[dict]:
    figs_raw = payload.get('figures')
    if isinstance(figs_raw, dict):
        items = figs_raw.get('figures') or []
    elif isinstance(figs_raw, list):
        items = figs_raw
    else:
        items = []
    return [f for f in items if isinstance(f, dict)]


def _stat_sig(path: Path) -> tuple[int, int]:
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return (0, 0)


class NotesRepository:
    """Strictly read-only reader over Windows encrypted notes, local jobs, and annotations."""

    def __init__(self, workspace: Path | str, max_notes_cache: int = 48):
        self.workspace = Path(workspace).resolve()
        self.max_notes_cache = max_notes_cache
        self._note_cache: OrderedDict[str, tuple[str, dict]] = OrderedDict()
        self._search_cache: OrderedDict[str, tuple[str, list[tuple[bool, str, str, str]], str]] = OrderedDict()

    def _local_key(self) -> str:
        ws = Settings(self.workspace)
        return str(ws.load()['local_key'])

    def _annotations_store(self, key: str):
        from scripts.local_history.storage import Store
        return Store(self.workspace / 'annotations', key)

    def _safe_job_dir(self, job_id: str) -> Path | None:
        if not re.fullmatch(r'[0-9]{1,24}', str(job_id)):
            return None
        return self.workspace / 'jobs' / str(job_id)

    def _remote_stamp(self) -> str:
        cache_dir = self.workspace / 'notes-cache'
        parts = [
            _stat_sig(cache_dir / 'index.enc'),
            _stat_sig(cache_dir / 'titles.enc'),
            _stat_sig(cache_dir / 'shared-titles.enc'),
        ]
        return hashlib.sha256(repr(parts).encode()).hexdigest()[:16]

    def _local_stamp(self, job_id: str) -> str:
        job_dir = self._safe_job_dir(job_id)
        if job_dir is None:
            return ''
        parts = [_stat_sig(job_dir / 'note.enc')]
        return hashlib.sha256(repr(parts).encode()).hexdigest()[:16]

    def catalog(self) -> tuple[list[dict], list[str]]:
        from scripts.local_history.storage import Store
        from windows_app.library import list_remote
        key = self._local_key()
        items: list[dict] = []

        # Published / synced remote notes cache (read-only).
        try:
            remote_rows = list_remote(self.workspace, key)
        except Exception:
            remote_rows = []
        for row in remote_rows:
            nid = str(row.get('id') or '')
            sid = str(row.get('sub_id') or (nid.split(':', 1)[1] if nid.startswith('data:') else ''))
            if not nid:
                continue
            items.append({
                'note_id': nid,
                'sub_id': sid,
                'course_id': str(row.get('course_id') or ''),
                'course_title': row.get('course_title') or '',
                'date': row.get('date') or '',
                'title': row.get('title') or '',
                'term': row.get('term') or '',
                'term_label': row.get('term_label') or '其他',
                'source': 'data',
                'status': 'published',
                'approved': True,
                'figure_count': row.get('figure_count'),
                'summary_chars': row.get('summary_chars'),
                'transcript_chars': row.get('transcript_chars'),
                '_job_id': None,
            })

        # Local queue notes (never acquires queue/run.lock).
        q_store = Store(self.workspace / 'queue', key)
        jobs: list[dict] = []
        if q_store.exists('queue.enc'):
            try:
                jobs = list((q_store.read('queue.enc') or {}).get('jobs') or [])
            except Exception:
                jobs = []
        for job in jobs:
            job_id = str(job.get('id') or '')
            job_dir = self._safe_job_dir(job_id)
            if job_dir is None:
                continue
            note_store = Store(job_dir, key)
            if not note_store.exists('note.enc'):
                continue
            try:
                note = note_store.read('note.enc')
            except Exception:
                continue
            nid = str(note.get('id') or f'local:{job_id}')
            sid = str(note.get('sub_id') or job.get('sub_id') or job_id)
            figs = _extract_figures(note)
            items.append({
                'note_id': nid,
                'sub_id': sid,
                'course_id': str(note.get('course_id') or job.get('course_id') or ''),
                'course_title': note.get('course_title') or job.get('course_title') or '',
                'date': note.get('date') or job.get('date') or '',
                'title': note.get('title') or job.get('title') or '',
                'term': note.get('term') or '',
                'term_label': note.get('term_label') or '本机笔记',
                'source': 'local',
                'status': job.get('status') or 'complete',
                'approved': bool(job.get('approval_sha256')),
                'figure_count': len(figs),
                'summary_chars': len(str(note.get('summary') or '')),
                'transcript_chars': len(str(note.get('transcript') or '')),
                '_job_id': job_id,
            })

        items.sort(
            key=lambda x: (
                x['date'] or '',
                1 if x['source'] == 'local' else 0,
                x['course_title'],
                x['note_id'],
            ),
            reverse=True,
        )

        terms: list[str] = []
        seen_terms: set[str] = set()
        for row in sorted(items, key=lambda r: (r['term'] or '', r['term_label'] or ''), reverse=True):
            lbl = row['term_label']
            if lbl and lbl not in seen_terms:
                seen_terms.add(lbl)
                terms.append(lbl)
        return items, terms

    def _public_descriptor(self, item: dict) -> dict:
        return {k: v for k, v in item.items() if not k.startswith('_')}

    def _load_payload(self, item: dict) -> dict:
        nid = item['note_id']
        stamp = self._local_stamp(item['_job_id']) if item['source'] == 'local' else self._remote_stamp()
        cached = self._note_cache.get(nid)
        if cached and cached[0] == stamp:
            self._note_cache.move_to_end(nid)
            return cached[1]
        key = self._local_key()
        if item['source'] == 'local':
            from scripts.local_history.storage import Store
            job_dir = self._safe_job_dir(item['_job_id'])
            if job_dir is None:
                raise Refused(f'无效的本机笔记编号：{nid}')
            payload = Store(job_dir, key).read('note.enc')
        else:
            from windows_app.library import read_remote
            payload = read_remote(self.workspace, key, nid)
        self._note_cache[nid] = (stamp, payload)
        self._note_cache.move_to_end(nid)
        while len(self._note_cache) > self.max_notes_cache:
            self._note_cache.popitem(last=False)
        return payload

    def list_notes(self, *, course: str | None = None, term: str | None = None, source: str | None = None) -> dict:
        items, terms = self.catalog()
        course_q = _normalize(course)
        term_q = _normalize(term)
        source_q = _normalize(source) or 'all'
        filtered: list[dict] = []
        for item in items:
            if source_q != 'all' and item['source'] != source_q:
                continue
            if course_q and course_q not in _normalize(item['course_title']) and course_q != _normalize(item['course_id']):
                continue
            if term_q and term_q not in _normalize(item['term_label']) and term_q not in _normalize(item['term']):
                continue
            filtered.append(self._public_descriptor(item))
        return {'total': len(filtered), 'terms': terms, 'notes': filtered}

    def _resolve_target(self, note_id: str) -> tuple[str, dict, list[str]]:
        raw = str(note_id or '').strip()
        if not raw:
            raise Refused('请提供 note_id（可先调用 list_notes 或 search_notes 获取）')
        items, _ = self.catalog()

        for item in items:
            if item['note_id'] == raw:
                others = [x['note_id'] for x in items if x['sub_id'] == item['sub_id'] and x['note_id'] != item['note_id']]
                return item['note_id'], item, others

        if ':' in raw:
            prefix, rest = raw.split(':', 1)
            prefix = prefix.lower()
            if prefix in ('local', 'data'):
                for item in items:
                    if item['source'] == prefix and (item['sub_id'] == rest or item['note_id'] == raw):
                        others = [x['note_id'] for x in items if x['sub_id'] == item['sub_id'] and x['note_id'] != item['note_id']]
                        return item['note_id'], item, others

        matches = [item for item in items if item['sub_id'] == raw]
        if matches:
            matches.sort(key=lambda x: (0 if x['source'] == 'data' else 1, x['note_id']))
            chosen = matches[0]
            others = [x['note_id'] for x in items if x['sub_id'] == chosen['sub_id'] and x['note_id'] != chosen['note_id']]
            return chosen['note_id'], chosen, others

        raise Refused(f'未找到笔记：{raw}')

    def search_notes(
        self,
        *,
        query: str,
        course: str | None = None,
        term: str | None = None,
        include_transcript: bool = False,
        limit: int = 12,
    ) -> dict:
        needle = _normalize(query)
        if not needle:
            raise Refused('请提供搜索关键字 query')
        tokens = [t for t in needle.split(' ') if t]
        max_results = max(1, min(40, int(limit or 12)))

        items, _ = self.catalog()
        course_q = _normalize(course)
        term_q = _normalize(term)
        hits: list[tuple[int, str, dict]] = []

        for item in items:
            if course_q and course_q not in _normalize(item['course_title']) and course_q != _normalize(item['course_id']):
                continue
            if term_q and term_q not in _normalize(item['term_label']) and term_q not in _normalize(item['term']):
                continue
            try:
                payload = self._load_payload(item)
            except Exception:
                continue
            figs = _extract_figures(payload)
            nid = item['note_id']
            stamp = self._local_stamp(item['_job_id']) if item['source'] == 'local' else self._remote_stamp()
            meta_text = _normalize(f"{item['course_title']} {item['date']} {item['title']}")
            cached_s = self._search_cache.get(nid)
            if cached_s and cached_s[0] == stamp:
                lines, full_norm = cached_s[1], cached_s[2]
                self._search_cache.move_to_end(nid)
            else:
                summary_text = str(payload.get('summary') or '')
                lines = _build_search_lines(summary_text)
                full_norm = _normalize(summary_text)
                self._search_cache[nid] = (stamp, lines, full_norm)
                self._search_cache.move_to_end(nid)
                while len(self._search_cache) > self.max_notes_cache:
                    self._search_cache.popitem(last=False)

            best_score = 0
            best_heading = ''
            best_excerpt = ''

            for is_heading, heading, cleaned, norm_line in lines:
                if needle in norm_line:
                    score = 120 if is_heading else 100
                    if score > best_score:
                        best_score = score
                        best_heading = heading
                        best_excerpt = _make_excerpt(cleaned, needle)
                        if best_score == 120:
                            break
                elif tokens and all(tok in norm_line for tok in tokens):
                    score = 95 if is_heading else 80
                    if score > best_score:
                        best_score = score
                        best_heading = heading
                        best_excerpt = _make_excerpt(cleaned, tokens[0])

            if best_score == 0 and tokens and all(tok in full_norm for tok in tokens):
                best_score = 65
                for _is_h, heading, cleaned, norm_line in lines:
                    if any(tok in norm_line for tok in tokens):
                        best_heading = heading
                        best_excerpt = _make_excerpt(cleaned, tokens[0])
                        break

            if best_score == 0 and include_transcript:
                transcript_text = str(payload.get('transcript') or '')
                t_norm = _normalize(transcript_text)
                if needle in t_norm or (tokens and all(tok in t_norm for tok in tokens)):
                    best_score = 55
                    best_heading = '课堂转录'
                    best_excerpt = _make_excerpt(transcript_text, needle if needle in t_norm else tokens[0])

            if best_score == 0 and (needle in meta_text or (tokens and all(tok in meta_text for tok in tokens))):
                best_score = 50
                best_excerpt = f"{item['course_title']} · {item['date']} {item['title']}".strip()

            if best_score > 0:
                hits.append((
                    best_score,
                    item['date'] or '',
                    {
                        'note_id': nid,
                        'sub_id': item['sub_id'],
                        'course_title': item['course_title'],
                        'date': item['date'],
                        'title': item['title'],
                        'term_label': item['term_label'],
                        'source': item['source'],
                        'heading': best_heading,
                        'excerpt': best_excerpt,
                        'figure_count': len(figs),
                    },
                ))

        hits.sort(key=lambda row: (row[0], row[1]), reverse=True)
        return {
            'query': query,
            'count': min(len(hits), max_results),
            'total_matches': len(hits),
            'results': [row[2] for row in hits[:max_results]],
        }

    def read_note(
        self,
        *,
        note_id: str,
        include_transcript: bool = False,
        include_asr: bool = False,
        include_annotations: bool = True,
    ) -> dict:
        canonical_id, item, others = self._resolve_target(note_id)
        payload = self._load_payload(item)
        figs = _extract_figures(payload)
        summary = str(payload.get('summary') or '')
        transcript = str(payload.get('transcript') or '')
        asr_transcript = str(payload.get('asr_transcript') or '')

        figure_entries = [
            {
                'index': idx,
                'figure_id': fig.get('id') or '',
                'caption': fig.get('caption') or '',
                'seconds': fig.get('seconds'),
                'timestamp': _format_clock(fig.get('seconds')),
                'mime': fig.get('mime') or 'image/jpeg',
            }
            for idx, fig in enumerate(figs, 1)
        ]

        result = {
            'note_id': canonical_id,
            'sub_id': str(payload.get('sub_id') or item['sub_id']),
            'course_id': str(payload.get('course_id') or item['course_id']),
            'course_title': payload.get('course_title') or item['course_title'],
            'date': payload.get('date') or item['date'],
            'title': payload.get('title') or item['title'],
            'term_label': payload.get('term_label') or item['term_label'],
            'source': item['source'],
            'summary_model': payload.get('summary_model'),
            'review': payload.get('review'),
            'coverage': payload.get('coverage'),
            'other_versions': others,
            'summary': summary,
            'figures': figure_entries,
            'transcript_chars': len(transcript),
            'asr_transcript_chars': len(asr_transcript),
        }
        if include_transcript:
            result['transcript'] = transcript
        if include_asr:
            result['asr_transcript'] = asr_transcript
        if include_annotations:
            try:
                from scripts.local_history import annotations as ann_mod
                key = self._local_key()
                lkey = ann_mod.canonical_lecture_key(sub_id=result['sub_id'], note_id=canonical_id)
                result['annotations'] = [
                    dict(a, display_tag=ann_mod.display_tag(a))
                    for a in ann_mod.list_active(self._annotations_store(key), lecture_key=lkey)
                ]
            except Exception:
                result['annotations'] = []
        return result

    def list_annotations(
        self,
        *,
        course: str | None = None,
        tag: str | None = None,
        unresolved_only: bool = False,
        note_id: str | None = None,
    ) -> dict:
        from scripts.local_history import annotations as ann_mod
        key = self._local_key()
        lecture_key = None
        if note_id and str(note_id).strip():
            try:
                canonical_id, item, _ = self._resolve_target(note_id)
                lecture_key = ann_mod.canonical_lecture_key(sub_id=item.get('sub_id'), note_id=canonical_id)
            except Exception:
                lecture_key = ann_mod.canonical_lecture_key(note_id=note_id)

        items = ann_mod.list_active(
            self._annotations_store(key),
            lecture_key=lecture_key,
            course=course,
            tag=tag,
            unresolved_only=bool(unresolved_only),
        )
        by_sub: dict[str, str] = {}
        try:
            catalog_items, _ = self.catalog()
            for c in catalog_items:
                sid = str(c.get('sub_id') or '')
                if sid and (sid not in by_sub or c.get('source') == 'data'):
                    by_sub[sid] = c['note_id']
        except Exception:
            pass

        out = []
        unresolved_count = 0
        for rec in items:
            t = rec.get('tag') or ''
            if t in ann_mod.UNRESOLVED_TAGS:
                unresolved_count += 1
            lkey = rec.get('lecture_key') or ''
            resolved_nid = by_sub.get(lkey) or rec.get('note_id') or lkey
            out.append({
                'id': rec['id'],
                'note_id': resolved_nid,
                'lecture_key': lkey,
                'course_id': rec.get('course_id') or '',
                'course_title': rec.get('course_title') or '',
                'date': rec.get('date') or '',
                'lecture_title': rec.get('lecture_title') or '',
                'term_label': rec.get('term_label') or '',
                'kind': rec.get('kind') or 'highlight',
                'heading': rec.get('heading') or '',
                'tag': t,
                'priority': ann_mod.priority_of(rec),
                'labels': rec.get('labels', []),
                'display_tag': ann_mod.display_tag(rec),
                'links': rec.get('links', []),
                'quote': rec.get('quote') or '',
                'formula_tex': rec.get('formula_tex') or '',
                'note': rec.get('note') or '',
                'updated_at': rec.get('updated_at'),
            })
        return {
            'total': len(out),
            'unresolved_count': unresolved_count,
            'annotations': out,
        }

    def get_note_figure(self, *, note_id: str, figure_id: str) -> dict:
        canonical_id, item, _ = self._resolve_target(note_id)
        payload = self._load_payload(item)
        figs = _extract_figures(payload)
        if not figs:
            raise Refused(f'笔记 {canonical_id} 没有配图')

        target = str(figure_id or '').strip()
        if not target:
            raise Refused('请提供 figure_id（sha256 或 read_note 返回的配图序号 1, 2, ...）')
        if target.startswith('#icourse-figure-'):
            target = target[len('#icourse-figure-'):]
        elif target.startswith('icourse-figure-'):
            target = target[len('icourse-figure-'):]

        chosen_idx: int | None = None
        chosen_fig: dict | None = None

        for i, f in enumerate(figs, 1):
            if str(f.get('id') or '') == target:
                chosen_idx, chosen_fig = i, f
                break

        if chosen_fig is None and re.fullmatch(r'[0-9a-fA-F]{6,64}', target):
            low = target.lower()
            matches = [(i + 1, f) for i, f in enumerate(figs) if str(f.get('id') or '').lower().startswith(low)]
            if len(matches) == 1:
                chosen_idx, chosen_fig = matches[0]
            elif len(matches) > 1:
                raise Refused(f'配图前缀 {target} 匹配多张图片，请传完整的 figure_id')

        if chosen_fig is None:
            num_str = target.lstrip('#')
            if num_str.isdigit():
                idx = int(num_str)
                if 1 <= idx <= len(figs):
                    chosen_idx = idx
                    chosen_fig = figs[idx - 1]

        if chosen_fig is None:
            raise Refused(f'未在笔记 {canonical_id} 中找到配图：{figure_id}')

        data = re.sub(r'\s+', '', str(chosen_fig.get('data') or ''))
        if not data:
            raise Refused(f'配图 {chosen_fig.get("id")} 缺少图片数据')
        mime = str(chosen_fig.get('mime') or 'image/jpeg').strip().lower()
        if not mime.startswith('image/'):
            mime = 'image/jpeg'

        return {
            'note_id': canonical_id,
            'course_title': payload.get('course_title') or item['course_title'],
            'date': payload.get('date') or item['date'],
            'title': payload.get('title') or item['title'],
            'index': chosen_idx,
            'total': len(figs),
            'figure_id': chosen_fig.get('id') or '',
            'caption': chosen_fig.get('caption') or '',
            'seconds': chosen_fig.get('seconds'),
            'timestamp': _format_clock(chosen_fig.get('seconds')),
            'mime': mime,
            'data': data,
        }


def _format_note_text(note_data: dict) -> str:
    lines = [
        f"# {note_data['course_title']} — {note_data['date']} {note_data['title'] or ''}".strip(),
        f"- note_id: `{note_data['note_id']}` (sub_id: `{note_data['sub_id']}`, source: `{note_data['source']}`)",
        f"- 学期: {note_data['term_label']}",
    ]
    if note_data.get('summary_model'):
        lines.append(f"- 摘要模型: {note_data['summary_model']}")
    if isinstance(note_data.get('review'), dict) and note_data['review'].get('status'):
        lines.append(f"- 审核状态: {note_data['review']['status']}")
    if note_data.get('other_versions'):
        lines.append(f"- 同课次其他版本: {', '.join(f'`{x}`' for x in note_data['other_versions'])}")
    lines.append(
        f"- 字数统计: 摘要 {len(note_data['summary']):,} 字"
        + f" · 整理转录 {note_data['transcript_chars']:,} 字"
        + (f" · ASR原文 {note_data['asr_transcript_chars']:,} 字" if note_data['asr_transcript_chars'] else '')
    )

    figs = note_data.get('figures') or []
    if figs:
        lines.append(f"- 课堂配图 ({len(figs)} 张，按需调用 `get_note_figure(note_id, figure_id)` 查看图片内容):")
        for f in figs:
            ts = f"[{f['timestamp']}] " if f.get('timestamp') else ''
            cap = f['caption'] or '（无图注）'
            lines.append(f"  {f['index']}. {ts}`{f['figure_id']}` — {cap}")
    else:
        lines.append('- 课堂配图: 无')

    anns = note_data.get('annotations') or []
    if anns:
        lines.append(f'- 个人批注与标记: {len(anns)} 条')

    parts = ['\n'.join(lines), '---', note_data['summary']]
    if anns:
        ann_lines = ['## 个人批注与重点标记']
        for a in anns:
            display = a.get('display_tag', a.get('tag'))
            tag_str = f"[{display}] " if display else ''
            sec_str = f"（{a['heading']}）" if a.get('heading') else ''
            if a.get('kind') == 'formula':
                q_str = f"`$${(a.get('formula_tex') or a.get('quote') or '').strip()}$$`"
            else:
                q_str = f"「{(a.get('quote') or '').strip()}」"
            ann_lines.append(f"- **{tag_str}{'公式理解' if a.get('kind') == 'formula' else '重点摘录'}**{sec_str}：{q_str}")
            if a.get('note'):
                for nl in str(a['note']).strip().splitlines():
                    ann_lines.append(f'  > {nl}')
        parts.extend(['---', '\n'.join(ann_lines)])
    if 'transcript' in note_data and note_data['transcript']:
        parts.extend(['---', '## 课堂整理转录', note_data['transcript']])
    if 'asr_transcript' in note_data and note_data['asr_transcript']:
        parts.extend(['---', '## 本机识别原文', note_data['asr_transcript']])
    return '\n\n'.join(parts)


class MCPServer:
    def __init__(self, repo: NotesRepository):
        self.repo = repo

    def handle_message(self, msg: dict) -> dict | None:
        if not isinstance(msg, dict):
            return self._error(None, -32600, 'Invalid Request')

        req_id = msg.get('id')
        method = msg.get('method')
        params = msg.get('params') or {}

        if 'id' not in msg or req_id is None:
            return None
        if not isinstance(method, str):
            return self._error(req_id, -32600, 'Invalid Request: missing method')

        try:
            if method == 'initialize':
                requested = params.get('protocolVersion') if isinstance(params, dict) else None
                version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else DEFAULT_PROTOCOL_VERSION
                return self._result(req_id, {
                    'protocolVersion': version,
                    'capabilities': {'tools': {'listChanged': False}},
                    'serverInfo': SERVER_INFO,
                    'instructions': (
                        'Read-only access to encrypted local iCourseNotes lecture summaries and figures. '
                        'Start with list_notes or search_notes, then call read_note for Markdown text, '
                        'and call get_note_figure only when you need to view a specific classroom image.'
                    ),
                })
            if method == 'ping':
                return self._result(req_id, {})
            if method == 'tools/list':
                return self._result(req_id, {'tools': TOOLS})
            if method == 'resources/list':
                return self._result(req_id, {'resources': []})
            if method == 'prompts/list':
                return self._result(req_id, {'prompts': []})
            if method == 'tools/call':
                return self._handle_tool_call(req_id, params)
            return self._error(req_id, -32601, f'Method not found: {method}')
        except Exception as exc:
            return self._error(req_id, -32603, f'Internal error: {type(exc).__name__}')

    def _handle_tool_call(self, req_id, params: dict) -> dict:
        if not isinstance(params, dict):
            return self._error(req_id, -32602, 'Invalid params')
        name = params.get('name')
        args = params.get('arguments') or {}
        if not isinstance(args, dict):
            return self._error(req_id, -32602, 'Tool arguments must be an object')

        try:
            with contextlib.redirect_stdout(sys.stderr):
                if name == 'list_notes':
                    data = self.repo.list_notes(
                        course=args.get('course'),
                        term=args.get('term'),
                        source=args.get('source'),
                    )
                    return self._tool_text(req_id, json.dumps(data, ensure_ascii=False, indent=2))
                if name == 'search_notes':
                    data = self.repo.search_notes(
                        query=args.get('query', ''),
                        course=args.get('course'),
                        term=args.get('term'),
                        include_transcript=bool(args.get('include_transcript')),
                        limit=args.get('limit', 12),
                    )
                    return self._tool_text(req_id, json.dumps(data, ensure_ascii=False, indent=2))
                if name == 'read_note':
                    note_data = self.repo.read_note(
                        note_id=args.get('note_id', ''),
                        include_transcript=bool(args.get('include_transcript')),
                        include_asr=bool(args.get('include_asr')),
                        include_annotations=args.get('include_annotations', True) is not False,
                    )
                    return self._tool_text(req_id, _format_note_text(note_data))
                if name == 'list_annotations':
                    data = self.repo.list_annotations(
                        course=args.get('course'),
                        tag=args.get('tag'),
                        unresolved_only=bool(args.get('unresolved_only')),
                        note_id=args.get('note_id'),
                    )
                    return self._tool_text(req_id, json.dumps(data, ensure_ascii=False, indent=2))
                if name == 'get_note_figure':
                    fig = self.repo.get_note_figure(
                        note_id=args.get('note_id', ''),
                        figure_id=args.get('figure_id', ''),
                    )
                    meta_line = (
                        f"课堂配图 {fig['index']}/{fig['total']} · {fig['course_title']}"
                        + (f" ({fig['date']})" if fig.get('date') else '')
                        + (f" · 时间戳 {fig['timestamp']}" if fig.get('timestamp') else '')
                        + f"\nfigure_id: {fig['figure_id']}\n图注: {fig['caption'] or '（无图注）'}"
                    )
                    return self._result(req_id, {
                        'content': [
                            {'type': 'text', 'text': meta_line},
                            {'type': 'image', 'data': fig['data'], 'mimeType': fig['mime']},
                        ],
                        'isError': False,
                    })
                return self._error(req_id, -32602, f'Unknown tool: {name}')
        except (Refused, ClientError) as exc:
            return self._tool_error(req_id, str(exc))
        except Exception as exc:
            return self._tool_error(req_id, f'读取失败（{type(exc).__name__}）')

    @staticmethod
    def _result(req_id, payload: dict) -> dict:
        return {'jsonrpc': '2.0', 'id': req_id, 'result': payload}

    @staticmethod
    def _error(req_id, code: int, message: str) -> dict:
        return {'jsonrpc': '2.0', 'id': req_id, 'error': {'code': code, 'message': message}}

    @staticmethod
    def _tool_text(req_id, text: str) -> dict:
        return {
            'jsonrpc': '2.0',
            'id': req_id,
            'result': {'content': [{'type': 'text', 'text': text}], 'isError': False},
        }

    @staticmethod
    def _tool_error(req_id, message: str) -> dict:
        return {
            'jsonrpc': '2.0',
            'id': req_id,
            'result': {'content': [{'type': 'text', 'text': message}], 'isError': True},
        }


def serve_stdio(server: MCPServer, stdin=None, stdout=None) -> None:
    in_stream = stdin or sys.stdin.buffer
    out_stream = stdout or sys.stdout.buffer
    while True:
        line = in_stream.readline()
        if not line:
            break
        raw = line.decode('utf-8', errors='replace').strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            resp = server._error(None, -32700, 'Parse error')
        else:
            resp = server.handle_message(msg)
        if resp is not None:
            encoded = (json.dumps(resp, ensure_ascii=False, allow_nan=False) + '\n').encode('utf-8')
            out_stream.write(encoded)
            out_stream.flush()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description='Read-only MCP stdio server for local Windows iCourseNotes.')
    parser.add_argument('--workspace', help='Path to the iCourseNotes workspace directory.')
    parser.add_argument('--self-check', action='store_true', help='Verify encrypted store access and exit.')
    args = parser.parse_args(argv)

    workspace = Path(args.workspace).expanduser().resolve() if args.workspace else default_workspace()
    repo = NotesRepository(workspace)
    if args.self_check:
        listing = repo.list_notes()
        sys.stdout.write(json.dumps({
            'ok': True,
            'notes': listing['total'],
            'terms': listing['terms'],
            'tools': [t['name'] for t in TOOLS],
        }, ensure_ascii=False) + '\n')
        return
    serve_stdio(MCPServer(repo))


if __name__ == '__main__':
    main()

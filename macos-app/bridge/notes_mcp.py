"""Read-only Model Context Protocol (MCP) stdio server for local iCourseNotes.

Exposes progressive, read-only tools so AI agents can search, list, read
decrypted lecture notes, and fetch classroom figures on demand as native MCP
ImageContent without flooding the context window or writing plaintext caches.

Never modifies control files, approvals, or remote repositories.
"""
from __future__ import annotations

from collections import OrderedDict
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import unicodedata


# Avoid writing Python caches into the sealed app when started by an external client.
if __name__ == '__main__':
    sys.dont_write_bytecode = True
    os.umask(0o077)
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import bridge_notes
import bridge_external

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


def resolve_project_root(explicit: str | None = None) -> Path:
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    if env_root := os.environ.get('ICOURSE_PROJECT_ROOT'):
        candidates.append(Path(env_root))
    here = Path(__file__).resolve().parent
    candidates.extend(here.parents[:8])
    for candidate in candidates:
        resolved = candidate.resolve()
        if (resolved / 'work' / 'local-runtime' / 'active-source.json').is_file():
            return resolved
    return (Path(explicit) if explicit else Path(os.environ.get('ICOURSE_PROJECT_ROOT') or here.parents[1])).resolve()


def bootstrap_bridge(project_root: str | None = None):
    root = resolve_project_root(project_root)
    from bridge_runtime import Workspace
    return Workspace(root)


def _normalize(text: str | None) -> str:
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
    """Return [(is_heading, enclosing_heading, clean_text, norm_text)] for fast search."""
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


class NotesRepository:
    """Read-only, mtime-aware cached reader over iCourseNotes encrypted stores."""

    def __init__(self, bridge, max_notes_cache: int = 48):
        self.bridge = bridge
        self.max_notes_cache = max_notes_cache
        self._note_cache: OrderedDict[str, tuple[tuple[int, int, str], dict]] = OrderedDict()
        self._search_cache: OrderedDict[str, tuple[tuple[int, int, str], list[tuple[bool, str, str, str]], str]] = OrderedDict()

    def _file_stamp(self, path: Path | None) -> tuple[int, int, str]:
        if path is None:
            return (0, 0, '')
        try:
            st = path.stat()
            return (st.st_mtime_ns, st.st_size, '')
        except OSError:
            return (0, 0, '')

    def _local_stamp(self, control: Path) -> tuple[int, int, str]:
        sid = control.name
        parts: list[tuple[int, int]] = []
        for candidate in (
            control / 'app-approval.json',
            control / 'execution-status.json',
            control / 'recovery' / 'app-editorial-revision.enc',
            control / 'recovery' / 'app-summary-formatting.enc',
            self.bridge.OUTPUTS / sid / 'summary.md',
        ):
            try:
                st = candidate.stat()
                parts.append((st.st_mtime_ns, st.st_size))
            except OSError:
                parts.append((0, 0))
        # Also include candidate.db mtime if present.
        for db in control.glob('lecture-*/*/candidate.db'):
            try:
                st = db.stat()
                parts.append((st.st_mtime_ns, st.st_size))
            except OSError:
                pass
        digest = hashlib.sha256(repr(parts).encode()).hexdigest()[:16]
        return (len(parts), 0, digest)

    def _editions_stamp(self) -> str:
        path = self.bridge.STATE / 'note-editions' / 'revisions.enc'
        st = self._file_stamp(path)
        return f'{st[0]}:{st[1]}'

    def _with_editions(self, stamp):
        return stamp[0], stamp[1], stamp[2] + ':' + self._editions_stamp()

    def catalog(self) -> tuple[list[dict], list[str]]:
        """Return (sorted note descriptors without markdown/images, ordered term_labels)."""
        from local_library import read_index

        storage = self.bridge.notes_store()
        with self.bridge.note_cache_module().snapshot(storage) as index:
            editions = bridge_notes.local_note_editions(self.bridge)
            published_rows = bridge_notes.list_with_local_editions(self.bridge, storage, index)
            published_ids = {r['sub_id'] for r in index['lectures']}

        items: list[dict] = []
        for row in published_rows:
            is_edited = row['sub_id'] in editions
            items.append({
                'note_id': f"data:{row['sub_id']}",
                'sub_id': row['sub_id'],
                'course_id': str(row.get('course_id') or ''),
                'course_title': row.get('course_title') or '',
                'date': row.get('date') or '',
                'title': row.get('title') or '',
                'term': row.get('term') or '',
                'term_label': row.get('term_label') or '其他',
                'source': 'local_edition' if is_edited else 'data',
                'figure_count': int(row.get('figures') or 0),
                'summary_chars': int(row.get('summary_chars') or 0),
                'transcript_chars': int(row.get('transcript_chars') or 0),
                'emailed': bool(row.get('emailed')),
                '_control': None,
                '_order': None,
            })

        # Imported archive bundles
        archive = self.bridge.library_store()
        if archive.exists('index.enc'):
            for col in read_index(archive).get('collections', {}).values():
                for row in col.get('lectures', []):
                    items.append({
                        'note_id': f"archive:{row['sub_id']}",
                        'sub_id': row['sub_id'],
                        'course_id': str(row.get('course_id') or ''),
                        'course_title': row.get('course_title') or '',
                        'date': row.get('date') or '',
                        'title': row.get('title') or '',
                        'term': row.get('term') or '',
                        'term_label': row.get('term_label') or '其他',
                        'source': 'archive',
                        'figure_count': int(row.get('figures') or 0),
                        'summary_chars': int(row.get('summary_chars') or 0),
                        'transcript_chars': int(row.get('transcript_chars') or 0),
                        'emailed': False,
                        '_control': None,
                        '_order': row.get('order'),
                    })

        # External summaries
        ext_store = bridge_external.external_summary_store(self.bridge)
        for sid, row in bridge_external.external_summary_index(ext_store).items():
            items.append({
                'note_id': f'external:{sid}',
                'sub_id': sid,
                'course_id': str(row.get('course_id') or ''),
                'course_title': row.get('course_title') or '',
                'date': row.get('date') or '',
                'title': row.get('title') or '',
                'term': row.get('term') or '',
                'term_label': row.get('term_label') or '其他',
                'source': 'external',
                'figure_count': int(row.get('figures') or 0),
                'summary_chars': int(row.get('summary_chars') or 0),
                'transcript_chars': int(row.get('transcript_chars') or 0),
                'emailed': False,
                '_control': None,
                '_order': None,
            })

        # Local unpushed/in-review lectures
        for row in bridge_notes.local_lectures(self.bridge):
            if row['sub_id'] in published_ids and row.get('status') in ('completed', 'delivered'):
                continue
            ctrl_name = Path(row['control']).name
            items.append({
                'note_id': f'local:{ctrl_name}',
                'sub_id': row['sub_id'],
                'course_id': str(row.get('course_id') or ''),
                'course_title': row.get('course_title') or '',
                'date': row.get('date') or '',
                'title': row.get('title') or '',
                'term': row.get('term') or '',
                'term_label': row.get('term_label') or '其他',
                'source': 'local',
                'status': row.get('status'),
                'approved': bool(row.get('approved')),
                'figure_count': None,
                'summary_chars': None,
                'transcript_chars': None,
                'emailed': False,
                '_control': row['control'],
                '_order': None,
            })

        titles = bridge_notes.local_titles(self.bridge)
        for item in items:
            if item['source'] in ('data', 'local_edition', 'archive'):
                title = bridge_notes.with_local_title(item, titles)['title']
                if title != item['title']:
                    item['title'] = item['_display_title'] = title
        items.sort(
            key=lambda x: (
                x['date'] or '',
                1 if x['source'] == 'local' else 0,
                -(x['_order'] or 0) if x['_order'] is not None else 0,
                x['course_title'],
                x['sub_id'],
            ),
            reverse=True,
        )

        terms: list[str] = []
        seen_terms: set[str] = set()
        for row in sorted(items, key=lambda r: r['term'], reverse=True):
            lbl = row['term_label']
            if lbl and lbl not in seen_terms:
                seen_terms.add(lbl)
                terms.append(lbl)
        return items, terms

    def _public_descriptor(self, item: dict) -> dict:
        return {k: v for k, v in item.items() if not k.startswith('_')}

    def list_notes(self, *, course: str | None = None, term: str | None = None, source: str | None = None) -> dict:
        items, terms = self.catalog()
        course_q = _normalize(course)
        term_q = _normalize(term)
        source_q = _normalize(source) or 'all'
        filtered: list[dict] = []
        for item in items:
            if source_q != 'all':
                if source_q == 'data' and item['source'] not in ('data', 'local_edition'):
                    continue
                elif source_q != 'data' and item['source'] != source_q:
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
            raise self.bridge.Refused('请提供 note_id（可先调用 list_notes 或 search_notes 获取）')
        items, _ = self.catalog()

        # Exact canonical note_id match
        for item in items:
            if item['note_id'] == raw:
                others = [x['note_id'] for x in items if x['sub_id'] == item['sub_id'] and x['note_id'] != item['note_id']]
                return item['note_id'], item, others

        # Accept AppModel prefixes (d/a/g/l) or source:sub_id
        if ':' in raw:
            prefix, rest = raw.split(':', 1)
            prefix = prefix.lower()
            if prefix == 'local':
                # Allow local:<sub_id> in addition to local:<control_name>
                matches = [x for x in items if x['source'] == 'local' and (x['sub_id'] == rest or x['note_id'] == raw)]
                if matches:
                    chosen = matches[0]
                    others = [x['note_id'] for x in items if x['sub_id'] == chosen['sub_id'] and x['note_id'] != chosen['note_id']]
                    return chosen['note_id'], chosen, others
            elif prefix in ('data', 'archive', 'external'):
                for item in items:
                    if item['sub_id'] == rest and (
                        (prefix == 'data' and item['source'] in ('data', 'local_edition'))
                        or item['source'] == prefix
                    ):
                        others = [x['note_id'] for x in items if x['sub_id'] == item['sub_id'] and x['note_id'] != item['note_id']]
                        return item['note_id'], item, others

        # Bare archive sub_id or Swift row ID (d123 / g123 / l123 / aarchive-...)
        bare = raw
        hint_source: str | None = None
        if len(raw) > 1 and raw[0] in ('d', 'g', 'l') and raw[1:].isdigit():
            hint_source = {'d': 'data', 'g': 'external', 'l': 'local'}[raw[0]]
            bare = raw[1:]
        elif raw.startswith('aarchive-'):
            hint_source = 'archive'
            bare = raw[1:]

        matches = [
            x for x in items
            if x['sub_id'] == bare and (
                hint_source is None
                or (hint_source == 'data' and x['source'] in ('data', 'local_edition'))
                or x['source'] == hint_source
            )
        ]
        if not matches and bare.startswith('local-latest-'):
            matches = [x for x in items if x['note_id'] == f'local:{bare}']
        if not matches:
            raise self.bridge.Refused(f'找不到笔记：{note_id}')
        # Prefer awaiting/unpushed local draft only when explicitly local or no published copy; otherwise prefer local draft first if newer.
        matches.sort(key=lambda x: (0 if x['source'] == 'local' else 1 if x['source'] in ('data', 'local_edition') else 2))
        chosen = matches[0]
        others = [x['note_id'] for x in items if x['sub_id'] == chosen['sub_id'] and x['note_id'] != chosen['note_id']]
        return chosen['note_id'], chosen, others

    def _load_payload(self, item: dict) -> dict:
        nid = item['note_id']
        sid = item['sub_id']
        source = item['source']

        if source in ('data', 'local_edition'):
            storage = self.bridge.notes_store()
            cache = self.bridge.note_cache_module()
            with cache.snapshot(storage) as index:
                if not any(str(row['sub_id']) == sid for row in index['lectures']):
                    raise self.bridge.Refused(f'本地缓存中未找到笔记 {sid}，请先在应用内同步。')
                filename = cache.filename(index, sid)
                st = self._file_stamp(storage.root / filename)
                stamp = (st[0], st[1], filename + ':' + self._editions_stamp())
                if nid in self._note_cache and self._note_cache[nid][0] == stamp:
                    self._note_cache.move_to_end(nid)
                    return self._note_cache[nid][1]
                if not storage.exists(filename):
                    raise self.bridge.Refused(f'本地缓存中未找到笔记 {sid}，请先在应用内同步。')
                note = bridge_notes.note_with_local_edition(storage.read(filename), bridge_notes.local_note_editions(self.bridge))
            asr = sorted(self.bridge.OUTPUTS.glob(f"local-latest-{note['course_id']}-{sid}-*/asr-transcript.md"))
            if asr:
                note = dict(note, asr_transcript=asr[-1].read_text())
        elif source == 'archive':
            from local_library import note as read_archive_note, read_index

            archive = self.bridge.library_store()
            col_stamp = self._file_stamp(self.bridge.STATE / 'imported-notes' / 'index.enc')
            col_stamp = self._with_editions(col_stamp)
            if nid in self._note_cache and self._note_cache[nid][0] == col_stamp:
                self._note_cache.move_to_end(nid)
                return self._note_cache[nid][1]
            note = read_archive_note(archive, sid)
            stamp = col_stamp
        elif source == 'external':
            ext_store = bridge_external.external_summary_store(self.bridge)
            row = bridge_external.external_summary_index(ext_store).get(sid)
            if not row:
                raise self.bridge.Refused(f'未找到外部成稿 {sid}')
            path = self.bridge.STATE / 'external-summaries' / row['artifact']
            stamp = self._with_editions(self._file_stamp(path))
            if nid in self._note_cache and self._note_cache[nid][0] == stamp:
                self._note_cache.move_to_end(nid)
                return self._note_cache[nid][1]
            note = ext_store.read(row['artifact'])
        elif source == 'local':
            control = Path(item['_control']).resolve()
            control.relative_to(self.bridge.WORK.resolve())
            stamp = self._with_editions(self._local_stamp(control))
            if nid in self._note_cache and self._note_cache[nid][0] == stamp:
                self._note_cache.move_to_end(nid)
                return self._note_cache[nid][1]
            note = bridge_notes.local_note(self.bridge, str(control))
            # Redact local filesystem path before caching/returning.
            note = {k: v for k, v in note.items() if k != 'control'}
        else:
            raise self.bridge.Refused(f'未知笔记来源：{source}')

        if source not in ('data', 'local_edition'):
            note = bridge_notes.note_with_local_edition(note, bridge_notes.local_note_editions(self.bridge))
        self._note_cache[nid] = (stamp, note)
        self._note_cache.move_to_end(nid)
        while len(self._note_cache) > self.max_notes_cache:
            self._note_cache.popitem(last=False)
        return note

    def _search_entry(self, item: dict, *, include_transcript: bool) -> tuple[list[tuple[bool, str, str, str]], str]:
        nid = item['note_id']
        source = item['source']
        if source in ('data', 'local_edition'):
            st = self._file_stamp(self.bridge.STATE / 'notes-cache' / 'index.enc')
            stamp = (st[0], st[1], ('T:' if include_transcript else 'S:') + self._editions_stamp())
        elif source == 'archive':
            st = self._file_stamp(self.bridge.STATE / 'imported-notes' / 'index.enc')
            stamp = (st[0], st[1], 'T' if include_transcript else 'S')
        elif source == 'external':
            st = self._file_stamp(self.bridge.STATE / 'external-summaries' / 'index.enc')
            stamp = (st[0], st[1], 'T' if include_transcript else 'S')
        else:
            st = self._local_stamp(Path(item['_control']))
            stamp = (st[0], st[1], ('T:' if include_transcript else 'S:') + st[2])

        if source not in ('data', 'local_edition'):
            stamp = self._with_editions(stamp)
        cached = self._search_cache.get(nid)
        if cached and cached[0] == stamp:
            self._search_cache.move_to_end(nid)
            return cached[1], cached[2]

        payload = self._load_payload(item)
        summary = str(payload.get('summary') or '')
        lines = _build_search_lines(summary)
        if include_transcript and (transcript := str(payload.get('transcript') or '').strip()):
            for raw in transcript.splitlines():
                _, cleaned = _clean_line(raw)
                if cleaned:
                    lines.append((False, '课堂整理转录', cleaned, _normalize(cleaned)))
        full_norm = ' '.join(item_norm for _, _, _, item_norm in lines)
        self._search_cache[nid] = (stamp, lines, full_norm)
        self._search_cache.move_to_end(nid)
        while len(self._search_cache) > 160:
            self._search_cache.popitem(last=False)
        return lines, full_norm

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
            raise self.bridge.Refused('请提供搜索关键词 query')
        tokens = [t for t in needle.split(' ') if t]
        max_results = max(1, min(int(limit or 12), 40))

        listing = self.list_notes(course=course, term=term, source='all')
        items, _ = self.catalog()
        by_id = {x['note_id']: x for x in items}

        hits: list[tuple[int, str, dict]] = []
        for desc in listing['notes']:
            item = by_id[desc['note_id']]
            try:
                lines, full_norm = self._search_entry(item, include_transcript=include_transcript)
                payload = self._load_payload(item)
            except Exception:
                continue

            figs = ((payload.get('figures') or {}).get('figures')) or []
            meta_text = _normalize(f"{item['course_title']} {item['title']} {item['date']} {item['term_label']}")

            best_score = 0
            best_heading: str | None = None
            best_excerpt: str | None = None

            # 1. Exact phrase match on a line
            for is_h, heading, clean, norm in lines:
                if needle in norm:
                    score = 120 if is_h else 60
                    if score > best_score:
                        best_score = score
                        best_heading = heading or None
                        best_excerpt = _make_excerpt(clean, needle)
                        if is_h:
                            break

            # 2. Multi-token AND match across the note if phrase wasn't found in a single line
            if best_score == 0 and tokens and all(tok in full_norm or tok in meta_text for tok in tokens):
                for is_h, heading, clean, norm in lines:
                    matched_toks = [tok for tok in tokens if tok in norm]
                    if not matched_toks:
                        continue
                    score = len(matched_toks) * (25 if is_h else 15)
                    if score > best_score:
                        best_score = score
                        best_heading = heading or None
                        best_excerpt = _make_excerpt(clean, matched_toks[0])

            # 3. Metadata match (course title / date / session title)
            if best_score == 0 and (needle in meta_text or (tokens and all(tok in meta_text for tok in tokens))):
                best_score = 50
                best_excerpt = f"{item['course_title']} · {item['date']} {item['title']}".strip()

            if best_score > 0:
                hits.append((
                    best_score,
                    item['date'] or '',
                    {
                        'note_id': item['note_id'],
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
        figs = ((payload.get('figures') or {}).get('figures')) or []
        summary = str(payload.get('summary') or '')
        transcript = str(payload.get('transcript') or '')
        asr_transcript = str(payload.get('asr_transcript') or '')

        figure_entries = []
        for idx, fig in enumerate(figs, 1):
            figure_entries.append({
                'index': idx,
                'figure_id': fig.get('id') or '',
                'caption': fig.get('caption') or '',
                'seconds': fig.get('seconds'),
                'timestamp': _format_clock(fig.get('seconds')),
                'mime': fig.get('mime') or 'image/jpeg',
            })

        result = {
            'note_id': canonical_id,
            'sub_id': payload.get('sub_id') or item['sub_id'],
            'course_id': payload.get('course_id') or item['course_id'],
            'course_title': payload.get('course_title') or item['course_title'],
            'date': payload.get('date') or item['date'],
            'title': item.get('_display_title') or payload.get('title') or item['title'],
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
                ann_mod = self.bridge.annotations_module()
                lkey = ann_mod.canonical_lecture_key(sub_id=result['sub_id'], note_id=canonical_id)
                result['annotations'] = [dict(a, display_tag=ann_mod.display_tag(a))
                                         for a in ann_mod.list_active(self.bridge.annotations_store(), lecture_key=lkey)]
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
        ann_mod = self.bridge.annotations_module()
        lecture_key = None
        if note_id and str(note_id).strip():
            try:
                canonical_id, item, _ = self._resolve_target(note_id)
                lecture_key = ann_mod.canonical_lecture_key(sub_id=item.get('sub_id'), note_id=canonical_id)
            except Exception:
                lecture_key = ann_mod.canonical_lecture_key(note_id=note_id)

        items = ann_mod.list_active(
            self.bridge.annotations_store(),
            lecture_key=lecture_key,
            course=course,
            tag=tag,
            unresolved_only=bool(unresolved_only),
        )
        # Enrich canonical note_id from catalog when available so callers can pass it directly to read_note
        by_sub: dict[str, str] = {}
        try:
            catalog_items, _ = self.catalog()
            for c in catalog_items:
                sid = str(c.get('sub_id') or '')
                if sid and (sid not in by_sub or c.get('source') in ('data', 'local_edition', 'archive')):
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
                'tag': t, 'priority': ann_mod.priority_of(rec), 'labels': rec.get('labels', []),
                'display_tag': ann_mod.display_tag(rec), 'links': rec.get('links', []),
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
        figs = ((payload.get('figures') or {}).get('figures')) or []
        if not figs:
            raise self.bridge.Refused(f'笔记 {canonical_id} 没有配图')

        target = str(figure_id or '').strip()
        if not target:
            raise self.bridge.Refused('请提供 figure_id（sha256 或 read_note 返回的配图序号 1, 2, ...）')

        if target.startswith('#icourse-figure-'):
            target = target[len('#icourse-figure-'):]
        elif target.startswith('icourse-figure-'):
            target = target[len('icourse-figure-'):]

        chosen_idx: int | None = None
        chosen_fig: dict | None = None

        # 1. Exact ID match
        for i, f in enumerate(figs, 1):
            if str(f.get('id') or '') == target:
                chosen_idx, chosen_fig = i, f
                break

        # 2. Unambiguous hex prefix (>= 6 hex chars)
        if chosen_fig is None and re.fullmatch(r'[0-9a-fA-F]{6,64}', target):
            low = target.lower()
            matches = [(i + 1, f) for i, f in enumerate(figs) if str(f.get('id') or '').lower().startswith(low)]
            if len(matches) == 1:
                chosen_idx, chosen_fig = matches[0]
            elif len(matches) > 1:
                raise self.bridge.Refused(f'配图前缀 {target} 匹配多张图片，请传完整的 figure_id')

        # 2. 1-based index fallback (e.g. "1" or "#1")
        if chosen_fig is None:
            num_str = target.lstrip('#')
            if num_str.isdigit():
                idx = int(num_str)
                if 1 <= idx <= len(figs):
                    chosen_idx = idx
                    chosen_fig = figs[idx - 1]

        if chosen_fig is None:
            raise self.bridge.Refused(f'未在笔记 {canonical_id} 中找到配图：{figure_id}')

        data = re.sub(r'\s+', '', str(chosen_fig.get('data') or ''))
        if not data:
            raise self.bridge.Refused(f'配图 {chosen_fig.get("id")} 缺少图片数据')

        mime = str(chosen_fig.get('mime') or 'image/jpeg').strip().lower()
        if not mime.startswith('image/'):
            mime = 'image/jpeg'

        return {
            'note_id': canonical_id,
            'course_title': payload.get('course_title') or item['course_title'],
            'date': payload.get('date') or item['date'],
            'title': item.get('_display_title') or payload.get('title') or item['title'],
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
                    'enum': ['all', 'data', 'local', 'archive', 'external'],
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
                'note_id': {'type': 'string', 'description': 'Canonical note_id (e.g. data:722397) or sub_id.'},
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


class MCPServer:
    def __init__(self, repo: NotesRepository):
        self.repo = repo

    def handle_message(self, msg: dict) -> dict | None:
        if not isinstance(msg, dict):
            return self._error(None, -32600, 'Invalid Request')

        req_id = msg.get('id')
        method = msg.get('method')
        params = msg.get('params') or {}

        # Notifications have no id and expect no response.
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
                    'capabilities': {
                        'tools': {'listChanged': False},
                    },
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
        except self.repo.bridge.Refused as exc:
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
    import argparse

    parser = argparse.ArgumentParser(description='Read-only MCP stdio server for local iCourseNotes.')
    parser.add_argument('--project', help='Path to the iCourseNotes project root containing work/.')
    parser.add_argument('--self-check', action='store_true', help='Verify encrypted store access and exit.')
    args = parser.parse_args(argv)

    bridge = bootstrap_bridge(args.project)
    repo = NotesRepository(bridge)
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

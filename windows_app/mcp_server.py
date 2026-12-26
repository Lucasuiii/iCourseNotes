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
import hashlib
import json
from pathlib import Path
import re
import sys

if __name__ == '__main__':
    sys.dont_write_bytecode = True

from windows_app.settings import ClientError, Settings, default_workspace

from scripts.local_history import notes_protocol as protocol


class Refused(RuntimeError):
    """User-facing validation or read-only refusal error."""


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
                'figure_count': row.get('figures', row.get('figure_count')),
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
        course_q = protocol.normalize(course)
        term_q = protocol.normalize(term)
        source_q = protocol.normalize(source) or 'all'
        filtered: list[dict] = []
        for item in items:
            if source_q != 'all' and item['source'] != source_q:
                continue
            if course_q and course_q not in protocol.normalize(item['course_title']) and course_q != protocol.normalize(item['course_id']):
                continue
            if term_q and term_q not in protocol.normalize(item['term_label']) and term_q not in protocol.normalize(item['term']):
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
        needle = protocol.normalize(query)
        if not needle:
            raise Refused('请提供搜索关键字 query')
        tokens = [t for t in needle.split(' ') if t]
        max_results = max(1, min(40, int(limit or 12)))

        items, _ = self.catalog()
        course_q = protocol.normalize(course)
        term_q = protocol.normalize(term)
        hits: list[tuple[int, str, dict]] = []

        for item in items:
            if course_q and course_q not in protocol.normalize(item['course_title']) and course_q != protocol.normalize(item['course_id']):
                continue
            if term_q and term_q not in protocol.normalize(item['term_label']) and term_q not in protocol.normalize(item['term']):
                continue
            try:
                payload = self._load_payload(item)
            except Exception:
                continue
            figs = _extract_figures(payload)
            nid = item['note_id']
            stamp = self._local_stamp(item['_job_id']) if item['source'] == 'local' else self._remote_stamp()
            meta_text = protocol.normalize(f"{item['course_title']} {item['date']} {item['title']}")
            cached_s = self._search_cache.get(nid)
            if cached_s and cached_s[0] == stamp:
                lines, full_norm = cached_s[1], cached_s[2]
                self._search_cache.move_to_end(nid)
            else:
                summary_text = str(payload.get('summary') or '')
                lines = protocol.build_search_lines(summary_text)
                full_norm = protocol.normalize(summary_text)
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
                        best_excerpt = protocol.make_excerpt(cleaned, needle)
                        if best_score == 120:
                            break
                elif tokens and all(tok in norm_line for tok in tokens):
                    score = 95 if is_heading else 80
                    if score > best_score:
                        best_score = score
                        best_heading = heading
                        best_excerpt = protocol.make_excerpt(cleaned, tokens[0])

            if best_score == 0 and tokens and all(tok in full_norm for tok in tokens):
                best_score = 65
                for _is_h, heading, cleaned, norm_line in lines:
                    if any(tok in norm_line for tok in tokens):
                        best_heading = heading
                        best_excerpt = protocol.make_excerpt(cleaned, tokens[0])
                        break

            if best_score == 0 and include_transcript:
                transcript_text = str(payload.get('transcript') or '')
                t_norm = protocol.normalize(transcript_text)
                if needle in t_norm or (tokens and all(tok in t_norm for tok in tokens)):
                    best_score = 55
                    best_heading = '课堂转录'
                    best_excerpt = protocol.make_excerpt(transcript_text, needle if needle in t_norm else tokens[0])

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
                'timestamp': protocol.format_clock(fig.get('seconds')),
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
                    for a in ann_mod.list_active(self._annotations_store(key), lecture_key=lkey, note_id=canonical_id)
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
        canonical_id = note_id
        if note_id and str(note_id).strip():
            try:
                canonical_id, item, _ = self._resolve_target(note_id)
                lecture_key = ann_mod.canonical_lecture_key(sub_id=item.get('sub_id'), note_id=canonical_id)
            except Exception:
                lecture_key = ann_mod.canonical_lecture_key(note_id=note_id)

        items = ann_mod.list_active(
            self._annotations_store(key),
            lecture_key=lecture_key,
            note_id=canonical_id,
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
            resolved_nid = ann_mod.resolved_note_id(rec, by_sub.get(lkey))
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
            'timestamp': protocol.format_clock(chosen_fig.get('seconds')),
            'mime': mime,
            'data': data,
        }


TOOLS = protocol.build_tools(
    sources=('all', 'data', 'local'),
    note_id_description='Canonical note_id (e.g. data:722397 or local:123) or sub_id.',
)
serve_stdio = protocol.serve_stdio


class MCPServer(protocol.MCPServer):
    def __init__(self, repo: NotesRepository):
        super().__init__(repo, TOOLS, (Refused, ClientError))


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

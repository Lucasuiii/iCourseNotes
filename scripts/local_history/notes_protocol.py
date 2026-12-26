"""Shared read-only MCP stdio protocol helpers for iCourseNotes."""
from __future__ import annotations

import contextlib
import json
import re
import sys
import unicodedata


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


def normalize(text: object) -> str:
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', str(text or '')).lower()).strip()


def format_clock(seconds: object) -> str:
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or seconds < 0:
        return ''
    total = int(seconds)
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f'{h}:{m:02d}:{s:02d}' if h else f'{m:02d}:{s:02d}'


def clean_line(raw: str) -> tuple[bool, str]:
    source = raw.strip()
    if not source or source.startswith('<') or source.startswith('!['):
        return False, ''
    is_heading = bool(re.match(r'^#{1,6}\s+', source))
    text = re.sub(r'^(?:#{1,6}|>|[-+]|\d+\.)\s+', '', source)
    text = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', text)
    text = text.replace('**', '').replace('`', '').replace('$', '')
    text = re.sub(r'\s+', ' ', text).strip()
    return is_heading, text


def build_search_lines(text: str) -> list[tuple[bool, str, str, str]]:
    heading = ''
    headings: list[tuple[bool, str, str, str]] = []
    body: list[tuple[bool, str, str, str]] = []
    for raw in str(text or '').splitlines():
        is_heading, cleaned = clean_line(raw)
        if not cleaned:
            continue
        if is_heading:
            heading = cleaned
            headings.append((True, heading, cleaned, normalize(cleaned)))
        else:
            body.append((False, heading, cleaned, normalize(cleaned)))
    return headings + body


def make_excerpt(text: str, needle: str, radius: int = 75) -> str:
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


def build_tools(sources: tuple[str, ...], note_id_description: str) -> list[dict]:
    return [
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
                        'enum': list(sources),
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
                    'note_id': {'type': 'string', 'description': note_id_description},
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
    def __init__(self, repo, tools: list[dict], refused_errors):
        self.repo = repo
        self.tools = tools
        self.refused_errors = refused_errors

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
                return self._result(req_id, {'tools': self.tools})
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
        except self.refused_errors as exc:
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

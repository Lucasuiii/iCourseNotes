from __future__ import annotations

from pathlib import Path
import re
from typing import Any, Callable

from windows_app import note_features
from windows_app.rpc_errors import RpcError, INVALID_PARAMS


def _markdown_options(params: dict[str, Any]) -> dict[str, bool]:
    return {
        'include_annotations': bool(params.get('include_annotations', True)),
        'handouts': bool(params.get('handouts', True)),
        'images': bool(params.get('images', True)),
        'transcript': bool(params.get('transcript', False)),
    }


class NoteHandlers:
    def __init__(self, controller: Callable[[], Any]) -> None:
        self.controller = controller

    def search(self, params: dict[str, Any]) -> dict[str, Any]:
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

    def plan_export_paths(self, params: dict[str, Any]) -> dict[str, Any]:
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

    def export_markdown(self, params: dict[str, Any]) -> dict[str, Any]:
        self.controller().export_markdown(
            str(params['note_id']),
            str(params['path']),
            **_markdown_options(params),
        )
        return {'ok': True, 'path': str(params['path'])}

    def export_markdown_batch(self, params: dict[str, Any]) -> dict[str, Any]:
        note_ids = list(params.get('note_ids') or [])
        out_dir = Path(str(params['directory']))
        exported = note_features.export_markdown_batch(
            self.controller(),
            note_ids,
            out_dir,
            **_markdown_options(params),
        )
        return {'ok': True, 'count': len(exported), 'paths': exported}

    def export_payload(self, params: dict[str, Any]) -> dict[str, Any]:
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

    def merge_pdf(self, params: dict[str, Any]) -> dict[str, Any]:
        raw_items = list(params.get('items') or [])
        entries: list[tuple[dict[str, Any], str]] = []
        for item in raw_items:
            if isinstance(item, dict) and 'path' in item:
                entries.append((dict(item.get('note') or {}), str(item['path'])))
            elif isinstance(item, (list, tuple)) and len(item) == 2:
                entries.append((dict(item[0] or {}), str(item[1])))
            else:
                raise RpcError(INVALID_PARAMS, 'merge_pdf items 格式无效。')
        output = str(params['output_path'])
        Path(output).parent.mkdir(parents=True, exist_ok=True)
        note_features.merge_pdf(entries, output)
        return {'ok': True, 'path': output}

    def related_corpus(self, params: dict[str, Any]) -> Any:
        ctrl = self.controller()
        raw_catalog = params.get('catalog')
        if raw_catalog is None:
            raw_catalog = ctrl.list_notes() or []
        elif not isinstance(raw_catalog, list):
            raise RpcError(INVALID_PARAMS, 'catalog 必须为列表。')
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

    def annotation_upsert(self, params: dict[str, Any]) -> Any:
        payload = params['payload'] if 'payload' in params else params
        if not isinstance(payload, dict):
            raise RpcError(INVALID_PARAMS, 'annotation payload 必须为对象。')
        try:
            return self.controller().upsert_annotation(dict(payload))
        except ValueError as err:
            raise RpcError(INVALID_PARAMS, str(err)) from None

    def annotation_delete(self, params: dict[str, Any]) -> Any:
        try:
            return self.controller().delete_annotation(str(params['id']))
        except ValueError as err:
            raise RpcError(INVALID_PARAMS, str(err)) from None

    def export_annotations_markdown(self, params: dict[str, Any]) -> dict[str, Any]:
        path = str(params['path'])
        items = params.get('items')
        if items is not None and not isinstance(items, list):
            raise RpcError(INVALID_PARAMS, 'items 必须为列表。')
        title = str(params.get('title') or '课程标记与疑点汇总')
        self.controller().export_annotations_markdown(path, items=items, title=title)
        return {'ok': True, 'path': path}

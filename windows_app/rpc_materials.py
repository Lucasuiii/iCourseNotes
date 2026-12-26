from __future__ import annotations

from pathlib import Path
import threading
from typing import Any, Callable

from windows_app import rpc_contracts as contracts
from windows_app.settings import ClientError
from windows_app.rpc_errors import RpcError, APP_ERROR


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


class MaterialHandlers:
    def __init__(self, controller: Callable[[], Any]) -> None:
        self.controller = controller
        self._materials_lock = threading.Lock()

    def references(self, _params: dict[str, Any]) -> Any:
        with self._materials_lock:
            return _enrich_material_references(self.controller().materials.references())

    def add(self, params: dict[str, Any]) -> dict[str, Any]:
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

    def save(self, params: dict[str, Any]) -> dict[str, Any]:
        course = str(params['course'])
        files = [
            contracts.canonical_material_ref(item)
            for item in (params.get('files') or [])
            if isinstance(item, dict)
        ]
        with self._materials_lock:
            ctrl = self.controller()
            ctrl.materials.save(course, files)
            return {'ok': True, 'references': _enrich_material_references(ctrl.materials.references())}

    def generate(self, params: dict[str, Any]) -> dict[str, Any]:
        from src.ai.handouts import InvalidHandout
        from windows_app.materials import page_numbers
        note_id = str(params['note_id'])
        plan = dict(params['plan'])
        if 'page_range' in plan:
            if 'numbers' in plan:
                raise ClientError('请只选择一种选页方式。')
            plan['numbers'] = page_numbers(plan.pop('page_range'))
        elif 'numbers' in plan:
            numbers = plan['numbers']
            if not isinstance(numbers, list) or any(type(n) is not int or n < 1 for n in numbers):
                raise ClientError('页码必须为正整数。')
            if len(numbers) > 24:
                raise ClientError('每讲最多 24 页。')
        if isinstance(plan.get('file'), dict):
            plan['file'] = contracts.canonical_material_ref(plan['file'])
        ctrl = self.controller()
        # Do not hold `_materials_lock` across multi-minute PDF rendering and LLM calls;
        # `Materials.generate` verifies base note identity before saving atomically.
        try:
            ctrl.materials.generate(ctrl, note_id, plan)
        except InvalidHandout as err:
            raise RpcError(APP_ERROR, str(err), {'error_type': 'InvalidHandout'}) from None
        return {'ok': True, 'note': contracts.normalize_note(ctrl.display_note(note_id))}

    def restore(self, params: dict[str, Any]) -> dict[str, Any]:
        note_id = str(params['note_id'])
        with self._materials_lock:
            ctrl = self.controller()
            ctrl.materials.restore(note_id)
            return {'ok': True, 'note': contracts.normalize_note(ctrl.display_note(note_id))}

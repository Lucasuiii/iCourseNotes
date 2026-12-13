"""Bridge commands for encrypted personal note annotations."""
from __future__ import annotations

import json
import sys

from bridge_runtime import Workspace


def cmd_annotations_list(b: Workspace, args):
    mod = b.annotations_module()
    store = b.annotations_store()
    items = mod.list_active(
        store,
        lecture_key=getattr(args, 'lecture_key', None),
        course=getattr(args, 'course', None),
        tag=getattr(args, 'tag', None),
        unresolved_only=bool(getattr(args, 'unresolved_only', False)),
    )
    b.out({'ok': True, 'annotations': items})


def cmd_annotations_upsert(b: Workspace, args):
    raw = sys.stdin.read()
    if not raw or not raw.strip():
        raise b.Refused('缺少批注内容')
    try:
        payload = json.loads(raw)
    except ValueError:
        raise b.Refused('批注数据格式无效') from None
    mod = b.annotations_module()
    try:
        saved = mod.upsert_item(b.annotations_store(), payload)
    except ValueError as exc:
        raise b.Refused(f'批注校验未通过：{exc}') from None
    b.out({'ok': True, 'annotation': saved})


def cmd_annotations_delete(b: Workspace, args):
    mod = b.annotations_module()
    try:
        removed = mod.delete_item(b.annotations_store(), args.id)
    except ValueError:
        raise b.Refused('批注编号无效') from None
    b.out({'ok': True, 'deleted': removed})

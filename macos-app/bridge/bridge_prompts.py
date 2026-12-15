"""Bridge commands for cross-workspace summary prompt preferences."""
from __future__ import annotations

import json
import sys

from bridge_runtime import Workspace


def _prompts_module(b: Workspace):
    try:
        from src.ai import summary_prompts
        return summary_prompts
    except ImportError:
        source = str(b.active_source())
        if source not in sys.path:
            sys.path.insert(0, source)
        from src.ai import summary_prompts
        return summary_prompts


def cmd_summary_prompts_get(b: Workspace, _args):
    mod = _prompts_module(b)
    try:
        snapshot = mod.prompt_snapshot()
    except ValueError as exc:
        raise b.Refused(str(exc)) from None
    b.out({'ok': True, **snapshot})


def cmd_summary_prompts_save(b: Workspace, _args):
    raw = sys.stdin.read()
    if not raw or not raw.strip():
        raise b.Refused('缺少提示词配置内容')
    try:
        payload = json.loads(raw)
    except ValueError:
        raise b.Refused('提示词配置 JSON 格式无效') from None
    mod = _prompts_module(b)
    try:
        mod.save_config(payload)
        snapshot = mod.prompt_snapshot()
    except ValueError as exc:
        raise b.Refused(f'提示词校验未通过：{exc}') from None
    b.out({'ok': True, **snapshot})

"""Tests for the cross-workspace summary prompt bridge commands."""
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

SRC_ROOT = Path(__file__).resolve().parents[3]
BRIDGE_ROOT = Path(__file__).resolve().parents[1]
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))
if str(BRIDGE_ROOT) not in sys.path:
    sys.path.insert(0, str(BRIDGE_ROOT))

import bridge_prompts
from bridge_runtime import Refused, Workspace


class SummaryPromptsBridgeTests(unittest.TestCase):
    def test_get_and_save_via_bridge_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "summary-prompts.json"
            b = Workspace(tmp)
            b.out = Mock()
            with patch.dict(os.environ, {"ICOURSE_SUMMARY_PROMPTS_FILE": str(cfg)}):
                bridge_prompts.cmd_summary_prompts_get(b, None)
                snap = b.out.call_args.args[0]
                self.assertTrue(snap["ok"])
                self.assertTrue(snap["using_default_profile"])
                self.assertIn("System Contract", snap["contract_preview"])

                payload = json.dumps({
                    "personal_profile": "每节开头先列 3 条核心结论。",
                    "course_instructions": {
                        "40188": {"course_title": "数学分析（三）", "instructions": "一致性收敛判定要写出完整 M 函数构造。"}
                    },
                }, ensure_ascii=False)
                with patch.object(sys, "stdin", StringIO(payload)):
                    bridge_prompts.cmd_summary_prompts_save(b, None)
                saved = b.out.call_args.args[0]
                self.assertTrue(saved["ok"])
                self.assertFalse(saved["using_default_profile"])
                self.assertEqual(saved["course_instructions"]["40188"]["course_title"], "数学分析（三）")

                # Invalid payload fails closed with Refused.
                with patch.object(sys, "stdin", StringIO("{bad json")):
                    with self.assertRaises(Refused):
                        bridge_prompts.cmd_summary_prompts_save(b, None)

    def test_personal_workspace_allows_summary_prompts_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "summary-prompts.json"
            env = dict(
                os.environ,
                ICOURSE_PERSONAL="1",
                ICOURSE_PROJECT_ROOT=tmp,
                ICOURSE_ENGINE_ROOT=str(SRC_ROOT),
                ICOURSE_SUMMARY_PROMPTS_FILE=str(cfg),
            )
            proc = subprocess.run(
                [sys.executable, str(BRIDGE_ROOT / "app_bridge.py"), "summary-prompts-get"],
                capture_output=True, text=True, env=env, cwd=str(SRC_ROOT),
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout)
            self.assertTrue(out["ok"])
            self.assertTrue(out["using_default_profile"])

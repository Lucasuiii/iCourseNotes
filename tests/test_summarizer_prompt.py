import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from src.ai import summary_prompts
from src.ai.summarizer import Summarizer, load_system_prompt


class SummarizerPromptTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.enterContext(patch.dict(os.environ, {
            "ICOURSE_SUMMARY_PROMPTS_FILE": str(Path(directory.name) / "summary-prompts.json"),
        }))

    def test_constructor_course_is_used_for_direct_calls_and_identity(self):
        summary_prompts.save_config({"course_instructions": {"123": "课程甲要求", "456": "课程乙要求"}})
        with patch("src.ai.summarizer.is_agy_enabled", return_value=True), \
             patch("src.ai.summarizer.config.resolve_model_providers", return_value=[]), \
             patch("src.ai.summarizer.summarize_with_agy", return_value=("正文", "mock")) as agy:
            summarizer = Summarizer(course_id="123", course_title="数学")
            summarizer.summarize("数学", "材料")
            self.assertIn("课程甲要求", agy.call_args.args[0])
            expected = hashlib.sha256(summarizer.system_prompt.encode()).hexdigest()
            self.assertEqual(summarizer.configuration("summary")["prompt_sha256"], expected)
            summarizer.summarize("历史", "材料", course_id="456")
            self.assertIn("课程乙要求", agy.call_args.args[0])
            self.assertNotIn("课程甲要求", agy.call_args.args[0])

    def test_default_prompt_is_external_markdown(self):
        prompt = load_system_prompt()
        self.assertIn("课程助教", prompt)
        self.assertIn("沿教师实际讲授的推进顺序", prompt)
        self.assertIn("补充说明", prompt)
        self.assertIn("原始材料此处不清晰", prompt)
        self.assertIn("Markdown", prompt)
        self.assertIn("使用 `**...**` 适量标记", prompt)
        self.assertIn("同一术语只在首次出现时标记", prompt)
        self.assertIn("不要标记整句、整段", prompt)
        self.assertNotIn("加粗小标题", prompt)
        self.assertIn("按教师实际采用的方法复原", prompt)
        self.assertIn("不得改用另一种证明", prompt)
        self.assertIn("材料中未清晰展开", prompt)
        self.assertIn("是否沿用了课堂的方法", prompt)

    def test_default_and_custom_share_evidence_and_output_rules(self):
        contract = summary_prompts.load_contract()
        self.assertIn("由已知条件直接推出的必要步骤", contract)
        self.assertIn("不代写证明或答案", contract)
        self.assertIn("<lecture_title>", contract)
        self.assertIn("### 课程事项提醒", contract)
        self.assertIn("KaTeX", contract)
        self.assertIn("分步", summary_prompts.load_default_profile())
        self.assertEqual(load_system_prompt(), contract + "\n\n" + summary_prompts.load_default_profile())
        self.assertTrue(summary_prompts.assemble_summary_prompt(config={"personal_profile":"简洁"}).startswith(contract))

    def test_named_styles_select_by_id_and_keep_other_drafts_out_of_model_input(self):
        styles = [{"id": "a", "name": "提纲", "content": "突出定理"},
                  {"id": "b", "name": "细读", "content": "解释背景"}]
        cfg = {"profiles": styles, "active_profile": "a", "course_instructions": {"12": "列出条件"}}
        summary_prompts.save_config(cfg)
        sent = load_system_prompt(course_id="12")
        self.assertIn("突出定理", sent)
        self.assertIn("列出条件", sent)
        self.assertNotIn("解释背景", sent)
        styles[0]["name"] = "速查"
        styles[1]["content"] = "仅用英文"
        summary_prompts.save_config(cfg)
        self.assertEqual(sent, load_system_prompt(course_id="12"))
        summary_prompts.save_config(dict(cfg, active_profile="b"))
        self.assertIn("仅用英文", load_system_prompt())
        summary_prompts.save_config(dict(cfg, active_profile="default"))
        self.assertIn(summary_prompts.load_default_profile(), load_system_prompt())
        self.assertEqual(summary_prompts.prompt_snapshot()["profiles"], styles)
        self.assertIn("列出条件", load_system_prompt(course_id="12"))

    def test_old_profile_migrates_without_writing_until_save(self):
        path = summary_prompts.config_path()
        legacy = '{"schema":1,"personal_profile":"我的旧习惯","course_instructions":{"1":"细讲"}}'
        path.write_text(legacy, encoding="utf-8")
        snap = summary_prompts.prompt_snapshot()
        self.assertEqual(path.read_text(encoding="utf-8"), legacy)
        self.assertEqual(snap["active_profile"], snap["profiles"][0]["id"])
        self.assertEqual(snap["profiles"][0]["content"], "我的旧习惯")
        summary_prompts.save_config(snap)
        self.assertIn("细讲", load_system_prompt(course_id="1"))
        self.assertIn("我的旧习惯", load_system_prompt())

    def test_invalid_style_cannot_replace_saved_list(self):
        style = {"id": "a", "name": "Proof", "content": "短证明"}
        cfg = {"profiles": [style], "active_profile": "a"}
        summary_prompts.save_config(cfg)
        for entries in (
            [style, dict(style, id="b", name=" proof ")],
            [style, dict(style, name="其他")],
            [dict(style, id="default")],
            [dict(style, name="")],
            [dict(style, name="默认笔记")],
            [dict(style, content="长" * 2001)],
        ):
            with self.assertRaises(ValueError):
                summary_prompts.save_config(dict(cfg, profiles=entries))
        with self.assertRaises(ValueError):
            summary_prompts.save_config(dict(cfg, active_profile="missing"))
        self.assertEqual(summary_prompts.load_config()["profiles"], [style])

    def test_outline_keeps_the_same_instructions_on_both_plain_routes(self):
        style = {"id": "a", "name": "考前提纲", "content": "优先列出结论与适用条件"}
        summary_prompts.save_config({"profiles": [style], "active_profile": "a"})
        with patch("src.ai.summarizer.is_agy_enabled", return_value=True), \
             patch("src.ai.summarizer.config.resolve_model_providers", return_value=[]), \
             patch("src.ai.summarizer.summarize_with_agy", return_value=("正文", "mock")) as agy:
            summarizer = Summarizer()
            client = MagicMock()
            client.chat.completions.create.return_value = SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="正文"))], usage=None)
            summarizer._call_llm(client, "mock", "课程", "课堂材料")
            summarizer.summarize("课程", "课堂材料")
            system, user = client.chat.completions.create.call_args.kwargs["messages"]
            self.assertIn(style["content"], system["content"])
            self.assertNotIn("详细、连贯", user["content"])
            self.assertEqual(agy.call_args.args[0], system["content"] + "\n\n" + user["content"])

    def test_custom_prompt_file_is_loaded(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "prompt.md"
            path.write_text("custom prompt", encoding="utf-8")
            self.assertEqual(load_system_prompt(path), "custom prompt")

    def test_empty_prompt_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "prompt.md"
            path.write_text("\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_system_prompt(path)

    def test_model_request_uses_material_boundary_without_length_target(self):
        client = MagicMock()
        client.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(
                message=SimpleNamespace(content="### 第一部分\n\n笔记")
            )],
            usage=None,
        )
        summarizer = Summarizer.__new__(Summarizer)
        summarizer.system_prompt = "system prompt"

        result = summarizer._call_llm(client, "test-model", "课程 A", "原始内容")

        self.assertEqual(result, "### 第一部分\n\n笔记")
        kwargs = client.chat.completions.create.call_args.kwargs
        user_message = kwargs["messages"][1]["content"]
        self.assertIn("<course_material>\n原始内容\n</course_material>", user_message)
        self.assertNotIn("字符数", user_message)
        self.assertEqual(kwargs["temperature"], 0.2)

    def test_course_terms_are_separate_from_unchanged_material(self):
        client = MagicMock()
        client.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="笔记"))],
            usage=None,
        )
        summarizer = Summarizer.__new__(Summarizer)
        summarizer.system_prompt = load_system_prompt()
        with patch("src.ai.course_glossary.course_terms",return_value=["希尔伯特矩阵"]):
            summarizer._call_llm(client, "model", "示例课程", "劳动举证")
        message = client.chat.completions.create.call_args.kwargs["messages"][1]["content"]
        self.assertIn("<course_material>\n劳动举证\n</course_material>", message)
        self.assertIn("<terminology_reference>", message)
        self.assertIn("希尔伯特矩阵", message)
        self.assertIn("不得全局强制替换", summarizer.system_prompt)
        client.chat.completions.create.assert_called_once()

    def test_three_layer_prompt_priority_and_per_course_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "summary-prompts.json"
            with patch.dict(os.environ, {"ICOURSE_SUMMARY_PROMPTS_FILE": str(cfg_path)}):
                saved = summary_prompts.save_config({
                    "personal_profile": "每节先用两句话给出核心结论，再用列表展开。",
                    "course_instructions": {
                        "38102": {
                            "course_title": "高等代数（上）",
                            "term_label": "2026–2027 秋季学期",
                            "instructions": "所有定理需附适用前提与典型反例。",
                        },
                        "39411": {
                            "course_title": "概率论",
                            "instructions": "",
                        },
                    },
                })
                self.assertEqual(set(saved["course_instructions"]), {"38102"})
                self.assertEqual(saved["course_instructions"]["38102"]["term_label"], "2026–2027 秋季学期")

                prompt_math = load_system_prompt(course_id="38102", course_title="高等代数（上）")
                prompt_other = load_system_prompt(course_id="99999", course_title="其他课程")
                self.assertIn("System Contract > Course Instructions > Personal Profile", prompt_math)
                self.assertIn("<personal_profile>\n每节先用两句话给出核心结论，再用列表展开。\n</personal_profile>", prompt_math)
                self.assertIn('<course_instructions course="高等代数（上）">\n所有定理需附适用前提与典型反例。\n</course_instructions>', prompt_math)
                self.assertNotIn("<course_instructions", prompt_other)
                self.assertIn("不得改用另一种证明", prompt_math)

                summarizer = Summarizer.__new__(Summarizer)
                summarizer._base_course_id = None
                summarizer._base_course_title = None
                summarizer.system_prompt = load_system_prompt()
                summarizer._default_system_prompt = summarizer.system_prompt
                summarizer.use_agy = False
                summarizer.providers = []
                summarizer._clients = {}

                cfg_38102 = summarizer.configuration("summary", course_id="38102")
                cfg_99999 = summarizer.configuration("summary", course_id="99999")
                self.assertNotEqual(cfg_38102["prompt_sha256"], cfg_99999["prompt_sha256"])
                self.assertEqual(cfg_38102["contract_sha256"], cfg_99999["contract_sha256"])

                # Updating course 38102 instructions leaves course 99999 identity unchanged.
                summary_prompts.save_config({
                    "personal_profile": "每节先用两句话给出核心结论，再用列表展开。",
                    "course_instructions": {
                        "38102": {"course_title": "高等代数（上）", "instructions": "补充矩阵分解的维数验证。"}
                    },
                })
                cfg_38102_v2 = summarizer.configuration("summary", course_id="38102")
                cfg_99999_v2 = summarizer.configuration("summary", course_id="99999")
                self.assertNotEqual(cfg_38102_v2["prompt_sha256"], cfg_38102["prompt_sha256"])
                self.assertEqual(cfg_99999_v2["prompt_sha256"], cfg_99999["prompt_sha256"])

    def test_profile_validation_and_reset_to_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "summary-prompts.json"
            with patch.dict(os.environ, {"ICOURSE_SUMMARY_PROMPTS_FILE": str(cfg_path)}):
                with self.assertRaises(ValueError):
                    summary_prompts.save_config({"personal_profile": "x" * (summary_prompts.MAX_USER_PROMPT_CHARS + 1)})
                # Saving identical text to built-in default collapses back to None (using default).
                default_text = summary_prompts.load_default_profile()
                saved = summary_prompts.save_config({"personal_profile": default_text, "course_instructions": {}})
                self.assertIsNone(saved["personal_profile"])
                snap = summary_prompts.prompt_snapshot()
                self.assertTrue(snap["using_default_profile"])
                self.assertEqual(snap["profiles"], [])

                # Empty custom personal_profile is preserved rather than snapping back to default.
                saved_empty = summary_prompts.save_config({"personal_profile": "", "course_instructions": {}})
                self.assertEqual(saved_empty["personal_profile"], "")
                snap_empty = summary_prompts.prompt_snapshot()
                self.assertFalse(snap_empty["using_default_profile"])
                self.assertIn("课程助教", summary_prompts.assemble_summary_prompt())

    def test_summarizer_routes_course_prompt_to_llm_and_runner(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "summary-prompts.json"
            with patch.dict(os.environ, {"ICOURSE_SUMMARY_PROMPTS_FILE": str(cfg_path)}):
                summary_prompts.save_config({
                    "personal_profile": "使用中英双语术语。",
                    "course_instructions": {"38102": {"course_title": "高代", "instructions": "标注线性映射核与像。"}},
                })
                client = MagicMock()
                client.chat.completions.create.return_value = SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content="<lecture_title>线性映射</lecture_title>\n\n### 正文"))],
                    usage=None,
                )
                summarizer = Summarizer.__new__(Summarizer)
                summarizer._base_course_id = None
                summarizer._base_course_title = None
                summarizer.system_prompt = load_system_prompt()
                summarizer._default_system_prompt = summarizer.system_prompt
                summarizer.use_agy = False
                summarizer.providers = [{"name": "mock", "models": ["m1"]}]
                summarizer._clients = {"mock": client}

                summarizer.summarize("高代", "材料内容", course_id="38102")
                sent_system = client.chat.completions.create.call_args.kwargs["messages"][0]["content"]
                self.assertIn("标注线性映射核与像。", sent_system)
                self.assertIn("使用中英双语术语。", sent_system)

                from src.pipeline.lecture_runner import LectureRunner
                runner = LectureRunner(None, MagicMock(), None, None, summarizer, MagicMock())
                runner._homework_course_id = "38102"
                ids_course = runner._artifact_identities("transcript text")
                runner._homework_course_id = "99999"
                ids_other = runner._artifact_identities("transcript text")
                self.assertNotEqual(ids_course["summary"], ids_other["summary"])

                runner._homework_course_id = "38102"
                runner._freeze_summary_prompt("38102", "运行时课程名")
                frozen = runner._summary_prompt
                self.assertIn('course="运行时课程名"', frozen)
                summary_prompts.save_config({"personal_profile": "切换风格"})
                expected = hashlib.sha256(frozen.encode()).hexdigest()
                self.assertEqual(runner._model_configuration("summary")["prompt_sha256"], expected)
                summarizer.summarize("运行时课程名", "材料", system_prompt=frozen)
                self.assertEqual(client.chat.completions.create.call_args.kwargs["messages"][0]["content"], frozen)
                summarizer.use_agy, summarizer.providers = True, []
                with patch("src.ai.summarizer.summarize_with_agy", side_effect=[("not json", "m"), ("正文", "m")]) as agy:
                    summarizer.summarize_with_keywords("运行时课程名", "材料", {}, [], system_prompt=frozen)
                    self.assertEqual(agy.call_count, 2)
                    self.assertTrue(all(call.args[0].startswith(frozen) for call in agy.call_args_list))


if __name__ == "__main__":
    unittest.main()

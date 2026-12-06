"""Token 计算只使用匿名替身，不下载 tokenizer 或执行模型。"""
import importlib.util
import tempfile
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "skills/mia-eval/scripts/token_usage.py"
spec = importlib.util.spec_from_file_location("token_usage_under_test", SOURCE)
tokens = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tokens)


class FakeTokenizer:
    def apply_chat_template(self, messages, **kwargs):
        self.messages, self.kwargs = messages, kwargs
        return [1] * 42


class TokenUsageTests(unittest.TestCase):
    def row(self, key="invocation-a", p=100, c=20):
        return {"invocation_id": key, "scope": "main_agent", "terminal": True,
                "usage": {"prompt_tokens": p, "completion_tokens": c, "total_tokens": p + c},
                "evidence_refs": ["usage-a"]}

    def context(self):
        return {"model": "synthetic-model", "tokenizer_model": "synthetic-model",
                "model_match_verified": True, "template_fields_verified": True, "complete": True, "text_only": True,
                "messages": [{"role": "system", "content": "匿名系统提示"},
                             {"role": "user", "content": "匿名输入"},
                             {"role": "assistant", "content": "匿名最终输出"}],
                "tools": [], "evidence_refs": ["last-prompt", "final-output"]}

    def test_sum_distinct_invocations_including_identical_usage(self):
        result = tokens.cumulative([self.row(), self.row("invocation-b")], True)
        self.assertEqual(result["total_tokens"], 240)
        self.assertEqual(result["prompt_tokens"], 200)
        self.assertEqual(result["status"], "measured")

    def test_duplicate_snapshots_rejected(self):
        self.assertEqual(tokens.cumulative([self.row(), self.row()], True)["status"], "unknown")

    def test_missing_partial_wrong_scope_non_terminal_or_conflicting_usage(self):
        for key, value in (("scope", "child"), ("terminal", False), ("evidence_refs", [])):
            row = self.row()
            row[key] = value
            self.assertEqual(tokens.cumulative([row], True)["status"], "unknown")
        for value in (None, True, -1, 1.5):
            row = self.row()
            row["usage"]["prompt_tokens"] = value
            self.assertIsNone(tokens.cumulative([row], True)["total_tokens"])
        row = self.row()
        row["usage"]["total_tokens"] = 999
        self.assertEqual(tokens.cumulative([row], True)["status"], "unknown")
        self.assertEqual(tokens.cumulative([self.row()], False)["status"], "unknown")
        self.assertEqual(tokens.cumulative([], True)["status"], "unknown")

    def test_zero_is_known(self):
        self.assertEqual(tokens.cumulative([self.row(p=0, c=0)], True)["total_tokens"], 0)

    def test_estimate_includes_final_assistant_and_tools(self):
        context, tokenizer = self.context(), FakeTokenizer()
        context["tools"] = [{"type": "function", "function": {"name": "synthetic_tool"}}]
        result = tokens.estimate(context, tokenizer, "synthetic-tokenizer")
        self.assertEqual(result["tokens"], 42)
        self.assertEqual(result["status"], "estimated")
        self.assertEqual(tokenizer.messages[-1]["role"], "assistant")
        self.assertEqual(tokenizer.kwargs["tools"], context["tools"])
        self.assertFalse(tokenizer.kwargs["add_generation_prompt"])

    def test_missing_tokenizer_or_model_match_is_unknown(self):
        self.assertEqual(tokens.estimate(self.context())["status"], "unknown")
        for key, value in (("tokenizer_model", "different"), ("model_match_verified", False),
                           ("template_fields_verified", False), ("complete", False), ("text_only", False), ("evidence_refs", [])):
            context = self.context()
            context[key] = value
            self.assertIsNone(tokens.estimate(context, FakeTokenizer(), "synthetic")["tokens"])

    def test_multimodal_opaque_blocks_or_missing_output_are_not_counted_as_text(self):
        for final in ({"role": "assistant", "content": [{"type": "image_url"}]},
                      {"role": "assistant", "content": "", "encrypted_content": "opaque"},
                      {"role": "user", "content": "no output"}):
            context = self.context()
            context["messages"][-1] = final
            self.assertEqual(tokens.estimate(context, FakeTokenizer(), "synthetic")["status"], "unknown")

    def test_template_failure_keeps_usage_unknown(self):
        class Broken:
            def apply_chat_template(self, *args, **kwargs):
                raise ValueError("unsupported template")
        self.assertEqual(tokens.estimate(self.context(), Broken(), "synthetic")["status"], "unknown")

    def test_tokenizer_symlink_rejected_before_loading_dependency(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / "resource").write_text("anonymous")
            (root / "link").symlink_to(root / "resource")
            with self.assertRaises(ValueError):
                tokens.local_tokenizer(root)


if __name__ == "__main__":
    unittest.main()

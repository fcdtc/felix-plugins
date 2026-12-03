"""unslop 规则检查回归；使用合成文稿，不调用模型或网络。"""

import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "skills/unslop/scripts/tone_lint.py"
SPEC = importlib.util.spec_from_file_location("unslop_tone_lint", SCRIPT)
linter = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(linter)


class ToneLintTests(unittest.TestCase):
    def cli(self, *args, text=None):
        return subprocess.run(
            [sys.executable, "-I", "-B", str(SCRIPT), *map(str, args)],
            input=text, text=True, capture_output=True,
        )

    def test_each_rule_matches_its_own_sample(self):
        for rule in linter.RULES:
            with self.subTest(rule=rule.number):
                warnings = linter.find_warnings(rule.sample)
                self.assertTrue(any(w.rule == rule.number for w in warnings))

    def test_normal_prose_uncertainty_and_real_percentage_are_kept(self):
        text = "我在本机试用了这个功能，感觉更方便。\n可能与缓存有关。\n100% 的测试通过。\n数学中的向量表示方向和大小。"
        self.assertEqual(linter.find_warnings(text), [])

    def test_each_rule_reports_at_most_once_per_line(self):
        warnings = linter.find_warnings("赋能团队，助力产品，全方位支持。")
        self.assertEqual([w.rule for w in warnings], [7])

    def test_multiple_rules_report_in_original_line_order(self):
        warnings = linter.find_warnings("普通正文。\n未来可期，平台赋能。\n专家认为有用。")
        self.assertEqual([(w.line, w.rule) for w in warnings], [(2, 7), (2, 25), (3, 5)])

    def test_one_contrast_does_not_warn(self):
        self.assertEqual(linter.find_warnings("不是覆盖原稿，而是保存副本。"), [])

    def test_contrasts_on_separate_lines(self):
        warnings = linter.find_warnings("不是随意调整，而是按记录修改。\n不会覆盖原稿，而是保存副本。")
        self.assertEqual([(w.line, w.rule) for w in warnings], [(1, 9), (2, 9)])

    def test_repeated_contrasts_on_same_line(self):
        warnings = linter.find_warnings("不是随意调整，而是按记录修改。不是覆盖原稿，而是保存副本。")
        self.assertEqual([(w.line, w.rule) for w in warnings], [(1, 9)])

    def test_fences_keep_original_line_numbers(self):
        text = "```text\n赋能\n```\n~~~\n封神\n~~~\n平台赋能。"
        self.assertEqual([(w.line, w.rule) for w in linter.find_warnings(text)], [(7, 7)])

    def test_shorter_or_different_fence_cannot_close_code_block(self):
        text = "````text\n```\n~~~\n赋能\n````\n平台赋能。"
        self.assertEqual([(w.line, w.rule) for w in linter.find_warnings(text)], [(6, 7)])

    def test_inline_code_supports_multiple_backticks_and_keeps_prose(self):
        text = "`赋能` 和 ``王炸 `code` 闭环`` 是代码，正文是平台赋能。"
        warnings = linter.find_warnings(text)
        self.assertEqual([w.rule for w in warnings], [7])
        self.assertNotIn("王炸", warnings[0].excerpt)

    def test_frontmatter_and_reference_definitions_are_skipped(self):
        text = "---\ntitle: 赋能\n---\n[来源]: https://example.com/封神\n平台赋能。"
        self.assertEqual([(w.line, w.rule) for w in linter.find_warnings(text)], [(5, 7)])

    def test_unclosed_frontmatter_does_not_hide_document(self):
        self.assertEqual([w.line for w in linter.find_warnings("---\n平台赋能。")], [2])

    def test_links_keep_labels_but_skip_destinations(self):
        text = "[资料](https://example.com/赋能)\n[资料][封神]\n<https://example.com/王炸>\n[赋能](https://example.com/)"
        self.assertEqual([(w.line, w.rule) for w in linter.find_warnings(text)], [(4, 7)])

    def test_html_skips_attributes_comments_and_hidden_content(self):
        text = '<!-- 赋能 -->\n<script>王炸</script><style>封神</style><pre>闭环</pre><code>助力</code><p title="赋能">普通正文</p>\n<p>平台赋能。</p>'
        self.assertEqual([(w.line, w.rule) for w in linter.find_warnings(text)], [(3, 7)])

    def test_multiline_html_skips_only_hidden_content_not_nearby_prose(self):
        text = '<SCRIPT>\n赋能\n</SCRIPT><p>专家认为有用。</p>\n<p>平台<span>赋能</span>。</p>'
        self.assertEqual([(w.line, w.rule) for w in linter.find_warnings(text)], [(3, 5), (4, 7)])

    def test_html_entities_are_decoded(self):
        warnings = linter.find_warnings("<p>&#x8d4b;&#x80fd;团队。</p>")
        self.assertEqual([w.rule for w in warnings], [7])

    def test_newline_entity_does_not_shift_source_line_numbers(self):
        warnings = linter.find_warnings("<p>&#10;平台赋能。</p>\n<p>未来可期。</p>")
        self.assertEqual([(w.line, w.rule) for w in warnings], [(1, 7), (2, 25)])

    def test_stdin_warns_but_returns_zero(self):
        result = self.cli("-", text="平台赋能。\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("WARN  -:1 [规则 7]", result.stdout)

    def test_clean_input_passes_without_claiming_quality(self):
        result = self.cli("-", text="加载器读取文件。")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("仍需通读复核", result.stdout)

    def test_multiple_files_are_read_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            files = [Path(temporary) / "a.md", Path(temporary) / "b.html"]
            contents = ["平台赋能。\n", "<p>未来可期。</p>\n"]
            for path, content in zip(files, contents):
                path.write_text(content, encoding="utf-8")
            result = self.cli(*files)
            self.assertEqual(result.returncode, 0, result.stderr)
            for path, content in zip(files, contents):
                self.assertIn(f"{path}:1", result.stdout)
                self.assertEqual(path.read_text(encoding="utf-8"), content)

    def test_read_errors_are_reported_and_do_not_claim_pass(self):
        with tempfile.TemporaryDirectory() as temporary:
            invalid = Path(temporary) / "invalid.txt"
            invalid.write_bytes(b"\xff")
            missing = Path(temporary) / "missing.md"
            result = self.cli(missing, invalid, "-", text="平台赋能。")
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stderr.count("ERROR"), 2)
            self.assertIn("WARN  -:1", result.stdout)
            self.assertNotIn("PASS", result.stdout)
            self.assertNotIn("Traceback", result.stderr)

    def test_missing_input_is_usage_error(self):
        result = self.cli()
        self.assertEqual(result.returncode, 2)
        self.assertIn("请提供文件路径", result.stderr)

    def test_self_test_ignores_input_paths(self):
        result = self.cli("--self-test", "/不存在的输入.md")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("PASS", result.stdout)


if __name__ == "__main__":
    unittest.main()

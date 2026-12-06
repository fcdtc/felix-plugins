"""Token 报告层契约与展示；匿名离线数据，不调用模型或平台。"""
import copy
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1] / "skills/mia-eval"
spec = importlib.util.spec_from_file_location("tokens_report_renderer", ROOT / "scripts/render_report.py")
renderer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(renderer)


class TokenReportTests(unittest.TestCase):
    def setUp(self):
        self.manifest, self.reports, self.synthesis = renderer.demo_data(version=4)
        self.report = self.reports["pass"]

    def validate(self, report=None):
        return renderer.validate_case(self.report if report is None else report, self.manifest)

    def stats(self, reports=None):
        return renderer.audit_statistics(self.manifest, self.reports if reports is None else reports)

    def summary(self, reports=None):
        return renderer.render_summary(self.manifest, self.reports if reports is None else reports, self.synthesis, set())

    def test_optional_v4_does_not_infer_old_metrics_or_mutate_report(self):
        self.report.pop("token_usage")
        self.report["metrics"].update(prompt_tokens=80000, completion_tokens=20000)
        before = copy.deepcopy(self.report)
        self.validate()
        stats = self.stats({"pass": self.report})["token_usage"]
        for item in stats.values():
            self.assertEqual(item, {"total_cases": 4, "known_cases": 0, "unknown_cases": 4,
                                    "sum_tokens": None, "mean_tokens": None})
        page = renderer.render_case(self.manifest, self.report)
        self.assertIn("无法统计", page)
        self.assertIn("无法估算", page)
        self.assertIn("80000", page)  # 旧资源表保留。
        self.assertEqual(self.report, before)

    def test_empty_usage_is_independent_and_unknown_fields_are_null(self):
        first, second = renderer.empty_token_usage(), renderer.empty_token_usage()
        first["cumulative"]["evidence_refs"].append("changed")
        self.assertEqual(second["cumulative"]["evidence_refs"], [])
        self.report["token_usage"] = second
        self.validate()
        for key, fields in (("cumulative", ("total_tokens", "prompt_tokens", "completion_tokens")),
                            ("context", ("tokens",))):
            for field in fields:
                with self.subTest(key=key, field=field):
                    report = copy.deepcopy(self.report)
                    report["token_usage"][key][field] = 0
                    with self.assertRaises(renderer.ContractError):
                        self.validate(report)

    def test_contract_rejects_invalid_values_and_missing_evidence(self):
        changes = [
            ("cumulative", "status", "estimated"), ("context", "status", "measured"),
            ("cumulative", "total_tokens", 1), ("context", "method", "character_ratio"),
            ("context", "model", ""), ("context", "tokenizer", ""), ("context", "method", ""),
        ]
        for key, fields in (("cumulative", ("total_tokens", "prompt_tokens", "completion_tokens")),
                            ("context", ("tokens",))):
            changes.extend((key, field, bad) for field in fields for bad in (-1, True, 1.5, "10", None))
        for key in ("cumulative", "context"):
            changes.extend((key, "evidence_refs", bad) for bad in ([], ["missing"], ["e-result", "e-result"], "e-result"))
            changes.extend((key, "reason", bad) for bad in ("", " ", None))
        for key, field, value in changes:
            with self.subTest(key=key, field=field, value=value):
                report = copy.deepcopy(self.report)
                report["token_usage"][key][field] = value
                with self.assertRaises(renderer.ContractError):
                    self.validate(report)
        for value in (None, {}, [], {"cumulative": {}}, dict(self.report["token_usage"], unexpected=0)):
            with self.subTest(value=value):
                report = copy.deepcopy(self.report)
                report["token_usage"] = value
                with self.assertRaises(renderer.ContractError):
                    self.validate(report)

    def test_unknown_requires_reason_and_valid_optional_refs(self):
        self.report["token_usage"] = renderer.empty_token_usage()
        self.validate()
        for key in ("cumulative", "context"):
            for field, value in (("reason", ""), ("evidence_refs", ["missing"])):
                report = copy.deepcopy(self.report)
                report["token_usage"][key][field] = value
                with self.subTest(key=key, field=field), self.assertRaises(renderer.ContractError):
                    self.validate(report)

    def test_demo_means_and_coverage_are_reproducible(self):
        for report in self.reports.values():
            self.validate(report)
        stats = self.stats()
        self.assertEqual(stats["statistics_schema_version"], 4)
        self.assertEqual(stats["token_usage"], {
            "cumulative": {"total_cases": 4, "known_cases": 3, "unknown_cases": 1, "sum_tokens": 84000, "mean_tokens": 28000},
            "context": {"total_cases": 4, "known_cases": 3, "unknown_cases": 1, "sum_tokens": 21000, "mean_tokens": 7000},
        })
        rail = self.summary().split('<aside class="report-rail"', 1)[1].split('</aside>', 1)[0]
        self.assertIn('<div class="stat"><span>平均累计总 Token</span><strong>28,000</strong>', rail)
        self.assertIn('<div class="stat"><span>平均 Context 占用</span><strong>7,000</strong>', rail)
        self.assertEqual(rail.count('<small>覆盖3/4例</small>'), 2)
        self.assertNotIn('（精确）', rail)
        self.assertNotIn('（估算）', rail)
        self.assertNotIn('统计口径', rail)

    def test_independent_denominators_and_missing_reports(self):
        self.reports["fail"]["token_usage"]["context"] = renderer.empty_token_usage()["context"]
        reports = {key: value for key, value in self.reports.items() if key != "custom-fail"}
        reports["outside-manifest"] = copy.deepcopy(self.report)
        stats = self.stats(reports)["token_usage"]
        self.assertEqual((stats["cumulative"]["known_cases"], stats["cumulative"]["mean_tokens"]), (2, 18000))
        self.assertEqual((stats["context"]["known_cases"], stats["context"]["mean_tokens"]), (1, 3000))
        self.assertEqual(stats["context"]["unknown_cases"], 3)
        self.assertIn("覆盖2/4例", self.summary(reports))
        self.assertIn("覆盖1/4例", self.summary(reports))

    def test_known_zero_is_not_unknown_and_empty_scope_is_not_zero(self):
        usage = self.report["token_usage"]
        usage["cumulative"].update(total_tokens=0, prompt_tokens=0, completion_tokens=0)
        usage["context"]["tokens"] = 0
        self.validate()
        stats = self.stats({"pass": self.report})["token_usage"]
        self.assertEqual(stats["cumulative"]["mean_tokens"], 0)
        self.assertEqual(stats["context"]["known_cases"], 1)
        self.assertIn("0 Token", renderer.render_case(self.manifest, self.report))
        self.manifest["cases"] = []
        empty = renderer.render_token_statistics(self.stats({}))
        self.assertIn("无法统计</strong><small>覆盖0/0例", empty)
        self.assertIn("无法估算</strong><small>覆盖0/0例", empty)

    def test_detail_and_embedded_case_share_values_scope_and_limitations(self):
        for page in (renderer.render_case(self.manifest, self.report), renderer.render_case_tab(self.manifest, self.reports)):
            for expected in ("12,000 Token", "3,000 Token", "累计总 Token（精确）", "Context 占用（估算）",
                             "所有 step 的 input + output", "最后一步输入 + 最终输出", "不含工具内部模型",
                             "local_tokenizer", "synthetic-model", "synthetic-tokenizer", "不代表服务端精确计数", "prompt_tokens"):
                self.assertIn(expected, page)
        missing = renderer.render_case_tab(self.manifest, {})
        self.assertEqual(missing.count("无法统计"), 4)
        self.assertEqual(missing.count("无法估算"), 4)
        placeholder = renderer.placeholder(self.manifest, self.manifest["cases"][0], ["缺少报告"])
        self.assertIn("无法统计", placeholder)
        self.assertIn("无法估算", placeholder)

    def test_new_text_is_escaped_and_fractional_mean_has_unit(self):
        usage = self.report["token_usage"]
        usage["context"].update(model='<script>alert("x")</script>', reason="<b>估算</b>")
        self.validate()
        page = renderer.render_case(self.manifest, self.report)
        self.assertNotIn('<script>alert("x")</script>', page)
        self.assertIn("&lt;b&gt;估算&lt;/b&gt;", page)
        self.assertEqual(renderer.token_text(123456.5), "123,456.5 Token")
        self.assertEqual(renderer.token_text(45678, True), "45,678 Token")

    def test_legacy_reports_and_statistics_are_unchanged(self):
        for version in (1, 2, 3):
            with self.subTest(version=version):
                manifest, reports, synthesis = renderer.demo_data(version=version)
                before = copy.deepcopy((manifest, reports))
                for report in reports.values():
                    renderer.validate_case(report, manifest)
                    self.assertNotIn("token_usage", report)
                stats = renderer.audit_statistics(manifest, reports)
                self.assertEqual(stats["statistics_schema_version"], 2)
                self.assertNotIn("token_usage", stats)
                page = renderer.render_summary(manifest, reports, synthesis, set())
                self.assertIn("无法统计</strong><small>覆盖0/4例", page)
                self.assertIn("无法估算</strong><small>覆盖0/4例", page)
                self.assertEqual((manifest, reports), before)


if __name__ == "__main__":
    unittest.main()

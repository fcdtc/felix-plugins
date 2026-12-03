"""三项内置审计、历史四项兼容及自定义维度门禁；全为离线匿名证据。"""
import argparse
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1] / "skills/mia-eval"


def module(name):
    spec = importlib.util.spec_from_file_location("v4_" + name, ROOT / "scripts" / (name + ".py"))
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


renderer = module("render_report")
prepare = module("prepare_audit")


def register_historical_execution(manifest, reports):
    """构造匿名旧四项 v4；只用于历史读取回归，不调用新 freeze。"""
    standard = "历史确认的全部适用职责有结果或合法退出依据"
    manifest["audit_spec"]["checks"].append({"id": "execution", "standard": standard})
    manifest["audit_scope"]["completion_criteria"] = [standard]
    digest = renderer.audit_spec_hash(manifest["audit_spec"])
    manifest["audit_spec_sha256"] = digest
    for case in manifest["cases"]:
        case["required_check_ids"] = list(case["required_check_ids"]) + ["execution"]
    for key, report in reports.items():
        status = "fail" if key == "pass" else "pass"
        report["audit_spec_sha256"] = digest
        report["verdict"]["execution"] = status
        report["checks"].append({"id": "execution", "requirement": standard, "expected": "满足历史确认标准",
                                 "observed": "匿名历史流程证据", "status": status, "evidence_refs": ["e-result"]})


class V4Tests(unittest.TestCase):
    def setUp(self):
        self.manifest, self.reports, self.synthesis = renderer.demo_data(version=4)
        self.report = self.reports["pass"]

    def validate(self):
        renderer.validate_manifest(self.manifest)
        return renderer.validate_case(self.report, self.manifest)

    def update_spec(self):
        digest = renderer.audit_spec_hash(self.manifest["audit_spec"])
        self.manifest["audit_spec_sha256"] = digest
        for report in self.reports.values():
            report["audit_spec_sha256"] = digest

    def test_current_demo_is_three_checks_three_classes_and_no_completion_fields(self):
        self.validate()
        self.assertEqual(set(renderer.required_checks(self.manifest)), {"identity", "design", "tool_usage"})
        self.assertEqual(renderer.verdict_axes(self.manifest), ("design",))
        self.assertEqual({c["id"] for c in self.manifest["audit_spec"]["checks"]}, {"identity", "design", "tool_usage"})
        self.assertNotIn("completion_criteria", self.manifest["audit_scope"])
        self.assertNotIn("execution", json.dumps(self.manifest))
        stats = renderer.audit_statistics(self.manifest, self.reports)
        self.assertEqual(stats["statistics_schema_version"], 4)
        self.assertEqual(stats["counts"], {"pass": 2, "fail": 1, "insufficient": 1})
        self.assertNotIn("smooth_rate", stats)
        self.assertEqual(set(stats["case_axes"]), {"identity", "design", "tool_usage"})
        self.assertEqual((stats["design_adherence"]["total"], stats["design_adherence"]["pass"]), (12, 10))
        self.assertNotIn("execution", json.dumps(stats))
        self.assertNotIn("流程完成率", json.dumps(stats, ensure_ascii=False))
        for report in self.reports.values():
            renderer.validate_case(report, self.manifest)
            self.assertNotIn("struggles", report)
            self.assertNotIn("smoothness", report["verdict"])
            self.assertEqual(len(report["checks"]), 3)
            self.assertEqual(set(report["verdict"]), {"design"})
            self.assertNotIn("execution", json.dumps(report))
            self.assertNotIn("completion_criteria", json.dumps(report))
        self.assertTrue(all(set(c["required_check_ids"]) == {"identity", "design", "tool_usage"} for c in self.manifest["cases"]))
        for page in (renderer.render_case(self.manifest, self.report), renderer.render_summary(self.manifest, self.reports, self.synthesis, set())):
            for deleted in ("流程完成率", "流程收尾标准", "流程完成：", "任务是否处理完", "结束时机", "是否提前结束", "执行顺畅性", "过程挣扎", "恢复/挣扎"):
                self.assertNotIn(deleted, page)

    def test_current_example_has_no_completion_verdict_or_criteria(self):
        manifest, report = renderer.example_for_spec(self.manifest["audit_spec"])
        renderer.validate_manifest(manifest)
        renderer.validate_case(report, manifest)
        self.assertEqual(report["verdict"], {"design": "pass"})
        self.assertNotIn("execution", json.dumps((manifest, report)))
        self.assertNotIn("completion_criteria", json.dumps((manifest, report)))

    def test_historical_execution_fields_cannot_leak_into_current_reports(self):
        for field in ("verdict", "checks", "audit_scope"):
            with self.subTest(field=field):
                manifest, reports, _ = renderer.demo_data(version=4)
                report = reports["pass"]
                if field == "verdict":
                    report["verdict"]["execution"] = "pass"
                elif field == "checks":
                    report["checks"].append(dict(report["checks"][0], id="execution"))
                else:
                    manifest["audit_scope"]["completion_criteria"] = ["旧流程收尾标准"]
                with self.assertRaises(renderer.ContractError):
                    renderer.validate_manifest(manifest)
                    renderer.validate_case(report, manifest)

    def test_required_pagination_violation_only_fails_design(self):
        next(c for c in self.report["checks"] if c["id"] == "design").update(
            status="fail", observed="固定设计要求查完，next_cursor 非空、可续页且无同范围完整替代，实际未续页")
        self.report["verdict"]["design"] = "fail"
        self.validate()
        self.assertEqual(self.report["verdict"], {"design": "fail"})
        self.assertEqual({c["id"]: c["status"] for c in self.report["checks"]},
                         {"identity": "pass", "design": "fail", "tool_usage": "pass"})
        self.assertEqual(renderer.assess(self.manifest, self.report)[0], "fail")
        tools = renderer.tool_adherence_stats(self.manifest, {"pass": self.report})
        self.assertEqual((tools["total"], tools["pass"], tools["fail"]), (1, 1, 0))
        axes = renderer.audit_statistics(self.manifest, {"pass": self.report})["case_axes"]
        self.assertNotIn("execution", axes)

    def test_historical_four_check_v4_preserves_verdict_and_statistics(self):
        register_historical_execution(self.manifest, self.reports)
        before = copy.deepcopy((self.manifest, self.reports))
        digest = self.manifest["audit_spec_sha256"]
        renderer.validate_manifest(self.manifest)
        for report in self.reports.values():
            renderer.validate_case(report, self.manifest)
        self.assertEqual(renderer.verdict_axes(self.manifest), ("design", "execution"))
        self.assertEqual(renderer.required_checks(self.manifest), {"identity", "design", "tool_usage", "execution"})
        self.assertEqual(renderer.assess(self.manifest, self.reports["pass"])[0], "fail")
        stats = renderer.audit_statistics(self.manifest, self.reports)
        self.assertEqual(stats["statistics_schema_version"], 4)
        self.assertEqual(stats["counts"], {"pass": 1, "fail": 2, "insufficient": 1})
        self.assertEqual((stats["design_adherence"]["total"], stats["design_adherence"]["pass"]), (16, 13))
        completion = stats["case_axes"]["execution"]
        self.assertEqual((completion["pass"], completion["fail"], completion["unknown"], completion["total"], completion["rate"]),
                         (2, 1, 1, 4, "66.7%"))
        self.assertIn("流程完成率", renderer.render_summary(self.manifest, self.reports, self.synthesis, set()))
        self.assertEqual((self.manifest, self.reports), before)
        self.assertEqual(renderer.audit_spec_hash(self.manifest["audit_spec"]), digest)

    def test_outcome_controls_tool_status_without_semantics(self):
        call = self.report["tool_usage_review"]["calls"][0]
        check = next(c for c in self.report["checks"] if c["id"] == "tool_usage")
        for outcome, expected in renderer.OUTCOME_STATUS.items():
            with self.subTest(outcome=outcome):
                call.update(outcome=outcome, status=expected, evidence_refs=[] if expected == "unknown" else ["e-result"])
                check.update(status=expected, evidence_refs=[] if expected == "unknown" else ["e-result"])
                self.validate()
                call["status"] = "fail" if expected != "fail" else "pass"
                with self.assertRaisesRegex(renderer.ContractError, "入参拒绝"):
                    self.validate()
                call["status"] = expected

    def test_semantic_error_does_not_change_successful_tool_call(self):
        self.report["verdict"]["design"] = "fail"
        next(c for c in self.report["checks"] if c["id"] == "design").update(status="fail", observed="业务对象传错，但 Tool 接受成功")
        self.validate()
        self.assertEqual(renderer.assess(self.manifest, self.report)[0], "fail")
        tools = renderer.tool_adherence_stats(self.manifest, {"pass": self.report})
        self.assertEqual((tools["pass"], tools["fail"]), (1, 0))

    def test_raw_error_and_retry_counters_are_not_quality_penalties(self):
        self.report["metrics"].update(tool_failures=9, business_errors=5, retries=7, latency_ms=50000)
        self.report["tool_usage_review"]["calls"][0].update(outcome="non_input_error", reason="确认是上游超时，不是入参错误")
        self.validate()
        self.assertEqual(renderer.assess(self.manifest, self.report)[0], "pass")

    def test_input_rejection_and_fixed_retry_are_both_counted(self):
        report = self.reports["fail"]
        renderer.validate_case(report, self.manifest)
        counts = renderer.tool_adherence_stats(self.manifest, {"fail": report})
        self.assertEqual((counts["total"], counts["pass"], counts["fail"]), (2, 1, 1))
        self.assertEqual(renderer.assess(self.manifest, report)[0], "fail")
        self.assertEqual(report["verdict"], {"design": "pass"})
        self.assertEqual([c["status"] for c in report["tool_usage_review"]["calls"]], ["fail", "pass"])
        self.assertEqual(next(c["status"] for c in report["checks"] if c["id"] == "tool_usage"), "fail")
        self.assertNotIn("execution", {c["id"] for c in report["checks"]})

    def test_unknown_zero_and_missing_call_inventory_are_distinct(self):
        self.report["tool_usage_review"] = {"inventory_complete": True, "calls": []}
        self.report["metrics"]["tool_calls"] = 0
        self.validate()
        stats = renderer.audit_statistics(self.manifest, {"pass": self.report})
        self.assertEqual(stats["tool_adherence"]["rate"], "N/A")
        self.assertFalse(stats["tool_adherence"]["inventory_complete"])
        self.report["tool_usage_review"]["inventory_complete"] = False
        with self.assertRaisesRegex(renderer.ContractError, "tool_usage"):
            self.validate()

    def test_no_parallel_semantic_tool_check_is_allowed(self):
        next(c for c in self.report["checks"] if c["id"] == "tool_usage").update(status="fail", observed="入参被接受但语义不合理")
        with self.assertRaisesRegex(renderer.ContractError, "另作语义"):
            self.validate()

    def test_spec_hash_registered_check_and_verdict_consistency(self):
        variants = [lambda: self.report.update(audit_spec_sha256="f" * 64),
                    lambda: self.report["checks"].pop(),
                    lambda: self.report["checks"].append(dict(self.report["checks"][0], id="foreign-check")),
                    lambda: self.report["checks"][0].update(requirement="擅自修改标准"),
                    lambda: self.report["verdict"].update(design="fail")]
        for change in variants:
            with self.subTest(change=change):
                self.setUp()
                change()
                with self.assertRaises(renderer.ContractError):
                    self.validate()

    def test_custom_fail_and_unknown_do_not_change_default_denominators_or_class(self):
        before = renderer.audit_statistics(self.manifest, self.reports)
        self.report["dimensions"][0].update(status="fail", reason="业务质量不满足专项标准")
        self.validate()
        self.assertEqual(renderer.assess(self.manifest, self.report)[0], "pass")
        after = renderer.audit_statistics(self.manifest, self.reports)
        self.assertEqual(before["design_adherence"], after["design_adherence"])
        self.assertEqual(before["case_axes"], after["case_axes"])
        self.report["dimensions"][0].update(status="unknown", evidence_refs=[], reason="缺输出，无法判断")
        self.validate()
        self.assertEqual(renderer.assess(self.manifest, self.report)[0], "pass")

    def test_custom_binary_applicability_and_missing_reports_keep_honest_denominator(self):
        self.report["dimensions"][0].update(status="not_applicable", reason="输入不包含学习记录，适用条件未触发")
        self.validate()
        stats = renderer.audit_statistics(self.manifest, self.reports)
        d = stats["dimensions"][0]
        self.assertEqual((d["total"], d["applicable"]), (4, 3))
        self.assertEqual(d["counts"], {"pass": 1, "fail": 1, "unknown": 1, "not_applicable": 1, "measured": 0})
        self.assertEqual((d["evaluated"], d["rate"]), (2, "50.0%"))
        self.report["dimensions"][0]["evidence_refs"] = []
        with self.assertRaises(renderer.ContractError):
            self.validate()
        stats = renderer.audit_statistics(self.manifest, {})["dimensions"][0]
        self.assertEqual((stats["applicable"], stats["counts"]["unknown"], stats["evaluated"], stats["rate"]), (4, 4, 0, "N/A"))

    def test_custom_result_rejects_missing_duplicate_and_unknown_dimensions(self):
        variants = [lambda: self.report["dimensions"].clear(),
                    lambda: self.report["dimensions"].append(copy.deepcopy(self.report["dimensions"][0])),
                    lambda: self.report["dimensions"][0].update(id="unregistered"),
                    lambda: self.report["dimensions"][0].update(status="measured", value=1)]
        for change in variants:
            with self.subTest(change=change):
                self.setUp()
                change()
                with self.assertRaises(renderer.ContractError):
                    self.validate()

    def test_numeric_dimensions_are_measured_without_invented_pass_threshold(self):
        definitions = [dict(id="score", name="专项评分", standard="按确认量表评分", applicability="全部 case", kind="score", scale={"min": -2, "max": 2}),
                       dict(id="count", name="专项计数", standard="记录证据支持的项目数", applicability="全部 case", kind="count", scale=None),
                       dict(id="ratio", name="专项比率", standard="正确项目 / 全部项目", applicability="全部 case", kind="ratio", scale=None)]
        self.manifest["audit_spec"]["dimensions"] = definitions
        self.update_spec()
        for report in self.reports.values():
            report["dimensions"] = [dict(id=d["id"], status="measured", reason="合成可核验测量", value=v, evidence_refs=["e-result"]) for d, v in zip(definitions, [-1, 2, {"numerator": 1, "denominator": 2}])]
            renderer.validate_case(report, self.manifest)
        self.reports["fail"]["dimensions"][2]["value"] = {"numerator": 9, "denominator": 10}
        stats = renderer.audit_statistics(self.manifest, self.reports)
        by_id = {d["id"]: d for d in stats["dimensions"]}
        self.assertEqual(by_id["score"]["measurement"]["mean"], -1)
        self.assertEqual(by_id["count"]["measurement"]["sum"], 8)
        self.assertEqual(by_id["ratio"]["measurement"], {"numerator": 12, "denominator": 16, "rate": "75.0%"})
        self.assertNotIn("rate", by_id["score"])
        self.report["dimensions"][0]["value"] = 3
        with self.assertRaises(renderer.ContractError):
            self.validate()
        self.report["dimensions"][0]["value"] = float("nan")
        with self.assertRaises(renderer.ContractError):
            self.validate()

    def test_custom_findings_are_independent_from_default_classification(self):
        finding = copy.deepcopy(self.reports["fail"]["findings"][0])
        finding.update(scope="custom_dimension", dimension_id="recommendation-evidence", claim="专项质量未达标")
        self.report["findings"] = [finding]
        self.validate()
        self.assertEqual(renderer.assess(self.manifest, self.report)[0], "pass")
        finding["dimension_id"] = "foreign"
        with self.assertRaises(renderer.ContractError):
            self.validate()

    def test_dimension_names_standards_and_reasons_are_html_escaped(self):
        d = self.manifest["audit_spec"]["dimensions"][0]
        d["name"] = '<script>bad()</script>'
        self.report["dimensions"][0]["reason"] = '<img src=x onerror=bad()>'
        self.update_spec()
        self.validate()
        page = renderer.render_summary(self.manifest, self.reports, self.synthesis, set())
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("&lt;img", page)
        self.assertNotIn("<img", page)
        self.assertNotIn("<script>bad()", page)

    def test_workflow_report_uses_native_node_keys_not_fake_agent_messages(self):
        spec = copy.deepcopy(self.manifest["audit_spec"])
        spec["target"].update(motif_type="workflow", agent_id="", graph_id="synthetic-graph")
        manifest, report = renderer.example_for_spec(spec)
        renderer.validate_manifest(manifest)
        renderer.validate_case(report, manifest)
        self.assertEqual(manifest["cases"][0]["message_ids"], [])
        call = report["tool_usage_review"]["calls"][0]
        self.assertEqual((call["session_id"], call["exec_cycle"], call["node_id"]), ("synthetic-session", 1, "synthetic-tool-node"))
        self.assertNotIn("message_id", call)
        call["message_id"] = "fake"
        with self.assertRaises(renderer.ContractError):
            renderer.validate_case(report, manifest)

    def test_v4_is_not_a_version_relabel_of_historical_reports(self):
        for version in (1, 2, 3):
            manifest, reports, _ = renderer.demo_data(version=version)
            with self.assertRaises(renderer.ContractError):
                renderer.validate_case(self.report, manifest)
            with self.assertRaises(renderer.ContractError):
                renderer.validate_case(reports["pass"], self.manifest)


class V4CommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        result = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "scripts/render_report.py"), "demo", "--out", str(self.root / "demo")], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.demo = self.root / "demo"

    def args(self):
        return argparse.Namespace(manifest=str(self.demo / "manifest.json"), report=str(self.demo / "reports/pass.json"), packet=str(self.demo / "evidence/pass/index.json"), audit_spec=str(self.demo / "audit/runtime/audit-spec.json"), out=str(self.root / "new/cases/pass.html"), overwrite=False)

    def test_frozen_contract_matches_outcome_and_default_classification_rules(self):
        contract = renderer.load_json(self.demo / "audit/runtime/report-contract.json")
        rules = "\n".join(contract["rules"])
        self.assertNotIn("outcome 对象", rules)
        self.assertIn("reason/outcome 字符串", rules)
        self.assertNotIn("逐调用 fail 不自动改变整体分类", rules)
        self.assertIn("自定义 dimensions/custom_dimension 发现完全独立", rules)
        self.assertIn("success/no_error/input_rejected/non_input_error/unknown", rules)
        self.assertEqual(contract["enums"]["call.outcome"], ["success", "no_error", "input_rejected", "non_input_error", "unknown"])

    def test_historical_frozen_four_check_v4_validates_and_rerenders_without_migration(self):
        # 把匿名 demo 文件组装成既有四项快照；历史夹具不调用已禁用的四项 freeze。
        runtime = self.demo / "audit/runtime"
        manifest_path = self.demo / "manifest.json"
        manifest = renderer.load_json(manifest_path)
        reports = {p.stem: renderer.load_json(p) for p in (self.demo / "reports").glob("*.json")}
        register_historical_execution(manifest, reports)
        frozen = manifest["audit_spec"]
        source_path = runtime / "scope/audit-spec-source.json"
        original = renderer.load_json(source_path)
        original["checks"] = copy.deepcopy(frozen["checks"])
        example, contract = prepare.report_contract(renderer, (ROOT / "scripts/render_report.py").read_bytes(), frozen)
        self.assertEqual(contract["object_fields"]["case.verdict"], ["design", "execution"])
        self.assertEqual(contract["enums"]["execution"], ["pass", "fail", "unknown"])
        for path, value in ((runtime / "audit-spec.json", frozen), (source_path, original),
                            (runtime / "worker-report-example.json", example), (runtime / "report-contract.json", contract),
                            (manifest_path, manifest)):
            path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        for key, report in reports.items():
            (self.demo / "reports" / (key + ".json")).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        snapshot_path = runtime / "snapshot.json"
        snapshot = renderer.load_json(snapshot_path)
        snapshot["audit_spec_sha256"] = renderer.audit_spec_hash(frozen)
        snapshot["audit_spec_source_sha256"] = renderer.audit_spec_hash(original)
        for entry in snapshot["files"]:
            body = (runtime / entry["path"]).read_bytes()
            entry.update(sha256=prepare.sha256(body), size_bytes=len(body))
            if entry["path"] == "audit-spec.json":
                entry.update(source_spec_sha256=snapshot["audit_spec_source_sha256"], audit_spec_sha256=snapshot["audit_spec_sha256"])
        snapshot_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
        before = {p: p.read_bytes() for p in self.demo.rglob("*.json")}
        verified = prepare.verify_spec_command(argparse.Namespace(spec=str(runtime / "audit-spec.json"), snapshot=str(snapshot_path)))
        self.assertEqual(verified["audit_spec_sha256"], snapshot["audit_spec_sha256"])
        case = renderer.case_command(self.args())
        self.assertEqual(case["status"], "fail")
        self.assertEqual(case["citation_verification"]["unchecked"], [])
        out = self.root / "historical-rerender"
        result = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "scripts/render_report.py"), "site",
                                 "--manifest", str(manifest_path), "--reports-dir", str(self.demo / "reports"),
                                 "--synthesis", str(self.demo / "synthesis.json"), "--audit-spec", str(runtime / "audit-spec.json"),
                                 "--out", str(out / "index.html")], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        stats = json.loads(result.stdout)
        expected = renderer.audit_statistics(manifest, reports)
        for key in ("statistics_schema_version", "counts", "case_axes", "design_adherence", "tool_adherence", "dimensions"):
            self.assertEqual(stats[key], expected[key])
        self.assertEqual(stats["case_axes"]["execution"]["rate"], "66.7%")
        self.assertIn("流程完成率", (out / "index.html").read_text(encoding="utf-8"))
        self.assertEqual(renderer.load_json(out / "statistics.json"), stats)
        self.assertTrue(all(path.read_bytes() == body for path, body in before.items()))

    def test_case_cli_enforces_spec_snapshot_packet_and_refs(self):
        result = renderer.case_command(self.args())
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["citation_verification"]["unchecked"], [])
        self.assertEqual(result["inventory_verification"]["known_calls"], 1)

    def test_case_rejects_missing_gate_inputs(self):
        for field in ("audit_spec", "packet"):
            with self.subTest(field=field):
                args = self.args()
                setattr(args, field, None)
                with self.assertRaises(renderer.ContractError):
                    renderer.case_command(args)
                self.assertFalse(Path(args.out).exists())

    def test_same_length_wrong_call_identity_is_rejected_before_output(self):
        path = self.demo / "reports/pass.json"
        report = renderer.load_json(path)
        report["tool_usage_review"]["calls"][0]["tool_call_id"] = "wrong-same-length"
        path.write_text(json.dumps(report), encoding="utf-8")
        with self.assertRaisesRegex(renderer.ContractError, "调用集合"):
            renderer.case_command(self.args())
        self.assertFalse(Path(self.args().out).exists())

    def test_summary_retains_unchecked_sources_for_human_targeted_review(self):
        path = self.demo / "reports/pass.json"
        report = renderer.load_json(path)
        report["evidence_index"][0].update(source="unregistered-rule.md", locator="not-resolved-by-packet")
        path.write_text(json.dumps(report), encoding="utf-8")
        args = self.args()
        args.out = str(self.demo / "cases/pass.html")
        args.overwrite = True
        renderer.case_command(args)
        summary = argparse.Namespace(manifest=args.manifest, reports_dir=str(self.demo / "reports"), synthesis=str(self.demo / "synthesis.json"), out=str(self.demo / "index.html"), overwrite=True, audit_spec=args.audit_spec)
        result = renderer.summary_command(summary)["citation_verification"]
        self.assertEqual(result["unchecked_count"], 1)
        self.assertEqual(result["unchecked_cases"], ["pass"])
        self.assertEqual(result["cases"]["pass"]["unchecked"], [{"id": "e-result", "source": "unregistered-rule.md"}])
        self.assertFalse(result["cases"]["pass"]["complete"])

    def test_summary_rechecks_packets_instead_of_trusting_html(self):
        packet = self.demo / "evidence/pass/tool-calls.json"
        calls = renderer.load_json(packet)
        calls[0]["tool_call_id"] = "tampered"
        packet.write_text(json.dumps(calls), encoding="utf-8")
        args = argparse.Namespace(manifest=str(self.demo / "manifest.json"), reports_dir=str(self.demo / "reports"), synthesis=str(self.demo / "synthesis.json"), out=str(self.root / "summary/index.html"), overwrite=False, audit_spec=str(self.demo / "audit/runtime/audit-spec.json"))
        with self.assertRaises(renderer.ContractError):
            renderer.summary_command(args)
        self.assertFalse(Path(args.out).exists())

    def test_changed_frozen_rule_is_rejected_even_if_manifest_hash_matches(self):
        rule = self.demo / "audit/runtime/skill/references/tool-call-scoring.md"
        rule.write_text(rule.read_text() + "\n篡改", encoding="utf-8")
        with self.assertRaisesRegex(renderer.ContractError, "冻结规范"):
            renderer.case_command(self.args())

    def test_workflow_native_packet_spec_and_renderer_end_to_end(self):
        workflow = module("workflow_packet")
        source = self.root / "workflow-source.json"
        source.write_text(json.dumps({"graph_id": "graph-1", "session_id": "session-1", "cycles": [{"exec_cycle": 1, "status": "finished", "input": {}, "output": {"result": "ok"}, "debug_info": [{"node_id": "tool-node", "node_alias": "工具节点", "status": "success", "input": {"value": 1}, "output": {"success": True}}]}]}), encoding="utf-8")
        mapping = self.root / "workflow-map.json"
        mapping.write_text(json.dumps([{"node_id": "tool-node", "tool_name": "synthetic-tool"}]), encoding="utf-8")
        packet_dir = self.root / "workflow-packet"
        workflow.build_packet(str(source), "/cycles", "graph-1", "session-1", str(packet_dir), str(mapping), complete=True)
        spec = copy.deepcopy(renderer.load_json(self.demo / "manifest.json")["audit_spec"])
        spec["target"].update(motif_type="workflow", agent_id="", graph_id="graph-1")
        spec["design_sources"] = [{"source": str(source), "sha256": prepare.sha256(source.read_bytes())}]
        spec_path = self.root / "workflow-spec.json"
        spec_path.write_text(json.dumps(spec), encoding="utf-8")
        run = self.root / "workflow-run"
        prepare.freeze_command(argparse.Namespace(skill_root=str(ROOT), run_dir=str(run), scope_file=[], audit_spec=str(spec_path)))
        manifest, report = renderer.example_for_spec(renderer.load_json(run / "runtime/audit-spec.json"))
        manifest["cases"][0]["session_id"] = "session-1"
        report["packet_index"] = str(packet_dir / "index.json")
        report["tool_usage_review"]["calls"][0].update(session_id="session-1", exec_cycle=1, node_id="tool-node")
        report["evidence_index"] = [{"id": "e-result", "source": "workflow-source", "locator": "/cycles/0/debug_info/0/output", "excerpt": "匿名工具成功回包"}]
        manifest_path = self.root / "workflow-manifest.json"
        report_path = self.root / "workflow-report.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        report_path.write_text(json.dumps(report), encoding="utf-8")
        args = argparse.Namespace(manifest=str(manifest_path), report=str(report_path), packet=report["packet_index"], audit_spec=str(run / "runtime/audit-spec.json"), out=str(self.root / "workflow-site/cases/pass.html"), overwrite=False)
        result = renderer.case_command(args)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["inventory_verification"]["known_calls"], 1)
        self.assertEqual(result["citation_verification"]["checked_count"], 1)
        self.assertNotIn("message_id", report["tool_usage_review"]["calls"][0])

    def test_missing_report_gets_placeholder_and_keeps_custom_case_denominator(self):
        (self.demo / "reports/pass.json").unlink()
        args = argparse.Namespace(manifest=str(self.demo / "manifest.json"), reports_dir=str(self.demo / "reports"), synthesis=str(self.demo / "synthesis.json"), out=str(self.demo / "index.html"), overwrite=True, audit_spec=str(self.demo / "audit/runtime/audit-spec.json"))
        result = renderer.summary_command(args)
        self.assertEqual(result["total"], 4)
        self.assertIn("pass", result["placeholder_cases"])
        self.assertEqual(result["dimensions"][0]["applicable"], 4)
        self.assertEqual(result["dimensions"][0]["counts"]["unknown"], 2)
        self.assertIn("证据不足占位", (self.demo / "cases/pass.html").read_text())


if __name__ == "__main__":
    unittest.main()

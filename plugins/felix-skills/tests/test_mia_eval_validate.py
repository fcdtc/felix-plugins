"""纯校验与冻结文本引用；匿名离线测试，无MIA或模型。"""
import argparse
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1] / "skills/mia-eval"


def module(name):
    spec = importlib.util.spec_from_file_location("validate_" + name, ROOT / "scripts" / (name + ".py"))
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


renderer = module("render_report")
prepare = module("prepare_audit")


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        result = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "scripts/render_report.py"), "demo",
                                 "--out", str(self.root / "demo")], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.demo = self.root / "demo"
        self.runtime = self.demo / "audit/runtime"

    def command(self, *extra):
        return subprocess.run([sys.executable, "-I", "-B", str(ROOT / "scripts/render_report.py"), "validate",
            "--manifest", str(self.demo / "manifest.json"), "--audit-spec", str(self.runtime / "audit-spec.json"),
            *extra], cwd=self.root, capture_output=True, text=True)

    def snapshot_bytes(self):
        return {str(p.relative_to(self.root)): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

    def test_validate_all_preserves_files_and_existing_statistics(self):
        before = self.snapshot_bytes()
        result = self.command("--reports-dir", str(self.demo / "reports"), "--synthesis", str(self.demo / "synthesis.json"))
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertFalse(data["rendered"])
        self.assertEqual(data["cases"]["fail"]["status"], "fail")
        expected = renderer.load_json(self.demo / "manifest.json")
        reports = {p.stem: renderer.load_json(p) for p in (self.demo / "reports").glob("*.json")}
        self.assertEqual(data["statistics"], renderer.audit_statistics(expected, reports))
        self.assertEqual(self.snapshot_bytes(), before)

    def test_validate_has_no_render_or_write_dependency(self):
        args = argparse.Namespace(manifest=str(self.demo / "manifest.json"), audit_spec=str(self.runtime / "audit-spec.json"),
            report=str(self.demo / "reports/pass.json"), reports_dir=None, packet=None, synthesis=None, inspect=False)
        with patch.object(renderer, "render_case", side_effect=AssertionError("不应渲染")), \
             patch.object(renderer, "render_summary", side_effect=AssertionError("不应渲染")), \
             patch.object(renderer, "save", side_effect=AssertionError("不应写文件")):
            result = renderer.validate_command(args)
        self.assertEqual(result["validation"], "ok")

    def test_missing_reports_keep_denominator_and_zero_report_directory(self):
        (self.demo / "reports/pass.json").unlink()
        result = self.command("--reports-dir", str(self.demo / "reports"))
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)["statistics"]
        self.assertEqual(data["total"], 4)
        self.assertIn("pass", data["placeholder_cases"])
        empty = self.root / "empty"
        empty.mkdir()
        result = self.command("--reports-dir", str(empty))
        self.assertEqual(json.loads(result.stdout)["statistics"]["design_adherence"]["total"], 0)

    def test_zero_cases_and_workflow_native_inventory(self):
        path = self.demo / "manifest.json"
        manifest = renderer.load_json(path)
        manifest["cases"] = []
        path.write_text(json.dumps(manifest))
        empty = self.root / "zero-reports"
        empty.mkdir()
        result = self.command("--reports-dir", str(empty))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["statistics"]["total"], 0)
        original = renderer.load_json(self.demo / "reports/pass.json")
        workflow = copy.deepcopy(manifest)
        target = dict(workflow["target"], motif_type="workflow", agent_id="", graph_id="anonymous-graph")
        workflow["target"] = target
        workflow["audit_spec"]["target"] = target
        workflow["audit_spec_sha256"] = renderer.audit_spec_hash(workflow["audit_spec"])
        report = copy.deepcopy(original)
        report.update(identity=target, audit_spec_sha256=workflow["audit_spec_sha256"])
        # 验证原生包边界复用现有函数，不为Workflow构造Agent消息。
        packet = self.root / "workflow/index.json"
        packet.parent.mkdir()
        report["packet_index"] = str(packet)
        call = report["tool_usage_review"]["calls"][0]
        call.pop("message_id")
        call.pop("tool_call_id")
        call.update(session_id="anonymous-session", exec_cycle=1, node_id="anonymous-node")
        case = {"case_key": report["case_key"], "ordinal":1, "title": report["title"], "session_id":"anonymous-session", "message_ids":[], "required_check_ids":[x["id"] for x in workflow["audit_spec"]["checks"]]}
        workflow["cases"] = [case]
        execution = {"session_id":"anonymous-session", "exec_cycle":1, "node_id":"anonymous-node", "missing_fields":[]}
        index = {"motif_type":"workflow", "graph_id":"anonymous-graph", "session_id":"anonymous-session", "messages":[], "executions":[execution], "tool_inventory_complete":True, "history_complete":True, "files":{"tool_calls":"tool-calls.json"}, "sources":{}}
        packet.write_text(json.dumps(index))
        (packet.parent / "tool-calls.json").write_text(json.dumps([execution]))
        renderer.validate_manifest(workflow)
        renderer.validate_case(report, workflow)
        self.assertEqual(renderer.verify_current_packet(workflow, report, str(packet))["known_calls"], 1)

    def test_frozen_spec_change_and_invalid_limits_are_rejected(self):
        path = self.runtime / "skill/references/audit-rubric.md"
        path.write_text(path.read_text() + "\n变化")
        result = self.command("--report", str(self.demo / "reports/pass.json"))
        self.assertEqual(result.returncode, 2)
        self.assertIn("哈希", result.stderr)
        with self.assertRaisesRegex(prepare.PrepareError, "max-chars"):
            prepare.verify_report_citations({"evidence_index":[]}, {"sources":{}}, max_chars=0)
        with self.assertRaisesRegex(prepare.PrepareError, "不存在"):
            prepare.verify_report_citations({"evidence_index":[]}, {"sources":{}}, evidence_ids=["missing"])

    def test_wrong_inventory_rejected_without_output(self):
        path = self.demo / "evidence/pass/tool-calls.json"
        data = renderer.load_json(path)
        data[0]["tool_call_id"] = "wrong"
        path.write_text(json.dumps(data))
        before = self.snapshot_bytes()
        result = self.command("--report", str(self.demo / "reports/pass.json"))
        self.assertEqual(result.returncode, 2)
        self.assertIn("调用集合", result.stderr)
        self.assertEqual(self.snapshot_bytes(), before)

    def test_inspect_returns_explicit_bounded_evidence(self):
        result = self.command("--report", str(self.demo / "reports/fail.json"), "--inspect", "--max-chars", "5")
        self.assertEqual(result.returncode, 0, result.stderr)
        inspection = json.loads(result.stdout)["cases"]["fail"]["inspection"]
        self.assertTrue(inspection["important_findings"])
        evidence = inspection["evidence"]["checked"][0]
        self.assertLessEqual(len(evidence["content"]), 5)
        self.assertTrue(evidence["truncated"])
        self.assertGreater(evidence["content_chars"], 5)

    def test_snapshot_text_sources_resolve_utf8_crlf_and_multiple_ranges(self):
        manifest = renderer.load_json(self.demo / "manifest.json")
        report = renderer.load_json(self.demo / "reports/pass.json")
        # 已冻结规则是UTF-8文本，使用快照来源而非任意报告路径。
        rule = self.runtime / "skill/references/audit-rubric.md"
        report["evidence_index"].append({"id": "rule", "source": str(rule), "locator": "L1;L3-L4", "excerpt": "不校验语义"})
        path = self.demo / "reports/pass.json"
        path.write_text(json.dumps(report, ensure_ascii=False))
        result = self.command("--report", str(path), "--inspect")
        self.assertEqual(result.returncode, 0, result.stderr)
        verification = json.loads(result.stdout)["cases"]["pass"]["citation_verification"]
        self.assertIn("rule", [x["id"] for x in verification["checked"]])
        self.assertEqual(prepare.resolve_text_locator("甲\r\n乙\r\n丙\r\n", "L1；L3"), "甲\n\n丙")
        self.assertEqual(prepare.resolve_text_locator("甲\n乙", "L2"), "乙")
        self.assertEqual(prepare.resolve_text_locator("甲\n乙", ""), "甲\n乙")
        self.assertEqual(prepare.resolve_text_locator("甲\n乙", '[""]'), "甲\n乙")
        self.assertEqual(prepare.resolve_text_locator("甲\n乙", "L1,L2"), "甲\n\n乙")

    def test_text_boundaries_and_unregistered_sources(self):
        for locator in ["L0", "L2-L1", "L3", "L01", "L1，错误", "[]"]:
            with self.subTest(locator=locator), self.assertRaises(prepare.PrepareError):
                prepare.resolve_text_locator("甲\n乙\n", locator)
        index = {"sources": {}}
        report = {"evidence_index": [{"id": "unknown", "source": str(self.root / "private.md"), "locator": "L1"}]}
        result = prepare.verify_report_citations(report, index)
        self.assertEqual(result["checked_count"], 0)
        self.assertFalse(result["complete"])

    def test_text_source_hash_encoding_and_symlink_fail_closed(self):
        path = self.root / "text.md"
        path.write_bytes("甲\n乙".encode())
        report = {"evidence_index": [{"id": "text", "source": "text", "locator": "L1"}]}
        index = {"sources": {"text": {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "format": "text"}}}
        result = prepare.verify_report_citations(report, index)
        self.assertEqual(result["checked"][0]["type"], "string")
        path.write_text("改变")
        with self.assertRaisesRegex(prepare.PrepareError, "哈希变化"):
            prepare.verify_report_citations(report, index)
        path.write_bytes(b"\xff")
        index["sources"]["text"]["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        with self.assertRaises(UnicodeError):
            prepare.verify_report_citations(report, index)
        link = self.root / "link.md"
        link.symlink_to(path)
        index["sources"]["text"]["path"] = str(link)
        with self.assertRaisesRegex(prepare.PrepareError, "符号链接"):
            prepare.verify_report_citations(report, index)


if __name__ == "__main__":
    unittest.main()

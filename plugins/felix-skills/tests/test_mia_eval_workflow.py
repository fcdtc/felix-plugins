"""官方 Workflow 既有响应的离线包回归；不查询平台、不运行模型。"""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "skills/mia-eval/scripts/workflow_packet.py"
SPEC = importlib.util.spec_from_file_location("mia_eval_workflow_packet", SCRIPT)
packet = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(packet)


def cycle(number=1, nodes=None):
    return {"exec_cycle": number, "start_time": 1770000000000, "cost": 1200,
            "status": 1, "input": '{"user_input":"匿名输入"}', "output": "匿名输出",
            "debug_info": nodes if nodes is not None else [
                {"node_id": "node-start", "node_alias": "入口", "status": 1, "input": "{}", "output": "{}"},
                {"node_id": "node-tool", "node_alias": "工具", "status": 1, "input": '{"query":"匿名"}', "output": '{"ok":true}'},
            ]}


class WorkflowPacketTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.source = self.root / "official.json"
        self.mapping = self.root / "tools.json"
        self.out = self.root / "packet"

    def write(self, value, tools=None):
        self.source.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        if tools is not None:
            self.mapping.write_text(json.dumps(tools, ensure_ascii=False), encoding="utf-8")

    def build(self, pointer="/records", tools=True, complete=True, internal=False):
        return packet.build_packet(self.source, pointer, "graph-fixed", "session-fixed", self.out,
                                   self.mapping if tools else None, complete, internal)

    def read(self, name):
        return json.loads((self.out / name).read_text(encoding="utf-8"))

    def test_normal_cycles_native_identity_sources_and_locators(self):
        self.write({"graph_id": "graph-fixed", "session_id": "session-fixed", "records": [cycle(1), cycle(2)]},
                   [{"node_id": "node-tool", "tool_name": "anonymous-query"}])
        index = self.build()
        self.assertEqual(index["motif_type"], "workflow")
        self.assertEqual(index["messages"], [])
        self.assertTrue(index["history_complete"])
        self.assertTrue(index["tool_inventory_complete"])
        self.assertEqual(len(index["executions"]), 4)
        self.assertEqual(index["issues"], [])
        self.assertEqual(index["ambiguous_executions"], [])
        calls = self.read("tool-calls.json")
        self.assertEqual([(row["session_id"], row["exec_cycle"], row["node_id"]) for row in calls],
                         [("session-fixed", 1, "node-tool"), ("session-fixed", 2, "node-tool")])
        self.assertEqual(calls[0]["tool_name"], "anonymous-query")
        self.assertEqual(calls[0]["input_locator"], "/records/0/debug_info/1/input")
        self.assertEqual(calls[0]["output_locator"], "/records/0/debug_info/1/output")
        self.assertIsNone(calls[0]["error_locator"])
        self.assertEqual(calls[0]["missing_fields"], [])
        for row in calls + index["executions"]:
            self.assertNotIn("message_id", row)
            self.assertNotIn("tool_call_id", row)
        source = index["sources"]["workflow-source"]
        self.assertEqual(source["path"], str(self.source))
        self.assertEqual(source["root_type"], "object")
        self.assertEqual(source["root_locator"], "")
        self.assertEqual(source["sha256"], hashlib.sha256(self.source.read_bytes()).hexdigest())
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o700)
        for path in self.out.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_pagination_not_confirmed_keeps_known_calls_but_incomplete(self):
        self.write({"records": [cycle()]}, [{"node_id": "node-tool", "tool_name": "query"}])
        index = self.build(complete=False)
        self.assertFalse(index["history_complete"])
        self.assertFalse(index["tool_inventory_complete"])
        self.assertEqual(len(self.read("tool-calls.json")), 1)
        self.assertTrue(any("分页" in text for text in index["limitations"]))

    def test_missing_tool_map_never_claims_zero_tools_or_inventory_complete(self):
        self.write({"records": [cycle()]})
        index = self.build(tools=False)
        self.assertTrue(index["history_complete"])
        self.assertFalse(index["tool_inventory_complete"])
        self.assertEqual(self.read("tool-calls.json"), [])
        self.assertTrue(any("未提供" in text for text in index["limitations"]))

    def test_explicit_empty_map_can_confirm_graph_has_no_tools(self):
        self.write({"records": [cycle()]}, [])
        index = self.build()
        self.assertTrue(index["tool_inventory_complete"])
        self.assertEqual(self.read("tool-calls.json"), [])
        self.assertIn("workflow-tool-map", index["sources"])

    def test_unknown_llm_internal_trace_is_incomplete_even_with_map(self):
        self.write({"records": [cycle()]}, [{"node_id": "node-tool", "tool_name": "query"}])
        index = self.build(internal=True)
        self.assertTrue(index["history_complete"])
        self.assertFalse(index["tool_inventory_complete"])
        self.assertTrue(any("内部工具" in text for text in index["limitations"]))
        self.assertEqual(len(self.read("tool-calls.json")), 1)

    def test_status_enums_and_error_are_preserved_without_outcome_inference(self):
        node = {"node_id": "node-tool", "node_alias": "工具", "status": 975,
                "input": '{"enum":"bad"}', "output": "", "error": {"err_code": 10001, "err_msg": "节点执行失败"}}
        record = cycle(nodes=[node])
        record["status"] = "new-enum"
        self.write({"records": [record]}, [{"node_id": "node-tool", "tool_name": "query"}])
        index = self.build()
        self.assertTrue(index["history_complete"])
        calls = self.read("tool-calls.json")
        self.assertNotIn("outcome", calls[0])
        self.assertNotIn("status", calls[0])
        self.assertEqual(calls[0]["error_locator"], "/records/0/debug_info/0/error")
        self.assertEqual(self.read("nodes.json")[0]["data"]["status"], 975)
        self.assertEqual(self.read("cycles.json")[0]["data"]["status"], "new-enum")
        self.assertEqual(packet.resolve_locator(json.loads(self.source.read_text()), calls[0]["error_locator"])[0], node["error"])

    def test_duplicate_nodes_preserve_raw_evidence_without_fake_unique_keys(self):
        first = {"node_id": "node-tool", "status": 1, "input": "first", "output": "first"}
        second = {"node_id": "node-tool", "status": 1, "input": "second", "output": "second"}
        self.write({"records": [cycle(nodes=[first, second])]}, [{"node_id": "node-tool", "tool_name": "query"}])
        index = self.build()
        self.assertFalse(index["history_complete"])
        self.assertFalse(index["tool_inventory_complete"])
        self.assertEqual(index["executions"], [])
        self.assertEqual(self.read("tool-calls.json"), [])
        self.assertEqual(len(self.read("nodes.json")), 2)
        self.assertEqual([row["locator"] for row in index["ambiguous_executions"]],
                         ["/records/0/debug_info/0", "/records/0/debug_info/1"])
        self.assertTrue(any("重复" in row["reason"] for row in index["issues"]))

    def test_duplicate_cycles_are_ambiguous_even_with_different_nodes(self):
        self.write({"records": [cycle(1), cycle(1, nodes=[{"node_id": "other", "status": 1, "input": "", "output": ""}])]}, [])
        index = self.build()
        self.assertFalse(index["history_complete"])
        self.assertEqual(index["executions"], [])
        self.assertEqual(len(self.read("cycles.json")), 2)
        self.assertEqual(len(index["ambiguous_executions"]), 3)

    def test_missing_identity_bad_structure_and_fields_do_not_claim_complete(self):
        malformed = cycle(nodes=[{"status": 1, "input": "{}", "output": "{}"}, {"node_id": "node-tool", "status": 1}])
        self.write({"records": [malformed, {"exec_cycle": True, "input": "", "output": "", "status": 1, "debug_info": []}, "not-a-cycle"]},
                   [{"node_id": "node-tool", "tool_name": "query"}])
        index = self.build()
        self.assertFalse(index["history_complete"])
        self.assertFalse(index["tool_inventory_complete"])
        self.assertTrue(index["issues"])
        calls = self.read("tool-calls.json")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["missing_fields"], ["input", "output"])
        self.assertIsNone(calls[0]["input_locator"])
        self.assertIsNone(calls[0]["output_locator"])
        self.assertEqual(len(self.read("nodes.json")), 2)

    def test_context_mismatch_marks_incomplete_without_relabeling_actual_calls(self):
        self.write({"graph_id": "other", "records": [cycle()]}, [{"node_id": "node-tool", "tool_name": "query"}])
        index = self.build()
        self.assertFalse(index["history_complete"])
        self.assertTrue(any("不一致" in row["reason"] for row in index["issues"]))
        self.assertEqual(index["executions"], [])
        self.assertEqual(self.read("tool-calls.json"), [])
        self.assertEqual(len(self.read("nodes.json")), 2)

    def test_pointer_wrapper_identity_conflict_is_not_relabelled(self):
        self.write({"data": {"graph_id": "other", "session_id": "other-session", "records": [cycle()]}}, [{"node_id": "node-tool", "tool_name": "query"}])
        index = self.build(pointer="/data/records")
        self.assertFalse(index["history_complete"])
        self.assertFalse(index["tool_inventory_complete"])
        self.assertEqual(index["executions"], [])
        self.assertEqual(self.read("tool-calls.json"), [])
        self.assertTrue(any(row["locator"] == "/data/session_id" for row in index["issues"]))

    def test_explicit_node_identity_conflicts_are_preserved_not_recognized(self):
        node = {"node_id": "node-tool", "graph_id": "other-graph", "session_id": "other-session", "exec_cycle": 3, "status": 1, "input": "{}", "output": "{}"}
        self.write({"records": [cycle(1, [node])]}, [{"node_id": "node-tool", "tool_name": "query"}])
        index = self.build()
        self.assertFalse(index["history_complete"])
        self.assertFalse(index["tool_inventory_complete"])
        self.assertEqual(index["executions"], [])
        self.assertEqual(self.read("tool-calls.json"), [])
        self.assertEqual(self.read("nodes.json")[0]["data"], node)
        self.assertIn("context_identity", self.read("nodes.json")[0]["missing_fields"])
        self.assertTrue(any("exec_cycle" in row["reason"] for row in index["issues"]))

    def test_null_input_or_output_is_missing_evidence_not_complete_success(self):
        node = {"node_id": "node-tool", "status": 1, "input": None, "output": None}
        self.write({"records": [cycle(nodes=[node])]}, [{"node_id": "node-tool", "tool_name": "query"}])
        index = self.build()
        self.assertFalse(index["history_complete"])
        self.assertFalse(index["tool_inventory_complete"])
        calls = self.read("tool-calls.json")
        self.assertEqual(calls[0]["missing_fields"], ["input", "output"])
        self.assertIsNotNone(calls[0]["input_locator"])

    def test_inventory_verifier_accepts_native_calls_and_rejects_forged_completeness(self):
        # 可信技能实现的公开接口；不读取或修改协作者源码。
        sys.path.insert(0, str(SCRIPT.parent))
        try:
            import prepare_audit
        finally:
            sys.path.pop(0)
        self.write({"records": [cycle()]}, [{"node_id": "node-tool", "tool_name": "query"}])
        self.build()
        packet_index = self.out / "index.json"
        calls = [{key: row[key] for key in ("session_id", "exec_cycle", "node_id", "tool_name")}
                 for row in self.read("tool-calls.json")]
        report = {"packet_index": str(packet_index), "identity": {"motif_type": "workflow", "graph_id": "graph-fixed"},
                  "tool_usage_review": {"inventory_complete": True, "calls": calls}}
        prepare_audit.verify_call_inventory(report, packet_index)
        index = self.read("index.json")
        index["history_complete"] = False
        packet_index.write_text(json.dumps(index), encoding="utf-8")
        with self.assertRaises(ValueError):
            prepare_audit.verify_call_inventory(report, packet_index)
        report["tool_usage_review"]["inventory_complete"] = False
        prepare_audit.verify_call_inventory(report, packet_index)
        index["history_complete"] = True
        index["ambiguous_executions"] = [{"session_id": "session-fixed", "exec_cycle": 1, "node_id": "ambiguous"}]
        packet_index.write_text(json.dumps(index), encoding="utf-8")
        report["tool_usage_review"]["inventory_complete"] = True
        with self.assertRaises(ValueError):
            prepare_audit.verify_call_inventory(report, packet_index)
        report["tool_usage_review"]["inventory_complete"] = False
        prepare_audit.verify_call_inventory(report, packet_index)
        calls[0]["node_id"] = "fabricated"
        with self.assertRaises(ValueError):
            prepare_audit.verify_call_inventory(report, packet_index)

    def test_cycle_object_and_explicit_nested_json_pointer_chain(self):
        self.write({"export/data": json.dumps({"cycles": [cycle()]}, ensure_ascii=False)}, [])
        index = self.build(pointer=json.dumps(["/export~1data", "/cycles/0"]))
        self.assertTrue(index["history_complete"])
        nodes = self.read("nodes.json")
        locator = nodes[0]["locator"]
        self.assertEqual(json.loads(locator), ["/export~1data", "/cycles/0/debug_info/0"])
        self.assertEqual(packet.resolve_locator(json.loads(self.source.read_text()), locator)[0]["node_id"], "node-start")

    def test_array_source_root_pointer_preserves_root_type(self):
        self.write([cycle()], [])
        index = self.build(pointer="")
        self.assertEqual(index["sources"]["workflow-source"]["root_type"], "array")
        self.assertTrue(index["history_complete"])

    def test_invalid_pointer_and_tool_map_are_rejected_before_writing(self):
        self.write({"records": [cycle()]}, [{"node_id": "node-tool", "tool_name": "q"}, {"node_id": "node-tool", "tool_name": "q"}])
        with self.assertRaisesRegex(packet.PacketError, "重复"):
            self.build()
        self.assertFalse(self.out.exists())
        self.mapping.write_text("[]", encoding="utf-8")
        for pointer in ("records", "/missing", "/records/01", "/records/~2", '/records/0/input/field'):
            with self.subTest(pointer=pointer), self.assertRaises(packet.PacketError):
                self.build(pointer=pointer)
        self.assertFalse(self.out.exists())

    def test_safe_paths_no_symlinks_traversal_or_overwrite(self):
        self.write({"records": [cycle()]}, [])
        link = self.root / "link.json"
        link.symlink_to(self.source)
        with self.assertRaisesRegex(packet.PacketError, "符号链接"):
            packet.build_packet(link, "/records", "graph", "session", self.out)
        with self.assertRaisesRegex(packet.PacketError, r"\.\."):
            packet.build_packet(self.source, "/records", "graph", "session", self.root / "nested" / ".." / "packet")
        self.build()
        before = (self.out / "index.json").read_bytes()
        with self.assertRaisesRegex(packet.PacketError, "已存在"):
            self.build()
        self.assertEqual((self.out / "index.json").read_bytes(), before)

    def test_invalid_json_duplicate_fields_and_nonfinite_rejected(self):
        for text in ('{"records":[],"records":[]}', '{"records":NaN}', '"not-a-container"'):
            self.source.write_text(text, encoding="utf-8")
            with self.subTest(text=text), self.assertRaises(packet.PacketError):
                self.build(tools=False)
        self.assertFalse(self.out.exists())

    def test_cli_uses_existing_source_and_reports_incomplete_issues(self):
        self.write({"records": [cycle(nodes=[])]})
        command = [sys.executable, "-I", "-B", str(SCRIPT), "--source", str(self.source),
                   "--cycles-pointer", "/records", "--graph-id", "graph-fixed", "--session-id", "session-fixed",
                   "--complete", "--out", str(self.out)]
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)
        self.assertEqual(output["index"], str(self.out / "index.json"))
        self.assertFalse(output["history_complete"])
        self.assertFalse(output["tool_inventory_complete"])
        self.assertGreater(output["issues"], 0)
        second = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(second.returncode, 2)


if __name__ == "__main__":
    unittest.main()

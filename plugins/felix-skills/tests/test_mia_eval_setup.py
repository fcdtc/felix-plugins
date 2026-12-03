"""run setup 纯离线回归；不调用 MIA、不启动 agent、不运行模型。"""
import base64
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
import warnings
import zipfile

PLUGIN = Path(__file__).resolve().parents[1]
ROOT = PLUGIN / "skills/mia-eval"


def module(name):
    path = ROOT / "scripts" / (name + ".py")
    spec = importlib.util.spec_from_file_location("setup_test_" + name, path)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


PREPARE = module("prepare_audit")
SETUP = module("run_setup")
RENDER = module("render_report")
WORKFLOW = module("workflow_packet")
API = vars(PREPARE)


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.source = self.base / "sources"
        self.source.mkdir(mode=0o700)
        self.target = {"motif_type": "agent", "motif_id": "9007199254740993123", "agent_id": "a-1", "graph_id": "", "version": "17"}
        self.records = [self.record("r-1"), self.record("r-2")]
        self.task_path = self.put("task.json", {"status_info": self.ok(), "tasks": {"t-1": {"task_id": "t-1", "motif_id": self.target["motif_id"],
                              "agent_eval_config": {"agent_id": "a-1", "version": 17}}}})
        self.records_path = self.put("records.json", {"status_info": self.ok(), "records": self.records, "total": 2})
        self.selection_path = self.put("selection.json", {"task_id": "t-1", "record_ids": ["r-2", "r-1"], "scope_note": "显式两例", "captured_at": "2026-11-27T00:00:00Z"})
        self.agent_path = self.put("agent.json", {"status_info": self.ok(), "agent_list": [{"agent_id": "a-1", "motif_id": self.target["motif_id"], "motif_version": 17,
                      "agent_meta": {"agent_id": "a-1", "model_config": {"system": "固定系统", "prompt": "固定用户 {input}", "skill_info": {"skill_meta": []}, "tool_info": {"tool_meta": []}}}}]})
        self.out = self.base / "inventory"

    @staticmethod
    def ok():
        return {"status_code": 0, "status_msg": ""}

    def record(self, rid, task="t-1"):
        return {"record_id": rid, "task_id": task, "data_id": "d-" + rid, "session_id": "s-" + rid, "status": 4, "fail_type": 0,
                "data_item": {"item_id": "d-" + rid, "data": json.dumps([{ "question": "自然输入", "large_id": 9007199254740993123}], ensure_ascii=False)},
                "exec_cycles": [{"exec_cycle": 0, "record_id": rid, "input": "", "output": "", "status": 0, "exec_error": {"err_code": 0, "err_msg": "", "log_id": ""}},
                                {"exec_cycle": 1, "record_id": rid, "status": 2, "graph_input": '{"input":"实际输入"}', "input": "实际渲染自然语言", "run_id": "run-" + rid,
                                 "output": "原始输出", "exec_error": {}}]}

    def put(self, name, value, raw=None):
        path = self.source / name
        path.write_bytes(raw if raw is not None else (json.dumps(value, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
        return path

    def read(self, path):
        return json.loads(Path(path).read_bytes())

    def inventory_args(self, **kwargs):
        values = dict(task=str(self.task_path), records=[str(self.records_path)], selection=str(self.selection_path), agent=str(self.agent_path), skill=[], out=str(self.out))
        values.update(kwargs)
        return SimpleNamespace(**values)

    def inventory(self, **kwargs):
        return SETUP.inventory_command(self.inventory_args(**kwargs), API)

    def freeze(self, inventory=None, target=None, dimensions=None):
        inventory = inventory or self.out / "inventory.json"
        inv = self.read(inventory)
        design = self.read(inv["design_sources"])
        descriptors = [{"source": s["source"], "sha256": s["sha256"]} for s in design["sources"]]
        if not descriptors:
            descriptors = [{"source": str(self.task_path), "sha256": PREPARE.sha256(self.task_path.read_bytes())}]
        spec = {"schema_version": 1, "target": target or inv["target"], "focus": ["完整固定职责"], "exclusions": [], "design_sources": descriptors,
                "checks": [{"id": k, "standard": "逐字要求：" + k} for k in ("identity", "design", "tool_usage", "extra-check")], "dimensions": dimensions or []}
        path = self.put("spec-%d.json" % len(list(self.source.glob("spec*"))), spec)
        run = self.base / ("run-%d" % len(list(self.base.glob("run-*"))))
        PREPARE.freeze_command(SimpleNamespace(skill_root=str(ROOT), run_dir=str(run), audit_spec=str(path), scope_file=[]))
        return run

    def history(self, rid="r-1", calls=True, has_more=False):
        identity = {"session_id": "s-" + rid, "motif_id": self.target["motif_id"], "agent_id": "a-1", "version": "17"}
        return self.put("history-" + rid + ".json", {"status_info": self.ok(), **identity, "has_more": has_more,
               "messages": [{"message_id": "message-" + rid, "role": "assistant", **identity,
                             "debug": {"sp": "固定系统", "pe": "实际输入", "tool_calls_json": json.dumps([{"tool_call_id": "call-1", "name": "visible-tool", "request": {"x": 1}, "response": {"ok": True}, "error": None, "status": 2}] if calls else []),
                                            "raw_events_json": json.dumps([{"event_id": "terminal-1", "type": "run_finished", "payload": {"run_finished_payload": {}}}]),
                                            "runtime_usage_json": json.dumps({"prompt_tokens": 1, "completion_tokens": 1})}}]})

    def init_args(self, run, entries=None, complete=False, inventory=None):
        metadata = self.put("metadata.json", {"title": "离线审计", "task_url": "https://example.test/evaluation?task_id=t-1", "generated_at": "2026-11-27T01:00:00Z",
                   "scope_complete": complete, "scope_note": "显式选择范围", "agent_purpose": "固定职责", "cli_context": "离线既有文件"})
        evidence = self.put("evidence-map.json", entries or [])
        return SimpleNamespace(run_dir=str(run), inventory=str(inventory or self.out / "inventory.json"), metadata=str(metadata), evidence_map=str(evidence))

    def init(self, run, entries=None, complete=False):
        return SETUP.init_run_command(self.init_args(run, entries, complete), API)

    def worker(self, run, key="case-0001", out=None):
        return SETUP.worker_command(SimpleNamespace(manifest=str(run / "manifest.json"), case_key=key, out_dir=str(out or self.base / "worker")), API)

    def assert_failure(self, function, pattern=None):
        with self.assertRaises((ValueError, OSError)) as exc:
            function()
        if pattern:
            self.assertRegex(str(exc.exception), pattern)

    def test_inventory_order_raw_bytes_inputs_and_private_modes(self):
        result = self.inventory()
        inv = self.read(result["inventory"])
        self.assertEqual([c["record_id"] for c in inv["cases"]], ["r-2", "r-1"])
        self.assertEqual(inv["target"], self.target)
        self.assertTrue(inv["pagination"]["complete"])
        self.assertTrue(result["design_complete"])
        self.assertEqual((self.out / "sources/task.json").read_bytes(), self.task_path.read_bytes())
        case = inv["cases"][0]
        self.assertEqual(len(case["cycles"]), 1)
        self.assertTrue(case["cycles"][0]["input_conflict"])
        self.assertEqual(len(case["cycles"][0]["mapped_inputs"]), 2)
        self.assertEqual(self.read(self.out / "cases/case-0001/input.json")[0]["large_id"], 9007199254740993123)
        self.assertEqual(stat.S_IMODE(self.out.stat().st_mode), 0o700)
        self.assertTrue(all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in self.out.rglob("*") if p.is_file()))

    def test_multi_cycle_failure_zero_failure_and_repeated_cycle_preserved(self):
        row = self.records[0]
        row["exec_cycles"].extend([{ "exec_cycle": 0, "exec_error": {"err_code": 3, "err_msg": "运行失败"}},
                                    {"exec_cycle": 2, "input": "第二轮", "exec_error": {"err_msg": "失败"}},
                                    {"exec_cycle": 2, "graph_input": {"retry": True}}])
        row["exec_cycles"][0]["metric_scores"] = [{"count_in": True, "metric": {"name": "尚未评分"}}]
        self.records_path = self.put("records.json", {"status_info": self.ok(), "records": self.records, "total": 2})
        self.inventory()
        case = self.read(self.out / "inventory.json")["cases"][1]
        self.assertEqual([c["exec_cycle"] for c in case["cycles"]], [1, 0, 2, 2])
        self.assertTrue((self.out / "cases/case-0002/mapped-input-2-attempt-2.json").exists())

    def test_official_empty_zero_placeholder_record_zero_is_excluded_before_identity_check(self):
        self.records[0]["exec_cycles"][0] = {"exec_cycle": 0, "record_id": 0, "input": "", "output": "", "status": 0,
                                             "exec_error": {"err_code": 0, "err_msg": "", "log_id": ""},
                                             "metric_scores": [{"count_in": True, "metric": {"name": "未评分定义", "metric_id": "metric-1"}}]}
        self.records_path = self.put("records.json", {"status_info": self.ok(), "records": self.records, "total": 2})
        self.inventory()
        case = self.read(self.out / "inventory.json")["cases"][1]
        self.assertEqual([c["exec_cycle"] for c in case["cycles"]], [1])
        # 真实失败零轮即使执行记录ID为0也保留；该ID不是父评测record_id。
        self.records[0]["exec_cycles"][0]["exec_error"]["err_msg"] = "真实失败"
        self.records[0]["exec_cycles"][1]["record_id"] = "45432665"
        self.records_path = self.put("records.json", {"status_info": self.ok(), "records": self.records, "total": 2})
        result = self.inventory(out=str(self.base / "valid-failed-zero-inventory"))
        cycles = self.read(result["inventory"])["cases"][1]["cycles"]
        self.assertEqual([c["exec_cycle"] for c in cycles], [0, 1])
        self.assertEqual([c["identity"]["record_id"] for c in cycles], ["0", "45432665"])
        self.records[0]["exec_cycles"][1]["task_id"] = "foreign-task"
        self.records_path = self.put("records.json", {"status_info": self.ok(), "records": self.records, "total": 2})
        self.assert_failure(lambda: self.inventory(out=str(self.base / "wrong-cycle-task")), "所属task冲突")

    def test_partial_pages_and_missing_selected_case_preserve_denominator(self):
        self.records_path = self.put("records.json", {"status_info": self.ok(), "records": self.records[:1], "total": 5})
        self.inventory()
        inv = self.read(self.out / "inventory.json")
        self.assertFalse(inv["scope_complete"])
        self.assertEqual(len(inv["cases"]), 2)
        self.assertIsNone(inv["cases"][0]["record"])
        run = self.freeze()
        self.init(run)
        manifest = self.read(run / "manifest.json")
        self.assertEqual(len(manifest["cases"]), 2)
        self.assertFalse(manifest["scope_complete"])
        result = self.worker(run)
        self.assertEqual(result["known_calls"], 0)
        self.assertFalse(self.read(result["skeleton"])["tool_usage_review"]["inventory_complete"])

    def test_page_metadata_gap_and_total_drift(self):
        p1 = self.put("page-1.json", {"status_info": self.ok(), "records": self.records[:1], "total": 2, "page": 1})
        p2 = self.put("page-2.json", {"status_info": self.ok(), "records": self.records[1:], "total": 3, "page": 3, "has_more": True})
        self.inventory(records=[str(p1), str(p2)])
        gaps = self.read(self.out / "inventory.json")["pagination"]["missing_fields"]
        self.assertGreaterEqual(len(gaps), 3)

    def test_offset_missing_pages_and_changed_status_filter_remain_partial(self):
        p1 = self.put("page-1.json", {"status_info": self.ok(), "records": self.records[:1], "total": 2, "offset": 0, "session_status": 4})
        p2 = self.put("page-2.json", {"status_info": self.ok(), "records": self.records[1:], "total": 2, "offset": 3, "session_status": 5})
        self.inventory(records=[str(p1), str(p2)])
        gaps = self.read(self.out / "inventory.json")["pagination"]["missing_fields"]
        self.assertTrue(any("offset" in g for g in gaps))
        self.assertTrue(any("session_status" in g for g in gaps))

    def test_duplicate_record_or_selection_fails_before_output(self):
        self.records_path = self.put("records.json", {"status_info": self.ok(), "records": [self.records[0], self.records[0]], "total": 2})
        self.assert_failure(self.inventory, "重复 record ID")
        self.assertFalse(self.out.exists())
        self.selection_path = self.put("selection.json", {"task_id": "t-1", "record_ids": ["r-1", "r-1"], "scope_note": "重复", "captured_at": "now"})
        self.assert_failure(self.inventory, "selection record ID 重复")

    def test_wrong_task_record_and_unsupported_shape(self):
        self.records[0]["task_id"] = "other"
        self.records_path = self.put("records.json", {"status_info": self.ok(), "records": self.records, "total": 2})
        self.assert_failure(self.inventory, "所属 task")
        self.task_path = self.put("task.json", {"status_info": self.ok(), "task": {}})
        self.assert_failure(self.inventory, "task.tasks")

    def test_integer_ids_are_lossless_float_bool_and_latest_rejected(self):
        for invalid in (1.0, True):
            with self.subTest(invalid=invalid):
                original = self.records[0]["record_id"]
                self.records[0]["record_id"] = invalid
                self.records_path = self.put("records.json", {"status_info": self.ok(), "records": self.records, "total": 2})
                self.assert_failure(self.inventory, "禁止 float/bool")
                self.records[0]["record_id"] = original
        response = self.read(self.task_path)
        response["tasks"]["t-1"]["agent_eval_config"]["version"] = "latest"
        self.task_path = self.put("task.json", response)
        self.assert_failure(self.inventory, "固定发布版本")
        self.assertEqual(SETUP._id(PREPARE, 900719925474099312345, "id"), "900719925474099312345")

    def test_zero_negative_versions_and_draft_agent_rejected(self):
        original = self.read(self.task_path)
        for version in (-1, "-1", 0, "0"):
            with self.subTest(version=version):
                value = copy.deepcopy(original)
                value["tasks"]["t-1"]["agent_eval_config"]["version"] = version
                self.task_path = self.put("task.json", value)
                self.assert_failure(self.inventory, "固定|只允许")
                self.assertFalse(self.out.exists())
        self.task_path = self.put("task.json", original)
        value = self.read(self.agent_path)
        value["agent_list"][0]["is_draft"] = True
        self.agent_path = self.put("agent.json", value)
        self.assert_failure(self.inventory, "is_draft=true")

    def test_fixed_agent_mismatch_and_missing_design_are_not_complete(self):
        response = self.read(self.agent_path)
        response["agent_list"][0]["motif_version"] = 18
        self.agent_path = self.put("agent.json", response)
        self.assert_failure(self.inventory, "固定 target/version")
        result = self.inventory(agent=None)
        self.assertFalse(result["design_complete"])
        self.assertTrue(self.read(self.out / "design-sources.json")["missing_fields"])

    def skill(self, members=None, version=3, encoded=None):
        response = self.read(self.agent_path)
        response["agent_list"][0]["agent_meta"]["model_config"]["skill_info"]["skill_meta"] = [{"component_id": "sk-1", "version": 3}]
        self.agent_path = self.put("agent.json", response)
        if encoded is None:
            raw = io.BytesIO()
            with warnings.catch_warnings(), zipfile.ZipFile(raw, "w") as archive:
                warnings.simplefilter("ignore", UserWarning)  # 有意构造重复成员失败夹具。
                for name, body in members or [("references/正文.txt", "正文")]:
                    archive.writestr(name, body)
            encoded = base64.b64encode(raw.getvalue()).decode("ascii")
        return self.put("skill.json", {"status_info": self.ok(), "components": [{"component_id": "sk-1", "latest_version": 999,
                       "version": {"version": version, "content": json.dumps({"component_id": "sk-1", "version": version, "instruction": "固定正文", "zip_base64": encoded}, ensure_ascii=False)}}]})

    def test_missing_explicit_skill_and_tool_lists_are_design_gaps(self):
        response = self.read(self.agent_path)
        model = response["agent_list"][0]["agent_meta"]["model_config"]
        model["skill_info"] = {}
        model["tool_info"] = {}
        self.agent_path = self.put("agent.json", response)
        self.assertFalse(self.inventory()["design_complete"])
        gaps = self.read(self.out / "design-sources.json")["missing_fields"]
        self.assertTrue(any("skill_meta" in g for g in gaps))
        self.assertTrue(any("tool_meta" in g for g in gaps))

    def test_skill_zip_fixed_version_archive_and_body_hash(self):
        skill = self.skill()
        self.inventory(skill=[str(skill)])
        design = self.read(self.out / "design-sources.json")
        self.assertTrue(design["complete"])
        source = design["sources"][1]
        self.assertEqual(source["version"], "3")
        self.assertEqual(PREPARE.sha256(Path(source["instruction"]["path"]).read_bytes()), source["instruction"]["sha256"])
        self.assertTrue((self.out / "skills/skill-0001/extracted/references/正文.txt").exists())

    def test_instruction_without_zip_does_not_claim_complete_skill_tree(self):
        skill = self.skill(encoded="")
        result = self.inventory(skill=[str(skill)])
        self.assertFalse(result["design_complete"])
        design = self.read(self.out / "design-sources.json")
        self.assertTrue(any("ZIP 包文件树缺证" in gap for gap in design["missing_fields"]))
        self.assertIsNone(design["sources"][1]["archive"])
        self.assertEqual(Path(design["sources"][1]["instruction"]["path"]).read_text(), "固定正文")

    def test_skill_wrong_float_version_and_missing_agent(self):
        for version in (4, 3.0):
            skill = self.skill(version=version)
            self.assert_failure(lambda: self.inventory(skill=[str(skill)]), "不匹配|禁止 float")
        skill = self.skill()
        self.assert_failure(lambda: self.inventory(agent=None, skill=[str(skill)]), "需要 Agent")

    def test_dangerous_zip_paths_and_symlink(self):
        for name in ("../escape", "/absolute", "dir\\evil", "C:/evil", "a/../b", "x//y"):
            with self.subTest(name=name):
                skill = self.skill([(name, "payload")])
                self.assert_failure(lambda: self.inventory(skill=[str(skill)]), "ZIP")
                self.assertFalse(self.out.exists())
        raw = io.BytesIO()
        with zipfile.ZipFile(raw, "w") as archive:
            entry = zipfile.ZipInfo("symlink")
            entry.create_system = 3
            entry.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(entry, "../escape")
        skill = self.skill(encoded=base64.b64encode(raw.getvalue()).decode("ascii"))
        self.assert_failure(lambda: self.inventory(skill=[str(skill)]), "符号链接")

    def test_zip_duplicates_file_directory_conflicts_and_limits(self):
        for members in ([ ("same", "1"), ("same", "2")], [("file", "x"), ("file/child", "y")]):
            skill = self.skill(members)
            self.assert_failure(lambda: self.inventory(skill=[str(skill)]), "重复|冲突")
        skill = self.skill([("too-big", "12345")])
        original = SETUP.MAX_ZIP_MEMBER_BYTES
        self.addCleanup(setattr, SETUP, "MAX_ZIP_MEMBER_BYTES", original)
        SETUP.MAX_ZIP_MEMBER_BYTES = 4
        self.assert_failure(lambda: self.inventory(skill=[str(skill)]), "超额")

    def test_symlink_source_or_existing_output_rejected(self):
        link = self.source / "task-link.json"
        link.symlink_to(self.task_path)
        self.assert_failure(lambda: self.inventory(task=str(link)), "符号链接")
        self.out.mkdir()
        marker = self.out / "keep"
        marker.write_bytes(b"keep")
        self.assert_failure(self.inventory, "新私有目录")
        self.assertEqual(marker.read_bytes(), b"keep")

    def test_init_and_worker_all_registered_dimensions_unknown_and_calls_exact(self):
        self.inventory()
        dimensions = [{"id": kind, "name": kind, "standard": "逐字标准 " + kind, "applicability": "所有例", "kind": kind,
                       "scale": {"min": 1, "max": 5} if kind == "score" else None} for kind in ("binary", "score", "count", "ratio")]
        run = self.freeze(dimensions=dimensions)
        history = self.history("r-2")
        result = self.init(run, [{"case_key": "case-0001", "history": str(history), "debug": []}])
        manifest = self.read(result["manifest"])
        self.assertEqual(manifest["cases"][0]["message_ids"], ["message-r-2"])
        self.assertEqual((run / "evidence/case-0001/history.json").read_bytes(), history.read_bytes())
        self.assertEqual((run / "evidence/case-0001/input.json").read_bytes(), (self.out / "cases/case-0001/input.json").read_bytes())
        result = self.worker(run)
        report = self.read(result["skeleton"])
        RENDER.validate_case(report, manifest)
        PREPARE.verify_call_inventory(report, report["packet_index"])
        self.assertEqual([c["requirement"] for c in report["checks"]], [c["standard"] for c in manifest["audit_spec"]["checks"]])
        self.assertTrue(all(c["status"] == "unknown" for c in report["checks"] + report["dimensions"]))
        self.assertTrue(all(d["value"] is None for d in report["dimensions"]))
        self.assertTrue(all(value is None for value in report["metrics"].values()))
        self.assertEqual(report["tool_usage_review"]["calls"][0]["tool_name"], "visible-tool")
        self.assertEqual(report["tool_usage_review"]["calls"][0]["outcome"], "unknown")
        self.assertFalse(Path(result["report"]).exists())
        task = Path(result["task"]).read_text()
        self.assertIn("首条回传 case_key=case-0001 + ordinal=1", task)
        self.assertIn(str(run / "runtime/skill/references/dispatch.md"), task)
        self.assertLess(len(task), 2500)
        self.assertEqual(RENDER.assess(manifest, report)[0], "insufficient")

    def test_complete_history_is_not_prejudged_and_complete_scope_is_explicit(self):
        self.inventory()
        run = self.freeze()
        entries = [{"case_key": "case-0001", "history": str(self.history("r-2"))},
                   {"case_key": "case-0002", "history": str(self.history("r-1", calls=False))}]
        self.init(run, entries, complete=True)
        self.assertTrue(self.read(run / "manifest.json")["scope_complete"])
        result = self.worker(run)
        report = self.read(result["skeleton"])
        self.assertFalse(report["tool_usage_review"]["inventory_complete"])
        self.assertEqual(report["verdict"], {"design": "unknown"})
        self.assertNotIn("completion_criteria", self.read(run / "manifest.json")["audit_scope"])
        self.assertNotIn("execution", {c["id"] for c in report["checks"]})
        for descriptor in self.read(run / "baseline/design-summary.json")["navigation"]:
            self.assertTrue(descriptor["source"].startswith(str(run / "runtime/design")))

    def test_new_init_metadata_rejects_completion_criteria(self):
        self.inventory()
        run = self.freeze()
        args = self.init_args(run)
        metadata = self.read(args.metadata)
        self.assertNotIn("completion_criteria", metadata)
        metadata["completion_criteria"] = ["旧通用收尾标准"]
        self.put("metadata.json", metadata)
        self.assert_failure(lambda: SETUP.init_run_command(args, API), "字段")
        self.assertFalse((run / "manifest.json").exists())

    def test_no_dimensions_zero_calls_still_unknown(self):
        self.inventory()
        run = self.freeze()
        history = self.history("r-2", calls=False)
        self.init(run, [{"case_key": "case-0001", "history": str(history)}])
        result = self.worker(run)
        report = self.read(result["skeleton"])
        self.assertEqual(report["dimensions"], [])
        self.assertEqual(report["tool_usage_review"], {"inventory_complete": False, "calls": []})
        self.assertEqual(next(c["status"] for c in report["checks"] if c["id"] == "tool_usage"), "unknown")

    def test_partial_cannot_be_declared_complete_and_unfrozen_rejected(self):
        self.inventory()
        run = self.freeze()
        self.assert_failure(lambda: self.init(run, complete=True), "scope_complete=true")
        self.assertFalse((run / "manifest.json").exists())
        plain = self.base / "unfrozen"
        plain.mkdir()
        self.assert_failure(lambda: self.init(plain))

    def test_second_task_target_mismatch_rejected(self):
        self.inventory()
        wrong = dict(self.target, motif_id="another-motif", agent_id="another-agent", version="2")
        run = self.freeze(target=wrong)
        self.assert_failure(lambda: self.init(run), "target")
        self.assertFalse((run / "manifest.json").exists())
        # 第二个独立 task 的 inventory 也成功，确保不硬编码本轮 task/target。
        task2 = self.put("task2.json", {"status_info": self.ok(), "tasks": {"t-2": {"task_id": "t-2", "motif_id": "another-motif", "agent_eval_config": {"agent_id": "another-agent", "version": 2}}}})
        rows2 = self.put("records2.json", {"status_info": self.ok(), "records": [self.record("other", "t-2")], "total": 1})
        selection2 = self.put("selection2.json", {"task_id": "t-2", "record_ids": ["other"], "scope_note": "另一任务", "captured_at": "now"})
        out2 = self.base / "inventory2"
        result = self.inventory(task=str(task2), records=[str(rows2)], selection=str(selection2), agent=None, out=str(out2))
        self.assertEqual(self.read(result["inventory"])["target"], wrong)

    def test_wrong_manifest_target_unknown_case_and_existing_worker_output(self):
        self.inventory()
        run = self.freeze()
        self.init(run)
        self.assert_failure(lambda: self.worker(run, "unknown"), "未知 case")
        out = self.base / "worker-existing"
        out.mkdir()
        self.assert_failure(lambda: self.worker(run, out=out), "新私有目录")
        manifest = self.read(run / "manifest.json")
        manifest["target"]["agent_id"] = "wrong"
        (run / "manifest.json").write_text(json.dumps(manifest))
        self.assert_failure(lambda: self.worker(run), "target")

    def test_init_existing_manifest_and_evidence_preserved(self):
        self.inventory()
        run = self.freeze()
        (run / "manifest.json").write_bytes(b"user work")
        self.assert_failure(lambda: self.init(run), "拒绝覆盖")
        self.assertEqual((run / "manifest.json").read_bytes(), b"user work")

    def test_packet_wrong_session_and_tampered_source_rejected(self):
        self.inventory()
        run = self.freeze()
        wrong = self.history("r-1")
        self.assert_failure(lambda: self.init(run, [{"case_key": "case-0001", "history": str(wrong)}]), "session_id")
        self.assertFalse((run / "manifest.json").exists())

    def test_failed_cycle_without_session_is_preserved_in_manifest(self):
        self.records[0]["session_id"] = ""
        self.records[0]["fail_type"] = 2
        self.records[0]["exec_cycles"] = [{"exec_cycle": 0, "exec_error": {"err_msg": "运行初始化失败"}, "status": 3}]
        self.records_path = self.put("records.json", {"status_info": self.ok(), "records": self.records, "total": 2})
        self.inventory()
        run = self.freeze()
        self.init(run)
        result = self.worker(run, "case-0002")
        self.assertEqual(result["known_calls"], 0)
        brief = self.read(run / "briefs/case-0002.json")
        self.assertEqual(brief["cycles"][0]["exec_error"]["err_msg"], "运行初始化失败")
        self.assertTrue(brief["missing_fields"])

    def test_workflow_native_keys_and_no_agent_messages(self):
        target = {"motif_type": "workflow", "motif_id": "w-motif", "agent_id": "", "graph_id": "graph-1", "version": "8"}
        self.task_path = self.put("task.json", {"status_info": self.ok(), "tasks": {"t-1": {"task_id": "t-1", "motif_id": "w-motif", "workflow_eval_config": {"graph_id": "graph-1", "version": 8}}}})
        self.inventory(agent=None)
        run = self.freeze()
        source = self.put("workflow-runtime.json", {"graph_id": "graph-1", "session_id": "s-r-2", "cycles": [{"exec_cycle": 1, "input": {}, "output": {}, "status": 2,
                          "debug_info": [{"node_id": "node-1", "input": {}, "output": {}, "status": 2}]}]})
        toolmap = self.put("workflow-toolmap.json", [{"node_id": "node-1", "tool_name": "native-tool"}])
        packet = self.base / "workflow-packet"
        WORKFLOW.build_packet(str(source), "/cycles", "graph-1", "s-r-2", str(packet), str(toolmap), complete=True)
        self.init(run, [{"case_key": "case-0001", "packet_index": str(packet / "index.json")}])
        result = self.worker(run)
        report = self.read(result["skeleton"])
        self.assertEqual(report["identity"], target)
        self.assertEqual(report["tool_usage_review"]["calls"], [{"session_id": "s-r-2", "exec_cycle": 1, "node_id": "node-1", "tool_name": "native-tool", "status": "unknown", "outcome": "unknown", "reason": "待独立审计", "evidence_refs": []}])
        self.assertTrue(all(c["message_ids"] == [] for c in self.read(run / "manifest.json")["cases"]))
        PREPARE.verify_call_inventory(report, report["packet_index"])

    def test_cli_glue_inventory_freeze_init_worker_and_pure_validator(self):
        cli = ROOT / "scripts/prepare_audit.py"
        def command(script, *args):
            result = subprocess.run([sys.executable, "-I", "-B", str(script), *map(str, args)],
                                    cwd=str(Path.cwd()), capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        command(cli, "inventory", "--task", self.task_path, "--records", self.records_path, "--selection", self.selection_path,
                "--agent", self.agent_path, "--out", self.out)
        run = self.freeze()
        entries = [{"case_key": "case-0001", "history": str(self.history("r-2"))}, {"case_key": "case-0002", "history": str(self.history("r-1"))}]
        args = self.init_args(run, entries, complete=True)
        command(cli, "init-run", "--run-dir", run, "--inventory", args.inventory, "--metadata", args.metadata, "--evidence-map", args.evidence_map)
        frozen_cli = run / "runtime/skill/scripts/prepare_audit.py"
        result = command(frozen_cli, "worker", "--manifest", run / "manifest.json", "--case-key", "case-0001", "--out-dir", self.base / "cli-worker")
        report = self.read(result["skeleton"])
        self.assertTrue(all(c["status"] == "unknown" for c in report["checks"]))
        self.assertFalse(Path(result["report"]).exists())
        renderer = run / "runtime/skill/scripts/render_report.py"
        command(renderer, "validate", "--manifest", run / "manifest.json", "--report", result["skeleton"],
                "--packet", report["packet_index"], "--audit-spec", run / "runtime/audit-spec.json")

    def test_evidence_map_unknown_case_and_workflow_history_rejected(self):
        self.inventory()
        run = self.freeze()
        self.assert_failure(lambda: self.init(run, [{"case_key": "unknown"}]), "未知/重复")
        self.assertFalse((run / "acquisition/run-setup").exists())
        self.assert_failure(lambda: self.init(run, [{"case_key": "case-0001", "debug": [str(self.history())]}]), "脱离 history")

    def test_inventory_derived_hash_and_packet_source_tampering_rejected(self):
        self.inventory()
        run = self.freeze()
        input_path = self.out / "cases/case-0001/input.json"
        original = input_path.read_bytes()
        input_path.write_bytes(b'{}')
        self.assert_failure(lambda: self.init(run), "hash")
        input_path.write_bytes(original)
        entries = [{"case_key": "case-0001", "history": str(self.history("r-2"))}]
        self.init(run, entries)
        (run / "evidence/case-0001/history.json").write_bytes(b'{}')
        self.assert_failure(lambda: self.worker(run), "source hash")

    def test_missing_known_tool_name_fails_without_fabricating_name(self):
        self.inventory()
        run = self.freeze()
        history = self.history("r-2")
        value = self.read(history)
        calls = json.loads(value["messages"][0]["debug"]["tool_calls_json"])
        del calls[0]["name"]
        value["messages"][0]["debug"]["tool_calls_json"] = json.dumps(calls)
        history.write_text(json.dumps(value))
        self.init(run, [{"case_key": "case-0001", "history": str(history)}])
        self.assert_failure(lambda: self.worker(run), "调用名称缺失/冲突")
        self.assertFalse((self.base / "worker").exists())

    def test_output_reports_and_frozen_hash_tamper_rejected(self):
        self.inventory()
        run = self.freeze()
        self.init(run)
        self.assert_failure(lambda: self.worker(run, out=run / "reports/case-0001"), "不能把骨架写入 reports")
        path = run / "runtime/audit-spec.json"
        path.write_bytes(path.read_bytes() + b' ')
        self.assert_failure(lambda: self.worker(run), "冻结资源哈希")

    def test_empty_selection_accepts_zero_records_without_inventing_cases(self):
        self.records_path = self.put("records.json", {"status_info": self.ok(), "records": [], "total": 0})
        self.selection_path = self.put("selection.json", {"task_id": "t-1", "record_ids": [], "scope_note": "已确认空范围", "captured_at": "now"})
        self.inventory()
        run = self.freeze()
        self.init(run, complete=True)
        self.assertEqual(self.read(run / "manifest.json")["cases"], [])
        self.assert_failure(lambda: self.worker(run), "未知 case")

    def test_workflow_wrong_native_target_and_agent_history_rejected(self):
        self.task_path = self.put("task.json", {"status_info": self.ok(), "tasks": {"t-1": {"task_id": "t-1", "motif_id": "w-motif", "workflow_eval_config": {"graph_id": "graph-1", "version": 8}}}})
        self.inventory(agent=None)
        run = self.freeze()
        self.assert_failure(lambda: self.init(run, [{"case_key": "case-0001", "history": str(self.history("r-2"))}]), "Workflow 必须")
        source = self.put("wrong-workflow.json", {"cycles": [{"exec_cycle": 1, "input": {}, "output": {}, "status": 2,
                          "debug_info": [{"node_id": "n", "input": {}, "output": {}, "status": 2}]}]})
        toolmap = self.put("wrong-map.json", [])
        packet = self.base / "wrong-workflow-packet"
        WORKFLOW.build_packet(str(source), "/cycles", "other-graph", "s-r-2", str(packet), str(toolmap), complete=True)
        self.assert_failure(lambda: self.init(run, [{"case_key": "case-0001", "packet_index": str(packet / "index.json")}]), "target/session")
        self.assertFalse((run / "manifest.json").exists())

    def test_zip_count_limit_and_nul_name_rejected(self):
        skill = self.skill([("one", "x"), ("two", "x")])
        original = SETUP.MAX_ZIP_MEMBERS
        SETUP.MAX_ZIP_MEMBERS = 1
        self.addCleanup(setattr, SETUP, "MAX_ZIP_MEMBERS", original)
        self.assert_failure(lambda: self.inventory(skill=[str(skill)]), "数量超额")
        SETUP.MAX_ZIP_MEMBERS = original
        raw = io.BytesIO()
        with zipfile.ZipFile(raw, "w") as archive:
            archive.writestr("evilxname", b"x")
        malformed = raw.getvalue().replace(b"evilxname", b"evil\x00name")
        skill = self.skill(encoded=base64.b64encode(malformed).decode("ascii"))
        self.assert_failure(lambda: self.inventory(skill=[str(skill)]), "ZIP 路径")

    def test_bad_status_duplicate_json_and_download_directory_shadow_are_safe(self):
        self.records_path = self.put("bad-records.json", None, raw=b'{"status_info":{"status_code":5},"records":[],"total":0}')
        self.assert_failure(self.inventory, "非成功")
        self.records_path = self.put("duplicate-json.json", None, raw=b'{"status_info":{"status_code":0},"records":[],"total":0,"total":0}')
        self.assert_failure(self.inventory, "字段重复")
        poisoned = self.base / "download"
        poisoned.mkdir()
        marker = self.base / "planted-executed"
        (poisoned / "json.py").write_text("from pathlib import Path\nPath(%r).write_text('executed')\n" % str(marker))
        (poisoned / "render_report.py").write_text("raise RuntimeError('untrusted renderer')")
        code = "import runpy; m=runpy.run_path(%r); p=runpy.run_path(%r); m['_renderer'](m['_api'](p)); print('trusted')" % (str(ROOT / "scripts/run_setup.py"), str(ROOT / "scripts/prepare_audit.py"))
        # 解释器仍从可信项目工作目录运行；下载目录只作为 sys.path 投毒候选，-I 排除 PYTHONPATH。
        env = dict(os.environ, PYTHONPATH=str(poisoned))
        completed = subprocess.run([sys.executable, "-I", "-B", "-c", code], cwd=str(Path.cwd()), env=env, capture_output=True, text=True)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("trusted", completed.stdout)
        self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()

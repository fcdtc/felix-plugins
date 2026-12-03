"""统一审计规范的离线结构、canonical hash 和安全读取回归。"""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "skills/mia-eval/scripts/audit_spec.py"
MODULE_SPEC = importlib.util.spec_from_file_location("mia_eval_spec_tests", SCRIPT)
audit_spec = importlib.util.module_from_spec(MODULE_SPEC)
MODULE_SPEC.loader.exec_module(audit_spec)


def valid_spec():
    return {"schema_version": 1,
            "target": {"motif_type": "agent", "motif_id": "anonymous-motif", "agent_id": "anonymous-agent", "graph_id": "", "version": "draft"},
            "focus": ["匿名确认范围"], "exclusions": [],
            "design_sources": [{"source": "/anonymous/design.json", "sha256": "a" * 64}],
            "checks": [{"id": key, "standard": "用户确认的匿名标准 " + key}
                       for key in ("identity", "design", "tool_usage")],
            "dimensions": [{"id": "quality", "name": "匿名质量", "standard": "用户确认的匿名维度标准", "applicability": "所有案例",
                            "kind": "score", "scale": {"min": -3, "max": 7}}]}


class AuditSpecTests(unittest.TestCase):
    def setUp(self):
        self.value = valid_spec()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def dump(self, name, value):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        return path

    def test_agent_workflow_empty_dimensions_and_all_kinds_return_original(self):
        self.assertIs(audit_spec.validate_spec(self.value), self.value)
        workflow = copy.deepcopy(self.value)
        workflow["target"].update(motif_type="workflow", agent_id="", graph_id="anonymous-graph")
        workflow["dimensions"] = []
        self.assertIs(audit_spec.validate_spec(workflow), workflow)
        for kind in ("binary", "count", "ratio"):
            with self.subTest(kind=kind):
                self.value["dimensions"][0].update(kind=kind, scale=None)
                self.assertIs(audit_spec.validate_spec(self.value), self.value)

    def test_current_spec_has_three_required_checks_and_legacy_spec_keeps_its_hash(self):
        self.assertEqual({c["id"] for c in self.value["checks"]}, {"identity", "design", "tool_usage"})
        self.assertNotIn("completion_criteria", self.value)
        historical = copy.deepcopy(self.value)
        historical["checks"].append({"id": "execution", "standard": "历史确认的流程完成标准"})
        before = copy.deepcopy(historical)
        expected = hashlib.sha256(json.dumps(historical, ensure_ascii=False, sort_keys=True,
                                             separators=(",", ":")).encode("utf-8")).hexdigest()
        path = self.dump("historical-four-checks.json", historical)
        original_bytes = path.read_bytes()
        self.assertEqual(audit_spec.verify_spec_file(path, expected), historical)
        self.assertEqual(historical, before)
        self.assertEqual(path.read_bytes(), original_bytes)
        self.assertEqual(audit_spec.spec_hash(historical), expected)

    def test_strict_fields_types_and_target_identity(self):
        mutations = [
            lambda s: s.update(schema_version=True),
            lambda s: s.update(schema_version=2),
            lambda s: s.update(extra="not registered"),
            lambda s: s.pop("focus"),
            lambda s: s.update(focus=[]),
            lambda s: s.update(focus=[""]),
            lambda s: s.update(exclusions=[3]),
            lambda s: s["target"].update(motif_type="unknown"),
            lambda s: s["target"].update(agent_id=""),
            lambda s: s["target"].update(graph_id="cannot have both"),
            lambda s: s["target"].update(motif_id=7),
            lambda s: s["target"].update(extra="forbidden"),
            lambda s: s.update(design_sources=[]),
            lambda s: s["design_sources"][0].update(sha256=""),
            lambda s: s["design_sources"][0].update(sha256="f" * 63),
            lambda s: s["design_sources"].append(copy.deepcopy(s["design_sources"][0])),
            lambda s: s["design_sources"][0].update(source=""),
        ]
        for i, mutate in enumerate(mutations):
            with self.subTest(mutation=i):
                value = copy.deepcopy(self.value)
                mutate(value)
                with self.assertRaises(audit_spec.SpecError):
                    audit_spec.validate_spec(value)

    def test_checks_must_be_registered_unique_and_have_confirmed_standards(self):
        mutations = [
            lambda s: s.update(checks=[]),
            lambda s: s["checks"].pop(),
            lambda s: s["checks"].append(copy.deepcopy(s["checks"][0])),
            lambda s: s["checks"][0].update(standard="   "),
            lambda s: s["checks"][0].pop("standard"),
            lambda s: s["checks"].append({"id": "completion_gate", "standard": "旧规则"}),
            lambda s: s["checks"].append({"id": "smoothness", "standard": "旧规则"}),
        ]
        for i, mutate in enumerate(mutations):
            with self.subTest(mutation=i):
                value = copy.deepcopy(self.value)
                mutate(value)
                with self.assertRaises(audit_spec.SpecError):
                    audit_spec.validate_spec(value)

    def test_dimension_conflicts_missing_standards_and_invalid_scales(self):
        mutations = [
            lambda d: d.update(id="../unsafe"),
            lambda d: d.update(id="tool_usage"),
            lambda d: d.update(id="identity"),
            lambda d: d.update(name=""),
            lambda d: d.update(standard="   "),
            lambda d: d.pop("standard"),
            lambda d: d.update(applicability=""),
            lambda d: d.update(kind="unsupported"),
            lambda d: d.update(kind=[]),
            lambda d: d.update(kind="binary"),
            lambda d: d.update(scale=None),
            lambda d: d.update(scale={"min": 1, "max": 1}),
            lambda d: d.update(scale={"min": 3, "max": 2}),
            lambda d: d.update(scale={"min": True, "max": 7}),
            lambda d: d.update(scale={"min": 0, "max": float("inf")}),
            lambda d: d.update(scale={"min": float("nan"), "max": 7}),
            lambda d: d.update(scale={"min": float("-inf"), "max": 7}),
        ]
        for i, mutate in enumerate(mutations):
            with self.subTest(mutation=i):
                value = copy.deepcopy(self.value)
                mutate(value["dimensions"][0])
                with self.assertRaises(audit_spec.SpecError):
                    audit_spec.validate_spec(value)
        for conflict in ("id", "name"):
            value = copy.deepcopy(self.value)
            second = copy.deepcopy(value["dimensions"][0])
            second.update(id="other", name="其他匿名名称")
            second[conflict] = value["dimensions"][0][conflict]
            value["dimensions"].append(second)
            with self.assertRaisesRegex(audit_spec.SpecError, "重复"):
                audit_spec.validate_spec(value)

    def test_canonical_hash_is_utf8_stable_and_separates_confirmed_standards(self):
        expected = hashlib.sha256(json.dumps(self.value, ensure_ascii=False, sort_keys=True,
                                             separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()
        self.assertEqual(audit_spec.spec_hash(self.value), expected)
        reordered = dict(reversed(list(self.value.items())))
        self.assertEqual(audit_spec.spec_hash(reordered), expected)
        changed = copy.deepcopy(self.value)
        changed["dimensions"][0]["standard"] = "另一个用户确认标准"
        self.assertNotEqual(audit_spec.spec_hash(changed), expected)
        changed["dimensions"][0]["scale"]["max"] = float("nan")
        with self.assertRaises(audit_spec.SpecError):
            audit_spec.spec_hash(changed)

    def test_verify_file_expected_hash_and_physical_paths(self):
        path = self.dump("approved.json", self.value)
        digest = audit_spec.spec_hash(self.value)
        self.assertEqual(audit_spec.verify_spec_file(path, digest), self.value)
        with self.assertRaisesRegex(audit_spec.SpecError, "不一致"):
            audit_spec.verify_spec_file(path, "b" * 64)
        for invalid in ("relative.json", str(self.root / "nested/../approved.json"), self.root):
            with self.subTest(path=str(invalid)), self.assertRaises(audit_spec.SpecError):
                audit_spec.verify_spec_file(invalid)
        link = self.root / "link.json"
        link.symlink_to(path)
        with self.assertRaisesRegex(audit_spec.SpecError, "符号链接"):
            audit_spec.verify_spec_file(link)
        directory = self.root / "linked-directory"
        directory.symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(audit_spec.SpecError, "符号链接"):
            audit_spec.verify_spec_file(directory / "approved.json")

    def test_verify_file_rejects_duplicate_keys_and_nonfinite_json(self):
        for i, body in enumerate(('{"a":1,"a":2}', '{"n":NaN}', '{"n":Infinity}', '{broken',
                                  json.dumps(self.value).replace('"max": 7', '"max": 1e999'))):
            path = self.root / ("invalid-%d.json" % i)
            path.write_text(body, encoding="utf-8")
            with self.subTest(body=i), self.assertRaises(audit_spec.SpecError):
                audit_spec.verify_spec_file(path)


if __name__ == "__main__":
    unittest.main()

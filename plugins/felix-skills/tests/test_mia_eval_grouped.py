"""匿名分组量表的单评与横评回归。"""
import copy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

path = Path(__file__).with_name("test_mia_eval_comparison.py")
spec = importlib.util.spec_from_file_location("fixture_compare", path)
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
cmp = fixture.cmp
renderer = cmp.load_renderer()
helper = renderer.grouped_module()


def rubric():
    text = "## 统一评分规则\n按例等权。\n"
    for group, code, kind in [("执行", "A1", "二元"), ("执行", "A2", "交付"),
                              ("判断", "B1", "案例"), ("产物", "C1", "产物"), ("服务", "D1", "对象")]:
        text += (f"## {group}\n### {code} 评估\n**口径** {kind} · **适用** 有依据 · "
                 "**不适用** 未触发 · **未知** 缺资料 · **配对** 同一目标\n")
        text += "**通过** **不通过**\n" if code.startswith("A") else "**0 分** **1 分** **2 分** **3 分**\n"
    return helper.compile_markdown(text)


def example(dimensions):
    definition = renderer.demo_data(4)[0]["audit_spec"]
    definition["dimensions"] = dimensions
    return renderer.example_for_spec(definition)


def site(root, task, dimensions):
    manifest, report = example(dimensions)
    key = "case-0001"
    manifest["cases"][0]["case_key"] = report["case_key"] = key
    manifest["task_url"] = f"https://mia-ai.bytedance.net/evaluation/remark?task_id={task}&space_id=1"
    for d in report["dimensions"]:
        if d["id"] == "c1":
            first = d["objects"][0]
            first["value"] = 3 if task == 1 else 1
            if task == 1:
                d["objects"].append(dict(first, key="only-left", value=0))
                d["objects"].append(dict(first, key="unknown", status="unknown", value=None))
            d["value"] = 1.5 if task == 1 else 1
        if d["id"] == "b1":
            d.update(status="unknown", value=None)
        if d["id"] == "d1":
            d.update(status="not_applicable", value=None, objects=[])
    renderer.validate_manifest(manifest)
    renderer.validate_case(report, manifest)
    reports = {key: report}
    stats = renderer.audit_statistics(manifest, reports)
    sources = [fixture.save(root / "manifest.json", manifest),
               fixture.save(root / "reports" / (key + ".json"), report)]
    source = fixture.save(root / "evidence" / key / "input.json", [{"question": 1}])
    fixture.save(root / "acquisition/run-setup/inventory.json",
                 dict(task_id=task, task=dict(task_name=f"模型{task}"),
                      cases=[dict(case_key=key, data_id="1", inputs=[dict(kind="original", **source)])]))
    fixture.save(root / "site/render-manifest.json", dict(source_files=sources, placeholder_cases=[]))
    fixture.save(root / "site/statistics.json", stats)
    summary = renderer.render_summary(manifest, reports, {"issues": []}, [])
    index = root / "site/index.html"
    index.write_text(summary)
    return index.as_uri()


class Grouped(unittest.TestCase):
    def test_single_and_comparison(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            urls = [site(root / str(task), task, rubric()) for task in (1, 2)]
            single = (root / "1/site/index.html").read_text()
            self.assertIn("1.50 / 3", single)
            self.assertIn("33.3%", single)
            self.assertIn("应交付完成率", single)
            out = root / "compare.html"
            cmp.generate(urls, out)
            page = out.read_text()
            self.assertEqual(page.count('class="group"'), 4)
            self.assertIn("+2.00", page)
            self.assertIn("0 对对象", page)
            self.assertIn("应交付完成率", page)
            self.assertIn("未知 1", page)

    def test_duplicate_wrong_mean_and_missing_evidence(self):
        manifest, report = example(rubric())
        for error in ("duplicate", "mean", "ref", "null"):
            broken = copy.deepcopy(report)
            d = broken["dimensions"][3]
            if error == "duplicate":
                d["objects"] *= 2
            elif error == "mean":
                d["value"] = 1
            elif error == "ref":
                d["objects"][0]["evidence_refs"] = ["bad-ref"]
            else:
                d["objects"][0]["value"] = None
            with self.assertRaises(renderer.ContractError):
                renderer.validate_case(broken, manifest)

    def test_intersection_by_type_layer_and_case_weight(self):
        def obj(key, score, layer="final", kind="a"):
            return dict(key=key, value=score, layer=layer, type=kind, status="measured")
        left = [obj("x", 0), obj("y", 2), obj("z", 3), obj("w", 3), obj("local:q", 2)]
        right = [obj("x", 1), obj("y", 1), obj("z", 2, "submitted"), obj("w", 0, kind="b"), obj("local:q", 1)]
        def index(items):
            return {"by_key": {"a": {"objects": items}, "b": {"objects": [obj("z", 3)]}}}
        samples, n = helper.paired_objects(index(left), index(right), [("a","a"), ("b","b")])
        self.assertEqual((samples, n), ([[1,3],[1,3]], 3))

    def test_delivery_missing_and_partial(self):
        objects = [dict(status=s) for s in ("completed", "missed", "unknown", "not_applicable")]
        result = helper.summarize(dict(unit="delivery", cases=[dict(objects=objects), dict(status="unknown")]))
        self.assertEqual(result, dict(rate="50.0%", completed=1, missed=1, unknown=1, exempt=1, missing_cases=1))

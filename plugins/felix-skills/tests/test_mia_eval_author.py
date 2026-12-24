"""从匿名设计材料生成 Markdown，再由真实单评编译器和校验器读取。"""
import importlib.util
import json
from pathlib import Path
import re
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1] / "skills/mia-eval"
spec = importlib.util.spec_from_file_location("author", ROOT / "scripts/author_dimensions.py")
author = importlib.util.module_from_spec(spec)
spec.loader.exec_module(author)
renderer = author.sibling("render_report")


def example():
    text = (ROOT / "references/author-dimensions.md").read_text(encoding="utf-8")
    return json.loads(re.search(r"```json\n(.*?)\n```", text, re.S)[1])


class AuthorTests(unittest.TestCase):
    def test_agent_markdown_and_safe_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "文档/量表.md"
            self.assertEqual(author.generate(example(), out), (1, 1))
            text = out.read_text()
            self.assertIn("### A1 时刻遵循", text)
            self.assertIn("agent_id=`demo-agent`", text)
            self.assertIn("**证据**", text)
            self.assertNotIn("$groups", text)
            with self.assertRaises(FileExistsError):
                author.generate(example(), out)
            self.assertEqual(out.read_text(), text)

    def test_workflow_and_five_units_roundtrip(self):
        data = example()
        data.update(目标类型="Workflow", graph_id=data.pop("agent_id"))
        first = data["分组"][0]["指标"][0]
        data["分组"][0]["指标"].append(dict(first, 名称="提交", 口径="交付"))
        levels = {f"{n} 分": f"可核验 {n} 项" for n in range(4)}
        data["分组"].append(dict(名称="质量", 评价对象="输出", 共用标准="参照输出约定",
                                 指标=[dict(first, 名称=k, 口径=k, 分档=levels)
                                       for k in ("案例", "对象", "产物")]))
        text, groups, total = author.render(data)
        self.assertEqual((groups, total), (2, 5))
        self.assertIn("graph_id=", text)
        dims = renderer.grouped_module().compile_markdown(text)
        self.assertEqual([d["unit"] for d in dims], ["binary","delivery","case","object","artifact"])
        self.assertIn("参照输出约定", dims[-1]["standard"])
        audit = renderer.demo_data(4)[0]["audit_spec"]
        audit.update(dimensions=dims)
        audit["target"].update(motif_type="workflow", graph_id="demo-agent", agent_id="")
        manifest, report = renderer.example_for_spec(audit)
        renderer.validate_manifest(manifest)
        renderer.validate_case(report, manifest)

    def test_reject_ambiguous_or_incomplete_materials(self):
        for key, val in [("适用",""), ("证据",""), ("配对",""), ("未知",""), ("不适用",""),
                         ("口径","评级"), ("分档",{"通过":"满足"}), ("标准","缺失\n### A2 多余标题")]:
            data = example()
            data["分组"][0]["指标"][0][key] = val
            with self.subTest(key=key), self.assertRaises(ValueError):
                author.render(data)
        with self.assertRaisesRegex(ValueError, "固定版本"):
            author.render(dict(example(), 版本="latest"))

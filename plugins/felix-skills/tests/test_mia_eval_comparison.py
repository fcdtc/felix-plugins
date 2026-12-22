import hashlib
import importlib.util
import json
import re
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "skills/mia-eval/scripts/compare_reports.py"
spec = importlib.util.spec_from_file_location("compare_reports", SCRIPT)
cmp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cmp)


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(data).encode()
    path.write_bytes(raw)
    return {"path": str(path), "sha256": hashlib.sha256(raw).hexdigest()}


def fixture(root, task, order, change=False):
    site = root / "site"
    keys = ["case-0001", "case-0002"]
    cases = [dict(case_key=k, required_check_ids=["design"]) for k in keys]
    manifest = dict(cases=cases, audit_spec_sha256="test", target=dict(version=task),
                    task_url=f"https://mia-ai.bytedance.net/evaluation/remark?task_id={task}&space_id=1")
    sources = [save(root / "manifest.json", manifest)]
    items, results = [], []
    for k, i in zip(keys, order):
        row = dict(user_id=task, question=i + int(change))
        source = save(root / "evidence" / k / "input.json", [row])
        items.append(dict(case_key=k, data_id=str(i), inputs=[dict(kind="original", **source)]))
        report = dict(case_key=k, metrics=dict(latency_ms=task*1000, tool_calls=0),
                      token_usage=dict(cumulative=dict(status="measured", total_tokens=100 // task)))
        sources.append(save(root / "reports" / (k + ".json"), report))
        status = "unknown" if i == 2 and task == 1 else ("pass" if i == 2 or task == 1 else "fail")
        results.append(dict(case_key=k, status=status))
    save(root / "acquisition/run-setup/inventory.json",
         dict(task_id=task, task=dict(task_name=f"模型{task}"), cases=items))
    save(site / "render-manifest.json", dict(source_files=sources, placeholder_cases=[]))
    dimension = dict(id=str(task), name="事实", standard="<匿名>", applicability="全部",
                     kind="binary", scale=None, cases=results, counts=dict(unknown=int(task == 1), not_applicable=0))
    metric = {"pass": 1, "evaluated": 2, "unknown": 0, "total": 2}
    save(site / "statistics.json", dict(total=2, dimensions=[dimension], audit_spec_sha256="test",
                                       design_adherence=metric, tool_adherence=metric))
    index = site / "index.html"
    index.write_text("匿名")
    return index.as_uri()


class Comparison(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "compare.html"
        self.a = fixture(self.root / "甲 组", 1, [1, 2])
        self.b = fixture(self.root / "乙", 2, [2, 1])

    def test_pairing_and_layout(self):
        self.assertEqual(cmp.generate([self.a, self.b], self.out), 2)
        page = self.out.read_text()
        self.assertIn("+100.0 个百分点", page)
        self.assertIn("&lt;匿名&gt;", page)
        self.assertNotIn("<匿名>", page)
        self.assertEqual(page.count("<section "), 3)
        self.assertEqual(page.count("<dialog "), 3)
        cost = page.split('id="cost"')[1].split("</table>")[0]
        self.assertEqual(cost.count("<tbody>"), 6)
        self.assertEqual(cost.count("中位数"), 1)
        self.assertIn('class="good">-50.0%', cost)
        self.assertIn('class="bad">+100.0%', cost)
        self.assertIn("0/2 对", cost)
        self.assertNotIn("inf", cost)
        self.assertEqual(len(re.findall("<tr><td>", cost)), 14)
        with self.assertRaises(FileExistsError):
            cmp.generate([self.a, self.b], self.out)

    def test_reject_conflicting_inputs_and_stale_reports(self):
        other = fixture(self.root / "丙", 3, [1, 2], change=True)
        with self.assertRaisesRegex(ValueError, "业务输入"):
            cmp.generate([self.a, other], self.out)
        (self.root / "乙/reports/case-0001.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "渲染记录"):
            cmp.generate([self.a, self.b], self.out)
        self.assertFalse(self.out.exists())

    def test_numeric(self):
        values = [dict(status="measured", value=2), dict(status="unknown")]
        self.assertEqual(cmp.measure("score", values)[0], 2)
        values[0]["value"] = {"numerator": 2, "denominator": 5}
        self.assertEqual(cmp.measure("ratio", values)[0], 0.4)

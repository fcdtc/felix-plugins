"""报告展示回归：三Tab、内嵌Case及统一业务维度表；仅匿名离线数据。"""
import copy
import importlib.util
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1] / "skills/mia-eval"
spec = importlib.util.spec_from_file_location("presentation_renderer", ROOT / "scripts/render_report.py")
renderer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(renderer)


class Nodes(HTMLParser):
    def __init__(self):
        super().__init__()
        self.nodes = []

    def handle_starttag(self, tag, attrs):
        self.nodes.append((tag, dict(attrs)))


class PresentationTests(unittest.TestCase):
    def setUp(self):
        self.manifest, self.reports, self.synthesis = renderer.demo_data(version=4)

    def page(self, reports=None):
        return renderer.render_summary(self.manifest, self.reports if reports is None else reports, self.synthesis, set())

    def test_three_tabs_and_only_overview_visible_at_rest(self):
        page = self.page()
        parser = Nodes()
        parser.feed(page)
        tabs = [attrs for tag, attrs in parser.nodes if attrs.get("role") == "tab"]
        self.assertEqual([a["aria-controls"] for a in tabs], ["overview", "issues", "cases"])
        self.assertEqual([a["aria-selected"] for a in tabs], ["true", "false", "false"])
        self.assertIn('tabindex="-1">案例列表</button>', page)
        self.assertIn('<h2 id="cases-heading">案例列表</h2>', page)
        self.assertNotIn("各个 Case", page)
        panels = [attrs for tag, attrs in parser.nodes if attrs.get("role") == "tabpanel"]
        self.assertEqual([a["id"] for a in panels], ["overview", "issues", "cases"])
        self.assertNotIn("hidden", panels[0])
        self.assertIn("hidden", panels[1])
        self.assertIn("hidden", panels[2])
        self.assertIn("问题汇总", page.split('id="issues"', 1)[1].split('id="cases"', 1)[0])
        self.assertIn("调用时间线", page.split('id="cases"', 1)[1])
        ids = [attrs["id"] for tag, attrs in parser.nodes if "id" in attrs]
        self.assertEqual(len(ids), len(set(ids)))

    def test_brief_layout_has_one_case_summary_before_metrics(self):
        for version in (1, 2, 3, 4):
            with self.subTest(version=version):
                manifest, reports, synthesis = renderer.demo_data(version=version)
                before = copy.deepcopy((manifest, reports, synthesis))
                statistics = renderer.audit_statistics(manifest, reports)
                page = renderer.render_summary(manifest, reports, synthesis, set())
                overview = page.split('<div id="overview"', 1)[1].split('<div id="issues"', 1)[0]
                rail, metrics = overview.split('<section class="metrics-panel"', 1)
                self.assertIn('<aside class="report-rail" aria-label="案例概况">', rail)
                self.assertEqual(overview.count('<div class="stats">'), 1)
                self.assertNotIn('<div class="stats">', metrics)
                self.assertIn('data-status="total"', rail)
                self.assertIn('data-status="insufficient"', rail)
                self.assertIn('class="evaluation-link"', rail)
                self.assertIn('id="metadata-details"', rail)
                self.assertNotIn('id="metadata-details" class="metadata-details" open', rail)
                if version < 4:
                    self.assertIn('data-status="recovered"', rail)
                self.assertEqual((manifest, reports, synthesis), before)
                self.assertEqual(renderer.audit_statistics(manifest, reports), statistics)

    def test_metrics_public_helper_keeps_case_summary_by_default(self):
        statistics = renderer.audit_statistics(self.manifest, self.reports)
        default = renderer.render_metrics(statistics, self.manifest, self.reports)
        metrics_only = renderer.render_metrics(statistics, self.manifest, self.reports, include_case_statistics=False)
        self.assertIn('<div class="stats">', default)
        self.assertNotIn('<div class="stats">', metrics_only)
        self.assertEqual(default, renderer.render_case_statistics(statistics) + metrics_only)

    def test_brief_mobile_keeps_all_metric_status_counts(self):
        style = (ROOT / "templates/style.css").read_text()
        for index, label in ((4, "失败"), (5, "无法判断"), (6, "不适用")):
            self.assertIn(f'.metric-row > td:nth-child({index})::before {{ content: "{label}";', style)
        self.assertNotIn('td:nth-child(n + 4) { display: none;', style)
        self.assertIn(':root:not([data-theme="light"])', style)
        self.assertIn(':root[data-theme="dark"]', style)

    def test_brief_collapsed_metadata_and_mobile_links_keep_their_boxes(self):
        style = (ROOT / "templates/style.css").read_text()
        self.assertIn('.metadata-details:not([open]) > .metadata-body { display: none; }', style)
        self.assertIn('.metric-detail table { width: max-content; min-width: 100%; }', style)
        self.assertIn('.metric-detail a { display: inline-block; max-width: 100%; }', style)

    def test_business_dimensions_share_top_table_without_repeated_name_or_standard(self):
        page = self.page()
        metrics = page.split('id="audit-metrics-table"', 1)[1].split('<div id="issues"', 1)[0]
        for axis in ("执行版本与对象关联通过占比", "设计遵循通过案例占比", "工具入参检查通过案例占比"):
            self.assertNotIn(axis, page)
        for d in self.manifest["audit_spec"]["dimensions"]:
            key = "dimension-" + d["id"]
            self.assertIn('data-metric-target="metric-detail-' + key + '"', metrics)
            detail = metrics.split('id="metric-detail-' + key + '"', 1)[1].split('</td></tr>', 1)[0]
            self.assertNotIn(d["name"], detail)
            self.assertNotIn(d["standard"], detail)
            self.assertNotIn("审核标准", detail)
            self.assertNotIn("适用条件", detail)
            self.assertIn("依据与缺口", detail)
        self.assertNotIn("按自定义维度汇总", page)

    def test_all_metrics_are_contiguous_without_a_dimension_section_header(self):
        second = copy.deepcopy(self.manifest["audit_spec"]["dimensions"][0])
        second.update(id="second-evidence", name="补充依据")
        self.manifest["audit_spec"]["dimensions"].append(second)
        for report in self.reports.values():
            result = copy.deepcopy(report["dimensions"][0])
            result["id"] = second["id"]
            report["dimensions"].append(result)
        before = copy.deepcopy(renderer.audit_statistics(self.manifest, self.reports))
        page = self.page()
        metrics = page.split('id="audit-metrics-table"', 1)[1].split('<div id="issues"', 1)[0]
        labels = re.findall(r'class="metric-name">([^<]+)</span>', metrics)
        self.assertEqual(labels, ["设计遵循率", "已知调用正确率"] +
                         [d["name"] for d in self.manifest["audit_spec"]["dimensions"]])
        self.assertNotIn("流程完成率", page)
        self.assertNotIn("execution", before["case_axes"])
        for removed in ("业务审核维度", "每项独立统计，展开查看逐例结果与依据", "metric-section-row"):
            self.assertNotIn(removed, page)
        self.assertEqual(renderer.audit_statistics(self.manifest, self.reports), before)

    def test_overview_omits_inventory_section_without_changing_coverage(self):
        for reports in (self.reports, {"pass": self.reports["pass"]}):
            before = copy.deepcopy(renderer.audit_statistics(self.manifest, reports))
            page = self.page(reports)
            overview = page.split('id="overview"', 1)[1].split('id="issues"', 1)[0]
            self.assertNotIn('<h3>调用清单完整性</h3>', page)
            self.assertNotIn('<th scope="col">已列调用数</th>', overview)
            self.assertIn("已知调用正确率", overview)
            self.assertEqual(renderer.audit_statistics(self.manifest, reports), before)
            self.assertIn("调用清单不完整", overview)
        complete = copy.deepcopy(self.reports)
        for report in complete.values():
            report["tool_usage_review"]["inventory_complete"] = True
        self.assertIn("工具使用正确率", self.page(complete))

    def test_measurements_remain_numeric_not_fake_pass_rates(self):
        definition = self.manifest["audit_spec"]["dimensions"][0]
        definition.update(kind="score", scale={"min": 1, "max": 5})
        for report in self.reports.values():
            report["dimensions"][0].update(status="measured", value=3)
        page = self.page()
        self.assertIn("均值 3", page)
        self.assertIn("已测量", page)
        self.assertIn("测量值", page)
        self.assertNotIn("通过率：3", page)

    def metric_detail(self, page, key):
        return page.split('id="metric-detail-' + key + '"', 1)[1].split('</div></td></tr>', 1)[0]

    def test_rate_denominators_exclude_unknown_and_not_applicable(self):
        self.reports["pass"]["dimensions"][0].update(status="not_applicable", reason="没有触发")
        before = copy.deepcopy((self.manifest, self.reports))
        stats = renderer.audit_statistics(self.manifest, self.reports)
        self.assertEqual(stats["statistics_schema_version"], 4)
        self.assertEqual((stats["design_adherence"]["total"], stats["design_adherence"]["evaluated"],
                          stats["design_adherence"]["rate"]), (12, 11, "90.9%"))
        self.assertEqual((stats["tool_adherence"]["total"], stats["tool_adherence"]["evaluated"],
                          stats["tool_adherence"]["rate"]), (5, 4, "75.0%"))
        dimension = stats["dimensions"][0]
        self.assertEqual((dimension["total"], dimension["applicable"], dimension["evaluated"],
                          dimension["rate"]), (4, 3, 2, "50.0%"))
        self.assertEqual(len(dimension["cases"]), 4)
        self.assertEqual((self.manifest, self.reports), before)
        for axis in stats["case_axes"].values():
            self.assertEqual(axis["evaluated"], axis["pass"] + axis["fail"])
            self.assertEqual(axis["rate"], renderer.ratio(axis["pass"], axis["evaluated"]))
        for tool in stats["tool_adherence_by_tool"]:
            self.assertEqual(tool["evaluated"], tool["pass"] + tool["fail"])
        page = self.page()
        self.assertIn("通过 / 可判定", page)
        self.assertIn("10 / 11", page)
        self.assertIn("3 / 4", page)

    def test_tool_expansion_retains_pass_only_and_unknown_only_tools(self):
        self.reports["pass"]["tool_usage_review"]["calls"][0]["tool_name"] = "all-pass-tool"
        self.reports["insufficient"]["tool_usage_review"]["calls"][0]["tool_name"] = "all-unknown-tool"
        stats = renderer.audit_statistics(self.manifest, self.reports)
        tools = {tool["tool_name"]: tool for tool in stats["tool_adherence_by_tool"]}
        self.assertEqual((tools["all-pass-tool"]["total"], tools["all-pass-tool"]["evaluated"],
                          tools["all-pass-tool"]["rate"]), (1, 1, "100.0%"))
        self.assertEqual((tools["all-unknown-tool"]["total"], tools["all-unknown-tool"]["evaluated"],
                          tools["all-unknown-tool"]["rate"]), (1, 0, "N/A"))
        detail = self.metric_detail(self.page(), "tools")
        self.assertIn("all-pass-tool", detail)
        self.assertIn("all-unknown-tool", detail)
        self.assertIn("100.0%", detail)
        self.assertIn("N/A", detail)
        report = copy.deepcopy(self.reports["insufficient"])
        stats = renderer.audit_statistics(self.manifest, {"insufficient": report})
        self.assertEqual((stats["tool_adherence"]["total"], stats["tool_adherence"]["evaluated"],
                          stats["tool_adherence"]["rate"]), (1, 0, "N/A"))
        self.assertIn("没有可判定调用时为 N/A", renderer.render_call_review(self.manifest, report))

    def test_numeric_measurements_exclude_missing_and_inapplicable_values(self):
        definition = self.manifest["audit_spec"]["dimensions"][0]
        definition.update(kind="ratio", scale=None)
        for report in self.reports.values():
            report["dimensions"][0].update(status="measured", value={"numerator": 3, "denominator": 4})
        self.reports["pass"]["dimensions"][0].update(status="unknown", value=None)
        self.reports["insufficient"]["dimensions"][0].update(status="not_applicable", value=None)
        stats = renderer.audit_statistics(self.manifest, self.reports)["dimensions"][0]
        self.assertEqual((stats["total"], stats["applicable"], stats["evaluated"]), (4, 3, 2))
        self.assertEqual(stats["measurement"], {"numerator": 6, "denominator": 8, "rate": "75.0%"})
        self.assertNotIn("data-open-case", self.metric_detail(self.page(), "dimension-recommendation-evidence"))
        self.assertEqual(len(stats["cases"]), 4)

    def test_metric_expansions_show_only_failed_checks_and_cases(self):
        self.reports["pass"]["dimensions"][0].update(status="not_applicable", reason="没有触发")
        page = self.page()
        design = self.metric_detail(page, "design")
        self.assertIn('data-open-case="case-panel-2"', design)
        for ordinal in (1, 3, 4):
            self.assertNotIn('data-open-case="case-panel-' + str(ordinal) + '"', design)
        dimension = self.metric_detail(page, "dimension-recommendation-evidence")
        self.assertIn('data-open-case="case-panel-4"', dimension)
        for ordinal in (1, 2, 3):
            self.assertNotIn('data-open-case="case-panel-' + str(ordinal) + '"', dimension)
        tools = self.metric_detail(page, "tools")
        self.assertIn("synthetic-tool", tools)
        self.assertIn("75.0%", tools)
        self.assertIn("无法判断", tools)
        self.assertIn("可判定调用数", tools)
        cases = page.split('<div id="cases"', 1)[1]
        for ordinal in range(1, 5):
            self.assertIn('id="case-panel-' + str(ordinal) + '"', cases)
        self.assertIn("无法判断", cases)
        self.assertIn("不适用", cases)

    def test_empty_failed_expansion_does_not_invent_a_failure(self):
        report = self.reports["pass"]
        for result in report["dimensions"]:
            result.update(status="unknown", reason="缺证", evidence_refs=[])
        page = self.page({"pass": report})
        for key in ("design", "dimension-recommendation-evidence"):
            detail = self.metric_detail(page, key)
            self.assertIn("没有失败案例", detail)
            self.assertNotIn("data-open-case", detail)
        stats = renderer.audit_statistics(self.manifest, {})
        self.assertEqual(stats["design_adherence"]["rate"], "N/A")
        self.assertEqual(stats["tool_adherence"]["rate"], "N/A")
        self.assertEqual(stats["dimensions"][0]["rate"], "N/A")
        self.assertEqual(stats["dimensions"][0]["evaluated"], 0)

    def test_numeric_expansion_keeps_measurements_in_full_case_details(self):
        self.manifest["audit_spec"]["dimensions"][0].update(kind="score", scale={"min": 1, "max": 5})
        for report in self.reports.values():
            report["dimensions"][0].update(status="measured", value=3, reason="可核对测量")
        page = self.page()
        detail = self.metric_detail(page, "dimension-recommendation-evidence")
        self.assertNotIn("data-open-case", detail)
        self.assertIn("没有失败案例", detail)
        self.assertIn("均值 3", page)
        self.assertIn("可核对测量", page.split('<div id="cases"', 1)[1])

    def test_all_cases_and_missing_placeholder_are_embedded_in_cases_tab(self):
        reports = {"pass": self.reports["pass"]}
        page = self.page(reports)
        body = page.split('id="cases"', 1)[1]
        for c in self.manifest["cases"]:
            self.assertIn('id="case-panel-' + str(c["ordinal"]) + '"', body)
            self.assertIn(c["title"], body)
        self.assertIn("缺少本例独立报告", body)
        self.assertIn("预期与实际检查", body)
        self.assertIn('href="cases/pass.html"', body)
        self.assertNotIn('data-open-case="case-panel-1"', page)
        self.assertNotIn("<iframe", page)

    def test_rendering_leaves_all_audit_objects_and_statistics_unchanged(self):
        before = copy.deepcopy((self.manifest, self.reports, self.synthesis))
        statistics = renderer.audit_statistics(self.manifest, self.reports)
        self.page()
        self.assertEqual((self.manifest, self.reports, self.synthesis), before)
        self.assertEqual(renderer.audit_statistics(self.manifest, self.reports), statistics)

    def test_embedded_detail_preserves_privacy_and_only_fact_findings(self):
        report = self.reports["pass"]
        report["identity"].update(motif_id="private-motif-id", agent_id="private-agent-id")
        self.manifest["target"] = copy.deepcopy(report["identity"])
        report["findings"] = [dict(self.reports["fail"]["findings"][0], suggestion="不要显示的修改建议", regression="不要显示的验证办法")]
        page = self.page()
        for secret in ("private-motif-id", "private-agent-id", "不要显示的修改建议", "不要显示的验证办法", "修改建议与回归验证"):
            self.assertNotIn(secret, page)
        self.assertIn(report["findings"][0]["expected"], page)
        self.assertIn(report["findings"][0]["observed"], page)

    def test_tab_metric_and_case_navigation_handlers(self):
        if not shutil.which("node"):
            self.skipTest("Node.js 不可用")
        source = (ROOT / "templates/controls.js").read_text()
        setup = r'''
const assert = require("node:assert/strict");
function node(attrs = {}, dataset = {}) {
  return { attrs, dataset, hidden: false, open: false, tabIndex: 0, events: {}, label: {textContent:"展开 ▾"},
    addEventListener(name, fn) { this.events[name] = fn; }, getAttribute(k) { return this.attrs[k] ?? null; },
    setAttribute(k,v) { this.attrs[k] = v; }, removeAttribute(k) { delete this.attrs[k]; },
    querySelector(selector) { return selector === "summary" ? this : this.label; }, focus() { this.focused = true; }, scrollIntoView() {} };
}
const nodes = {"theme-choice":node(), overview:node(), issues:node(), cases:node(), detail:node(), "case-panel-1":node()};
nodes.detail.hidden = true;
const tabs = ["overview","issues","cases"].map(name => node({"aria-controls":name}, {}));
const metric = node({"aria-controls":"detail", "aria-expanded":"false"}, {metricTarget:"detail"});
const link = node({}, {openCase:"case-panel-1"});
const hashes = [];
global.window = {location:{hash:"#issues"}, history:{replaceState(_a,_b,h) {hashes.push(h); window.location.hash=h;}}, addEventListener(name, fn) {this[name]=fn;}};
global.document = {documentElement:node(), getElementById(id) {return nodes[id] ?? null;}, querySelectorAll(selector) {return selector === '[role="tab"]' ? tabs : selector === '[data-metric-target]' ? [metric] : selector === '[data-open-case]' ? [link] : [];}};
'''
        checks = r'''
assert.equal(nodes.issues.hidden, false); assert.equal(nodes.overview.hidden, true);
tabs[0].events.click(); assert.equal(nodes.overview.hidden,false); assert.equal(nodes.issues.hidden,true);
metric.events.click(); assert.equal(nodes.detail.hidden,false); assert.equal(metric.attrs["aria-expanded"],"true");
metric.events.click(); assert.equal(nodes.detail.hidden,true); assert.equal(metric.label.textContent,"展开 ▾");
let prevented=false; link.events.click({preventDefault(){prevented=true;},button:0});
assert.equal(prevented,true); assert.equal(nodes.cases.hidden,false); assert.equal(nodes["case-panel-1"].open,true); assert.equal(window.location.hash,"#cases");
tabs[2].events.keydown({key:"Home",preventDefault(){}}); assert.equal(nodes.overview.hidden,false); assert.equal(tabs[0].focused,true);
window.location.hash="#unknown"; window.hashchange(); assert.equal(nodes.overview.hidden,false);
process.stdout.write("ok");
'''
        result = subprocess.run(["node", "-e", setup + source + checks], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "ok")


class FirstPassReportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        result = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "scripts/render_report.py"),
                                 "demo", "--out", str(self.root / "input")], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.input = self.root / "input"
        self.frozen = self.input / "audit/runtime/skill"

    def run_site(self, out, frozen=True):
        script = (self.frozen if frozen else ROOT) / "scripts/render_report.py"
        return subprocess.run([sys.executable, "-I", "-B", str(script), "site",
                               "--manifest", str(self.input / "manifest.json"),
                               "--reports-dir", str(self.input / "reports"),
                               "--synthesis", str(self.input / "synthesis.json"),
                               "--audit-spec", str(self.input / "audit/runtime/audit-spec.json"),
                               "--out", str(out / "index.html")], capture_output=True, text=True)

    def test_one_frozen_command_directly_outputs_the_final_report(self):
        out = self.root / "output"
        before = {p: p.read_bytes() for p in self.input.rglob("*.json")}
        result = self.run_site(out)
        self.assertEqual(result.returncode, 0, result.stderr)
        statistics = json.loads(result.stdout)
        stored = renderer.load_json(out / "statistics.json")
        self.assertEqual(statistics, stored)
        for key in ("counts", "design_adherence", "tool_adherence", "case_axes", "dimensions"):
            self.assertEqual(statistics[key], renderer.audit_statistics(renderer.load_json(self.input / "manifest.json"),
                {p.stem:renderer.load_json(p) for p in (self.input / "reports").glob("*.json")})[key])
        page = (out / "index.html").read_text()
        self.assertIn('tabindex="-1">案例列表</button>', page)
        self.assertIn('data-metric-target="metric-detail-dimension-recommendation-evidence"', page)
        self.assertNotIn("修改建议与回归验证", page)
        for removed in ("流程完成率", "流程收尾标准", "任务是否处理完"):
            self.assertNotIn(removed, page)
            self.assertTrue(all(removed not in p.read_text() for p in (out / "cases").glob("*.html")))
        self.assertNotIn("execution", json.dumps(stored))
        self.assertNotIn("completion_criteria", json.dumps(stored))
        self.assertTrue((self.frozen / "templates/case-body.html").is_file())
        self.assertTrue(all(p.read_bytes() == data for p, data in before.items()))
        info = renderer.load_json(out / "render-manifest.json")
        self.assertEqual(info["tabs"], ["综合表现", "问题汇总", "案例列表"])
        self.assertEqual(len(info["case_pages"]), 4)
        self.assertTrue(info["frozen_renderer"])
        self.assertEqual(info["source_schema_version"], 4)
        self.assertIn("case-body.html", {Path(p["path"]).name for p in info["renderer_files"]})

    def test_missing_reports_are_real_placeholders_not_fake_checks(self):
        (self.input / "reports/pass.json").unlink()
        result = self.run_site(self.root / "missing")
        self.assertEqual(result.returncode, 0, result.stderr)
        stats = json.loads(result.stdout)
        self.assertEqual(stats["total"], 4)
        self.assertEqual(stats["placeholder_cases"], ["pass"])
        self.assertFalse(stats["design_adherence"]["checks_complete"])
        self.assertTrue((self.root / "missing/cases/pass.html").is_file())
        self.assertIn("缺少本例独立报告", (self.root / "missing/index.html").read_text())

    def test_bad_packet_fails_before_creating_output(self):
        path = self.input / "evidence/fail/tool-calls.json"
        calls = renderer.load_json(path)
        calls[0]["tool_call_id"] = "wrong"
        path.write_text(json.dumps(calls))
        out = self.root / "invalid"
        result = self.run_site(out)
        self.assertEqual(result.returncode, 2)
        self.assertIn("调用集合", result.stderr)
        self.assertFalse(out.exists())

    def test_existing_output_requires_an_independent_directory(self):
        out = self.root / "existing"
        out.mkdir()
        marker = out / "keep.txt"
        marker.write_text("保留")
        result = self.run_site(out)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(marker.read_text(), "保留")
        self.assertFalse((out / "index.html").exists())

    def test_frozen_contract_has_one_output_path_and_suppressed_axes(self):
        contract = renderer.load_json(self.input / "audit/runtime/report-contract.json")
        self.assertEqual(contract["presentation"]["tabs"], ["综合表现", "问题汇总", "案例列表"])
        self.assertEqual(contract["presentation"]["hidden_case_axes"], ["identity", "design", "tool_usage"])
        self.assertEqual(contract["presentation"]["entry_command"], "site")
        self.assertEqual(contract["presentation"]["metric_expansion_statuses"], ["fail"])
        self.assertEqual(contract["presentation"]["tool_metric_expansion"], "全部逐工具统计")
        self.assertIn("unknown与not_applicable排除", contract["presentation"]["pass_rate_denominator"])
        self.assertIn("postprocess_html", contract["presentation"])
        self.assertFalse(contract["presentation"]["postprocess_html"])


if __name__ == "__main__":
    unittest.main()

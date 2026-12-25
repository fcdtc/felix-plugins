"""从两份本地 MIA 单评快照生成离线横评。"""
import argparse
import hashlib
import importlib.util
import json
import math
import os
import re
import statistics
from html import escape
from collections import Counter
from pathlib import Path
from string import Template
from urllib.parse import parse_qs, quote, unquote, urlsplit

TEMPLATE = Path(__file__).resolve().parents[1] / "templates/comparison.html"
BASE = {
    "design_adherence": ("设计遵循率", "通过检查项 ÷ 可判定检查项。两份报告各自统计，检查项范围可能不同。"),
    "tool_adherence": ("工具使用正确率", "正确调用 ÷ 可判定调用。仅入参错误被拒绝计错。"),
}


def load_renderer():
    spec = importlib.util.spec_from_file_location("mia_eval_renderer", Path(__file__).with_name("render_report.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique(items, key):
    result = {}
    for item in items:
        value = item[key]
        require(value and value not in result, f"{key} 为空或重复")
        result[value] = item
    return result


def local_path(url):
    u = urlsplit(url)
    require(u.scheme in ("", "file") and u.netloc in ("", "localhost"), "请提供本地单评目录的 index.html 路径或 file:// 链接")
    path = Path(unquote(u.path) if u.scheme else url).expanduser().resolve(strict=True)
    require(path.is_file() and path.suffix == ".html", "需要本地单评 HTML")
    return path


def load(path, digest=None):
    data = path.read_bytes()
    if digest:
        require(hashlib.sha256(data).hexdigest() == digest, f"文件与单评渲染记录不符：{path.name}")
    return json.loads(data)


def signature(rows):
    # 仅忽略每轮外层的运行账号，保留上下文与轮次顺序。
    rows = rows if isinstance(rows, list) else [rows]
    require(rows, "缺少原始输入")
    clean = []
    for row in rows:
        require(isinstance(row, dict) and row.keys() - {"user_id"}, "缺少可核对的业务输入")
        clean.append({k: v for k, v in row.items() if k != "user_id"})
    return json.dumps(clean, sort_keys=True)


class Report:
    def __init__(self, url, label):
        self.path = local_path(url)
        site = self.path.parent
        root = site.parent
        stats = load(site / "statistics.json")
        lineage = load(site / "render-manifest.json")
        sources = unique([dict(name=Path(f["path"]).name, sha=f["sha256"])
                          for f in lineage["source_files"]], "name")
        manifest = load(root / "manifest.json", sources["manifest.json"]["sha"])
        inventory = load(root / "acquisition/run-setup/inventory.json")
        require(stats["audit_spec_sha256"] == manifest["audit_spec_sha256"], "报告与规范不匹配")
        task = str(inventory["task_id"])
        u = urlsplit(manifest["task_url"])
        query = parse_qs(u.query)
        self.task_url = ""
        if u.scheme == "https" and u.hostname == "mia-ai.bytedance.net" and task.isdigit():
            require(query.get("task_id", [task]) == [task], "MIA 任务与输入清单不匹配")
            space = query.get("space_id", [""])[0]
            if space.isdigit():
                self.task_url = f"https://mia-ai.bytedance.net/evaluation/remark?space_id={space}&task_id={task}"
        name = inventory["task"].get("task_name") or f"任务 {task}"
        self.label = escape(label or (name.upper() if re.fullmatch(r"ds\d+", name, re.I) else name))
        self.task = escape(task)
        self.version = escape(str(manifest["target"]["version"]))
        self.stats = stats
        self.dimensions = unique(stats["dimensions"], "name")
        cases = unique(manifest["cases"], "case_key")
        index = unique(inventory["cases"], "case_key")
        require(len(cases) == stats["total"] > 0, "统计与清单案例数不符")
        self.inputs, self.metrics = {}, {}
        definitions = manifest.get("audit_spec", {}).get("dimensions", [])
        grouped = any("group" in d for d in definitions)
        reports = {}
        if grouped:
            renderer = load_renderer()
            renderer.validate_audit_spec(manifest["audit_spec"])
            require(renderer.audit_spec_hash(manifest["audit_spec"]) == stats["audit_spec_sha256"], "分组规范摘要不一致")
        self.checks = {tuple(c["required_check_ids"]) for c in cases.values()}
        for key in cases:
            require(re.fullmatch(r"case-\d+", key), "无效案例键")
            item = index[key]
            data_id = str(item["data_id"] or "")
            require(data_id and data_id not in self.inputs, "数据 ID 缺失或重复")
            originals = [d for d in item["inputs"] if d["kind"] == "original"]
            require(len(originals) == 1, f"{key} 缺少唯一原始输入")
            original = originals[0]
            rows = load(root / "evidence" / key / "input.json", original["sha256"])
            self.inputs[data_id] = (signature(rows), key)
            self.metrics[key] = {}
            if key in lineage["placeholder_cases"]:
                continue
            file = key + ".json"
            report = load(root / "reports" / file, sources[file]["sha"])
            require(report["case_key"] == key, "逐例报告错位")
            if grouped:
                renderer.validate_case(report, manifest)
                reports[key] = report
            values = dict(report["metrics"])
            usage = report.get("token_usage", {}).get("cumulative", {})
            for field in ("total_tokens", "prompt_tokens", "completion_tokens"):
                values[field] = usage.get(field) if usage.get("status") == "measured" else None
            self.metrics[key] = values
        if grouped:
            require(renderer.dimension_statistics(manifest, reports) == stats["dimensions"],
                    "分组统计与原始报告不一致，请使用同版渲染器重建单评")
        for d in self.dimensions.values():
            d["by_key"] = unique(d["cases"], "case_key")
            require(d["by_key"].keys() == cases.keys(), "维度案例与清单不一致")

    def source(self, out):
        href = quote(os.path.relpath(self.path, out.parent))
        task_link = f'<a href="{escape(self.task_url)}">MIA 任务 {self.task} ↗</a>　' if self.task_url else ""
        return (f'<div><h3>{self.label}</h3>版本 {self.version}<br>'
                f'{task_link}'
                f'<a href="{href}">本地原报告 ↗</a></div>')


class WorkflowReport:
    def __init__(self, url, label):
        self.path = local_path(url)
        data = load(self.path.with_suffix(".workflow.json"))
        require(data["schema"] == 1 and hashlib.sha256(self.path.read_bytes()).hexdigest() == data["html_sha256"],
                "Workflow 单评 HTML 与统计文件不一致")
        self.label = escape(label or data["label"])
        self.task_url = data["task_url"]
        self.inputs, self.metrics, self.dimensions = {}, {}, {}
        cases = data["cases"]
        for row in cases:
            key = row["case_id"]
            data_id = row["source"]["data_id"]
            require(data_id not in self.inputs, "Workflow 单评的数据 ID 重复")
            self.inputs[data_id] = (signature(row["original_input"]), key)
            self.metrics[key] = row["metrics"]
        for d in data["dimensions"]:
            rows = [dict(row["ratings"][d["id"].upper()], case_key=row["case_id"]) for row in cases]
            counts = Counter(r["status"] for r in rows)
            self.dimensions[d["name"]] = dict(d, cases=rows, by_key=unique(rows, "case_key"),
                                               counts=dict(unknown=counts["unknown"], not_applicable=counts["not_applicable"]),
                                               evaluated=counts["measured"]+counts["pass"]+counts["fail"])
        self.stats = {}
        self.checks = []

    def source(self, out):
        url = urlsplit(self.task_url)
        task = (f'<a href="{escape(self.task_url)}">MIA 评分任务</a>　'
                if url.scheme == "https" and url.netloc == "mia-ai.bytedance.net" else "")
        local = escape(quote(os.path.relpath(self.path, out.parent)))
        return f'<div><h3>{self.label}</h3>{task}<a href="{local}">本地原报告 ↗</a></div>'


def report_for(url, label):
    path = local_path(url)
    return (WorkflowReport if path.with_suffix(".workflow.json").is_file() else Report)(url, label)


def match(left, right):
    require(not left.path.samefile(right.path), "请提供两份不同的单评报告")
    require(left.label != right.label, "同名任务请用 --labels 指定两个不同名称")
    require(left.inputs.keys() == right.inputs.keys(), "数据 ID 集合不同，无法全量配对")
    pairs = []
    for data_id, (signature_a, a) in left.inputs.items():
        signature_b, b = right.inputs[data_id]
        require(signature_a == signature_b, f"{a} 与 {b} 的业务输入不同")
        pairs.append((a, b))
    return pairs


def table(headers, groups):
    head = "".join(f"<th>{h}</th>" for h in headers)
    bodies = []
    for group in groups:
        if isinstance(group, str):
            bodies.append(f'<tbody><tr class="group"><th colspan="{len(headers)}">{escape(group)}</th></tr></tbody>')
            continue
        rows = ["<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in group]
        bodies.append("<tbody>" + "".join(rows) + "</tbody>")
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead>{"".join(bodies)}</table></div>'


def fraction(p, n):
    return p / n if n else None


def bar(rate, count):
    if rate is None:
        return "—"
    return (f'<b>{rate:.1%}</b> <em>{count}</em>'
            f'<i><u style="width:{rate:.1%}"></u></i>')


def measure(kind, cases):
    if kind == "binary":
        p = sum(c["status"] == "pass" for c in cases)
        n = sum(c["status"] in ("pass", "fail") for c in cases)
        value = fraction(p, n)
        return value, bar(value, f"{p}/{n}")
    values = [c["value"] for c in cases if c["status"] == "measured"]
    if not values:
        return None, "—"
    if kind == "ratio":
        value = fraction(sum(v["numerator"] for v in values), sum(v["denominator"] for v in values))
        return value, bar(value, f"{len(values)} 例")
    value = statistics.mean(values)
    return value, f"均值 {value:,.2f} · {len(values)} 例"


def quality(reports, pairs, headings):
    rows, raw, dialogs = [], [], []

    def add(name, standard, results, percent=True):
        (a, x), (b, y) = results
        diff = "—"
        if a is not None and b is not None:
            if percent:
                color = "good" if a > b else "bad" if a < b else ""
                diff = f'<b class="{color}">{(a-b)*100:+.1f} 个百分点</b>' if a != b else "0.0"
            else:
                diff = f"{a-b:+.2f}"
        key = f"d{len(rows)}"
        rows.append([f'<button data-dialog="{key}">{escape(name)} ›</button>', x, y, diff])
        dialogs.append(f'<dialog id="{key}"><form method="dialog"><button>关闭 ×</button></form>'
                       f'<h2>{escape(name)}</h2><pre>{standard}</pre></dialog>')

    for key, (name, standard) in BASE.items():
        if not all(key in report.stats for report in reports):
            continue
        results = []
        for report in reports:
            item = report.stats[key]
            p, n = item["pass"], item["evaluated"]
            value = fraction(p, n)
            results.append((value, bar(value, f"{p}/{n}")))
            standard += f"\n{report.label} · 共 {item['total']}，未知 {item['unknown']}"
        if key == "design_adherence":
            standard += "；".join(f"\n{r.label} 每例检查项数 " + "、".join(
                str(n) for n in sorted({len(ids) for ids in r.checks})) for r in reports)
        add(name, standard, results)

    left, right = reports
    grouped = any("group" in d for r in reports for d in r.dimensions.values())
    groups = [rows]
    last_group = None
    if grouped:
        helper = load_renderer().grouped_module()
    for name in dict.fromkeys([*left.dimensions, *right.dimensions]):
        dims = [r.dimensions.get(name) for r in reports]
        original, notes = [], []
        group = next((d["group"] for d in dims if d and "group" in d), None)
        if grouped and group != last_group:
            last_group = group
            rows = []
            groups.extend([group or "其他维度", rows])
        for report, d in zip(reports, dims):
            if not d:
                original.append("—")
                continue
            counts = d["counts"]
            original.append(measure(d["kind"], d["cases"])[1] +
                            f" · 未知 {counts['unknown']} · 不适用 {counts['not_applicable']}")
            if "group" in d:
                original[-1] = measure(d["kind"], d["cases"])[1] + "<br>" + helper.coverage(d)
                if d["unit"] != "binary" and not (d["unit"] == "case" and d["kind"] == "binary"):
                    original[-1] += "<br>" + helper.detail(d)
                notes.append(report.label + " · " + helper.coverage(d))
            notes.append(f"{report.label}\n{escape(d['standard'])}\n{escape(d['applicability'])}")
        raw.append([escape(name), *original])
        a, b = dims
        keys = ("standard", "kind", "scale")
        if group:
            keys += ("unit", "group", "applicability", "rules_sha256")
        if not a or not b or any(a.get(k) != b.get(k) for k in keys):
            add(name, "\n\n".join(notes), [(None, v) for v in original])
            continue
        if group and a["unit"] in ("artifact", "object"):
            samples, total = helper.paired_objects(a, b, pairs)
            results = []
            for values in samples:
                score = statistics.mean(values) if values else None
                if a["kind"] == "binary":
                    results.append((score, bar(score, f"{sum(values)}/{len(values)} 例 · {total} 对对象")
                                    if values else "— · 0 对对象"))
                    continue
                results.append((score, f"{score:.2f} 分 · {len(values)} 对案例 · {total} 对同类对象"
                                if values else "— · 0 对对象"))
            add(name, "\n\n".join(notes), results, a["kind"] == "binary")
            continue
        valid = ("pass", "fail") if a["kind"] == "binary" else ("measured",)
        common = [(i, j) for i, j in pairs if a["by_key"][i]["status"] in valid
                  and b["by_key"][j]["status"] in valid]
        results = [measure(d["kind"], [d["by_key"][pair[k]] for pair in common])
                   for k, d in enumerate(dims)]
        if group and not common:
            results = [(None, "— · 0 对案例")] * 2
        add(name, "\n\n".join(notes), results, a["kind"] in ("binary", "ratio"))
        if group and a["unit"] == "delivery":
            samples, n = helper.paired_objects(a, b, pairs, delivery=True)
            completed = []
            for values in samples:
                rate = fraction(sum(values), n)
                completed.append((rate, bar(rate, f"{sum(values)}/{n} 项") if n else "— · 0 对事项"))
            add("应交付完成率", "\n".join(r.label + " · " + helper.detail(d)
                                     for r, d in zip(reports, dims)), completed)
    return dict(quality=table(["维度", *headings, "差值"], groups),
                raw=table(["维度", *headings], [raw]) if raw else "无自定义维度",
                dialogs="".join(dialogs))


def costs(reports, pairs, headings):
    groups, extra = [], []
    for field, label in (("latency_ms", "耗时"), ("total_tokens", "累计 Token"),
                         ("prompt_tokens", "输入 Token"), ("completion_tokens", "输出 Token"),
                         ("model_calls", "模型调用"), ("tool_calls", "工具调用")):
        values = [[r.metrics[pair[k]].get(field) for k, r in enumerate(reports)] for pair in pairs]
        known = [row for row in values if None not in row]
        require(all(type(v) in (int, float) and math.isfinite(v) and v >= 0
                    for row in known for v in row), f"{label} 有无效测量")
        seconds = field == "latency_ms"
        stats = [("总量", sum), ("均值", statistics.mean)]
        if seconds:
            stats = [("均值", statistics.mean), ("中位数", statistics.median),
                     ("P90", lambda v: sorted(v)[math.ceil(len(v)*0.9)-1]), ("最大值", max)]
        rows = []
        for metric, fn in stats:
            name = f"{label} · {metric}"
            if len(known) != len(pairs):
                name += f" <em>{len(known)}/{len(pairs)} 对</em>"
            if not known:
                rows.append([name, "—", "—", "—"])
                continue
            x, y = [fn(v) for v in zip(*known)]
            display = [f"{v/1000:.1f} 秒" if seconds else
                       f"{v:,.1f}" if metric == "均值" else f"{v:,}" for v in (x, y)]
            color = "good" if x < y else "bad" if x > y else ""
            change = f'<b class="{color}">{x/y-1:+.1%}</b>' if y else "—"
            rows.append([name, *display, change])
        groups.append(rows)
    for field, label in (("tool_failures", "工具失败"), ("business_errors", "业务错误"), ("retries", "重试")):
        row = [label]
        for r in reports:
            values = [m[field] for m in r.metrics.values() if m.get(field) is not None]
            row.append(f"{sum(values)} 次 / {len(values)} 例" if values else "—")
        extra.append(row)
    return dict(cost=table(["指标", *headings, "相对变化"], groups),
                extra="<details><summary>工具失败、业务错误和重试的记录覆盖度</summary>" +
                table(["指标", *headings], [extra]) + "</details>")


def generate(urls, out, labels=(None, None)):
    reports = [report_for(url, label) for url, label in zip(urls, labels)]
    pairs = match(*reports)
    headings = [r.label for r in reports]
    page = Template(TEMPLATE.read_text(encoding="utf-8")).substitute(
        title=" 与 ".join(headings), count=len(pairs),
        sources="".join(r.source(out) for r in reports),
        **quality(reports, pairs, headings), **costs(reports, pairs, headings))
    require(out.suffix.lower() == ".html", "输出需要 .html 后缀")
    out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(out, "x", encoding="utf-8", opener=lambda path, flags: os.open(path, flags, 0o600)) as f:
        f.write(page)
    return len(pairs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", nargs=2, metavar="单评链接")
    parser.add_argument("--labels", nargs=2, default=(None, None), metavar=("名称A", "名称B"))
    parser.add_argument("--out", type=Path, default=Path(".eval/mia-comparison.html"))
    args = parser.parse_args()
    try:
        count = generate(args.reports, args.out, args.labels)
    except (ValueError, KeyError, TypeError, IndexError, OSError, AttributeError) as exc:
        parser.error(f"无法生成横评，请核对单评目录和输入：{exc}")
    print(f"{count} 对案例 · {args.out.absolute()}")

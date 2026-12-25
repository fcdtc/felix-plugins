"""将主 Agent 根据 MIA 固定设计整理的材料写成可直接编译的分组量表。"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
from string import Template, ascii_uppercase


def sibling(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


grouped = sibling("grouped_dimensions")
TEMPLATE = Path(__file__).resolve().parents[1] / "templates/dimensions.md"


def field(data, key, multiline=False):
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"缺少非空文本「{key}」")
    value = value.strip()
    if re.search(r"(?m)^\s*#{1,3}\s|\*\*口径\*\*|\{\{[^}]+\}\}|待填写", value):
        raise ValueError(f"「{key}」含模板占位符或额外标题")
    if not multiline and ("\n" in value or "\r" in value or " · **" in value):
        raise ValueError(f"「{key}」应为单行")
    return value


def rows(data, key):
    values = data.get(key)
    if not isinstance(values, list) or not values or not all(isinstance(v, dict) for v in values):
        raise ValueError(f"「{key}」应为非空对象数组")
    return values


def render(data):
    raw = TEMPLATE.read_text(encoding="utf-8")
    main, group_tpl, item_tpl = [Template(t.strip()) for t in re.split(r"<!-- (?:group|item) -->", raw)]
    kind = field(data, "目标类型")
    if kind not in ("Agent", "Workflow"):
        raise ValueError("目标类型须为 Agent 或 Workflow")
    identity = "agent_id" if kind == "Agent" else "graph_id"
    version = field(data, "版本")
    if version.lower() in ("latest", "draft", "最新", "草稿", "-1"):
        raise ValueError("需要固定版本或精确草稿 revision")
    target = (f"{kind} · {field(data, '名称')} · {version} · "
              f"motif_id=`{field(data, 'motif_id')}` · {identity}=`{field(data, identity)}`")
    groups, overview, expected = [], [], []
    names = set()
    for i, group in enumerate(rows(data, "分组")):
        title = field(group, "名称")
        if i >= len(ascii_uppercase) or title in names or title in ("统一评分规则", "评分示例"):
            raise ValueError(f"分组重复、保留名称或超过 26 组：{title}")
        names.add(title)
        prefix = ascii_uppercase[i]
        items, types, metrics = [], [], set()
        for n, item in enumerate(rows(group, "指标"), 1):
            code = prefix + str(n)
            name = field(item, "名称")
            unit = field(item, "口径")
            if name in metrics or unit not in grouped.UNITS:
                raise ValueError(f"{code} 名称重复或口径无效")
            metrics.add(name)
            binary = unit in ("二元", "交付") or set(item.get("分档") or {}) == {"通过", "不通过"}
            result = "通过 / 不通过" if binary else "0–3 分"
            if result not in types:
                types.append(result)
            labels = ["通过", "不通过"] if binary else ["3 分", "2 分", "1 分", "0 分"]
            levels = item.get("分档")
            if not isinstance(levels, dict) or set(levels) != set(labels):
                raise ValueError(f"{code} 分档应为 {'、'.join(labels)}")
            lines = [field(levels, k) for k in labels]
            if len(set(lines)) != len(lines):
                raise ValueError(f"{code} 各档须有不同的判定依据")
            items.append(item_tpl.substitute(
                code=code, name=name, unit=unit, active=field(item, "适用"),
                excluded=field(item, "不适用"), unknown=field(item, "未知"),
                pair=field(item, "配对"), evidence=field(item, "证据"),
                standard=field(item, "标准", True),
                levels="\n".join(f"- **{k}**：{v}" for k, v in zip(labels, lines))))
            expected.append((code.lower(), title, grouped.UNITS[unit]))
        codes = prefix + "1" + ("–" + code if len(items) > 1 else "")
        cells = [title, field(group, "评价对象"), codes, "、".join(types)]
        overview.append("| " + " | ".join(s.replace("|", "&#124;") for s in cells) + " |")
        shared = field(group, "共用标准", True) + "\n\n" if "共用标准" in group else ""
        groups.append(group_tpl.substitute(group=title, shared=shared, items="\n\n".join(items)))
    markdown = main.substitute(
        title=field(data, "标题"), target=target, scene=field(data, "场景"),
        focus=field(data, "关注点"), sources=field(data, "设计依据"),
        overview="\n".join(overview), groups="\n\n".join(groups), example=field(data, "评分示例", True)) + "\n"
    parsed = grouped.compile_markdown(markdown)
    if [(d["id"], d["group"], d["unit"]) for d in parsed] != expected:
        raise ValueError("回编译的分组、编号或口径与输入不一致")
    return markdown, len(groups), len(parsed)


def generate(data, out):
    if out.suffix.lower() != ".md":
        raise ValueError("输出须为 Markdown 文件")
    markdown, count, total = render(data)
    out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(out, "x", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
        f.write(markdown)
    return count, total


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        data = json.loads(args.input.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("输入应为对象")
        count, total = generate(data, args.out)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"已回编译 {count} 组 {total} 项 · {args.out.absolute()}")

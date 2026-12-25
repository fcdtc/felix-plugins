"""分组量表的 Markdown 编译、逐对象校验和统计。只处理显式标记的量表。"""
import argparse
import hashlib
import json
import math
import re
from collections import Counter
from pathlib import Path
from statistics import mean

UNITS = {"二元": "binary", "交付": "delivery", "案例": "case", "对象": "object", "产物": "artifact"}
DETAIL = {"delivery", "object", "artifact"}
LABELS = {"measured": "已评", "unknown": "未知", "not_applicable": "不适用",
          "completed": "已完成", "missed": "未完成"}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def compile_markdown(source):
    sections = re.split(r"(?m)^## (?!#)(.+)$", source)
    rules = dict(zip(sections[1::2], sections[2::2])).get("统一评分规则", "").strip()
    check(rules, "缺少统一评分规则")
    dimensions = []
    for group, body in zip(sections[1::2], sections[2::2]):
        parts = re.split(r"(?m)^### (.+)$", body)
        shared = parts[0].strip()
        for title, content in zip(parts[1::2], parts[2::2]):
            code, name = title.strip().split(maxsplit=1)
            check(re.fullmatch(r"[A-Z][0-9]+", code), "维度编号无效：" + code)
            check(not any(d["id"] == code.lower() for d in dimensions), "重复维度：" + code)
            scope, standard = content.strip().split("\n", 1)
            match = re.fullmatch(r"\*\*口径\*\* (\S+) · \*\*适用\*\* (.+) · \*\*不适用\*\* (.+) · \*\*未知\*\* (.+) · \*\*配对\*\* (.+)", scope)
            check(match and match[1] in UNITS, "缺少适用、缺证或配对规则：" + code)
            unit = UNITS[match[1]]
            binary = unit in ("binary", "delivery") or ("**通过**" in standard and "**不通过**" in standard)
            levels = ["通过", "不通过"] if binary else [f"{n} 分" for n in range(4)]
            check(all(f"**{level}**" in standard for level in levels), "缺评分档：" + code)
            dimensions.append(dict(id=code.lower(), name=code + " " + name, group=group.strip(),
                                   unit=unit, applicability=scope, kind="binary" if binary else "score",
                                   scale=None if binary else {"min": 0, "max": 3},
                                   standard="\n\n".join(filter(None, (shared, standard.strip()))),
                                   rules_sha256=hashlib.sha256(rules.encode()).hexdigest()))
    check(dimensions and len(dimensions) == source.count("**口径**"), "口径与二级维度数量不一致")
    return dimensions


def validate_result(definition, result, refs):
    unit = definition["unit"]
    status = result["status"]
    if "**不适用** 无 ·" in definition["applicability"]:
        check(status != "not_applicable", "每例必评项不能记不适用")
    if unit == "case" and status == "measured":
        check(type(result["value"]) is int, "案例评分应为整数")
    if unit not in DETAIL:
        return
    objects = result["objects"]
    check(isinstance(objects, list), "objects 须为数组")
    delivery = unit == "delivery"
    allowed = {"unknown", "not_applicable"} | ({"completed", "missed"} if delivery else {"measured"})
    if not delivery and definition.get("kind") == "binary":
        allowed = {"pass", "fail", "unknown", "not_applicable"}
    seen, scores = set(), []
    for obj in objects:
        check(isinstance(obj, dict) and set(obj) == {"key", "type", "layer", "status", "value", "reason", "evidence_refs"},
              "逐对象字段不完整")
        check(all(isinstance(obj[k], str) and obj[k].strip() for k in ("key", "type", "layer", "reason")), "对象标识、类型、层级和理由必填")
        check(obj["layer"] in (("submitted", "final") if unit == "artifact" else ("decision",)), "对象证据层级错误")
        identity = (obj["key"], obj["type"])
        check(identity not in seen, "同一对象重复计分")
        seen.add(identity)
        check(obj["status"] in allowed, "对象状态错误")
        refs(obj, "dimension.objects", obj["status"] != "unknown")
        check(set(obj["evidence_refs"]) <= set(result["evidence_refs"]), "维度须包含对象引用")
        if obj["status"] == "measured":
            check(type(obj["value"]) is int and 0 <= obj["value"] <= 3, "对象分数必须是 0–3 整数")
            scores.append(obj["value"])
        else:
            check(obj["value"] is None, "未评分对象分值须为空")
    if delivery:
        check(objects or status == "unknown" or result["evidence_refs"], "无应交付项须有证据")
        return
    if definition.get("kind") == "binary":
        states = {obj["status"] for obj in objects}
        expected = next((s for s in ("fail", "unknown", "pass", "not_applicable") if s in states), None)
        check(status == expected if states else status in ("unknown", "not_applicable"), "案例与逐件判定不符")
        return
    expected = ("measured" if scores else "unknown" if any(o["status"] == "unknown" for o in objects)
                or (not objects and status == "unknown") else "not_applicable")
    check(status == expected, "案例状态与对象状态不符")
    if scores:
        check(math.isclose(result["value"], mean(scores), abs_tol=1e-10), "案例分须为已评分对象算术平均")


def percent(a, b):
    return f"{a/b:.1%}" if b else "—"


def coverage(row):
    n = row["evaluated"]
    u, x = row["counts"]["unknown"], row["counts"]["not_applicable"]
    return (f"有效 {n}/{n+u}（{percent(n,n+u)}） · 未知 {u}（{percent(u,n+u)}） · 不适用 {x}")


def summarize(row):
    items = [o for c in row["cases"] for o in c.get("objects", [])]
    counts = Counter(o["status"] for o in items)
    if row["unit"] == "delivery":
        done, missed = counts["completed"], counts["missed"]
        return dict(completed=done, missed=missed, unknown=counts["unknown"], exempt=counts["not_applicable"],
                    rate=percent(done, done+missed),
                    missing_cases=sum(not c.get("objects") and c["status"] == "unknown" for c in row["cases"]))
    if row["unit"] == "case":
        items = row["cases"]
        counts = Counter(c["status"] for c in items)
    hist = Counter(o["value"] for o in items if o["status"] == "measured")
    return dict(distribution=[hist[n] for n in range(4)], evaluated=counts["measured"],
                unknown=counts["unknown"], not_applicable=counts["not_applicable"],
                unknown_rate=percent(counts["unknown"], counts["unknown"]+counts["measured"]))


def detail(row):
    if row.get("kind") == "binary" and row["unit"] != "delivery":
        items = [o for c in row["cases"] for o in c.get("objects", [])]
        if not items:
            return coverage(row)
        counts = Counter(o["status"] for o in items)
        return (f"对象通过 {counts['pass']} · 不通过 {counts['fail']} · "
                f"未知 {counts['unknown']} · 不适用 {counts['not_applicable']}")
    data = summarize(row)
    if row["unit"] == "delivery":
        return ("应交付完成率 {rate} · 完成 {completed} · 未完成 {missed} · 未知 {unknown} · "
                "免交付 {exempt} · 缺清单 {missing_cases} 例").format(**data)
    return ("对象已评 {evaluated} · 未知 {unknown}（{unknown_rate}） · 不适用 {not_applicable} · "
            "0 / 1 / 2 / 3 分各 " + " / ".join(map(str, data["distribution"])) + " 个").format(**data)


def paired_objects(a, b, pairs, delivery=False):
    binary = not delivery and a.get("kind") == "binary"
    samples = [[], []]
    total = 0
    for i, j in pairs:
        indexes = []
        for d, key in ((a, i), (b, j)):
            items = d["by_key"][key].get("objects", [])
            valid = ("completed", "missed") if delivery else ("measured",)
            if binary:
                valid = ("pass", "fail")
            indexes.append({(o["key"], o["type"], o["layer"]): o for o in items
                            if o["status"] in valid and not o["key"].startswith("local:")})
        common = indexes[0].keys() & indexes[1].keys()
        if not common:
            continue
        total += len(common)
        for target, index in zip(samples, indexes):
            if delivery:
                target.extend(index[k]["status"] == "completed" for k in common)
            elif binary:
                target.append(all(index[k]["status"] == "pass" for k in common))
            else:
                target.append(mean(index[k]["value"] for k in sorted(common)))
    return samples, total


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("markdown", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(compile_markdown(args.markdown.read_text(encoding="utf-8")), ensure_ascii=False, indent=2))
    except (ValueError, OSError) as error:
        parser.error(str(error))

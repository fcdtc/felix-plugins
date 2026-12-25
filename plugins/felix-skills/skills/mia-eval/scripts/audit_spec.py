#!/usr/bin/env python3
"""统一审计规范的纯结构校验与指纹；结构合法不代表用户已确认标准。"""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat


class SpecError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise SpecError(message)


def fields(value, names, where):
    require(isinstance(value, dict) and set(value) == set(names.split()),
            where + " 字段不匹配；必需且仅允许 " + names)


def text(value, where, empty=False):
    require(isinstance(value, str) and (empty or bool(value.strip())),
            where + " 必须是字符串" + ("" if empty else "且非空"))
    require(not any(ord(c) < 32 and c not in "\n\r\t" for c in value), where + " 含控制字符")


def texts(value, where, nonempty=False):
    require(isinstance(value, list) and (not nonempty or bool(value)), where + " 必须是字符串数组" + ("且非空" if nonempty else ""))
    for item in value:
        text(item, where)


def finite_number(value, where):
    require(type(value) in (int, float) and (type(value) is int or math.isfinite(value)),
            where + " 必须是有限数值，不能用 bool")


def validate_spec(value):
    """仅校验用户确认后内部格式，不生成标准、不替代用户确认；返回原对象。"""
    fields(value, "schema_version target focus exclusions design_sources checks dimensions", "audit_spec")
    require(type(value["schema_version"]) is int and value["schema_version"] == 1, "audit_spec.schema_version 必须为 1")
    target = value["target"]
    fields(target, "motif_type motif_id agent_id graph_id version", "target")
    for key in ("motif_type", "motif_id", "agent_id", "graph_id", "version"):
        text(target[key], "target." + key, empty=key in ("agent_id", "graph_id", "version"))
    require(target["motif_type"] in ("agent", "workflow"), "target.motif_type 必须为 agent/workflow")
    active, inactive = ("agent_id", "graph_id") if target["motif_type"] == "agent" else ("graph_id", "agent_id")
    text(target[active], "target." + active)
    require(target[inactive] == "", "target." + inactive + " 必须为空字符串")
    texts(value["focus"], "focus", nonempty=True)
    texts(value["exclusions"], "exclusions")
    sources = value["design_sources"]
    require(isinstance(sources, list) and bool(sources), "design_sources 必须是非空数组")
    seen_sources = set()
    for source in sources:
        fields(source, "source sha256", "design_sources[]")
        text(source["source"], "design_sources[].source")
        require(isinstance(source["sha256"], str) and re.fullmatch(r"[0-9a-f]{64}", source["sha256"]) is not None,
                "design_sources[].sha256 必须为 SHA-256")
        require(source["source"] not in seen_sources, "design_sources 来源重复")
        seen_sources.add(source["source"])
    checks = value["checks"]
    require(isinstance(checks, list) and bool(checks), "checks 必须是非空数组")
    check_ids = set()
    for check in checks:
        fields(check, "id standard", "checks[]")
        text(check["id"], "checks[].id")
        text(check["standard"], "checks[].standard")
        require(check["id"] not in check_ids, "checks ID 重复")
        require(check["id"] not in ("completion_gate", "smoothness"), "禁止旧固定检查 ID: " + check["id"])
        check_ids.add(check["id"])
    require({"identity", "design", "tool_usage"}.issubset(check_ids),
            "checks 必须注册 identity/design/tool_usage")
    dimensions = value["dimensions"]
    require(isinstance(dimensions, list), "dimensions 必须是数组")
    dimension_ids, names = set(), set()
    for dimension in dimensions:
        grouped = isinstance(dimension, dict) and "group" in dimension
        extra = " group unit rules_sha256" if grouped else ""
        fields(dimension, "id name standard applicability kind scale" + extra, "dimensions[]")
        if grouped:
            text(dimension["group"], "dimension.group")
            require(isinstance(dimension["rules_sha256"], str) and
                    re.fullmatch("[a-f0-9]{64}", dimension["rules_sha256"]), "分组规则摘要无效")
            if dimension["unit"] in ("binary", "delivery"):
                require(dimension["kind"] == "binary", "二元和交付项须使用 binary")
            else:
                require(dimension["unit"] in ("artifact", "case", "object") and
                        (dimension["kind"] == "binary" or (dimension["kind"] == "score" and dimension["scale"] == {"min": 0, "max": 3})),
                        "分组评分项须使用 0–3 量表")
        text(dimension["id"], "dimensions[].id")
        require(re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", dimension["id"]) is not None, "dimensions[].id 必须是安全 slug")
        require(dimension["id"] not in dimension_ids and dimension["id"] not in check_ids,
                "dimension ID 重复或与 checks 冲突")
        for key in ("name", "standard", "applicability"):
            text(dimension[key], "dimensions[]." + key)
        require(dimension["name"] not in names, "dimension name 重复")
        require(isinstance(dimension["kind"], str) and dimension["kind"] in ("binary", "score", "count", "ratio"),
                "dimensions[].kind 必须为 binary/score/count/ratio")
        if dimension["kind"] == "score":
            fields(dimension["scale"], "min max", "dimensions[].scale")
            for key in ("min", "max"):
                finite_number(dimension["scale"][key], "dimensions[].scale." + key)
            require(dimension["scale"]["min"] < dimension["scale"]["max"], "score scale.min 必须小于 max")
        else:
            require(dimension["scale"] is None, "非 score 的 scale 必须为 null")
        dimension_ids.add(dimension["id"])
        names.add(dimension["name"])
    return value


def spec_hash(value):
    """SHA-256 指纹只依赖 canonical JSON，不依赖文件缩进或字段顺序。"""
    try:
        body = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (ValueError, TypeError, UnicodeError, RecursionError) as exc:
        raise SpecError("无法计算规范指纹: " + str(exc)) from exc
    return hashlib.sha256(body).hexdigest()


def verify_spec_file(path, expected_hash=None):
    """读取绝对物理普通 JSON 文件；拒绝重复字段、符号链接及非有限数值。"""
    path = Path(path)
    require(path.is_absolute() and ".." not in path.parts, "规范必须使用不含 .. 的物理绝对路径")
    for part in reversed((path,) + tuple(path.parents)):
        require(not part.is_symlink(), "拒绝符号链接: " + str(part))

    def pairs(items):
        result = {}
        for key, item in items:
            require(key not in result, "JSON 字段重复: " + key)
            result[key] = item
        return result

    def constant(item):
        raise SpecError("JSON 不允许非有限数值: " + item)

    try:
        fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(stream.fileno())
            require(stat.S_ISREG(before.st_mode), "规范只允许普通文件")
            body = stream.read()
            after = os.fstat(stream.fileno())
        require((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) ==
                (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns), "读取期间规范文件变化")
        value = validate_spec(json.loads(body, object_pairs_hook=pairs, parse_constant=constant))
        digest = spec_hash(value)
        if expected_hash is not None:
            require(isinstance(expected_hash, str) and re.fullmatch(r"[0-9a-f]{64}", expected_hash) is not None,
                    "expected_hash 必须为 SHA-256")
            require(digest == expected_hash, "统一规范 SHA-256 不一致")
        return value
    except (OSError, ValueError, UnicodeError, RecursionError) as exc:
        if isinstance(exc, SpecError):
            raise
        raise SpecError("读取规范失败: " + str(exc)) from exc

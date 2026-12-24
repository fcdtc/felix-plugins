#!/usr/bin/env python3
"""确定性审计准备（标准库 Python 3.9+）：freeze 固定资源，packet 本地索引证据。"""
# 在导入 json 等模块之前隔离启动；下载目录中的同名模块不能进入导入路径。
import sys
if __name__ == "__main__" and not sys.flags.isolated:
    import os
    os.execv(sys.executable, [sys.executable, "-I", "-B", os.path.abspath(__file__)] + sys.argv[1:])

import argparse
import ast
import hashlib
import json
import os
import re
import stat
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType


class PrepareError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise PrepareError(message)


def physical_path(value):
    path = Path(value)
    require(path.is_absolute() and ".." not in path.parts,
            "必须使用不含 .. 的物理绝对路径: " + str(path))
    for part in reversed((path,) + tuple(path.parents)):
        require(not part.is_symlink(), "拒绝符号链接: " + str(part))
    return path


def read_bytes(path):
    path = physical_path(path)
    fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        require(stat.S_ISREG(before.st_mode), "只允许普通文件: " + str(path))
        value = stream.read()
        after = os.fstat(stream.fileno())
    require((before.st_size, before.st_mtime_ns, before.st_ctime_ns) ==
            (after.st_size, after.st_mtime_ns, after.st_ctime_ns),
            "读取期间源文件变化: " + str(path))
    return value


def private_dir(path):
    path = physical_path(path)
    if not path.exists():
        if not path.parent.exists():
            private_dir(path.parent)
        path.mkdir(mode=0o700)
    require(path.is_dir(), "不是目录: " + str(path))
    path.chmod(0o700)


def new_private_dir(path):
    """目录本身以独占 mkdir 创建，不接管竞争者已经创建的输出目录。"""
    path = physical_path(path)
    if not path.parent.exists():
        private_dir(path.parent)
    path.mkdir(mode=0o700)
    path.chmod(0o700)


def write_bytes(path, content):
    path = physical_path(path)
    require(not path.exists(), "冻结/派生目标已存在: " + str(path))
    if not path.parent.exists():
        private_dir(path.parent)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(content)


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def save_json(path, value):
    write_bytes(path, json_bytes(value))


def sha256(value):
    return hashlib.sha256(value).hexdigest()


def value_hash(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                            separators=(",", ":"), allow_nan=False).encode("utf-8"))


def parse_json(value):
    def pairs(items):
        result = {}
        for key, item in items:
            require(key not in result, "JSON 字段重复: " + key)
            result[key] = item
        return result

    def constant(item):
        raise PrepareError("JSON 不允许非有限数值: " + item)

    try:
        return json.loads(value, object_pairs_hook=pairs, parse_constant=constant)
    except (ValueError, UnicodeError) as exc:
        raise PrepareError("不合法 JSON: " + str(exc)) from exc


def json_type(value):
    if value is None:
        return "null"
    if type(value) is bool:
        return "boolean"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    if isinstance(value, str):
        return "string"
    return "number"


def pointer_token(value):
    return str(value).replace("~", "~0").replace("/", "~1")


def resolve_pointer(value, pointer):
    """严格 RFC6901（非 URI fragment），数组下标遵循无前导零的 ABNF。"""
    require(isinstance(pointer, str) and (pointer == "" or pointer.startswith("/")),
            "定位必须是 RFC6901 JSON Pointer: " + repr(pointer))
    if not pointer:
        return value
    for encoded in pointer[1:].split("/"):
        require(re.search(r"~(?![01])", encoded) is None, "JSON Pointer 含无效 ~ 转义")
        token = encoded.replace("~1", "/").replace("~0", "~")
        if isinstance(value, dict):
            require(token in value, "JSON Pointer 对象字段不存在: " + token)
            value = value[token]
        elif isinstance(value, list):
            require(re.fullmatch(r"0|[1-9][0-9]*", token) is not None,
                    "JSON Pointer 数组下标必须是非负整数且无前导零: " + token)
            # 超长下标必定越界，无需转换成任意长度整数。
            require(len(token) <= len(str(len(value))), "JSON Pointer 数组下标越界: " + token)
            position = int(token)
            require(position < len(value), "JSON Pointer 数组下标越界: " + token)
            value = value[position]
        else:
            raise PrepareError("JSON Pointer 不能继续遍历 " + json_type(value))
    return value


def locator_chain(locator):
    if isinstance(locator, str):
        locator = parse_json(locator) if locator.startswith("[") else [locator]
    require(isinstance(locator, list) and bool(locator) and all(isinstance(p, str) for p in locator),
            "locator 必须是 JSON Pointer 或非空 JSON Pointer 字符串数组")
    return locator


def resolve_locator(value, locator):
    """仅显式链边界解码 JSON 字符串，不把自然文本自动当对象。"""
    for position, pointer in enumerate(locator_chain(locator)):
        if position:
            require(isinstance(value, str), "JSON Pointer 链边界必须是 JSON 字符串")
            value = parse_json(value)
        value = resolve_pointer(value, pointer)
    return value


def citation_source(index, source):
    require(isinstance(source, str), "证据 source 必须是字符串")
    require(isinstance(index, dict), "packet 必须是对象")
    sources = index.get("sources")
    require(isinstance(sources, dict), "packet 缺 sources 对象")
    for key, descriptor in sources.items():
        require(isinstance(key, str) and isinstance(descriptor, dict) and isinstance(descriptor.get("path"), str),
                "packet source 必须有字符串 key/path")
        digest = descriptor.get("sha256")
        require(isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest) is not None,
                "packet source 缺合法 SHA-256: " + key)
    if source in sources:
        return source
    matches = [key for key, row in sources.items() if source in (row["path"], Path(row["path"]).name)]
    require(len(matches) < 2, "证据 source 不唯一，请使用 packet source ID 或完整物理路径: " + source)
    return matches[0] if matches else None


def citation_registry(packet_index, snapshot_path=None):
    """仅增加已核验快照登记的来源；不会读取报告自报的任意绝对路径。"""
    require(isinstance(packet_index, dict) and isinstance(packet_index.get("sources"), dict), "packet 缺 sources 对象")
    index = dict(packet_index, sources=dict(packet_index["sources"]))
    if snapshot_path is None:
        return index
    snapshot_path = physical_path(snapshot_path)
    verify_spec_command(argparse.Namespace(spec=str(snapshot_path.with_name("audit-spec.json")), snapshot=str(snapshot_path)))
    snapshot = parse_json(read_bytes(snapshot_path))
    for entry in snapshot["files"]:
        path = snapshot_path.parent / relative_resource(entry["path"], "snapshot.files.path")
        if path.suffix not in (".json", ".md", ".txt"):
            continue
        key = "frozen:" + entry["path"]
        require(key not in index["sources"], "冻结来源 ID 冲突: " + key)
        index["sources"][key] = {"path": str(path), "sha256": entry["sha256"],
                                  "format": "json" if path.suffix == ".json" else "text"}
    return index


def resolve_text_locator(value, locator):
    """UTF-8文本行定位；显式空根兼容旧引用，分号/逗号分段，不猜自然语言。"""
    require(isinstance(value, str) and isinstance(locator, str), "文本定位必须是字符串")
    if locator == "" or locator.startswith("[") and parse_json(locator) == [""]:
        return value
    ranges = re.split(r"[;；,，]\s*", locator)
    lines, parts = value.splitlines(), []
    for item in ranges:
        match = re.fullmatch(r"L([1-9][0-9]*)(?:-L?([1-9][0-9]*))?", item)
        require(match is not None, "文本定位必须是 L1 或 L1-L3，以分号分隔多段")
        require(len(match[1]) <= 12 and (match[2] is None or len(match[2]) <= 12), "文本行范围越界")
        start, end = int(match[1]), int(match[2] or match[1])
        require(1 <= start <= end <= len(lines), "文本行范围越界或倒置")
        parts.append("\n".join(lines[start - 1:end]))
    return "\n\n".join(parts)


def verify_report_citations(report, packet_index, snapshot_path=None, evidence_ids=None, max_chars=None):
    """校验注册 JSON/冻结文本定位；可返回显式有界片段，不证明 claim 或 excerpt 的语义。"""
    require(isinstance(report, dict) and isinstance(report.get("evidence_index"), list), "报告缺 evidence_index")
    index = citation_registry(packet_index, snapshot_path)
    selected = set(evidence_ids) if evidence_ids is not None else None
    all_ids = [e.get("id") for e in report["evidence_index"] if isinstance(e, dict)]
    require(len(all_ids) == len(set(all_ids)), "evidence_index ID 重复")
    require(selected is None or selected.issubset(all_ids), "请求读取的 evidence ID 不存在")
    require(max_chars is None or type(max_chars) is int and 1 <= max_chars <= 100000, "max-chars 须为1至100000")
    checked, unchecked, loaded = [], [], {}
    for evidence in report["evidence_index"]:
        require(isinstance(evidence, dict) and all(isinstance(evidence.get(k), str) for k in ("id", "source", "locator")),
                "证据必须有 id/source/locator 字符串")
        if selected is not None and evidence["id"] not in selected:
            continue
        key = citation_source(index, evidence["source"])
        if key is None:
            unchecked.append({"id": evidence["id"], "source": evidence["source"]})
            continue
        descriptor = index["sources"][key]
        if key not in loaded:
            body = read_bytes(descriptor["path"])
            require(sha256(body) == descriptor.get("sha256"), "证据来源哈希变化: " + key)
            require(descriptor.get("format", "json") in ("json", "text"), "来源 format 不支持: " + key)
            value = body.decode("utf-8") if descriptor.get("format") == "text" else parse_json(body)
            if "root_type" in descriptor:
                require(json_type(value) == descriptor["root_type"], "证据来源根类型不一致: " + key)
            loaded[key] = value
        try:
            is_text = descriptor.get("format") == "text"
            value = resolve_text_locator(loaded[key], evidence["locator"]) if is_text else resolve_locator(loaded[key], evidence["locator"])
        except PrepareError as exc:
            raise PrepareError("证据 " + evidence["id"] + " 定位无效: " + str(exc)) from exc
        result = {"id": evidence["id"], "source": key,
                  "locator": evidence["locator"] if is_text else locator_chain(evidence["locator"]),
                  "source_sha256": descriptor["sha256"], "value_sha256": value_hash(value), "type": json_type(value)}
        if max_chars is not None:
            content = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)
            result.update(content=content[:max_chars], content_chars=len(content), truncated=len(content) > max_chars)
        checked.append(result)
    return {"checked_count": len(checked), "checked": checked, "unchecked": unchecked, "complete": not unchecked}


def citations_command(args):
    require(sys.flags.isolated, "解析下载 JSON 必须使用 python -I")
    report = parse_json(read_bytes(args.report))
    index = parse_json(read_bytes(args.packet))
    return verify_report_citations(report, index, getattr(args, "snapshot", None),
                                   getattr(args, "evidence_id", None), getattr(args, "max_chars", None))


def relative_resource(value, where):
    require(isinstance(value, str) and bool(value) and "\\" not in value,
            where + " 必须是安全相对路径")
    path = Path(value)
    require(not path.is_absolute() and ".." not in path.parts and str(path) == value and value != ".",
            where + " 必须是安全相对路径")
    return path


def verify_call_inventory(report, packet_index):
    """精确核验 Agent/Workflow 原生调用键；仅消费同级 JSON，不执行证据。"""
    require(isinstance(report, dict), "报告必须是对象")
    index_path = physical_path(packet_index)
    require(report.get("packet_index") == str(index_path), "report.packet_index 与已注册 packet 路径不一致")
    index = parse_json(read_bytes(index_path))
    require(isinstance(index, dict) and isinstance(index.get("files"), dict), "packet 缺 files 对象")
    registered = relative_resource(index["files"].get("tool_calls"), "packet.files.tool_calls")
    require(registered == Path("tool-calls.json"), "packet 工具索引必须为同级 tool-calls.json")
    tools = parse_json(read_bytes(index_path.parent / registered))
    require(isinstance(tools, list), "tool-calls.json 必须是数组")
    require(type(index.get("history_complete")) is bool, "packet 缺 history_complete 布尔值")
    identity = report.get("identity", {})
    require(isinstance(identity, dict), "report.identity 必须是对象")
    workflow = identity.get("motif_type") == "workflow"
    require(index.get("motif_type", "agent") == ("workflow" if workflow else "agent"), "报告与 packet motif_type 不一致")

    def nonempty(value):
        return isinstance(value, str) and bool(value.strip())

    def call_key(item):
        if workflow:
            key = (item.get("session_id"), item.get("exec_cycle"), item.get("node_id"))
            valid = nonempty(key[0]) and type(key[1]) is int and key[1] >= 0 and nonempty(key[2])
        else:
            key = (item.get("message_id"), item.get("tool_call_id"))
            valid = all(nonempty(value) for value in key)
        return key if valid else None

    if workflow:
        require(index.get("messages") == [], "Workflow packet 不能伪造 Agent messages")
        require(nonempty(index.get("session_id")) and nonempty(index.get("graph_id")), "Workflow packet 缺原生 session_id/graph_id")
        require(identity.get("graph_id") == index["graph_id"], "Workflow 报告与 packet graph_id 身份不一致")
        require(type(index.get("tool_inventory_complete")) is bool, "Workflow packet 缺 tool_inventory_complete")
        associated = index.get("executions")
        require(isinstance(associated, list) and all(isinstance(e, dict) for e in associated), "Workflow packet 缺 executions 数组")
        associated_keys = [call_key(item) for item in associated]
        valid_keys = [key for key in associated_keys if key is not None]
        require(all(key[0] == index["session_id"] for key in valid_keys), "Workflow executions 会话身份冲突")
        require(len(valid_keys) == len(set(valid_keys)), "Workflow executions 原生复合 ID 重复")
        valid_keys = set(valid_keys)
    else:
        associated = index.get("messages")
        require(isinstance(associated, list) and all(isinstance(m, dict) for m in associated), "packet 缺 messages 数组")
        valid_keys = [m["message_id"] for m in associated if nonempty(m.get("message_id"))]
        require(len(valid_keys) == len(set(valid_keys)), "packet message_id 重复")
        valid_keys = set(valid_keys)
    review = report.get("tool_usage_review")
    require(isinstance(review, dict) and type(review.get("inventory_complete")) is bool and isinstance(review.get("calls"), list),
            "报告缺 tool_usage_review 调用清单")
    known, seen, missing_identity = [], set(), False
    for item in tools:
        require(isinstance(item, dict), "工具索引 item 必须是对象")
        key = call_key(item)
        if key is None:
            missing_identity = True
            continue
        require((key if workflow else key[0]) in valid_keys, "工具索引调用身份未注册于 packet 原生执行索引")
        require(key not in seen, "工具索引复合调用 ID 重复")
        seen.add(key)
        known.append(key)
    reported = []
    for item in review["calls"]:
        require(isinstance(item, dict), "报告调用 item 必须是对象")
        key = call_key(item)
        require(key is not None, "报告调用缺可识别原生复合 ID")
        reported.append(key)
    require(len(reported) == len(set(reported)), "报告复合调用 ID 重复")
    require(set(reported) == seen, "报告调用复合 ID 集合与 packet 不一致：calls 无缺项且不能额外造 calls")
    require(reported == known, "报告调用顺序与 packet 索引顺序不一致；源顺序不明确时保留原顺序")
    associated_complete = all((call_key(item) is not None if workflow else nonempty(item.get("message_id"))) and
                              isinstance(item.get("missing_fields"), list) and not item["missing_fields"] for item in associated)
    details_complete = all(isinstance(item.get("missing_fields"), list) and not item["missing_fields"] for item in tools)
    complete = index["history_complete"] and associated_complete and details_complete and not missing_identity
    if workflow:
        ambiguous = index.get("ambiguous_executions", [])
        require(isinstance(ambiguous, list), "Workflow ambiguous_executions 必须是数组")
        complete = complete and index["tool_inventory_complete"] and not ambiguous
    require(not review["inventory_complete"] or complete,
            "inventory_complete=true 需要完整 packet history、关联执行与调用身份及详情无缺口")
    return {"packets": 1, "known_calls": len(known), "reported_calls": len(reported),
            "complete_packets": int(complete), "unidentified_calls": len(tools) - len(known)}


def audit_spec_module():
    """仅载入当前维护脚本的可信同级规范模块，不查找下载目录。"""
    path = physical_path(Path(__file__).absolute().with_name("audit_spec.py"))
    module = ModuleType("mia_eval_prepare_spec")
    module.__file__ = str(path)
    exec(compile(read_bytes(path), str(path), "exec"), module.__dict__)
    return module


def verify_spec_command(args):
    require(sys.flags.isolated, "解析下载 JSON 必须使用 python -I")
    module = audit_spec_module()
    spec_path, snapshot_path = physical_path(args.spec), physical_path(args.snapshot)
    runtime = snapshot_path.parent
    require(snapshot_path.name == "snapshot.json" and spec_path == runtime / "audit-spec.json",
            "verify-spec 必须核验同一 runtime 的 audit-spec.json/snapshot.json")
    snapshot = parse_json(read_bytes(snapshot_path))
    require(isinstance(snapshot, dict) and snapshot.get("schema_version") == 1 and isinstance(snapshot.get("files"), list),
            "snapshot 格式不合法")
    registered = {}
    for entry in snapshot["files"]:
        require(isinstance(entry, dict), "snapshot.files 必须是对象数组")
        relative = relative_resource(entry.get("path"), "snapshot.files.path")
        require(str(relative) not in registered, "snapshot 路径重复")
        digest = entry.get("sha256")
        require(isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest) is not None, "snapshot SHA-256 不合法")
        require(type(entry.get("size_bytes")) is int and entry["size_bytes"] >= 0, "snapshot size_bytes 不合法")
        body = read_bytes(runtime / relative)
        require(sha256(body) == digest and len(body) == entry["size_bytes"], "冻结资源哈希或大小变化: " + str(relative))
        registered[str(relative)] = entry
    require("audit-spec.json" in registered, "snapshot 未登记 audit-spec.json")
    spec = module.verify_spec_file(spec_path, snapshot.get("audit_spec_sha256"))
    require(isinstance(snapshot.get("audit_spec_sha256"), str), "snapshot 缺冻结规范 canonical hash")
    for source in spec["design_sources"]:
        path = physical_path(source["source"])
        require(runtime in path.parents and path.parent == runtime / "design", "规范 design_sources 必须是 runtime 内冻结设计文件")
        relative = str(path.relative_to(runtime))
        require(relative in registered and registered[relative]["sha256"] == source["sha256"],
                "design_sources 与冻结资源登记不一致: " + relative)
    source_relative = relative_resource(snapshot.get("audit_spec_source"), "snapshot.audit_spec_source")
    require(str(source_relative) in registered, "snapshot 未登记用户确认规范副本")
    original = module.verify_spec_file(runtime / source_relative, snapshot.get("audit_spec_source_sha256"))
    require(isinstance(snapshot.get("audit_spec_source_sha256"), str), "snapshot 缺确认原规范 canonical hash")
    rewrites = snapshot.get("design_source_rewrites")
    require(isinstance(rewrites, list) and len(rewrites) == len(spec["design_sources"]) == len(original["design_sources"]),
            "snapshot 设计来源改写记录缺失")
    for rewrite, before, after in zip(rewrites, original["design_sources"], spec["design_sources"]):
        require(rewrite == {"source": before["source"], "frozen_source": after["source"], "sha256": after["sha256"]} and
                before["sha256"] == after["sha256"], "设计来源改写记录与规范不一致")
    require(dict(original, design_sources=spec["design_sources"]) == spec, "冻结规范改变了用户确认标准或范围")
    frozen_files, _ = resource_files(runtime / "skill")
    require({str(path.relative_to(runtime)) for path in frozen_files} ==
            {path for path in registered if path.startswith("skill/")}, "snapshot 未完整登记冻结 Skill 资源")
    require({"worker-report-example.json", "report-contract.json"}.issubset(registered), "snapshot 缺冻结报告资源")
    for folder in ("scope", "design"):
        directory = physical_path(runtime / folder)
        require(directory.is_dir(), "缺冻结资源目录: " + folder)
        actual = set()
        for path in directory.rglob("*"):
            path = physical_path(path)
            if path.is_file():
                actual.add(str(path.relative_to(runtime)))
        require(actual == {path for path in registered if path.startswith(folder + "/")},
                "snapshot 未完整登记冻结资源: " + folder)
    return {"audit_spec_sha256": module.spec_hash(spec), "files": len(registered), "design_sources": len(spec["design_sources"])}


def resource_files(root):
    """仅固定技能维护资源；templates 的目录树也完整保留。"""
    root = physical_path(root)
    require(root.is_dir(), "skill-root 不存在")
    files, directories = [root / "SKILL.md"], []
    for name, suffix in (("references", ".md"), ("scripts", ".py"), ("templates", None)):
        directory = physical_path(root / name)
        require(directory.is_dir(), "缺少固定资源目录: " + name)
        directories.append(directory)
        pending = [directory]
        while pending:
            parent = pending.pop()
            for child in sorted(parent.iterdir()):
                physical_path(child)
                if child.is_dir():
                    if suffix is None:
                        directories.append(child)
                        pending.append(child)
                elif suffix is None or child.suffix == suffix:
                    require(child.is_file(), "固定资源不是普通文件: " + str(child))
                    files.append(child)
    for path in files:
        physical_path(path)
        require(path.is_file(), "缺少固定资源文件: " + str(path))
    return sorted(files), sorted(directories)


def report_contract(renderer, source, audit_spec=None):
    """字段来自已验证的 schema4 demo，冻结规范约束真实 worker 示例。"""
    manifest, reports, synthesis = renderer.demo_data(version=4)
    renderer.validate_manifest(manifest)
    renderer.validate_synthesis(synthesis, manifest)
    for report in reports.values():
        renderer.validate_case(report, manifest)
    require(renderer.assess(manifest, reports["pass"])[0] == "pass", "renderer pass 示例不通过")
    objects = {}

    def collect(value, where, adapt=False):
        if isinstance(value, dict):
            names = list(value)
            if where in objects and not adapt:
                require(objects[where] == names, "demo 对象字段不一致: " + where)
            objects[where] = names
            for key, item in value.items():
                collect(item, where + "." + key, adapt=adapt)
        elif isinstance(value, list):
            for item in value:
                collect(item, where + "[]", adapt=adapt)

    for report in reports.values():
        collect(report, "case")
    enums = {}

    def walk(node, bindings):
        if isinstance(node, ast.For) and isinstance(node.target, ast.Name):
            if isinstance(node.iter, (ast.Tuple, ast.List)) and all(
                    isinstance(item, ast.Constant) and isinstance(item.value, str) for item in node.iter.elts):
                for item in node.iter.elts:
                    for statement in node.body:
                        walk(statement, dict(bindings, **{node.target.id: item.value}))
                return
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "enum":
            choices, where = node.args[1:3]
            # current(value) 在 schema4 合同中取真分支；不执行 AST 或下载的表达式。
            if (isinstance(choices, ast.IfExp) and isinstance(choices.test, ast.Call) and
                    isinstance(choices.test.func, ast.Name) and choices.test.func.id == "current"):
                choices = choices.body
            if isinstance(choices, ast.Constant) and isinstance(choices.value, str):
                name = where.value if isinstance(where, ast.Constant) else bindings.get(getattr(where, "id", ""))
                if isinstance(name, str):
                    enums[name] = choices.value.split()
        for child in ast.iter_child_nodes(node):
            walk(child, bindings)

    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name.startswith("validate_"):
            walk(node, {})
    contract = {
        "schema_version": manifest["schema_version"],
        "renderer": "skill/scripts/render_report.py",
        "example": "worker-report-example.json",
        "presentation": {
            "tabs": ["综合表现", "问题汇总", "案例列表"],
            "hidden_case_axes": ["identity", "design", "tool_usage"],
            "entry_command": "site",
            "postprocess_html": False,
            "dimension_detail_fields": ["案例", "判定", "测量值", "依据与缺口"],
            "metric_expansion_statuses": ["fail"],
            "tool_metric_expansion": "全部逐工具统计",
            "pass_rate_denominator": "pass＋fail；unknown与not_applicable排除，全部记录仍保留",
            "case_details": "第三Tab内嵌完整详情，案例链接切换并展开，独立详情页保留"
        },
        "object_fields": objects,
        "enums": enums,
        "required_check_ids": sorted(renderer.required_checks(manifest)),
        "numeric_nullable_fields": ["case.timeline[].duration_ms"] + ["case.metrics." + key for key in renderer.METRICS] + ["case.token_usage.cumulative." + key for key in ("prompt_tokens", "completion_tokens", "total_tokens")] + ["case.token_usage.context.tokens"],
        "optional_object_fields": {"case": ["token_usage"]},
        "rules": [
            "对象字段必需且仅允许 object_fields 所列字段；数组可为空，ID 和关联字段用字符串。",
            "tool_usage_review 必需且仅含 inventory_complete:boolean 与 calls:array；Agent calls 每项含 message_id/tool_call_id/tool_name/status/reason/outcome 字符串与 evidence_refs 字符串数组；Workflow 原生调用用 session_id/exec_cycle/node_id 替代 message_id/tool_call_id，exec_cycle 是非负整数。",
            "calls 状态仅 pass/fail/unknown；pass/fail 必须引用本报告 evidence_index，unknown 说明缺口并保留在已知调用总数，不计通过率分母。",
            "Agent 调用键 (message_id,tool_call_id)、Workflow 调用键 (session_id,exec_cycle,node_id) 在本 case 唯一，start/end 合并一次，初次错误和修正重试分别记一次，修正不覆盖原 fail；Workflow 不伪造 Agent 消息，不能把未知 LLM 内部调用认领为完整工具清单。",
            "逐条核对 packet 的 index.json 与 tool-calls.json 全部调用索引，核对完整轮次，calls 无缺项；主线程再按复合 ID 核对集合，不只核对数量。",
            "inventory_complete 仅在全部轮次及调用索引核对无缺项时为 true；清单不完整时仅列已知调用下限，不伪造未知总量。",
            "metrics.tool_calls 为 null 或非负整数；inventory_complete=true 时非 null 值必须等于 calls 长度，不完整时不得小于已知 calls 长度。",
            "工具正确率=calls pass 数/可判定 calls 数（pass＋fail），unknown 不计分母但保留调用；按调用数加权，不取案例平均，清单不完整只显示已知占比；零可判定调用 N/A。",
            "设计遵循率=checks pass 条数/可判定 checks 条数（pass＋fail），unknown 不计分母但保留检查；不筛检查 ID 或类型、不平均各 case；零可判定 checks 为 N/A。案例轴及二元维度也按 pass/（pass＋fail）统计，not_applicable 不计通过率分母。",
            "除工具使用正确率保留全部逐工具统计外，指标展开只显示失败案例或失败 checks；全部状态和数值测量仍保留在案例列表及独立详情。没有失败显示空状态，不补造数值通过线。",
            "先读 runtime/audit-spec.json，以它为唯一评测规范；可选 baseline/audit-brief.json 只作导航。统一规范来自用户确认，冻结和结构校验绝不能代替用户确认；design_summary 指向历史职责；focus/exclusions 限定本次可检查内容。引用领域原规则前核对适用范围，显式排除的细则不扣分。",
            "新增主动事项依据实际独立目的、额外内容和生成/push 参数；任务介绍、原交付说明及通知规则允许的有据关怀按原通知职责判断，思考标签不是新增或发送证据。",
            "设计明确要求的查询、安排评估、生产及通知阶段逐项归 design；必要分页仍可续且无同范围完整替代时，design 引用未续页证据，不推测隐藏页具体遗漏。schema4 禁止 completion_gate/smoothness 固定检查。",
            "audit_spec_sha256 必须与冻结规范 canonical hash 一致；checks 必须逐项覆盖 registered_checks，不能新增/漏项或另编标准。",
            "dimensions 结果为 id/status/reason/value/evidence_refs，unit 为 artifact/object/delivery 另必填 objects，按冻结 references/grouped-dimensions.md 逐对象取证，仅覆盖规范注册维度；名称、标准、适用范围及 score 量尺来自统一规范，不保留 demo 自定义维度。binary 状态 pass/fail/unknown/not_applicable 且 value 永远 null；其他 kind 状态 measured/unknown/not_applicable，unknown/not_applicable 的 value 为 null。",
            "dimensions[].value 为 number/object/null：score 的 measured value 必须在有限 scale.min/max 范围内（允许负值），不擅设达标阈值；count 是非负整数；ratio 保留非负有限 numerator/denominator 对象，零分母显示 N/A。",
            "派发 worker 前与 summary 前运行 verify-spec --spec runtime/audit-spec.json --snapshot runtime/snapshot.json 核验规范、冻结设计与全部资源；不可只核验规范文件本身。",
            "packet input-index.json 提供原输入及 mapped 输入的根类型、源哈希和规范定位；直接引用自动 locator（RFC6901 根为空字符串，嵌套容器用 JSON 编码 Pointer 链），用 verify-citations --packet INDEX --report REPORT 或 case --packet INDEX 解析并核验已注册来源。未经注册的来源保留 unchecked，不冒充全量证据定位已验证。",
            "进度或报告交付不是宿主 completed；首条 case_key+ordinal 核对后 started，report-ready 仍占槽，宿主完成通知后才 finished 并持续补位。只有必要人工输入阻塞全部剩余工作时暂停。",
            "tool_usage 检查归纳同一 calls：存在 fail 则 fail，无 fail 但 unknown 或库存不全则 unknown，完整且全 pass（含零调用）则 pass；内置检查及 motif_flow 发现决定整体分类，自定义 dimensions/custom_dimension 发现完全独立，不改变内置分类。",
            "outcome 仅 success/no_error/input_rejected/non_input_error/unknown，status 依次 pass/pass/fail/pass/unknown；仅 Agent 入参错误被 Tool 拒绝算错，业务语义归 design，非入参运行失败另记事实。",
            "业务调用判定读取 skill/references/tool-call-scoring.md；HTML 仅展示调用顺序、工具名、判定、原因，不展示调用敏感 ID 或证据原文。",
            "默认整站由冻结render_report.py site直接生成；三Tab为综合表现、问题汇总、案例列表。除工具指标保留全部逐工具统计外，主表展开只列失败案例及失败检查；完整判定、测量值和依据保留案例详情；三个内置案例占比只保留机器统计；不编辑生成后HTML或另建view后处理。",
            "schema_version 与 manifest 一致；case_key 必须属于 manifest。身份未知用空字符串，不能认领目标身份。",
            "checks/evidence_index/findings 的 id 与 timeline 的正整数 step 各自唯一。",
            "evidence_refs 引用本报告 evidence_index；非 unknown 检查、confirmed 发现与已判定维度必须有引用；schema4 无 struggles 字段。",
            "metrics 与 duration_ms 未提供用 null；已提供须非负有限数值，不能用 bool。",
            "新报告填写 token_usage；旧 v4 缺省兼容为未知。先读 skill/references/token-usage.md，使用离线 token_usage.py 计算已核实主模型终态累计及匹配本地 tokenizer 的 Context 估算；无 tokenizer 或完整输入输出时 context 保持 unknown。",
            "token_usage.cumulative 的 measured 为完整主 Agent 累计输入+输出，不含工具内部模型；context 的 estimated 为最后一步输入+最终输出的本地分词估算。已知数值是非负整数且必须引用 evidence_index，unknown 数值为 null。汇总两项分别按已知 case 求平均并标覆盖数量，不把缺报告或未知当零。",
            "thinking 缺失不阻断通过；baseline/trace 不完整、必要检查或判定 unknown 不能认领通过。",
            "工具 Mock 不等于 Agent 失败。分类/比率由固定 renderer 重算。",
        ],
    }
    example = reports["pass"]
    if audit_spec is not None:
        manifest, example = renderer.example_for_spec(audit_spec)
        renderer.validate_manifest(manifest)
        renderer.validate_case(example, manifest)
        contract.update(audit_spec_sha256=renderer.audit_spec_hash(audit_spec),
                        registered_checks=audit_spec["checks"], dimensions=audit_spec["dimensions"],
                        required_check_ids=sorted(check["id"] for check in audit_spec["checks"]))
        # 自定义规范可以没有维度，保留 demo 汇总出的对象字段定义，但不留下其结果值。
        collect(example, "case", adapt=True)
        if audit_spec["target"]["motif_type"] == "workflow":
            contract["object_fields"]["case.tool_usage_review.calls[]"] = [
                "session_id", "exec_cycle", "node_id", "tool_name", "status", "outcome", "reason", "evidence_refs"]
    for key in renderer.verdict_axes(manifest):
        contract["enums"][key] = ["pass", "fail", "unknown"]
    return example, contract


def freeze_command(args):
    root, run = physical_path(args.skill_root), physical_path(args.run_dir)
    require(root != run and root not in run.parents, "RUN_DIR 不允许位于技能源码目录内")
    runtime = physical_path(run / "runtime")
    require(not runtime.exists(), "冻结目标 runtime 已存在")
    if run.exists():
        require(run.is_dir() and set(p.name for p in run.iterdir()).issubset({"acquisition"}),
                "已有 RUN_DIR 必须为空或仅有 acquisition")
        if (run / "acquisition").exists():
            physical_path(run / "acquisition")
            require((run / "acquisition").is_dir(), "acquisition 必须是目录")
    files, directories = resource_files(root)
    scopes = [physical_path(path) for path in (args.scope_file or [])]
    require(all(run != path and run not in path.parents for path in scopes), "规则源不允许位于 RUN_DIR 内")
    spec_path = getattr(args, "audit_spec", None)
    module, audit_spec, design_paths = None, None, []
    if spec_path is not None:
        spec_path = physical_path(spec_path)
        require(run != spec_path and run not in spec_path.parents, "确认规范源不允许位于 RUN_DIR 内")
        module = audit_spec_module()
        audit_spec = module.verify_spec_file(spec_path)
        require("execution" not in {check["id"] for check in audit_spec["checks"]},
                "新审计规范已移除 execution；旧四项规范仅支持历史读取与重渲染")
        design_paths = [physical_path(item["source"]) for item in audit_spec["design_sources"]]
        require(all(run != path and run not in path.parents for path in design_paths), "设计来源不允许位于 RUN_DIR 内")
    sources = files + scopes + ([spec_path] if spec_path is not None else []) + design_paths
    contents = {path: read_bytes(path) for path in sources}
    if audit_spec is not None:
        require(parse_json(contents[spec_path]) == audit_spec, "读取期间确认规范变化")
        for path, descriptor in zip(design_paths, audit_spec["design_sources"]):
            require(sha256(contents[path]) == descriptor["sha256"], "设计来源哈希与确认规范不一致: " + str(path))
    for path in sources:
        require(read_bytes(path) == contents[path], "复制前源文件字节变化: " + str(path))
    private_dir(run)
    new_private_dir(runtime)
    private_dir(runtime / "skill")
    for directory in directories:
        private_dir(runtime / "skill" / directory.relative_to(root))
    entries = []
    for path in files:
        destination = runtime / "skill" / path.relative_to(root)
        write_bytes(destination, contents[path])
        entries.append({"source_path": str(path), "path": str(destination.relative_to(runtime)),
                        "sha256": sha256(contents[path]), "size_bytes": len(contents[path])})
    for i, path in enumerate(scopes, 1):
        destination = runtime / "scope" / ("scope-%04d.md" % i)
        write_bytes(destination, contents[path])
        entries.append({"source_path": str(path), "path": str(destination.relative_to(runtime)),
                        "sha256": sha256(contents[path]), "size_bytes": len(contents[path])})
    spec_source_hash, frozen_spec_hash = None, None
    if audit_spec is not None:
        spec_source_hash = module.spec_hash(audit_spec)
        destination = runtime / "scope/audit-spec-source.json"
        write_bytes(destination, contents[spec_path])
        entries.append({"source_path": str(spec_path), "path": str(destination.relative_to(runtime)),
                        "sha256": sha256(contents[spec_path]), "size_bytes": len(contents[spec_path])})
        frozen_sources = []
        for i, (path, descriptor) in enumerate(zip(design_paths, audit_spec["design_sources"]), 1):
            destination = runtime / "design" / ("design-%04d" % i + path.suffix)
            write_bytes(destination, contents[path])
            entries.append({"source_path": str(path), "path": str(destination.relative_to(runtime)),
                            "sha256": sha256(contents[path]), "size_bytes": len(contents[path])})
            frozen_sources.append({"source": str(destination), "sha256": descriptor["sha256"]})
        # 只重写可追溯来源位置，不改变经用户确认的标准、适用范围或维度。
        audit_spec = dict(audit_spec, design_sources=frozen_sources)
        module.validate_spec(audit_spec)
        frozen_spec_hash = module.spec_hash(audit_spec)
        body = json_bytes(audit_spec)
        write_bytes(runtime / "audit-spec.json", body)
        entries.append({"source_path": str(spec_path), "path": "audit-spec.json",
                        "derived_from": "confirmed spec; rewrite design_sources to frozen physical paths",
                        "sha256": sha256(body), "size_bytes": len(body),
                        "source_spec_sha256": spec_source_hash, "audit_spec_sha256": frozen_spec_hash})
    require(resource_files(root) == (files, directories), "复制期间固定资源文件集合变化")
    for path in sources:
        require(read_bytes(path) == contents[path], "复制期间源文件字节变化: " + str(path))
    # 只执行调用者指定的可信维护目录之冻结副本；绝不从下载目录导入。
    renderer_path = runtime / "skill/scripts/render_report.py"
    require(renderer_path.is_file(), "缺少可信 render_report.py")
    renderer_source = read_bytes(renderer_path)
    renderer = ModuleType("mia_eval_frozen_renderer")
    renderer.__file__ = str(renderer_path)
    exec(compile(renderer_source, str(renderer_path), "exec"), renderer.__dict__)
    example, contract = report_contract(renderer, renderer_source, audit_spec)
    derived = [("worker-report-example.json", example)]
    if callable(getattr(renderer, "axis_examples", None)):
        derived.append(("axis-examples.json", renderer.axis_examples(version=4)))
        contract["axis_examples"] = "axis-examples.json"
    derived.append(("report-contract.json", contract))
    for name, value in derived:
        body = json_bytes(value)
        write_bytes(runtime / name, body)
        derivation = "axis_examples(version=4)" if name == "axis-examples.json" else (
            "example_for_spec(frozen audit-spec) / validator" if audit_spec is not None else "demo_data(version=4) / validator")
        entries.append({"source_path": str(renderer_path), "derived_from": derivation,
                        "path": name, "sha256": sha256(body), "size_bytes": len(body)})
    # 包括可信脚本执行期间的改动也不能悄悄改变本轮来源。
    require(resource_files(root) == (files, directories), "生成示例期间源资源集合变化")
    for path in sources:
        require(read_bytes(path) == contents[path], "冻结期间源文件字节变化: " + str(path))
    for entry in entries:
        require(sha256(read_bytes(runtime / entry["path"])) == entry["sha256"], "冻结副本哈希不一致")
    snapshot = {"schema_version": 1, "skill_root": str(root), "run_dir": str(run),
                "frozen_at": datetime.now(timezone.utc).isoformat(), "files": entries}
    if audit_spec is not None:
        snapshot.update(audit_spec_sha256=frozen_spec_hash, audit_spec_source_sha256=spec_source_hash,
                        audit_spec_source="scope/audit-spec-source.json",
                        design_source_rewrites=[{"source": str(path), "frozen_source": item["source"], "sha256": item["sha256"]}
                                                for path, item in zip(design_paths, audit_spec["design_sources"])])
    save_json(runtime / "snapshot.json", snapshot)
    result = {"snapshot": str(runtime / "snapshot.json"), "files": len(entries)}
    if audit_spec is not None:
        result["audit_spec_sha256"] = frozen_spec_hash
    return result


# 仅访问明确的结构字段才解析 JSON 字符串；request/output/content 等自然语言不解析。
JSON_CONTAINERS = {
    "message_snapshot_json", "raw_events_json", "runtime_steps_json", "runtime_usage_json",
    "token_usage_json", "tool_calls_json", "runtime_segments_json", "selected_skills_json",
    "selected_tools_json", "skill_refs_json", "data_json", "facts_json", "usage_json",
}
IDENTITY_KEYS = ("session_id", "message_id", "motif_id", "agent_id", "version", "run_id", "trace_id")
ID_ALIASES = {"session_id": "sessionId", "message_id": "messageId", "run_id": "runId"}
TERMINAL_PAYLOADS = ("run_finished_payload", "run_failed_payload", "run_cancelled_payload",
                     "run_interrupted_payload", "terminal_payload")
TERMINAL_TYPES = {"run_finished", "run_failed", "run_cancelled", "run_interrupted", "terminal"}


class Node:
    """locator 是 JSON Pointer 链；链边界仅在值为字符串时进行一次 JSON 解码。"""
    def __init__(self, value, source, locator=None):
        self.value, self.source, self.locator = value, source, locator or [""]

    def child(self, key):
        escaped = pointer_token(key)
        locator = self.locator[:-1] + [self.locator[-1] + "/" + escaped]
        return Node(self.value[key], self.source, locator)

    def ref(self):
        return {"source": self.source, "locator": self.locator}

    def container(self, key, issues):
        if not isinstance(self.value, dict) or key not in self.value:
            return None
        node = self.child(key)
        if isinstance(node.value, str):
            require(key in JSON_CONTAINERS, "拒绝解析未知 JSON 容器: " + key)
            try:
                return Node(parse_json(node.value), node.source, node.locator + [""])
            except PrepareError as exc:
                issues.append(dict(node.ref(), field=key, error=str(exc)))
                return None
        return node


def identifier(value):
    if isinstance(value, str) and value:
        return value
    if type(value) is int:
        return str(value)
    return None


def identities(node):
    result, invalid = {}, []
    if not isinstance(node.value, dict):
        return result, invalid
    for key in IDENTITY_KEYS:
        for alias in (key, ID_ALIASES.get(key, key)):
            if alias not in node.value:
                continue
            value = identifier(node.value[alias])
            if value is None:
                invalid.append(key)
            elif key in result and result[key] != value:
                invalid.append(key)
            else:
                result[key] = value
    return result, sorted(set(invalid))


def response_status(node):
    value = node.value
    infos = [value["status_info"]] if "status_info" in value else []
    if isinstance(value.get("data"), dict) and "status_info" in value["data"]:
        infos.append(value["data"]["status_info"])
    if not infos or any(not isinstance(info, dict) or "status_code" not in info for info in infos):
        return {"state": "unknown", "raw": infos}
    ok = all((type(info["status_code"]) is int and info["status_code"] == 0) or
             info["status_code"] == "0" for info in infos)
    return {"state": "ok" if ok else "failed", "raw": infos}


def evidence_nodes(node, issues):
    """history 已知 message/debug/snapshot 层，不遍历任意业务对象。"""
    result = [node]
    if isinstance(node.value, dict) and isinstance(node.value.get("debug"), dict):
        result.insert(0, node.child("debug"))
    snapshot = node.container("message_snapshot_json", issues)
    if snapshot and isinstance(snapshot.value, dict):
        result.append(snapshot)
        if isinstance(snapshot.value.get("debug"), dict):
            result.append(snapshot.child("debug"))
    return result


def ref_below(ref, node):
    if ref["source"] != node.source or len(ref["locator"]) < len(node.locator):
        return False
    position = len(node.locator) - 1
    if ref["locator"][:position] != node.locator[:position]:
        return False
    child, parent = ref["locator"][position], node.locator[position]
    return child == parent or child.startswith(parent + "/")


def described(node):
    value = node.value
    item = dict(node.ref(), sha256=value_hash(value), type=type(value).__name__)
    if isinstance(value, (dict, list, str)):
        item["length"] = len(value)
    if isinstance(value, dict):
        item["fields"] = list(value)
    return item


def deduplicate(nodes):
    groups = {}
    for node in nodes:
        digest = value_hash(node.value)
        if digest not in groups:
            groups[digest] = {"node": node, "sources": []}
        if node.ref() not in groups[digest]["sources"]:
            groups[digest]["sources"].append(node.ref())
    return list(groups.values())


def first_body(node):
    if isinstance(node.value, dict) and isinstance(node.value.get("data"), dict):
        return node.child("data")
    return node


def nested_identity_conflicts(node, expected, issues):
    """检查明确的调用/事件/快照结构，不扫描自然语言或工具回包内业务 ID。"""
    for key in ("raw_events_json", "tool_calls_json", "runtime_steps_json", "runtime_segments_json"):
        container = node.container(key, issues)
        if not container or not isinstance(container.value, list):
            continue
        for i, value in enumerate(container.value):
            if not isinstance(value, dict):
                continue
            child = container.child(i)
            checks = [child]
            if key == "raw_events_json" and isinstance(value.get("payload"), dict) and isinstance(value["payload"].get("tool_payload"), dict):
                checks.append(child.child("payload").child("tool_payload"))
            for candidate in checks:
                ids, invalid = identities(candidate)
                if invalid or any(field in expected and expected[field] != val for field, val in ids.items()):
                    return True
    return False


def message_prompt_nodes(nodes, issues):
    snapshots, sp_pe = [], []
    for node in nodes:
        if all(isinstance(node.value.get(key), str) and node.value[key].strip() for key in ("sp", "pe")):
            sp_pe.append(Node({key: node.value[key] for key in ("sp", "pe")}, node.source, node.locator))
        steps = node.container("runtime_steps_json", issues)
        if steps and isinstance(steps.value, list):
            for i, step in enumerate(steps.value):
                if isinstance(step, dict) and isinstance(step.get("prompt_built"), dict):
                    snapshots.append(steps.child(i).child("prompt_built"))
        events = node.container("raw_events_json", issues)
        if not events or not isinstance(events.value, list):
            continue
        for i, event in enumerate(events.value):
            if not isinstance(event, dict) or not isinstance(event.get("payload"), dict):
                continue
            payload = events.child(i).child("payload")
            if isinstance(payload.value.get("prompt_built_payload"), dict):
                snapshots.append(payload.child("prompt_built_payload"))
            debug = payload.value.get("debug_payload")
            if isinstance(debug, dict):
                data = payload.child("debug_payload").container("data_json", issues)
                if data and isinstance(data.value, dict):
                    if isinstance(data.value.get("prompt_built"), dict):
                        snapshots.append(data.child("prompt_built"))
                    elif "message_list" in data.value:
                        snapshots.append(data)
    return deduplicate(snapshots), deduplicate(sp_pe)


def usable_prompt(value):
    return (isinstance(value.get("message_list"), list) and bool(value["message_list"])) or (
        isinstance(value.get("prompt_parts"), dict) and bool(value["prompt_parts"]) and
        isinstance(value.get("user_message"), dict) and bool(value["user_message"]))


def raw_event_nodes(nodes, issues):
    result, present = [], False
    for node in nodes:
        events = node.container("raw_events_json", issues)
        if events and isinstance(events.value, list):
            present = True
            for i, event in enumerate(events.value):
                if isinstance(event, dict):
                    result.append(events.child(i))
                else:
                    issues.append(dict(events.child(i).ref(), field="raw_events_json", error="事件必须是对象"))
    return deduplicate(result), present


def terminal_event(value):
    payload = value.get("payload", {})
    return (isinstance(payload, dict) and any(isinstance(payload.get(key), dict) for key in TERMINAL_PAYLOADS)) or (
        isinstance(value.get("type"), str) and value["type"] in TERMINAL_TYPES)


def request_comparison_hash(value):
    """只为明确调用 request/input/arguments 做 JSON 容器比较，原值永不改写。"""
    if isinstance(value, str):
        try:
            parsed = parse_json(value)
            if isinstance(parsed, (dict, list)):
                return value_hash(parsed)
        except PrepareError:
            pass
    return value_hash(value)


def tool_index(nodes, events, message_id, issues):
    calls, present = [], False
    for node in nodes:
        array = node.container("tool_calls_json", issues)
        if array and isinstance(array.value, list):
            present = True
            for i, value in enumerate(array.value):
                if isinstance(value, dict):
                    calls.append(array.child(i))
                else:
                    issues.append(dict(array.child(i).ref(), field="tool_calls_json", error="调用必须是对象"))
    for event in events:
        node = event["node"]
        payload = node.value.get("payload")
        if isinstance(payload, dict) and isinstance(payload.get("tool_payload"), dict):
            present = True
            calls.append(node.child("payload").child("tool_payload"))
    grouped = {}
    for node in calls:
        value = node.value
        call_id = identifier(value.get("tool_call_id", value.get("id")))
        key = ("id", call_id) if call_id is not None else ("unassociated", value_hash(value))
        entry = grouped.setdefault(key, {"message_id": message_id, "tool_call_id": call_id, "sources": [], "fields": {}})
        if node.ref() not in entry["sources"]:
            entry["sources"].append(node.ref())
        for field, aliases in (("name", ("name",)), ("request", ("request", "arguments", "input")),
                               ("output", ("output", "result", "response")), ("error", ("error",)),
                               ("status", ("status",)), ("raw_status", ("raw_status",)),
                               ("latency_ms", ("latency_ms", "latencyMs")), ("tool_type", ("tool_type",))):
            for alias in aliases:
                if alias not in value:
                    continue
                variants = entry["fields"].setdefault(field, [])
                digest = value_hash(value[alias])
                match = next((item for item in variants if item["sha256"] == digest), None)
                if match is None:
                    match = {"value": value[alias], "sha256": digest, "sources": []}
                    variants.append(match)
                if node.child(alias).ref() not in match["sources"]:
                    match["sources"].append(node.child(alias).ref())
                break
    missing = []
    for entry in grouped.values():
        fields = entry["fields"]
        gaps = []
        if entry["tool_call_id"] is None:
            gaps.append("tool_call_id")
        for key in ("name", "request"):
            if key not in fields:
                gaps.append(key)
        has_output = any(item["value"] is not None for item in fields.get("output", []))
        has_error = any(bool(item["value"].strip()) if isinstance(item["value"], str) else bool(item["value"])
                        for item in fields.get("error", []))
        if not has_output and not has_error:
            gaps.append("output_or_error")
        if not any(key in fields for key in ("status", "raw_status")):
            gaps.append("status")
        if len(fields.get("name", [])) > 1 or len({request_comparison_hash(item["value"])
                                                  for item in fields.get("request", [])}) > 1:
            gaps.append("identity_or_request_conflict")
        entry["missing_fields"] = gaps
        if gaps:
            missing.append("tool_calls.details")
    return list(grouped.values()), present, sorted(set(missing))


def usage_nodes(nodes, events, issues):
    runtime, tokens, observation = [], [], []
    for node in nodes:
        for key, target in (("runtime_usage_json", runtime), ("token_usage_json", tokens)):
            item = node.container(key, issues)
            if item and isinstance(item.value, dict) and item.value:
                target.append(item)
    for event in events:
        node = event["node"]
        payload = node.value.get("payload")
        if not isinstance(payload, dict) or not isinstance(payload.get("observation_payload"), dict):
            continue
        obs = node.child("payload").child("observation_payload")
        if isinstance(obs.value.get("usage_payload"), dict) and obs.value["usage_payload"]:
            observation.append(obs.child("usage_payload"))
        else:
            item = obs.container("usage_json", issues)
            if item and isinstance(item.value, dict) and item.value:
                observation.append(item)
    # 每消息只选一份；优先官方 runtime，其次 token，最后一个原始 usage 观察。
    candidates = runtime + tokens + list(reversed(observation))
    usage_keys = {"prompt_tokens", "completion_tokens", "total_tokens", "latency_ms", "total_latency_ms",
                  "model_call_count", "tool_call_count", "token_usage", "latency", "tool_usage", "workflow_usage"}
    return deduplicate([node for node in candidates if any(
        key in node.value and node.value[key] not in (None, {}, []) for key in usage_keys)])


def packet_command(args):
    require(sys.flags.isolated, "解析下载 JSON 必须使用 python -I")
    history_path, out = physical_path(args.history), physical_path(args.out)
    debug_paths = [physical_path(path) for path in (args.debug or [])]
    input_paths = [physical_path(path) for path in getattr(args, "input", [])]
    require(not out.exists(), "packet 必须使用尚不存在的独立目录")
    require(out != history_path.parent and all(out not in path.parents for path in [history_path] + debug_paths + input_paths),
            "派生目录不能包含输入文件")
    sources, roots, input_bytes = {}, {}, {}
    for name, path in [("history", history_path)] + [("debug-%04d" % i, p) for i, p in enumerate(debug_paths, 1)] + [("input-%04d" % i, p) for i, p in enumerate(input_paths, 1)]:
        body = read_bytes(path)
        value = parse_json(body)
        is_input = name.startswith("input-")
        require(is_input or isinstance(value, dict), "官方 JSON 根必须是对象: " + str(path))
        root = Node(value, name)
        roots[name] = root
        input_bytes[path] = body
        sources[name] = {"path": str(path), "sha256": sha256(body), "root_type": json_type(value),
                         "root_locator": [""], "kind": "input" if is_input else "runtime",
                         "status_info": {"state": "not_applicable", "raw": []} if is_input else response_status(root)}
    history = first_body(roots["history"])
    issues, gaps, rejected = [], [], []
    rows = history.value.get("messages")
    if not isinstance(rows, list):
        rows = []
        gaps.append("history.messages")
    has_more = history.value.get("has_more")
    if type(has_more) is not bool:
        gaps.append("history.has_more")
    elif has_more:
        gaps.append("necessary_previous_history")
    if sources["history"]["status_info"]["state"] != "ok":
        gaps.append("history.status_info")
    root_ids, root_invalid = identities(roots["history"])
    body_ids, body_invalid = identities(history)
    root_invalid += body_invalid + [key for key, val in body_ids.items() if key in root_ids and root_ids[key] != val]
    root_ids.update(body_ids)
    messages, seen = [], set()
    for i, value in enumerate(rows):
        if not isinstance(value, dict):
            issues.append(dict(history.child("messages").child(i).ref(), field="messages", error="消息必须是对象"))
            gaps.append("history.message_shape")
            continue
        node = history.child("messages").child(i)
        own, invalid = identities(node)
        candidates = evidence_nodes(node, issues)
        message_id = own.get("message_id")
        if message_id is None:
            embedded_ids = {identities(candidate)[0]["message_id"] for candidate in candidates
                            if "message_id" in identities(candidate)[0]}
            if len(embedded_ids) == 1:
                message_id = embedded_ids.pop()
                own["message_id"] = message_id
            elif len(embedded_ids) > 1:
                invalid.append("message_id")
        entry = {"ordinal": len(messages) + 1, "message_id": message_id, "role": value.get("role"),
                 "identity": dict(root_ids, **own), "sources": [node.ref()], "missing_fields": [],
                 "optional_missing_fields": [], "nodes": []}
        if message_id is None:
            entry["missing_fields"].append("identity.message_id")
        elif message_id in seen:
            entry["missing_fields"].append("identity.duplicate_message_id")
            gaps.append("history.duplicate_message_id")
        else:
            seen.add(message_id)
        if any(ref_below(issue, node) for issue in issues):
            entry["missing_fields"].append("evidence.parse_or_identity_issue")
        # session 可来自权威 history 内嵌 debug，但不能从 run_id 或外部 debug 猜。
        if "session_id" not in entry["identity"]:
            sessions = {identities(candidate)[0]["session_id"] for candidate in candidates
                        if "session_id" in identities(candidate)[0]}
            if len(sessions) == 1:
                entry["identity"]["session_id"] = sessions.pop()
        if invalid or root_invalid or any(key in own and own[key] != val for key, val in root_ids.items()):
            entry["missing_fields"].append("identity.conflict")
        for candidate in candidates:
            ids, bad = identities(candidate)
            conflict = bad or any(key in entry["identity"] and entry["identity"][key] != val for key, val in ids.items())
            if conflict:
                entry["missing_fields"].append("identity.conflict")
                issues.append(dict(candidate.ref(), field="identity", error="history 内身份冲突"))
            else:
                entry["nodes"].append(candidate)
                for key, val in ids.items():
                    entry["identity"].setdefault(key, val)
        if "session_id" not in entry["identity"]:
            entry["missing_fields"].append("identity.session_id")
        messages.append(entry)
    indexes = history.value.get("message_indexes", [])
    if isinstance(indexes, list):
        for i, value in enumerate(indexes):
            # 标量 message_indexes 是平台序号，不是 message_id；仅显式 ID 对象可占位。
            message_id = identities(Node(value, "history"))[0].get("message_id") if isinstance(value, dict) else None
            if message_id and message_id not in seen:
                seen.add(message_id)
                messages.append({"ordinal": len(messages) + 1, "message_id": message_id, "role": None,
                                 "identity": dict(root_ids, message_id=message_id),
                                 "sources": [history.child("message_indexes").child(i).ref()],
                                 "missing_fields": ["history.message_body"], "optional_missing_fields": [], "nodes": []})
                gaps.append("history.message_body")
    require(messages or gaps, "history 不含可识别消息")
    sessions = {entry["identity"].get("session_id") for entry in messages} - {None}
    if len(sessions) > 1:
        gaps.append("history.session_conflict")
        for entry in messages:
            entry["missing_fields"].append("identity.conflict")
    for name, root in roots.items():
        if name == "history" or name.startswith("input-"):
            continue
        body = first_body(root)
        candidates = evidence_nodes(body, issues)
        ids, bad = identities(root)
        body_identity, body_invalid = identities(body)
        bad += body_invalid + [key for key, val in body_identity.items() if key in ids and ids[key] != val]
        ids.update(body_identity)
        for candidate in candidates:
            nested, invalid = identities(candidate)
            bad += invalid + [key for key, val in nested.items() if key in ids and ids[key] != val]
            for key, val in nested.items():
                ids.setdefault(key, val)
        matches = [entry for entry in messages if ids.get("message_id") is not None and entry["message_id"] == ids["message_id"]]
        reason = None
        if sources[name]["status_info"]["state"] != "ok":
            reason = "debug.status_info"
        elif bad:
            reason = "debug.identity_conflict"
        elif len(matches) != 1:
            reason = "debug.message_id_unmatched"
        elif not ids.get("session_id") or not matches[0]["identity"].get("session_id"):
            reason = "debug.session_id_unverified"
        elif any(key in matches[0]["identity"] and val != matches[0]["identity"][key] for key, val in ids.items()):
            reason = "debug.identity_conflict"
        if reason:
            rejected.append({"source": name, "identity": ids, "reason": reason})
            gaps.append(reason)
            for entry in matches:
                entry["missing_fields"].append(reason)
        else:
            expected = dict(matches[0]["identity"], **ids)
            if any(nested_identity_conflicts(candidate, expected, issues) for candidate in candidates):
                rejected.append({"source": name, "identity": ids, "reason": "debug.nested_identity_conflict"})
                gaps.append("debug.nested_identity_conflict")
                matches[0]["missing_fields"].append("debug.nested_identity_conflict")
                continue
            matches[0]["nodes"].extend(candidates)
            matches[0]["sources"].append(body.ref())
            for key, val in ids.items():
                matches[0]["identity"].setdefault(key, val)
    new_private_dir(out)
    tools, timeline, thinking, prompts, usages, needs_debug = [], [], [], [], [], []
    for entry in messages:
        message_id, nodes = entry["message_id"], entry.pop("nodes")
        missing = entry["missing_fields"]
        input_only = entry["role"] in ("user", "system")
        if any(nested_identity_conflicts(node, entry["identity"], issues) for node in nodes):
            missing.append("evidence.identity_conflict")
        events, events_present = raw_event_nodes(nodes, issues)
        snapshots, sp_pe = message_prompt_nodes(nodes, issues)
        has_prompt = any(usable_prompt(item["node"].value) for item in snapshots) or bool(sp_pe)
        first_saved = False
        for kind, groups in (("prompt_built", snapshots), ("sp_pe", sp_pe)):
            for group in groups:
                node = group["node"]
                item = {"message_id": message_id, "kind": kind, "sha256": value_hash(node.value),
                        "fields": {key: {"sha256": value_hash(value), "type": type(value).__name__,
                                         "length": len(value) if isinstance(value, (dict, list, str)) else None}
                                   for key, value in node.value.items()}, "sources": group["sources"]}
                # sp_pe 是两个字段的投影，不伪称 source locator 指向该新对象。
                if kind == "sp_pe":
                    item["projection_fields"] = ["sp", "pe"]
                usable = usable_prompt(node.value) if kind == "prompt_built" else True
                if not first_saved and usable:
                    path = "prompts/message-%04d-first.json" % entry["ordinal"]
                    save_json(out / path, node.value)
                    item["snapshot_file"] = path
                    first_saved = True
                prompts.append(item)
        terminal_refs, event_ids = [], {}
        for group in events:
            node, value = group["node"], group["node"].value
            ids, bad = identities(node)
            event_id = identifier(value.get("event_id"))
            conflict = bad or any(key in entry["identity"] and entry["identity"][key] != val for key, val in ids.items())
            if event_id and event_id in event_ids and event_ids[event_id] != value_hash(value):
                conflict = True
            if event_id:
                event_ids[event_id] = value_hash(value)
            if conflict:
                missing.append("raw_events.identity_conflict")
            is_terminal = terminal_event(value) and not conflict
            payload = value.get("payload")
            item = {"message_id": message_id, "event_id": event_id,
                    "identity": ids, "identity_conflict": bool(conflict),
                    "type": value.get("type"), "sequence": value.get("sequence"),
                    "timestamp_ms": value.get("timestamp_ms"),
                    "payload_fields": list(payload) if isinstance(payload, dict) else [],
                    "terminal_observed": is_terminal, "sha256": value_hash(value), "sources": group["sources"]}
            timeline.append(item)
            if is_terminal:
                terminal_refs.extend(group["sources"])
            if isinstance(payload, dict) and isinstance(payload.get("thinking_payload"), dict):
                think = node.child("payload").child("thinking_payload")
                if isinstance(think.value.get("text"), str) and think.value["text"]:
                    text = think.child("text")
                    path = "thinking/thinking-%06d.txt" % (len(thinking) + 1)
                    encoded = text.value.encode("utf-8")
                    write_bytes(out / path, encoded)
                    thinking.append({"message_id": message_id, "file": path, "sha256": sha256(encoded),
                                     "size_bytes": len(encoded), "source": text.ref(), "read_on_demand": True})
        calls, calls_present, calls_missing = tool_index(nodes, events, message_id, issues)
        tools.extend(calls)
        usage = usage_nodes(nodes, events, issues)
        if usage:
            selected = usage[0]["node"]
            usages.append({"message_id": message_id, "value": selected.value,
                           "sources": usage[0]["sources"], "alternatives": [described(g["node"]) for g in usage[1:]]})
        if not input_only:
            for field, present in (("prompt", has_prompt), ("tool_calls", calls_present),
                                   ("raw_events", events_present), ("terminal_event", bool(terminal_refs)), ("usage", bool(usage))):
                if not present:
                    missing.append(field)
            missing.extend(calls_missing)
            if sources["history"]["status_info"]["state"] != "ok":
                missing.append("history.status_info")
        if not any(item["message_id"] == message_id for item in thinking):
            entry["optional_missing_fields"].append("thinking")
        for node in nodes:
            if "status_info" in node.value and response_status(node)["state"] != "ok":
                missing.append("evidence.status_info")
                issues.append(dict(node.ref(), field="status_info", error="内嵌证据返回非成功状态"))
        source_names = {node.source for node in nodes}
        if any(issue["source"] in source_names and any(ref_below(issue, node) for node in nodes)
               for issue in issues):
            missing.append("evidence.parse_or_identity_issue")
        entry["missing_fields"] = sorted(set(missing))
        entry["terminal_sources"] = terminal_refs
        entry["debug_complete"] = not entry["missing_fields"] and not input_only
        if entry["missing_fields"] and not input_only and message_id is not None:
            needs_debug.append(message_id)
    for issue in issues:
        gaps.append("parse_or_identity_issue")
    # 源字节不改写，全部原事件经 timeline + pointer 链可追溯。
    for path, body in input_bytes.items():
        require(read_bytes(path) == body, "解析期间输入字节变化: " + str(path))
    index = {"schema_version": 1, "sources": sources,
             "locator_format": "sources 的物理文件；locator 是 RFC6901 JSON Pointer 链，链边界只对字符串做 JSON 解码；projection_fields 表示字段投影。",
             "has_more": has_more, "message_indexes": indexes,
             "history_complete": not gaps and not any(e["missing_fields"] for e in messages),
             "messages": messages, "needs_debug_message_ids": list(dict.fromkeys(needs_debug)),
             "missing_fields": sorted(set(gaps) | {field for entry in messages for field in entry["missing_fields"]}),
             "global_missing_fields": sorted(set(gaps)), "issues": issues, "rejected_debug": rejected,
             "files": {"tool_calls": "tool-calls.json", "timeline": "timeline-index.json", "usage": "usage.json",
                       "thinking": "thinking-index.json", "prompts": "prompt-index.json", "inputs": "input-index.json"},
             "note": "仅证据覆盖索引，不是 Agent 通过判定；未知原始 enum 不映射成成功或失败。"}
    input_index = []
    for name, root in roots.items():
        if not name.startswith("input-"):
            continue
        # 提供根及顶层输入字段定位，数组还提供每个元素的字段；正文仍从原文件完整读取。
        nodes = [root]
        if isinstance(root.value, dict):
            nodes.extend(root.child(key) for key in root.value)
        elif isinstance(root.value, list):
            for position, value in enumerate(root.value):
                element = root.child(position)
                nodes.append(element)
                if isinstance(value, dict):
                    nodes.extend(element.child(key) for key in value)
        input_index.append({"source": name, "path": sources[name]["path"], "sha256": sources[name]["sha256"],
                            "root_type": sources[name]["root_type"],
                            "locations": [dict(described(node), report_locator=json.dumps(node.locator, ensure_ascii=False)) for node in nodes]})
    for name, value in (("input-index.json", input_index), ("tool-calls.json", tools), ("timeline-index.json", timeline),
                        ("usage.json", {"aggregation": "none; one original usage per message", "messages": usages}),
                        ("thinking-index.json", thinking), ("prompt-index.json", prompts), ("index.json", index)):
        save_json(out / name, value)
    return {"index": str(out / "index.json"), "messages": len(messages),
            "needs_debug_message_ids": index["needs_debug_message_ids"], "history_complete": index["history_complete"]}


def run_setup_command(args):
    """可信同级准备模块提供机械组装；不从来源/下载目录导入执行代码。"""
    path = physical_path(Path(__file__).absolute().with_name("run_setup.py"))
    module = ModuleType("mia_eval_run_setup")
    module.__file__ = str(path)
    exec(compile(read_bytes(path), str(path), "exec"), module.__dict__)
    handler = {"inventory": module.inventory_command, "init-run": module.init_run_command,
               "worker": module.worker_command}[args.command]
    return handler(args, globals())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    freeze = commands.add_parser("freeze", help="从可信技能维护目录冻结本轮资源")
    freeze.add_argument("--skill-root", required=True)
    freeze.add_argument("--run-dir", required=True)
    freeze.add_argument("--scope-file", action="append", default=[])
    freeze.add_argument("--audit-spec", help="用户已确认的规范 JSON 物理绝对路径；冻结不代替用户确认")
    packet = commands.add_parser("packet", help="纯本地派生一个 case 的 history/debug 索引")
    packet.add_argument("--history", required=True)
    packet.add_argument("--debug", action="append", default=[])
    packet.add_argument("--input", action="append", default=[], help="原始输入或 mapped 输入 JSON；可重复，保留根类型与自动定位")
    packet.add_argument("--out", required=True)
    citations = commands.add_parser("verify-citations", help="核验报告中 packet 已注册来源的哈希与 JSON Pointer")
    citations.add_argument("--packet", required=True, help="packet 的 index.json 物理绝对路径")
    citations.add_argument("--report", required=True)
    citations.add_argument("--snapshot", help="显式登记已核验冻结JSON/文本来源；未知来源仍unchecked")
    read_evidence = commands.add_parser("read-evidence", help="从已注册引用读取有界原片段，不执行证据或认定结论")
    read_evidence.add_argument("--packet", required=True)
    read_evidence.add_argument("--report", required=True)
    read_evidence.add_argument("--snapshot")
    read_evidence.add_argument("--evidence-id", action="append", required=True)
    read_evidence.add_argument("--max-chars", type=int, default=4000)
    verify_spec = commands.add_parser("verify-spec", help="派发和汇总前核验规范及全部冻结资源")
    verify_spec.add_argument("--spec", required=True, help="runtime/audit-spec.json 物理绝对路径")
    verify_spec.add_argument("--snapshot", required=True, help="同级 runtime/snapshot.json 物理绝对路径")
    inventory = commands.add_parser("inventory", help="从已有官方响应及显式选择生成私有素材清单")
    inventory.add_argument("--task", required=True)
    inventory.add_argument("--records", action="append", required=True)
    inventory.add_argument("--selection", required=True)
    inventory.add_argument("--agent")
    inventory.add_argument("--skill", action="append", default=[])
    inventory.add_argument("--out", required=True)
    init_run = commands.add_parser("init-run", help="冻结后按显式证据映射初始化manifest、brief和packet")
    init_run.add_argument("--run-dir", required=True)
    init_run.add_argument("--inventory", required=True)
    init_run.add_argument("--metadata", required=True)
    init_run.add_argument("--evidence-map", required=True)
    worker = commands.add_parser("worker", help="生成任务指针与全unknown骨架，不启动模型")
    worker.add_argument("--manifest", required=True)
    worker.add_argument("--case-key", required=True)
    worker.add_argument("--out-dir", required=True)
    args = parser.parse_args(argv)
    try:
        result = {"freeze": freeze_command, "packet": packet_command, "verify-citations": citations_command,
                  "verify-spec": verify_spec_command, "read-evidence": citations_command,
                  "inventory": run_setup_command, "init-run": run_setup_command, "worker": run_setup_command}[args.command](args)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0
    except (ValueError, OSError, UnicodeError, RecursionError) as exc:
        print("审计准备失败：" + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

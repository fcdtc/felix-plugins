#!/usr/bin/env python3
"""离线来源盘点、冻结运行初始化与未审计 worker 骨架（Python 3.9+）。

CLI 由 prepare_audit 接入；三个 command(args, api) 只使用标准库和可信同级校验器。
"""
import sys
if __name__ == "__main__" and not sys.flags.isolated:
    import os
    os.execv(sys.executable, [sys.executable, "-I", "-B", os.path.abspath(__file__)] + sys.argv[1:])

import base64
import binascii
import io
import json
from pathlib import Path, PurePosixPath
import re
import stat
from types import ModuleType, SimpleNamespace
import zipfile

MAX_ZIP_MEMBERS = 2048
MAX_ZIP_BYTES = 64 * 1024 * 1024
MAX_ZIP_MEMBER_BYTES = 16 * 1024 * 1024
WAITING = "待独立审计"


def _api(api):
    value = SimpleNamespace(**api)
    value.require(sys.flags.isolated, "解析来源 JSON 必须使用 python -I")
    return value


def _text(a, value, where, empty=False):
    a.require(isinstance(value, str) and (empty or bool(value.strip())) and
              not any(ord(c) < 32 and c not in "\n\r\t" for c in value), where + " 必须为字符串")
    return value


def _id(a, value, where, empty=False):
    a.require(type(value) is int and value >= 0 or isinstance(value, str) and (empty or bool(value.strip())),
              where + " 只允许非负 Python 整数或字符串，禁止 float/bool")
    return _text(a, str(value), where, empty)


def _json(a, path):
    a.require(isinstance(path, (str, Path)), "JSON 来源必须为物理绝对路径")
    path = a.physical_path(path)
    body = a.read_bytes(path)
    return path, body, a.parse_json(body)


def _object(a, value, where):
    a.require(isinstance(value, dict), where + " 不支持的响应形态，必须为对象")
    return value


def _status(a, value, where):
    info = _object(a, value.get("status_info"), where + ".status_info")
    a.require(type(info.get("status_code")) is int and info["status_code"] == 0,
              where + " 官方响应非成功或 status_code 未知")
    return info


def _resource(a, path, body, **extra):
    return dict(source=str(path), sha256=a.sha256(body), size_bytes=len(body), **extra)


def _renderer(a):
    # 安全入口只来自本文件的可信同级目录，绝不由 evidence/manifest 指定代码。
    path = a.physical_path(Path(__file__).absolute().with_name("render_report.py"))
    module = ModuleType("mia_eval_setup_renderer")
    module.__file__ = str(path)
    exec(compile(a.read_bytes(path), str(path), "exec"), module.__dict__)
    return module


def _fixed(a, value, where):
    value = _id(a, value, where)
    stripped = value.strip()
    a.require(stripped.lower() not in ("latest", "draft", "current", "newest") and
              not (re.fullmatch(r"[+-]?[0-9]+", stripped) and int(stripped) <= 0),
              where + " 必须为固定发布版本；0/-1/草稿无精确 revision 契约不支持")
    return value


def _target(a, task):
    agent = task.get("agent_eval_config")
    workflow = task.get("workflow_eval_config")
    a.require(bool(agent) != bool(workflow), "task 必须恰有一个明确 agent_eval_config/workflow_eval_config；未知 Workflow 形态需适配")
    kind = "agent" if agent else "workflow"
    config = _object(a, agent or workflow, "task." + kind + "_eval_config")
    active = "agent_id" if kind == "agent" else "graph_id"
    return {"motif_type": kind, "motif_id": _id(a, task.get("motif_id"), "task.motif_id"),
            "agent_id": _id(a, config.get(active), active) if kind == "agent" else "",
            "graph_id": _id(a, config.get(active), active) if kind == "workflow" else "",
            "version": _fixed(a, config.get("version"), "task 固定 version")}


def _container(a, value, where):
    if isinstance(value, str):
        value = a.parse_json(value)
    a.require(isinstance(value, (list, dict)), where + " 必须为显式 JSON 对象/数组容器")
    return value


def _empty(value):
    if value is None or value == "" or value is False or type(value) is int and value == 0:
        return True
    if isinstance(value, (dict, list)):
        return all(_empty(v) for v in (value.values() if isinstance(value, dict) else value))
    return False


def _placeholder(cycle):
    # record_id 和未评分的 metric 定义是脚手架，不是执行证据；未知非空字段保守保留。
    if cycle.get("exec_cycle") != 0:
        return False
    for key, value in cycle.items():
        if key in ("exec_cycle", "record_id"):
            continue
        if key == "metric_scores" and isinstance(value, list):
            if all(isinstance(row, dict) and _empty({k: v for k, v in row.items() if k in ("score", "value", "comment", "reason", "result")})
                   and set(row).issubset({"metric", "count_in", "score", "value", "comment", "reason", "result"}) for row in value):
                continue
        if not _empty(value):
            return False
    return True


def _zip_plan(a, encoded):
    _text(a, encoded, "zip_base64", empty=True)
    if not encoded:
        return None, []
    a.require(len(encoded) <= (MAX_ZIP_BYTES * 4 // 3 + 8), "Skill 归档编码超额")
    try:
        raw = base64.b64decode(encoded, validate=True)
        a.require(len(raw) <= MAX_ZIP_BYTES, "Skill 归档超额")
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            a.require(len(entries) <= MAX_ZIP_MEMBERS, "ZIP 成员数量超额")
            names, total, plan = set(), 0, []
            for entry in entries:
                name = entry.filename
                path = PurePosixPath(name)
                a.require(name == entry.orig_filename and name and "\x00" not in name and "\\" not in name and not path.is_absolute() and
                          ".." not in path.parts and not re.match(r"^[A-Za-z]:", name), "危险 ZIP 路径: " + name)
                normalized = str(path)
                a.require(normalized != "." and normalized not in names and
                          normalized + ("/" if entry.is_dir() else "") == name, "ZIP 重复/非规范成员: " + name)
                names.add(normalized)
                mode = entry.external_attr >> 16
                a.require(stat.S_IFMT(mode) in (0, stat.S_IFREG, stat.S_IFDIR), "ZIP 禁止符号链接或特殊文件: " + name)
                a.require(not entry.flag_bits & 1, "不支持加密 ZIP")
                total += entry.file_size
                a.require(entry.file_size <= MAX_ZIP_MEMBER_BYTES and total <= MAX_ZIP_BYTES, "ZIP 解压尺寸超额")
                body = b"" if entry.is_dir() else archive.read(entry)
                a.require(len(body) == entry.file_size, "ZIP 成员尺寸不一致")
                plan.append((normalized, entry.is_dir(), body))
            files = {name for name, directory, _ in plan if not directory}
            a.require(not any(parent.as_posix() in files for name, _, _ in plan for parent in PurePosixPath(name).parents if str(parent) != "."),
                      "ZIP 文件与目录路径冲突")
        return raw, plan
    except (binascii.Error, zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise a.PrepareError("不合法 Skill ZIP: " + str(exc)) from exc


def inventory_command(args, api):
    a = _api(api)
    out = a.physical_path(args.out)
    a.require(not out.exists(), "inventory 输出必须为新私有目录")
    task_path, task_body, response = _json(a, args.task)
    _object(a, response, "task"); _status(a, response, "task")
    selection_path, selection_body, selection = _json(a, args.selection)
    a.require(isinstance(selection, dict) and set(selection) == {"task_id", "record_ids", "scope_note", "captured_at"}, "selection 字段契约不匹配")
    task_id = _text(a, selection["task_id"], "selection.task_id")
    record_ids = selection["record_ids"]
    a.require(isinstance(record_ids, list), "selection.record_ids 必须为数组")
    for value in record_ids:
        _text(a, value, "selection.record_ids[]")
    a.require(len(record_ids) == len(set(record_ids)), "selection record ID 重复")
    for key in ("scope_note", "captured_at"):
        _text(a, selection[key], "selection." + key)
    tasks = _object(a, response.get("tasks"), "task.tasks")
    a.require(task_id in tasks, "selection.task_id 不在 task.tasks 中")
    task = _object(a, tasks[task_id], "task.tasks[task_id]")
    a.require(_id(a, task.get("task_id"), "task.task_id") == task_id, "task_id 与任务索引不一致")
    target = _target(a, task)
    sources = [("task.json", task_path, task_body), ("selection.json", selection_path, selection_body)]
    rows, pages, totals, gaps = {}, [], [], []
    for ordinal, value in enumerate(args.records or [], 1):
        path, body, page = _json(a, value)
        _object(a, page, "records"); _status(a, page, "records")
        a.require(isinstance(page.get("records"), list) and type(page.get("total")) is int and page["total"] >= 0, "records 必须有 records[]/非负整数 total")
        if "task_id" in page:
            a.require(_id(a, page["task_id"], "records.task_id") == task_id, "分页所属 task 冲突")
        for field, minimum in (("page", 1), ("page_size", 1), ("offset", 0)):
            if field in page:
                a.require(type(page[field]) is int and page[field] >= minimum, "分页 " + field + " 必须为明确整数")
        if "has_more" in page:
            a.require(type(page["has_more"]) is bool, "分页 has_more 必须为 bool")
        totals.append(page["total"])
        pages.append(dict(_resource(a, path, body), ordinal=ordinal, total=page["total"], fetched=len(page["records"]),
                          pagination={k: page[k] for k in ("page", "page_size", "offset", "has_more", "session_status") if k in page}))
        sources.append(("records-%04d.json" % ordinal, path, body))
        for position, row in enumerate(page["records"]):
            _object(a, row, "record")
            rid = _id(a, row.get("record_id"), "record.record_id")
            a.require(rid not in rows, "重复 record ID（含跨页）: " + rid)
            a.require(_id(a, row.get("task_id"), "record.task_id") == task_id, "record 所属 task 冲突")
            rows[rid] = (row, path, "/records/" + str(position))
    if not pages:
        gaps.append("未提供 records 分页")
    if len(set(totals)) > 1:
        gaps.append("分页 total 在抓取期间变化")
    if totals and any(total != len(rows) for total in totals):
        gaps.append("分页 total 与去重抓取记录数不一致：不能认领全量")
    page_numbers = [p["pagination"].get("page") for p in pages]
    numbered = [n for n in page_numbers if n is not None]
    a.require(all(type(n) is int and n >= 1 for n in numbered), "分页 page 必须为正整数")
    if numbered and (len(numbered) != len(pages) or sorted(numbered) != list(range(1, len(numbered) + 1))):
        gaps.append("分页页码有重复或范围缺口")
    if numbered and page_numbers != sorted(numbered):
        gaps.append("分页输入顺序不是页码顺序，不能核实末页")
    offsets = [p["pagination"].get("offset") for p in pages]
    if any(offset is not None for offset in offsets):
        expected = 0
        for page, offset in zip(pages, offsets):
            if offset != expected:
                gaps.append("分页 offset 存在缺口/重叠或缺失")
                break
            expected += page["fetched"]
    filters = [p["pagination"].get("session_status") for p in pages]
    if any(value is not None for value in filters) and any(value != filters[0] for value in filters):
        gaps.append("分页 session_status 筛选范围不一致")
    if any(p["pagination"].get("has_more") is True for p in pages[-1:]):
        gaps.append("最后分页 has_more=true")
    a.require(not totals or len(rows) <= max(totals), "抓取记录数超过 total，响应范围冲突")
    cases, derived = [], []
    for ordinal, rid in enumerate(record_ids, 1):
        key = "case-%04d" % ordinal
        case_gaps, mappings, cycles = [], [], []
        case = {"case_key": key, "ordinal": ordinal, "record_id": rid, "data_id": "", "session_id": "", "status": None,
                "cycles": cycles, "inputs": mappings, "missing_fields": case_gaps, "record": None}
        if rid not in rows:
            case_gaps.append("选定 record 未取得")
            gaps.append("缺少选定 record: " + rid)
            cases.append(case)
            continue
        row, source, locator = rows[rid]
        case["record"] = {"source": str(source), "locator": locator, "path": str(out / "cases" / key / "record.json")}
        case["status"] = {k: row[k] for k in ("status", "session_status", "fail_type") if k in row}
        if "status" not in row and "session_status" not in row:
            case_gaps.append("缺 record/session 状态，不能按 cycle.status 推断筛选状态")
        case["session_id"] = _id(a, row.get("session_id", ""), "record.session_id", True)
        data = _object(a, row.get("data_item"), "record.data_item")
        case["data_id"] = _id(a, row.get("data_id", data.get("item_id", "")), "record.data_id", True)
        if "data_id" in row and "item_id" in data:
            a.require(case["data_id"] == _id(a, data["item_id"], "data_item.item_id"), "data_id/item_id 冲突")
        derived.append(("cases/%s/record.json" % key, row))
        if data.get("data") in (None, ""):
            case_gaps.append("缺原始 data_item.data")
        else:
            original = _container(a, data["data"], "data_item.data")
            path = "cases/%s/input.json" % key
            derived.append((path, original))
            mappings.append({"kind": "original", "path": str(out / path), "source": str(source), "locator": locator + "/data_item/data"})
        raw_cycles = row.get("exec_cycles")
        a.require(isinstance(raw_cycles, list), "record.exec_cycles 必须为数组")
        occurrences = {}
        for position, cycle in enumerate(raw_cycles):
            _object(a, cycle, "exec_cycle")
            number = cycle.get("exec_cycle")
            a.require(type(number) is int and number >= 0, "exec_cycle 必须为非负整数")
            if _placeholder(cycle):
                continue
            if "record_id" in cycle:
                _id(a, cycle["record_id"], "cycle.record_id")  # 轮次执行记录ID，与父评测record_id是不同身份域。
            if "task_id" in cycle:
                a.require(_id(a, cycle["task_id"], "cycle.task_id") == task_id, "cycle 所属task冲突")
            occurrences[number] = occurrences.get(number, 0) + 1
            suffix = str(number) + ("-attempt-%d" % occurrences[number] if occurrences[number] > 1 else "")
            cycle_ref = {"exec_cycle": number, "record_index": position, "source": str(source), "locator": locator + "/exec_cycles/" + str(position),
                         "identity": {k: _id(a, cycle[k], "cycle." + k, True) for k in ("record_id", "session_id", "run_id", "trace_id", "message_id") if k in cycle},
                         "status": cycle.get("status"), "exec_error": cycle.get("exec_error"), "mapped_inputs": [], "input_conflict": False}
            if cycle_ref["identity"].get("session_id") and case["session_id"]:
                a.require(cycle_ref["identity"]["session_id"] == case["session_id"], "cycle.session_id 冲突")
            values = []
            for field in ("graph_input", "input"):
                if cycle.get(field) in (None, ""):
                    continue
                # graph_input 是明确 JSON 容器；input 可能为渲染后的自然语言，按原类型保留。
                mapped = _container(a, cycle[field], "cycle.graph_input") if field == "graph_input" else cycle[field]
                tail = "-input" if field == "input" and values else ""
                path = "cases/%s/mapped-input-%s%s.json" % (key, suffix, tail)
                derived.append((path, mapped))
                descriptor = {"kind": "mapped", "field": field, "exec_cycle": number, "record_index": position,
                              "path": str(out / path), "source": str(source), "locator": cycle_ref["locator"] + "/" + field}
                mappings.append(descriptor); cycle_ref["mapped_inputs"].append(descriptor)
                values.append(mapped)
            cycle_ref["input_conflict"] = len(values) == 2 and values[0] != values[1]
            cycles.append(cycle_ref)
        if not cycles:
            case_gaps.append("无已取得真实执行轮次")
        if not case["session_id"]:
            case_gaps.append("缺 session_id")
        cases.append(case)
    design, design_gaps, zip_plans = [], [], []
    expected_skills = {}
    if getattr(args, "agent", None):
        a.require(target["motif_type"] == "agent", "Workflow 不能使用 Agent 素材冒充设计")
        path, body, response = _json(a, args.agent)
        _object(a, response, "Agent"); _status(a, response, "Agent")
        agents = response.get("agent_list")
        a.require(isinstance(agents, list), "Agent 不支持的响应形态：缺 agent_list[]")
        matches = []
        for row in agents:
            _object(a, row, "agent_list[]")
            if _id(a, row.get("agent_id"), "Agent.agent_id") == target["agent_id"]:
                matches.append(row)
        a.require(len(matches) == 1, "Agent 固定 agent_id 不能唯一匹配")
        agent = matches[0]
        a.require(agent.get("is_draft") is not True, "Agent is_draft=true 与固定正式发布版本冲突；精确草稿 revision 不支持")
        a.require(_id(a, agent.get("motif_id"), "Agent.motif_id") == target["motif_id"] and
                  _fixed(a, agent.get("motif_version"), "Agent.motif_version") == target["version"], "Agent 固定 target/version 不匹配")
        meta = _object(a, agent.get("agent_meta"), "Agent.agent_meta")
        if "agent_id" in meta:
            a.require(_id(a, meta["agent_id"], "agent_meta.agent_id") == target["agent_id"], "agent_meta.agent_id 冲突")
        model = _object(a, meta.get("model_config"), "Agent.agent_meta.model_config")
        base = "/agent_list/" + str(agents.index(agent)) + "/agent_meta/model_config"
        navigation = [{"kind": "agent", "locator": "/agent_list/" + str(agents.index(agent))},
                      {"kind": "system", "locator": base + "/system"}, {"kind": "user", "locator": base + "/prompt"}]
        for field in ("system", "prompt"):
            if not isinstance(model.get(field), str):
                design_gaps.append("Agent 缺 " + field)
        skill_info = _object(a, model.get("skill_info", {}), "model_config.skill_info")
        skill_meta = skill_info.get("skill_meta", [])
        if "skill_meta" not in skill_info:
            design_gaps.append("Agent 缺明确 skill_meta 清单，不能认领零挂载 Skill")
        a.require(isinstance(skill_meta, list), "skill_meta 必须为数组")
        for component in skill_meta:
            _object(a, component, "skill_meta[]")
            cid = _id(a, component.get("component_id"), "skill.component_id")
            a.require(cid not in expected_skills, "Agent skill component_id 重复")
            expected_skills[cid] = _fixed(a, component.get("version"), "skill 固定 version")
        for kind, field in (("skill", "skill_info"), ("tool", "tool_info")):
            if field in model:
                navigation.append({"kind": kind, "locator": base + "/" + field})
            else:
                design_gaps.append("Agent 缺 " + field + " 可见契约")
        tool_info = _object(a, model.get("tool_info", {}), "model_config.tool_info")
        if "tool_meta" not in tool_info:
            design_gaps.append("Agent 缺明确 tool_meta 清单，不能认领零工具")
        else:
            a.require(isinstance(tool_info["tool_meta"], list), "tool_meta 必须为数组")
            for tool in tool_info["tool_meta"]:
                _object(a, tool, "tool_meta[]")
                _text(a, tool.get("name"), "tool_meta.name")
                _id(a, tool.get("component_id"), "tool_meta.component_id")
                _fixed(a, tool.get("component_version"), "tool_meta 固定 component_version")
                if not isinstance(tool.get("common_config"), dict) or not tool["common_config"].get("input_json_schema"):
                    design_gaps.append("Tool 缺可见输入 schema: " + tool["name"])
        design.append(dict(_resource(a, path, body), kind="agent", target=target, navigation=navigation))
        sources.append(("agent.json", path, body))
    else:
        design_gaps.append("未提供固定 Agent 素材" if target["motif_type"] == "agent" else "Workflow 仅支持任务 metadata；固定 Graph 尚未提供")
    supplied = set()
    for ordinal, value in enumerate(getattr(args, "skill", None) or [], 1):
        a.require(getattr(args, "agent", None), "Skill 严格固定版本匹配需要 Agent skill_meta，不能猜 latest")
        path, body, response = _json(a, value)
        _object(a, response, "Skill"); _status(a, response, "Skill")
        components = response.get("components")
        a.require(isinstance(components, list) and bool(components), "Skill 不支持的响应形态：缺 components[]")
        sources.append(("skill-%04d.json" % ordinal, path, body))
        for position, component in enumerate(components):
            _object(a, component, "Skill.components[]")
            cid = _id(a, component.get("component_id"), "Skill.component_id")
            version = _object(a, component.get("version"), "Skill.version")
            number = _fixed(a, version.get("version"), "Skill.version.version")
            a.require(cid in expected_skills and expected_skills[cid] == number and cid not in supplied, "Skill component/version 不匹配或重复")
            supplied.add(cid)
            a.require(isinstance(version.get("content"), str), "Skill.version.content 必须为显式 JSON 字符串")
            content = _object(a, a.parse_json(version["content"]), "Skill.version.content")
            for field, expected in (("component_id", cid), ("version", number)):
                if field in content:
                    a.require(_id(a, content[field], "Skill.content." + field) == expected, "Skill content 身份/版本冲突")
            instruction = _text(a, content.get("instruction"), "Skill.instruction", True).encode("utf-8")
            raw, plan = _zip_plan(a, content.get("zip_base64", ""))
            if raw is None:
                design_gaps.append("Skill 仅取得入口 instruction，ZIP 包文件树缺证: " + cid)
            if not instruction:
                design_gaps.append("Skill 正文为空: " + cid)
            folder = "skills/skill-%04d" % (len(zip_plans) + 1)
            zip_plans.append((folder, instruction, raw, plan))
            design.append(dict(_resource(a, path, body), kind="skill", component_id=cid, version=number,
                               navigation=[{"kind": "skill", "locator": json.dumps(["/components/%d/version/content" % position, "/instruction"], ensure_ascii=False)}],
                               instruction={"path": str(out / folder / "instruction.txt"), "sha256": a.sha256(instruction)},
                               archive={"path": str(out / folder / "archive.zip"), "sha256": a.sha256(raw)} if raw is not None else None,
                               files=[{"path": str(out / folder / "extracted" / name), "sha256": a.sha256(content), "size_bytes": len(content)} for name, directory, content in plan if not directory]))
    for cid in expected_skills.keys() - supplied:
        design_gaps.append("未提供固定 Skill 正文: " + cid)
    source_paths = [path for _, path, _ in sources]
    a.require(all(out != p and out not in p.parents for p in source_paths), "来源不能放在 inventory 输出中")
    for _, path, body in sources:
        a.require(a.read_bytes(path) == body, "盘点期间来源变化: " + str(path))
    a.new_private_dir(out)
    source_index = []
    for name, path, body in sources:
        destination = out / "sources" / name
        a.write_bytes(destination, body)
        source_index.append(dict(_resource(a, path, body), copy=str(destination)))
    for path, value in derived:
        a.save_json(out / path, value)
    for case in cases:
        for descriptor in case["inputs"]:
            descriptor["sha256"] = a.sha256(a.read_bytes(Path(descriptor["path"])))
        if case["record"]:
            case["record"]["sha256"] = a.sha256(a.read_bytes(Path(case["record"]["path"])))
    for folder, instruction, raw, plan in zip_plans:
        a.new_private_dir(out / folder)
        a.write_bytes(out / folder / "instruction.txt", instruction)
        if raw is not None:
            a.write_bytes(out / folder / "archive.zip", raw)
            a.new_private_dir(out / folder / "extracted")
            for name, directory, body in plan:
                destination = out / folder / "extracted" / a.relative_resource(name, "ZIP member")
                if directory:
                    if not destination.exists():
                        a.private_dir(destination)
                else:
                    a.write_bytes(destination, body)
    a.save_json(out / "design-sources.json", {"schema_version": 1, "target": target, "complete": not design_gaps,
                                             "missing_fields": design_gaps, "sources": design})
    inventory = {"schema_version": 1, "task_id": task_id, "target": target, "task": task, "selection": selection,
                 "pagination": {"pages": pages, "totals": totals, "fetched_records": len(rows), "complete": not gaps, "missing_fields": gaps},
                 "scope_complete": not gaps and not any(c["missing_fields"] for c in cases),
                 "cases": cases, "sources": source_index, "design_sources": str(out / "design-sources.json")}
    a.save_json(out / "inventory.json", inventory)
    return {"inventory": str(out / "inventory.json"), "cases": len(cases), "scope_complete": inventory["scope_complete"], "design_complete": not design_gaps}


def _missing_packet(a, destination, target, session):
    a.new_private_dir(destination)
    index = {"schema_version": 1, "motif_type": target["motif_type"], "sources": {}, "history_complete": False,
             "messages": [], "files": {"tool_calls": "tool-calls.json"}, "missing_fields": ["未取得本例运行证据"],
             "note": "缺证占位索引，不是官方 history；空 known calls 不代表真实零调用。"}
    if target["motif_type"] == "workflow":
        index.update(graph_id=target["graph_id"], session_id=session, executions=[], tool_inventory_complete=False, ambiguous_executions=[])
    a.save_json(destination / "tool-calls.json", [])
    a.save_json(destination / "index.json", index)
    return destination / "index.json"


def _packet(a, path, target, session):
    path, _, index = _json(a, path)
    _object(a, index, "packet")
    a.require(index.get("motif_type", "agent") == target["motif_type"], "packet motif_type 不匹配")
    a.require(type(index.get("history_complete")) is bool and isinstance(index.get("messages"), list), "packet 缺 messages/history_complete")
    if target["motif_type"] == "workflow":
        a.require(index["messages"] == [] and index.get("graph_id") == target["graph_id"] and index.get("session_id") == session,
                  "Workflow packet 原生 target/session 不匹配")
    else:
        for message in index["messages"]:
            identity = _object(a, message.get("identity"), "packet message.identity")
            for key, expected in dict(target, session_id=session).items():
                if key in identity:
                    a.require(_id(a, identity[key], "packet identity." + key, True) == expected, "packet " + key + " 身份冲突")
    files = _object(a, index.get("files"), "packet.files")
    a.require(a.relative_resource(files.get("tool_calls"), "packet tool_calls") == Path("tool-calls.json"), "packet 工具文件必须为同级 tool-calls.json")
    _, _, calls = _json(a, path.parent / "tool-calls.json")
    a.require(isinstance(calls, list), "packet calls 必须为数组")
    for source in _object(a, index.get("sources"), "packet.sources").values():
        _object(a, source, "packet source")
        source_path = source.get("path")
        a.require(isinstance(source_path, str), "packet source.path 必须为物理绝对路径")
        a.require(a.sha256(a.read_bytes(a.physical_path(source_path))) == source.get("sha256"), "packet source hash 变化")
    # 复用既有原生身份校验，不把未知身份的索引项伪造为 report calls。
    identity_fields = ("session_id", "exec_cycle", "node_id") if target["motif_type"] == "workflow" else ("message_id", "tool_call_id")
    identified = []
    for call in calls:
        _object(a, call, "packet call")
        if all(call.get(key) is not None and call.get(key) != "" for key in identity_fields):
            identified.append({key: call[key] for key in identity_fields})
    if target["motif_type"] != "workflow" or session:
        a.verify_call_inventory({"packet_index": str(path), "identity": target,
                                 "tool_usage_review": {"inventory_complete": False, "calls": identified}}, str(path))
    else:
        a.require(not calls and index["history_complete"] is False, "缺 session 的 Workflow 必须为无调用缺证占位")
    return path, index, calls


def _frozen(a, run):
    result = a.verify_spec_command(SimpleNamespace(spec=str(run / "runtime/audit-spec.json"), snapshot=str(run / "runtime/snapshot.json")))
    _, _, snapshot = _json(a, run / "runtime/snapshot.json")
    a.require(snapshot.get("run_dir") == str(run), "snapshot.run_dir 与既有 RUN_DIR 不一致")
    _, _, spec = _json(a, run / "runtime/audit-spec.json")
    return spec, result["audit_spec_sha256"], snapshot


def _mkdir_missing(a, path):
    path = a.physical_path(path)
    if path.exists():
        a.require(path.is_dir(), "目标必须为目录: " + str(path))
    else:
        a.new_private_dir(path)


def init_run_command(args, api):
    a = _api(api)
    run = a.physical_path(args.run_dir)
    a.require(run.is_dir(), "init-run 只接受既有冻结 RUN_DIR")
    spec, digest, snapshot = _frozen(a, run)
    renderer = _renderer(a)
    inventory_path, inventory_body, inventory = _json(a, args.inventory)
    a.require(isinstance(inventory, dict) and type(inventory.get("schema_version")) is int and inventory["schema_version"] == 1 and inventory.get("target") == spec["target"], "inventory target 与冻结规范不一致")
    a.require(run not in inventory_path.parents and inventory_path.parent not in (run,) + tuple(run.parents), "inventory 私有来源目录必须与 RUN_DIR 分离")
    pagination = _object(a, inventory.get("pagination"), "inventory.pagination")
    a.require(type(inventory.get("scope_complete")) is bool and type(pagination.get("complete")) is bool and
              isinstance(pagination.get("missing_fields"), list), "inventory 缺明确范围/分页完整性字段")
    metadata_path, metadata_body, metadata = _json(a, args.metadata)
    legacy_completion = "execution" in renderer.verdict_axes({"schema_version": 4, "audit_spec": spec})
    names = {"title", "task_url", "generated_at", "scope_complete", "scope_note", "agent_purpose", "cli_context"}
    if legacy_completion:
        names.add("completion_criteria")
    a.require(isinstance(metadata, dict) and set(metadata) == names, "metadata 字段契约不匹配")
    a.require(type(metadata["scope_complete"]) is bool, "metadata.scope_complete 必须为 bool")
    _text(a, metadata["cli_context"], "metadata.cli_context")
    map_path, map_body, evidence_map = _json(a, args.evidence_map)
    a.require(isinstance(evidence_map, list), "evidence-map 必须为数组")
    cases = inventory.get("cases")
    a.require(isinstance(cases, list), "inventory.cases 必须为数组")
    keys = [c.get("case_key") for c in cases if isinstance(c, dict)]
    a.require(len(keys) == len(cases) == len(set(keys)), "inventory case_key 重复或未知结构")
    selected = inventory.get("selection", {})
    a.require(isinstance(selected, dict) and selected.get("task_id") == inventory.get("task_id") and
              [c.get("record_id") for c in cases] == selected.get("record_ids"), "inventory 选择身份/顺序冲突")
    mappings = {}
    for row in evidence_map:
        a.require(isinstance(row, dict) and set(row).issubset({"case_key", "history", "debug", "packet_index"}) and "case_key" in row,
                  "evidence-map 项字段不合法")
        key = row["case_key"]
        a.require(key in keys and key not in mappings, "evidence-map 未知/重复 case_key")
        a.require(isinstance(row.get("debug", []), list), "evidence-map.debug 必须为路径数组")
        a.require(not (row.get("history") and row.get("packet_index")), "history 与既有 packet_index 不能同时指定")
        if spec["target"]["motif_type"] == "workflow":
            a.require(row.get("packet_index") and not row.get("history") and not row.get("debug"), "Workflow 必须显式提供既有原生 packet_index")
        else:
            a.require(not row.get("packet_index"), "Agent 用显式 history 建立 packet-001，不接管外部 packet")
            a.require(row.get("history") or not row.get("debug"), "debug 不能脱离 history")
        mappings[key] = row
    destinations = [run / p for p in ("manifest.json", "acquisition.json", "baseline/design-summary.json", "synthesis.json")]
    destinations += [run / "briefs" / (key + ".json") for key in keys]
    for path in destinations:
        a.require(not a.physical_path(path).exists(), "初始化目标已存在，拒绝覆盖: " + str(path))
    acquisition_dir = a.physical_path(run / "acquisition/run-setup")
    a.require(not acquisition_dir.exists(), "已有 run-setup acquisition，拒绝混写")
    for folder in ("acquisition", "baseline", "briefs", "evidence"):
        directory = a.physical_path(run / folder)
        a.require(not directory.exists() or directory.is_dir(), "目标必须为目录: " + str(directory))
    manifest = {"schema_version": 4, **{k: metadata[k] for k in ("title", "task_url", "generated_at", "scope_complete", "scope_note")},
                "target": spec["target"], "audit_spec": spec, "audit_spec_sha256": digest,
                "audit_scope": {"profile": "motif_flow", "focus": spec["focus"], "exclusions": spec["exclusions"],
                                "agent_purpose": metadata["agent_purpose"]}, "cases": []}
    if legacy_completion:
        manifest["audit_scope"]["completion_criteria"] = metadata["completion_criteria"]
    buffers, plans, all_gaps, source_buffers = {}, [], list(pagination["missing_fields"]), {}
    if not pagination["complete"] and not all_gaps:
        all_gaps.append("inventory 分页未认领完整")
    for case in cases:
        key = case["case_key"]
        a.require(re.fullmatch(r"case-[0-9]{4,}", key) is not None, "inventory case_key 非安全稳定键")
        a.require(type(case.get("ordinal")) is int and case["ordinal"] == keys.index(key) + 1, "inventory ordinal/顺序冲突")
        session = _id(a, case.get("session_id"), "case.session_id", True)
        a.require(isinstance(case.get("missing_fields"), list) and isinstance(case.get("inputs"), list) and isinstance(case.get("cycles"), list), "inventory case 必须有 inputs/cycles/missing_fields 数组")
        gaps = list(case["missing_fields"])
        if not case.get("record"):
            gaps.append("未取得本例原始 record")
        if not any(d.get("kind") == "original" for d in case["inputs"]):
            gaps.append("未取得本例原始 input")
        if not case["cycles"]:
            gaps.append("未取得本例必要执行轮次")
        if not session:
            gaps.append("缺少本例 session_id")
        base = run / "evidence" / key
        a.require(not a.physical_path(base).exists(), "已有 case evidence 目录，拒绝混写")
        inputs = []
        for descriptor in ([case["record"]] if case.get("record") else []) + case.get("inputs", []):
            path, body, _ = _json(a, descriptor["path"])
            a.require(inventory_path.parent / "cases" / key == path.parent and a.sha256(body) == descriptor.get("sha256"), "inventory case 来源/hash 不匹配")
            destination = base / path.name
            a.require(destination not in buffers, "本例输入文件目标重复")
            buffers[destination] = body
            source_buffers[path] = body
            if path.name != "record.json":
                inputs.append(str(destination))
        row = mappings.get(key, {})
        history, debug, packet, index = None, [], base / "packet-001/index.json", None
        for field, values in (("history", [row["history"]] if row.get("history") else []), ("debug", row.get("debug", []))):
            for ordinal, value in enumerate(values, 1):
                path, body, document = _json(a, value)
                _object(a, document, "evidence " + field)
                source_buffers[path] = body
                # 只核对官方结构上下文/明确消息身份，不递归扫描业务 input/output。
                contexts = [document]
                if isinstance(document.get("data"), dict):
                    contexts.append(document["data"])
                if field == "history":
                    for context in list(contexts):
                        if isinstance(context.get("messages"), list):
                            contexts.extend(m for m in context["messages"] if isinstance(m, dict))
                for context in list(contexts):
                    if isinstance(context.get("debug"), dict):
                        contexts.append(context["debug"])
                for context in contexts:
                    for identity_key, expected in dict(spec["target"], session_id=session).items():
                        if identity_key in context:
                            a.require(_id(a, context[identity_key], "history." + identity_key, True) == expected, "evidence " + identity_key + " 身份冲突")
                destination = base / ("history.json" if field == "history" else "debug-%04d.json" % ordinal)
                buffers[destination] = body
                if field == "history":
                    history = destination
                else:
                    debug.append(str(destination))
        if row.get("packet_index"):
            packet, index, _ = _packet(a, row["packet_index"], spec["target"], session)
        if not history and not index:
            gaps.append("未提供 history/packet，仅保留缺证占位")
        if index and (not index["history_complete"] or not index.get("tool_inventory_complete", True)):
            gaps.append("packet 证据/工具库存未完整")
        all_gaps.extend(key + ": " + gap for gap in gaps)
        manifest["cases"].append({"case_key": key, "ordinal": case["ordinal"], "title": "案例 %d" % case["ordinal"], "session_id": session,
                                  "message_ids": [], "required_check_ids": [c["id"] for c in spec["checks"]]})
        plans.append((case, history, debug, inputs, packet, index, gaps))
    renderer.validate_manifest(manifest)
    a.require(not metadata["scope_complete"] or inventory.get("scope_complete") is True and not all_gaps, "scope_complete=true 与取证/分页缺口矛盾；请显式使用 false")
    design_path, design_body, design = _json(a, inventory["design_sources"])
    a.require(design_path == inventory_path.parent / "design-sources.json" and design.get("target") == spec["target"], "design-sources target/path 不匹配")
    frozen_sources = {item["source"]: item["sha256"] for item in snapshot["design_source_rewrites"]}
    for descriptor in design.get("sources", []):
        a.require(frozen_sources.get(descriptor.get("source")) == descriptor.get("sha256"), "设计导航来源未纳入冻结规范或 hash 不一致")
    for source in inventory.get("sources", []):
        copy_path = a.physical_path(source["copy"])
        a.require(copy_path.parent == inventory_path.parent / "sources" and a.sha256(a.read_bytes(copy_path)) == source["sha256"], "inventory 原字节副本 hash/path 变化")
    for path, body in {inventory_path: inventory_body, metadata_path: metadata_body, map_path: map_body, design_path: design_body, **source_buffers}.items():
        a.require(a.read_bytes(path) == body, "初始化期间来源字节变化: " + str(path))
    # 前置契约检查全部完成后才创建缺失目录；已有共享目录权限和内容保持不变。
    for folder in ("acquisition", "baseline", "briefs", "evidence"):
        _mkdir_missing(a, run / folder)
    a.new_private_dir(acquisition_dir)
    for name, body in (("inventory.json", inventory_body), ("metadata.json", metadata_body), ("evidence-map.json", map_body)):
        a.write_bytes(acquisition_dir / name, body)
    for destination, body in buffers.items():
        a.write_bytes(destination, body)
    briefs = []
    for case, history, debug, inputs, packet, index, gaps in plans:
        key = case["case_key"]
        if history:
            result = a.packet_command(SimpleNamespace(history=str(history), debug=debug, input=inputs, out=str(packet.parent)))
            packet, index, _ = _packet(a, result["index"], spec["target"], case["session_id"])
            if not index["history_complete"]:
                gaps.append("history packet 必要字段/分页未完整")
        elif index is None:
            packet = _missing_packet(a, packet.parent, spec["target"], case["session_id"])
            _, index, _ = _packet(a, packet, spec["target"], case["session_id"])
        member = next(c for c in manifest["cases"] if c["case_key"] == key)
        if spec["target"]["motif_type"] == "agent":
            member["message_ids"] = list(dict.fromkeys(m["message_id"] for m in index["messages"] if isinstance(m.get("message_id"), str) and m["message_id"]))
        brief = {"schema_version": 1, "case_key": key, "ordinal": case["ordinal"], "task_id": inventory["task_id"], "target": spec["target"],
                 "audit_spec_sha256": digest, "task_url": metadata["task_url"], "captured_at": selected["captured_at"], "cli_context": metadata["cli_context"],
                 "record_id": case["record_id"], "data_id": case["data_id"], "session_id": case["session_id"], "cycles": case["cycles"],
                 "inputs": inputs, "history": str(history) if history else None, "debug": debug, "packet_index": str(packet), "missing_fields": gaps}
        briefs.append(brief)
    final_gaps = all_gaps + [b["case_key"] + ": " + g for b in briefs for g in b["missing_fields"]]
    a.require(not manifest["scope_complete"] or not final_gaps, "packet 发现证据缺口，不能认领 scope_complete=true；保留已生成证据，未写 manifest")
    renderer.validate_manifest(manifest)
    rewrites = {item["source"]: item["frozen_source"] for item in snapshot["design_source_rewrites"]}
    design_navigation = [dict(item, source=rewrites[item["source"]]) for item in design.get("sources", [])]
    navigation = {"schema_version": 1, "target": spec["target"], "complete": design.get("complete") is True,
                  "sources": [{"source": s["source"], "sha256": s["sha256"]} for s in spec["design_sources"]],
                  "source_rewrites": snapshot["design_source_rewrites"], "navigation": design_navigation,
                  "missing_fields": design.get("missing_fields", []), "note": "仅固定原文 path/hash/locator 导航，无业务结论。"}
    a.save_json(run / "baseline/design-summary.json", navigation)
    for brief in briefs:
        a.save_json(run / "briefs" / (brief["case_key"] + ".json"), brief)
    a.save_json(run / "acquisition.json", {"schema_version": 1, "task_id": inventory["task_id"], "target": spec["target"],
                                          "captured_at": selected["captured_at"], "cli_context": metadata["cli_context"], "selection": selected,
                                          "pagination": inventory["pagination"], "scope_complete": manifest["scope_complete"], "scope_note": metadata["scope_note"],
                                          "missing_fields": list(dict.fromkeys(final_gaps)), "sources": inventory["sources"]})
    a.save_json(run / "synthesis.json", {"summary": "尚未审计，等待各例独立审计完成后归并。", "issues": []})
    a.save_json(run / "manifest.json", manifest)
    return {"manifest": str(run / "manifest.json"), "cases": len(cases), "scope_complete": manifest["scope_complete"]}


def worker_command(args, api):
    a = _api(api)
    manifest_path, _, manifest = _json(a, args.manifest)
    run = manifest_path.parent
    a.require(manifest_path.name == "manifest.json", "worker 必须使用 RUN_DIR/manifest.json")
    spec, digest, _ = _frozen(a, run)
    renderer = _renderer(a)
    renderer.validate_manifest(manifest)
    a.require(manifest["schema_version"] == 4 and manifest["target"] == spec["target"] and manifest["audit_spec_sha256"] == digest and manifest["audit_spec"] == spec,
              "manifest target/spec 与冻结规范不一致")
    matches = [c for c in manifest["cases"] if c["case_key"] == args.case_key]
    a.require(len(matches) == 1, "未知 case_key: " + str(args.case_key))
    case = matches[0]
    brief_path, _, brief = _json(a, run / "briefs" / (case["case_key"] + ".json"))
    a.require(brief.get("case_key") == case["case_key"] and brief.get("ordinal") == case["ordinal"] and brief.get("target") == manifest["target"] and
              brief.get("audit_spec_sha256") == digest and brief.get("session_id") == case["session_id"], "本例 brief 身份/spec 不匹配")
    packet, index, known = _packet(a, brief["packet_index"], manifest["target"], case["session_id"])
    workflow = manifest["target"]["motif_type"] == "workflow"
    if not workflow:
        actual = [m["message_id"] for m in index["messages"] if isinstance(m.get("message_id"), str) and m["message_id"]]
        a.require(set(case["message_ids"]).issubset(actual), "packet 未覆盖 manifest 必要消息")
    calls = []
    for call in known:
        _object(a, call, "packet call")
        fields = ("session_id", "exec_cycle", "node_id") if workflow else ("message_id", "tool_call_id")
        if any(call.get(k) is None or call.get(k) == "" for k in fields):
            continue  # 未识别调用仍在 packet 缺口中；不造复合身份。
        if workflow:
            a.require(type(call["exec_cycle"]) is int and call["exec_cycle"] >= 0, "Workflow exec_cycle 必须为非负整数")
        item = {k: call[k] for k in fields}
        name = call.get("tool_name")
        if not workflow:
            variants = call.get("fields", {}).get("name", [])
            a.require(isinstance(variants, list) and len(variants) == 1 and isinstance(variants[0], dict), "Agent 调用名称缺失/冲突，不能伪造工具名")
            name = variants[0].get("value")
        item.update(tool_name=_text(a, name, "真实调用 tool_name"), status="unknown", outcome="unknown", reason=WAITING, evidence_refs=[])
        calls.append(item)
    report = {"schema_version": 4, "case_key": case["case_key"], "title": case["title"], "summary": "未审计骨架，等待独立审计；不是评测结果。",
              "identity": dict(manifest["target"]), "context": {"input_summary": WAITING, "output_summary": WAITING, "annotations_summary": WAITING},
              "verdict": {key: "unknown" for key in renderer.verdict_axes(manifest)}, "coverage": {"baseline": "partial", "trace": "partial", "thinking": "partial"},
              "checks": [{"id": c["id"], "requirement": c["standard"], "expected": c["standard"], "observed": WAITING, "status": "unknown", "evidence_refs": []} for c in spec["checks"]],
              "dimensions": [{"id": d["id"], "status": "unknown", "reason": WAITING, "value": None, "evidence_refs": [],
                              **({"objects": []} if d.get("unit") in ("delivery", "artifact", "object") else {})}
                             for d in spec["dimensions"]],
              "timeline": [], "findings": [], "metrics": {k: None for k in renderer.METRICS}, "token_usage": renderer.empty_token_usage(), "tool_usage_review": {"inventory_complete": False, "calls": calls},
              "limitations": ["未审计：此文件仅为结构骨架，所有结论未知，不得作为已完成报告或直接放入 reports。", "空已知调用不代表真实零调用，全部必要消息和输入仍须独立读取。"],
              "evidence_index": [], "audit_spec_sha256": digest, "packet_index": str(packet)}
    unidentified = len(known) - len(calls)
    if unidentified:
        report["limitations"].append("packet 中另有 %d 项调用缺可识别原生复合身份，仍须读取原索引；骨架未伪造身份。" % unidentified)
    report["limitations"].extend(str(gap) for gap in brief.get("missing_fields", []))
    renderer.validate_case(report, manifest)
    # 已知调用集合/顺序及必要原生身份交给现有共享校验器，不复制 validator。
    if workflow and not case["session_id"] and not known:
        a.require(index["history_complete"] is False, "缺 session 的 Workflow 不能认领完整")
    else:
        a.verify_call_inventory(report, str(packet))
    out = a.physical_path(args.out_dir)
    a.require(not out.exists() and out != run and run / "reports" not in (out,) + tuple(out.parents), "worker 输出必须为新私有目录，不能把骨架写入 reports")
    frozen = run / "runtime/skill"
    doc = a.read_bytes(frozen / "references/run-setup.md").decode("utf-8")
    match = re.search(r"<!-- worker-pointer-template:start -->\n```text\n(.*?)\n```\n<!-- worker-pointer-template:end -->", doc, re.S)
    a.require(match is not None, "冻结 run-setup.md 缺单一 worker 指针模板")
    task = match.group(1).format(case_key=case["case_key"], ordinal=case["ordinal"], target=json.dumps(manifest["target"], ensure_ascii=False),
                                 spec=run / "runtime/audit-spec.json", spec_hash=digest, snapshot=run / "runtime/snapshot.json",
                                 skill=frozen / "SKILL.md", dispatch=frozen / "references/dispatch.md", manifest=manifest_path, brief=brief_path,
                                 packet=packet, skeleton=out / "report-skeleton.json", output=run / "reports" / (case["case_key"] + ".json"),
                                 html=run / "review-pages/cases" / (case["case_key"] + ".html"))
    for folder in (run / "reports", run / "review-pages", run / "review-pages/cases"):
        _mkdir_missing(a, folder)
    a.new_private_dir(out)
    a.write_bytes(out / "task.txt", (task + "\n").encode("utf-8"))
    a.save_json(out / "report-skeleton.json", report)
    return {"task": str(out / "task.txt"), "skeleton": str(out / "report-skeleton.json"), "report": str(run / "reports" / (case["case_key"] + ".json")), "known_calls": len(calls)}

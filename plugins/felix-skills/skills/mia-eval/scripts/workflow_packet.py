#!/usr/bin/env python3
"""从既有官方 Workflow JSON 制作私有证据包；不查询平台、不运行模型。"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import sys


class PacketError(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise PacketError(message)


def no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "JSON 字段重复：" + key)
        result[key] = value
    return result


def parse_json(text):
    def invalid(value):
        raise PacketError("JSON 含非有限数字：" + value)
    return json.loads(text, object_pairs_hook=no_duplicates, parse_constant=invalid)


def safe_path(value):
    path = Path(value).absolute()
    require(".." not in path.parts, "路径不能含 ..")
    require(not any(part.is_symlink() for part in (path,) + tuple(path.parents)), "路径不能含符号链接")
    return path


def identifier(value, name):
    require((isinstance(value, str) and bool(value.strip())) or (type(value) is int and value >= 0), name + " 缺失或不合法")
    return str(value)


def pointer_value(value, pointer):
    require(isinstance(pointer, str) and (pointer == "" or pointer.startswith("/")), "locator 必须为 RFC6901 Pointer")
    if pointer == "":
        return value
    for raw in pointer[1:].split("/"):
        require(re.search(r"~(?![01])", raw) is None, "Pointer 转义不合法")
        token = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(value, dict):
            require(token in value, "Pointer 字段不存在：" + token)
            value = value[token]
        elif isinstance(value, list):
            require(re.fullmatch(r"0|[1-9][0-9]*", token) is not None, "Pointer 数组索引不合法")
            require(int(token) < len(value), "Pointer 数组索引越界")
            value = value[int(token)]
        else:
            raise PacketError("Pointer 不能穿过非容器值")
    return value


def resolve_locator(value, locator):
    if locator.startswith("["):
        pointers = parse_json(locator)
        require(isinstance(pointers, list) and bool(pointers) and all(isinstance(p, str) for p in pointers), "嵌套 locator 必须为 Pointer 字符串数组")
    else:
        pointers = [locator]
    current = value
    for index, pointer in enumerate(pointers):
        if index:
            require(isinstance(current, str), "Pointer 链中间值必须是 JSON 字符串")
            current = parse_json(current)
        current = pointer_value(current, pointer)
    return current, pointers


def extend_locator(pointers, suffix):
    result = pointers[:-1] + [pointers[-1] + suffix]
    return result[0] if len(result) == 1 else json.dumps(result, ensure_ascii=False, separators=(",", ":"))


def load_source(path):
    path = safe_path(path)
    raw = path.read_bytes()
    value = parse_json(raw.decode("utf-8"))
    require(isinstance(value, (dict, list)), "官方 JSON 根必须为 object 或 array")
    return path, raw, value


def read_tool_map(path):
    if path is None:
        return None, None
    source, raw, rows = load_source(path)
    require(isinstance(rows, list), "tool-map 必须为 [{node_id,tool_name}] 数组")
    result = {}
    for row in rows:
        require(isinstance(row, dict) and set(row) == {"node_id", "tool_name"}, "tool-map 项字段必须为 node_id/tool_name")
        node_id = identifier(row["node_id"], "tool-map node_id")
        require(node_id not in result, "tool-map node_id 重复")
        require(isinstance(row["tool_name"], str) and bool(row["tool_name"].strip()), "tool-map tool_name 不能为空")
        result[node_id] = row["tool_name"]
    return result, {"path": str(source), "sha256": hashlib.sha256(raw).hexdigest(), "root_type": "array", "root_locator": ""}


def build_packet(source, cycles_pointer, graph_id, session_id, out, tool_map=None,
                 complete=False, internal_calls_unavailable=False):
    require(type(complete) is bool and type(internal_calls_unavailable) is bool, "完整性开关必须为 bool")
    graph_id = identifier(graph_id, "graph_id")
    session_id = identifier(session_id, "session_id")
    source_path, raw, value = load_source(source)
    out = safe_path(out)
    require(not out.exists(), "输出目录已存在，不能覆盖证据包")
    mapped_tools, map_source = read_tool_map(tool_map)
    selected, pointers = resolve_locator(value, cycles_pointer)
    if isinstance(selected, dict):
        cycles = [(selected, "")]
    else:
        require(isinstance(selected, list), "cycles-pointer 必须指向轮次对象或数组")
        cycles = [(cycle, "/" + str(i)) for i, cycle in enumerate(selected)]

    sources = {"workflow-source": {"path": str(source_path), "sha256": hashlib.sha256(raw).hexdigest(),
                                    "root_type": "object" if isinstance(value, dict) else "array", "root_locator": ""}}
    if map_source is not None:
        sources["workflow-tool-map"] = map_source
    issues, nodes, cycle_rows = [], [], []

    def issue(message, locator):
        issues.append({"reason": message, "source": "workflow-source", "locator": locator})

    # 核对定位链经过的封装对象、轮次和节点上的显式身份，不递归搜索业务 input/output。
    def matching_context(data, base):
        valid = True
        if not isinstance(data, dict):
            return valid
        for key, expected in (("graph_id", graph_id), ("session_id", session_id)):
            if key not in data:
                continue
            try:
                actual = identifier(data[key], key)
            except PacketError:
                actual = None
            if actual != expected:
                valid = False
                issue(key + " 与明确查询上下文不一致", extend_locator(base, "/" + key))
        return valid

    context_valid = matching_context(value, [""])
    cursor, prefix = value, []
    for chain_index, pointer in enumerate(pointers):
        if chain_index:
            cursor = parse_json(cursor)
            context_valid = matching_context(cursor, prefix + [""]) and context_valid
        path_prefix = ""
        for token in pointer[1:].split("/") if pointer else []:
            path_prefix += "/" + token
            cursor = pointer_value(cursor, "/" + token)
            context_valid = matching_context(cursor, prefix + [path_prefix]) and context_valid
        prefix.append(pointer)

    if not cycles:
        issue("未取得任何必要执行轮次，不能确认完整", extend_locator(pointers, ""))
    cycle_keys = []
    for cycle, suffix in cycles:
        cycle_locator = extend_locator(pointers, suffix)
        if not isinstance(cycle, dict):
            issue("轮次不是对象，保留原始证据但不能确认完整", cycle_locator)
            continue
        exec_cycle = cycle.get("exec_cycle")
        cycle_valid = type(exec_cycle) is int and exec_cycle >= 0
        if cycle_valid:
            cycle_keys.append(exec_cycle)
        else:
            issue("exec_cycle 缺失或不是非负整数，不能构造真实复合定位", cycle_locator)
        cycle_base = parse_json(cycle_locator) if cycle_locator.startswith("[") else [cycle_locator]
        cycle_context_valid = matching_context(cycle, cycle_base) and context_valid
        missing = [key for key in ("input", "output", "status", "debug_info") if key not in cycle or cycle[key] is None]
        if missing:
            issue("轮次缺字段：" + ",".join(missing), cycle_locator)
        cycle_rows.append({"exec_cycle": exec_cycle if cycle_valid else None, "source": "workflow-source",
                           "locator": cycle_locator, "missing_fields": missing, "data": cycle})
        debug = cycle.get("debug_info")
        if not isinstance(debug, list):
            issue("debug_info 缺失或不是节点数组", cycle_locator)
            continue
        if not debug:
            issue("debug_info 为空，无法确认该轮节点执行覆盖", cycle_locator)
        for position, node in enumerate(debug):
            node_locator = extend_locator(pointers, suffix + "/debug_info/" + str(position))
            if not isinstance(node, dict):
                issue("节点 debug 不是对象", node_locator)
                continue
            try:
                node_id = identifier(node.get("node_id"), "node_id")
            except PacketError:
                node_id = None
                issue("node_id 缺失，不能构造真实复合定位", node_locator)
            node_base = parse_json(node_locator) if node_locator.startswith("[") else [node_locator]
            node_context_valid = matching_context(node, node_base) and cycle_context_valid
            if "exec_cycle" in node and (type(node["exec_cycle"]) is not int or node["exec_cycle"] != exec_cycle):
                node_context_valid = False
                issue("节点 exec_cycle 与所属轮次不一致", extend_locator(node_base, "/exec_cycle"))
            node_missing = [key for key in ("input", "output", "status") if key not in node or node[key] is None]
            if node_id is None:
                node_missing.append("node_id")
            if not cycle_valid:
                node_missing.append("exec_cycle")
            if not node_context_valid:
                node_missing.append("context_identity")
            if node_missing:
                issue("节点缺字段：" + ",".join(node_missing), node_locator)
            nodes.append({"session_id": session_id, "exec_cycle": exec_cycle if cycle_valid else None,
                          "node_id": node_id, "missing_fields": node_missing, "source": "workflow-source",
                          "locator": node_locator, "data": node})

    duplicated_cycles = {key for key, count in Counter(cycle_keys).items() if count > 1}
    if duplicated_cycles:
        issue("同一 session 的 exec_cycle 重复，不能认领唯一执行轮次", extend_locator(pointers, ""))
    keys = [(row["session_id"], row["exec_cycle"], row["node_id"]) for row in nodes]
    duplicated_keys = {key for key, count in Counter(keys).items() if count > 1}
    ambiguous = [row for row in nodes if (row["session_id"], row["exec_cycle"], row["node_id"]) in duplicated_keys
                 or row["exec_cycle"] in duplicated_cycles]
    if ambiguous:
        issue("同轮节点重复，native 复合键存在歧义；原节点及 locator 全部保留，不去重或伪造 ID", ambiguous[0]["locator"])
    executions, calls = [], []
    for row in nodes:
        key = (row["session_id"], row["exec_cycle"], row["node_id"])
        if key in duplicated_keys or row["exec_cycle"] in duplicated_cycles or row["node_id"] is None or row["exec_cycle"] is None or "context_identity" in row["missing_fields"]:
            continue
        executions.append({key: row[key] for key in ("session_id", "exec_cycle", "node_id", "missing_fields")})
        if mapped_tools is None or row["node_id"] not in mapped_tools:
            continue
        call = {key: row[key] for key in ("session_id", "exec_cycle", "node_id", "missing_fields", "source", "locator")}
        call["tool_name"] = mapped_tools[row["node_id"]]
        suffixes = {"input": "input_locator", "output": "output_locator", "error": "error_locator"}
        for field, locator_field in suffixes.items():
            if field in row["data"]:
                base = parse_json(row["locator"]) if row["locator"].startswith("[") else [row["locator"]]
                call[locator_field] = extend_locator(base, "/" + field)
            else:
                call[locator_field] = None
        calls.append(call)

    history_complete = complete and not issues
    limitations = []
    if not complete:
        limitations.append("未确认分页与全部必要轮次已取得，history_complete=false。")
    if issues:
        limitations.append("轮次或节点身份/字段存在缺口，历史与工具库存均不能认领完整。")
    if mapped_tools is None:
        limitations.append("未提供结合固定 Graph 确认的 tool-map，已知工具 calls 为空，不能认领零调用或完整库存。")
    if internal_calls_unavailable:
        limitations.append("LLM 内部工具 trace 尚不可读，tool-map 不能覆盖隐藏内部调用，工具库存不完整。")
    tool_complete = history_complete and mapped_tools is not None and not internal_calls_unavailable
    index = {"schema_version": 1, "motif_type": "workflow", "graph_id": graph_id, "session_id": session_id,
             "history_complete": history_complete, "messages": [], "executions": executions,
             "tool_inventory_complete": tool_complete, "sources": sources,
             "files": {"tool_calls": "tool-calls.json", "nodes": "nodes.json", "cycles": "cycles.json"},
             "issues": issues, "limitations": limitations,
             "ambiguous_executions": [{key: row[key] for key in ("session_id", "exec_cycle", "node_id", "source", "locator")}
                                      for row in ambiguous]}
    # 写出前核对读取到的原字节，避免读取/冻结间来源悄悄改变。
    require(source_path.read_bytes() == raw, "原始 Workflow 来源在准备期间变化")
    if map_source:
        require(hashlib.sha256(Path(map_source["path"]).read_bytes()).hexdigest() == map_source["sha256"], "tool-map 在准备期间变化")
    safe_path(out)
    out.mkdir(parents=True, mode=0o700)
    out.chmod(0o700)
    for name, payload in (("index.json", index), ("tool-calls.json", calls), ("nodes.json", nodes), ("cycles.json", cycle_rows)):
        path = out / name
        with path.open("x", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        path.chmod(0o600)
    return index


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True)
    parser.add_argument("--cycles-pointer", required=True)
    parser.add_argument("--graph-id", required=True)
    parser.add_argument("--session-id", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--tool-map", help="结合固定 Graph 确认已覆盖真实工具节点及内部工具的映射；空数组可确认无工具")
    parser.add_argument("--complete", action="store_true", help="确认分页与全部必要轮次已取得")
    parser.add_argument("--internal-calls-unavailable", action="store_true", help="已知或无法确认 LLM 内部工具 trace 覆盖时，明确保留库存不完整")
    args = parser.parse_args(argv)
    try:
        index = build_packet(args.source, args.cycles_pointer, args.graph_id, args.session_id, args.out,
                             args.tool_map, args.complete, args.internal_calls_unavailable)
        print(json.dumps({"index": str(safe_path(args.out) / "index.json"),
                          "history_complete": index["history_complete"],
                          "tool_inventory_complete": index["tool_inventory_complete"],
                          "issues": len(index["issues"])}, ensure_ascii=False))
        return 0
    except (PacketError, OSError, ValueError, TypeError) as exc:
        print("Workflow 证据包准备失败：" + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

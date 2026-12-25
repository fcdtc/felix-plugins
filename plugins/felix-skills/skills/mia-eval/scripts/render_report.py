#!/usr/bin/env python3
"""确定性、离线、仅标准库的评测报告渲染器（Python 3.9+）。"""
import argparse
import copy
import html
import hashlib
import importlib.util
import ipaddress
import json
import math
import re
import sys
import tempfile
from collections import Counter
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
SLOT = re.compile(r"\{\{([A-Z][A-Z0-9_]*)\}\}")
METRICS = ("latency_ms", "model_calls", "tool_calls", "tool_failures", "business_errors", "retries", "prompt_tokens", "completion_tokens")
LABELS = {"pass": "顺畅通过", "fail": "失败", "recovered": "恢复/挣扎", "insufficient": "证据不足"}
CHECK_LABELS = {"identity": "执行版本和对象", "design": "设计要求", "tool_usage": "工具使用案例检查", "execution": "任务是否处理完", "completion_gate": "是否提前结束", "smoothness": "是否需要返工"}
CALL_STATUS_LABELS = {"pass": "正确", "fail": "错误", "unknown": "无法判断"}
CURRENT_LABELS = {"pass": "通过", "fail": "失败", "insufficient": "证据不足"}
DEFAULT_CHECKS = {"identity", "design", "tool_usage"}
OUTCOME_STATUS = {"success": "pass", "no_error": "pass", "input_rejected": "fail", "non_input_error": "pass", "unknown": "unknown"}
DIMENSION_STATUS_LABELS = {"pass": "通过", "fail": "失败", "unknown": "无法判断", "not_applicable": "不适用", "measured": "已测量"}


def current(value):
    return value["schema_version"] == 4


def classification_labels(value):
    return CURRENT_LABELS if current(value) else LABELS


@lru_cache(maxsize=1)
def spec_module():
    source = Path(__file__).resolve().with_name("audit_spec.py")
    spec = importlib.util.spec_from_file_location("mia_eval_audit_spec", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@lru_cache(maxsize=1)
def grouped_module():
    source = Path(__file__).resolve().with_name("grouped_dimensions.py")
    spec = importlib.util.spec_from_file_location("mia_eval_grouped", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def validate_audit_spec(value):
    module = spec_module()
    try:
        return module.validate_spec(value)
    except module.SpecError as exc:
        raise ContractError("统一规范不合法：" + str(exc)) from exc


def audit_spec_hash(value):
    return spec_module().spec_hash(value)


def digest(value, where):
    require(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None, where + " 必须为 SHA-256")


class ContractError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise ContractError(message)


def fields(value, names, where, optional=""):
    require(isinstance(value, dict), where + " 必须是对象")
    required = set(names.split())
    require(required <= set(value) <= required | set(optional.split()),
            where + " 字段不匹配；必需 " + names + ("；可选 " + optional if optional else ""))


def empty_token_usage(reason="缺少主 Agent Token 用量证据；不从旧 metrics 推断统计范围"):
    """返回独立的未知值对象；历史 schema 不自动补字段。"""
    return {
        "cumulative": {"status": "unknown", "total_tokens": None, "prompt_tokens": None,
                       "completion_tokens": None, "reason": reason, "evidence_refs": []},
        "context": {"status": "unknown", "tokens": None, "method": "", "model": "",
                    "tokenizer": "", "reason": reason, "evidence_refs": []},
    }


def validate_token_usage(value, refs):
    fields(value, "cumulative context", "token_usage")
    cumulative, context = value["cumulative"], value["context"]
    fields(cumulative, "status total_tokens prompt_tokens completion_tokens reason evidence_refs", "token_usage.cumulative")
    fields(context, "status tokens method model tokenizer reason evidence_refs", "token_usage.context")
    for key, item, known_status, numeric in (
        ("cumulative", cumulative, "measured", ("total_tokens", "prompt_tokens", "completion_tokens")),
        ("context", context, "estimated", ("tokens",)),
    ):
        where = "token_usage." + key
        enum(item["status"], known_status + " unknown", where + ".status")
        text(item["reason"], where + ".reason")
        known = item["status"] == known_status
        refs(item, where, known)
        for name in numeric:
            if known:
                number(item[name], where + "." + name, integer=True, nullable=False)
            else:
                require(item[name] is None, where + "." + name + " 未知时必须为 null")
    if cumulative["status"] == "measured":
        require(cumulative["total_tokens"] == cumulative["prompt_tokens"] + cumulative["completion_tokens"],
                "token_usage.cumulative.total_tokens 必须等于 prompt_tokens + completion_tokens")
    for name in ("method", "model", "tokenizer"):
        text(context[name], "token_usage.context." + name, empty=context["status"] == "unknown")
    if context["status"] == "estimated":
        require(context["method"] == "local_tokenizer", "token_usage.context.method 必须为 local_tokenizer")


def text(value, where, empty=False):
    require(isinstance(value, str) and (empty or bool(value.strip())), where + " 必须是字符串" + ("" if empty else "且非空"))
    require(not any(ord(c) < 32 and c not in "\n\r\t" for c in value), where + " 含控制字符")


def texts(value, where):
    require(isinstance(value, list), where + " 必须是字符串数组")
    for item in value:
        text(item, where)


def unique(values, where):
    require(len(values) == len(set(values)), where + " 重复")


def enum(value, choices, where):
    require(isinstance(value, str) and value in choices.split(), where + " 不合法")


def number(value, where, integer=False, nullable=True):
    if value is None and nullable:
        return
    require(type(value) in ((int,) if integer else (int, float)), where + " 必须是非负有限数值；不能用 bool")
    require(value >= 0 and (type(value) is int or math.isfinite(value)), where + " 必须是非负有限数值")


def schema(value):
    require(isinstance(value, dict), "报告/manifest 必须是对象")
    require(type(value.get("schema_version")) is int and value["schema_version"] in (1, 2, 3, 4), "schema_version 必须为整数 1、2、3 或 4")


def agent_flow(manifest):
    return manifest["schema_version"] in (2, 3, 4)


def required_checks(manifest):
    if current(manifest):
        registered = {check["id"] for check in manifest["audit_spec"]["checks"]}
        return DEFAULT_CHECKS | (registered & {"execution"})
    base = {"identity", "design", "execution", "smoothness"}
    return base | {"tool_usage", "completion_gate"} if agent_flow(manifest) else base


def verdict_axes(manifest):
    """新规范只保留 design；旧冻结规范按原注册项兼容，不改历史判定。"""
    if current(manifest) and "execution" not in {c["id"] for c in manifest["audit_spec"]["checks"]}:
        return ("design",)
    return ("design", "execution")


def scoped_findings(manifest, report):
    return [f for f in report["findings"] if not agent_flow(manifest) or f["scope"] == ("motif_flow" if current(manifest) else "agent_flow")]


def identity(value, where, version=3):
    fields(value, "motif_type motif_id agent_id graph_id version" if version == 4 else "motif_id agent_id version", where)
    for key in value:
        text(value[key], where + "." + key, empty=(where == "identity" or version == 4 and key in ("agent_id", "graph_id")))
    if version == 4 and where == "target":
        enum(value["motif_type"], "agent workflow", "target.motif_type")
        active = "agent_id" if value["motif_type"] == "agent" else "graph_id"
        inactive = "graph_id" if active == "agent_id" else "agent_id"
        require(bool(value[active]) and value[inactive] == "", "target 必须精确定位对应 Agent 或 Workflow")


def safe_url(value):
    text(value, "task_url", empty=True)
    if not value:
        return
    require(not any(c.isspace() or ord(c) < 32 for c in value) and "\\" not in value, "task_url 不合法")
    try:
        parsed = urlsplit(value)
        port = parsed.port
        require(parsed.scheme == "https" and bool(parsed.hostname) and parsed.username is None and parsed.password is None, "task_url 仅允许有效 https URL，不能包含凭据")
        require(port is None or 0 < port < 65536, "task_url 端口不合法")
        host = parsed.hostname
        if ":" in host:
            ipaddress.IPv6Address(host)
        else:
            host = host.rstrip(".")
            require(len(host) <= 253 and all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label) for label in host.split(".")), "task_url 主机不合法")
    except ValueError as exc:
        raise ContractError("task_url 不合法") from exc


def validate_manifest(value):
    schema(value)
    names = "schema_version title task_url generated_at scope_complete scope_note target cases"
    fields(value, names + (" audit_scope" if agent_flow(value) else "") + (" audit_spec audit_spec_sha256" if current(value) else ""), "manifest")
    if current(value):
        validate_audit_spec(value["audit_spec"])
        digest(value["audit_spec_sha256"], "manifest.audit_spec_sha256")
        require(audit_spec_hash(value["audit_spec"]) == value["audit_spec_sha256"], "manifest 统一规范哈希不一致")
        require(value["target"] == value["audit_spec"]["target"], "manifest.target 与统一规范不一致")
    if agent_flow(value):
        scope = value["audit_scope"]
        legacy_completion = "execution" in verdict_axes(value)
        fields(scope, "profile focus agent_purpose exclusions" + (" completion_criteria" if legacy_completion else ""), "audit_scope")
        enum(scope["profile"], "motif_flow" if current(value) else "agent_flow", "audit_scope.profile")
        for key in ("focus", "exclusions") + (("completion_criteria",) if legacy_completion else ()):
            texts(scope[key], "audit_scope." + key)
            require(bool(scope[key]) or current(value) and key == "exclusions", "audit_scope." + key + " 不能为空")
        text(scope["agent_purpose"], "audit_scope.agent_purpose")
    require(type(value["scope_complete"]) is bool, "scope_complete 必须是 boolean")
    text(value["scope_note"], "scope_note")
    schema(value)
    for key in ("title", "generated_at"):
        text(value[key], "manifest." + key)
    safe_url(value["task_url"])
    identity(value["target"], "target", value["schema_version"])
    if current(value):
        require(value["audit_scope"]["focus"] == value["audit_spec"]["focus"] and value["audit_scope"]["exclusions"] == value["audit_spec"]["exclusions"], "audit_scope 与统一规范范围不一致")
    require(isinstance(value["cases"], list), "cases 必须为数组")
    for case in value["cases"]:
        fields(case, "case_key ordinal title session_id message_ids required_check_ids", "manifest.case")
        text(case["case_key"], "case_key")
        require(bool(SLUG.fullmatch(case["case_key"])) and len(case["case_key"]) <= 80, "case_key 必须为最长 80 字符的小写安全 slug")
        number(case["ordinal"], "ordinal", integer=True, nullable=False)
        require(case["ordinal"] >= 1, "ordinal 从 1 开始")
        text(case["title"], "title")
        text(case["session_id"], "session_id", empty=True)
        for key in ("message_ids", "required_check_ids"):
            texts(case[key], key)
            unique(case[key], key)
        require(required_checks(value).issubset(case["required_check_ids"]), "required_check_ids 缺少必需检查: " + "/".join(sorted(required_checks(value))))
        if current(value):
            require(set(case["required_check_ids"]) == {c["id"] for c in value["audit_spec"]["checks"]}, "case 必查项必须与统一规范注册项一致")
            if value["target"]["motif_type"] == "workflow":
                require(case["message_ids"] == [], "Workflow 不伪造 Agent message_ids，使用原生节点执行定位")
    unique([c["case_key"] for c in value["cases"]], "manifest case_key")
    unique([c["ordinal"] for c in value["cases"]], "manifest ordinal")
    return value


def member(manifest, key):
    matches = [c for c in manifest["cases"] if c["case_key"] == key]
    require(len(matches) == 1, "报告引用 manifest 以外的 case_key: " + str(key))
    return matches[0]


def validate_case(value, manifest):
    schema(value)
    require(value["schema_version"] == manifest["schema_version"], "case 与 manifest schema_version 必须一致；历史报告须重新审计而非改标签")
    names = "schema_version case_key title summary identity context verdict coverage checks timeline findings metrics limitations evidence_index"
    names += " audit_spec_sha256 packet_index dimensions" if current(value) else " struggles"
    fields(value, names + (" tool_usage_review" if value["schema_version"] >= 3 else ""), "case",
           optional="token_usage" if current(value) else "")
    if current(value):
        digest(value["audit_spec_sha256"], "case.audit_spec_sha256")
        require(value["audit_spec_sha256"] == manifest["audit_spec_sha256"], "case 使用了不同的统一评测规范")
        text(value["packet_index"], "case.packet_index")
        require(Path(value["packet_index"]).is_absolute(), "packet_index 必须为绝对路径")
    for key in ("case_key", "title", "summary"):
        text(value[key], key)
    member(manifest, value["case_key"])
    identity(value["identity"], "identity", value["schema_version"])
    fields(value["context"], "input_summary output_summary annotations_summary", "context")
    for key, item in value["context"].items():
        text(item, key, empty=True)
    axes = verdict_axes(manifest)
    fields(value["verdict"], " ".join(axes) + ("" if current(value) else " smoothness"), "verdict")
    for key in axes:
        enum(value["verdict"][key], "pass fail unknown", key)
    if not current(value):
        enum(value["verdict"]["smoothness"], "smooth recovered struggling unknown", "smoothness")
    fields(value["coverage"], "baseline trace thinking", "coverage")
    for key in ("baseline", "trace"):
        enum(value["coverage"][key], "complete partial missing", key)
    enum(value["coverage"]["thinking"], "available partial missing", "thinking")
    for key in ("checks", "timeline", "findings", "evidence_index") + (("dimensions",) if current(value) else ("struggles",)):
        require(isinstance(value[key], list), key + " 必须为数组")
    for evidence in value["evidence_index"]:
        fields(evidence, "id source locator excerpt", "evidence")
        for key, item in evidence.items():
            text(item, "evidence." + key, empty=key == "locator")
    ids = [e["id"] for e in value["evidence_index"]]
    unique(ids, "evidence id")

    def refs(item, where, required=False):
        texts(item["evidence_refs"], where + ".evidence_refs")
        unique(item["evidence_refs"], where + ".evidence_refs")
        require(all(ref in ids for ref in item["evidence_refs"]), where + " evidence_refs 引用不存在")
        require(not required or bool(item["evidence_refs"]), where + " 必须至少关联一条证据")

    if "token_usage" in value:
        validate_token_usage(value["token_usage"], refs)

    for check in value["checks"]:
        fields(check, "id requirement expected observed status evidence_refs", "check")
        for key in ("id", "requirement", "expected", "observed"):
            text(check[key], "check." + key)
        enum(check["status"], "pass fail unknown", "check.status")
        refs(check, "check", check["status"] != "unknown")
    unique([c["id"] for c in value["checks"]], "check id")
    if current(value):
        checks = {c["id"]: c for c in value["checks"]}
        registered = {c["id"]: c for c in manifest["audit_spec"]["checks"]}
        require(set(checks) == set(registered), "报告必评检查缺失或出现未注册检查")
        for key in registered:
            require(checks[key]["requirement"] == registered[key]["standard"], "检查标准与统一规范不一致：" + key)
        for key in axes:
            require(value["verdict"][key] == checks[key]["status"], "verdict 与检查结论不一致：" + key)
        definitions = {d["id"]: d for d in manifest["audit_spec"]["dimensions"]}
        unique([d.get("id") for d in value["dimensions"] if isinstance(d, dict)], "dimension id")
        require({d.get("id") for d in value["dimensions"] if isinstance(d, dict)} == set(definitions), "自定义维度缺失或出现未注册维度")
        for result in value["dimensions"]:
            unit = definitions[result["id"]].get("unit")
            extra = " objects" if unit and unit in grouped_module().DETAIL else ""
            fields(result, "id status reason value evidence_refs" + extra, "dimension")
            text(result["reason"], "dimension.reason")
            definition = definitions[result["id"]]
            choices = "pass fail unknown not_applicable" if definition["kind"] == "binary" else "measured unknown not_applicable"
            enum(result["status"], choices, "dimension.status")
            refs(result, "dimension", result["status"] != "unknown")
            if definition["kind"] == "binary" or result["status"] != "measured":
                require(result["value"] is None, "未测量或二元维度 value 必须为 null")
            elif definition["kind"] == "ratio":
                fields(result["value"], "numerator denominator", "dimension.value")
                for key in result["value"]:
                    number(result["value"][key], "dimension.value." + key, nullable=False)
            elif definition["kind"] == "count":
                number(result["value"], "dimension.value", integer=True, nullable=False)
            else:
                measured = result["value"]
                require(type(measured) in (int, float) and math.isfinite(measured), "评分必须为有限数值")
                require(definition["scale"]["min"] <= measured <= definition["scale"]["max"], "评分超出确认量表")
            if unit:
                try:
                    grouped_module().validate_result(definition, result, refs)
                except ValueError as exc:
                    raise ContractError(f"{definition['name']}：{exc}") from exc
    for step in value["timeline"]:
        fields(step, "step action result duration_ms evidence_refs", "timeline")
        number(step["step"], "timeline.step", integer=True, nullable=False)
        require(step["step"] >= 1, "timeline.step 从 1 开始")
        for key in ("action", "result"):
            text(step[key], "timeline." + key)
        number(step["duration_ms"], "duration_ms")
        refs(step, "timeline")
    unique([t["step"] for t in value["timeline"]], "timeline.step")
    for finding in value["findings"]:
        names = "id severity category layer claim expected observed impact confidence evidence_refs suggestion regression"
        fields(finding, names + (" scope" if agent_flow(manifest) else "") + (" dimension_id" if current(value) else ""), "finding")
        if agent_flow(manifest):
            enum(finding["scope"], "motif_flow platform_context custom_dimension" if current(value) else "agent_flow platform_context", "finding.scope")
        if current(value):
            text(finding["dimension_id"], "finding.dimension_id", empty=True)
            if finding["scope"] == "custom_dimension":
                require(finding["dimension_id"] in definitions, "发现引用未注册自定义维度")
            else:
                require(finding["dimension_id"] == "", "默认发现不得引用自定义维度")
        for key in ("id", "category", "layer", "claim", "expected", "observed", "impact", "suggestion", "regression"):
            text(finding[key], "finding." + key)
        enum(finding["severity"], "P0 P1 P2", "severity")
        enum(finding["confidence"], "confirmed hypothesis", "confidence")
        refs(finding, "finding", finding["confidence"] == "confirmed")
    unique([f["id"] for f in value["findings"]], "finding id")
    for struggle in value.get("struggles", []):
        fields(struggle, "pattern description evidence_refs avoidable optimization", "struggle")
        for key in ("pattern", "description", "optimization"):
            text(struggle[key], "struggle." + key)
        require(type(struggle["avoidable"]) is bool, "avoidable 必须是 boolean")
        refs(struggle, "struggle", True)
    fields(value["metrics"], " ".join(METRICS), "metrics")
    for key in METRICS:
        number(value["metrics"][key], "metrics." + key)
    if value["schema_version"] >= 3:
        review = value["tool_usage_review"]
        fields(review, "inventory_complete calls", "tool_usage_review")
        require(type(review["inventory_complete"]) is bool, "tool_usage_review.inventory_complete 必须是 boolean")
        require(isinstance(review["calls"], list), "tool_usage_review.calls 必须是数组")
        workflow = current(value) and manifest["target"]["motif_type"] == "workflow"
        identity_fields = "session_id exec_cycle node_id" if workflow else "message_id tool_call_id"
        for call in review["calls"]:
            fields(call, identity_fields + " tool_name status reason evidence_refs" + (" outcome" if current(value) else ""), "tool_usage_review.call")
            if workflow:
                number(call["exec_cycle"], "call.exec_cycle", integer=True, nullable=False)
                text(call["session_id"], "call.session_id")
                text(call["node_id"], "call.node_id")
                require(call["session_id"] == member(manifest, value["case_key"])["session_id"], "Workflow 调用会话与 case 不一致")
            if current(value):
                enum(call["outcome"], "success no_error input_rejected non_input_error unknown", "call.outcome")
                require(call["status"] == OUTCOME_STATUS[call["outcome"]], "工具判定只能由入参拒绝/运行结果确定，不评价语义")
            for key in (("node_id", "session_id") if workflow else ("message_id", "tool_call_id")) + ("tool_name", "reason"):
                text(call[key], "tool_usage_review.call." + key)
            enum(call["status"], "pass fail unknown", "tool_usage_review.call.status")
            refs(call, "tool_usage_review.call", call["status"] != "unknown")
        keys = [(call["session_id"], call["exec_cycle"], call["node_id"]) if workflow else (call["message_id"], call["tool_call_id"]) for call in review["calls"]]
        unique(keys, "tool_usage_review 原生调用复合定位")
        total = value["metrics"]["tool_calls"]
        number(total, "metrics.tool_calls", integer=True)
        if total is not None:
            if review["inventory_complete"]:
                require(total == len(review["calls"]), "metrics.tool_calls 与完整 calls 数量必须一致")
            else:
                require(total >= len(review["calls"]), "metrics.tool_calls 不能小于已知 calls 数量下限")
    if current(value):
        expected_tool_status = "fail" if any(c["status"] == "fail" for c in review["calls"]) else (
            "unknown" if not review["inventory_complete"] or any(c["status"] == "unknown" for c in review["calls"]) else "pass")
        require(checks["tool_usage"]["status"] == expected_tool_status, "tool_usage 检查必须归纳同一份 calls；不得另作语义扣分")
    texts(value["limitations"], "limitations")
    if any(value["verdict"][key] == "fail" for key in axes):
        require(any(item["evidence_refs"] for group in ("checks", "timeline", "findings") for item in value[group]), "verdict fail 必须关联检查、轨迹或偏差证据")
    return value


def validate_synthesis(value, manifest):
    fields(value, "summary issues", "synthesis")
    text(value["summary"], "synthesis.summary")
    require(isinstance(value["issues"], list), "issues 必须是数组")
    for issue in value["issues"]:
        fields(issue, "id priority title layer problem examples", "issue")
        for key in ("id", "title", "layer", "problem"):
            text(issue[key], "issue." + key)
        enum(issue["priority"], "P0 P1 P2", "issue.priority")
        require(isinstance(issue["examples"], list) and bool(issue["examples"]), "问题必须引用至少一个具体 case")
        for example in issue["examples"]:
            fields(example, "case_key description", "issue.example")
            for key in ("case_key", "description"):
                text(example[key], "issue.example." + key)
            member(manifest, example["case_key"])
        unique([example["case_key"] for example in issue["examples"]], "issue example case_key")
    unique([issue["id"] for issue in value["issues"]], "issue id")
    return value


def assess(manifest, report, page_missing=False):
    reasons = []
    if report is None:
        return "insufficient", ["缺少 case JSON 与可核验报告"]
    if current(manifest):
        reasons = []
        if report["identity"] != manifest["target"]:
            reasons.append("执行版本或对象关联无法确认")
        if any(report["coverage"][k] != "complete" for k in ("baseline", "trace")):
            reasons.append("设计或运行证据不完整")
        checks = {c["id"]: c for c in report["checks"]}
        if any(key not in checks or checks[key]["status"] == "unknown" for key in member(manifest, report["case_key"])["required_check_ids"]):
            reasons.append("必要检查尚无法判断")
        if not any(step["evidence_refs"] for step in report["timeline"]):
            reasons.append("缺少可核验运行轨迹")
        if page_missing:
            reasons.append("缺少经校验的详情页")
        hard_fail = (any(c["status"] == "fail" for c in report["checks"]) or
                     "fail" in report["verdict"].values() or
                     any(f["confidence"] == "confirmed" for f in scoped_findings(manifest, report)))
        if hard_fail:
            return "fail", ["至少一项默认审计要求不满足"] + reasons
        return ("insufficient", reasons) if reasons else ("pass", ["固定规范的内置审计要求满足；自定义维度独立展示"])
    case = member(manifest, report["case_key"])
    if report["identity"] != manifest["target"]:
        reasons.append("身份/版本不匹配，不能计顺畅通过")
    for key, label in (("baseline", "Agent 设计内容"), ("trace", "实际调用记录")):
        if report["coverage"][key] != "complete":
            reasons.append(label + "不完整")
    checks = {c["id"]: c for c in report["checks"]}
    if not case["required_check_ids"]:
        reasons.append("尚未列出这个 case 必须检查的内容")
    for key in case["required_check_ids"]:
        if key not in checks or checks[key]["status"] == "unknown":
            label = checks[key]["requirement"] if key in checks else CHECK_LABELS.get(key, "一项必要要求")
            reasons.append("还无法确认：" + label)
    if any(c["status"] == "unknown" for c in report["checks"]):
        reasons.append("有检查项尚未得出结论")
    if "unknown" in report["verdict"].values():
        reasons.append("是否按设计执行、任务是否做完或是否需要返工，仍有一项无法判断")
    if not any(step["evidence_refs"] for step in report["timeline"]):
        reasons.append("缺少实际调用记录，无法判断过程是否顺利")
    if page_missing:
        reasons.append("缺少已渲染 case HTML；已生成证据不足占位页")
    hard_fail = ("fail" in (report["verdict"]["design"], report["verdict"]["execution"])
                 or any(c["status"] == "fail" for c in report["checks"])
                 or any(f["confidence"] == "confirmed" for f in scoped_findings(manifest, report)))
    if hard_fail:
        return "fail", ["实际记录显示，至少有一项设计要求没有满足"] + reasons
    if reasons:
        return "insufficient", reasons
    # v2错误计数仅是事实：首次不可用后正确受阻并继续不自动算挣扎。
    issues = report["struggles"] or (report["metrics"]["retries"] or 0) > 0 or (not agent_flow(manifest) and
              any((report["metrics"][key] or 0) > 0 for key in ("tool_failures", "business_errors")))
    if report["verdict"]["smoothness"] != "smooth" or issues:
        return "recovered", ["最终按设计要求处理完了任务，但过程中有重试、返工或其他已记录问题"]
    return "pass", ["按设计要求处理完了任务；必要记录完整，没有发现本次范围内的问题"]


def esc(value):
    return html.escape(str(value), quote=True)


def fmt(value):
    return "未提供" if value is None else str(value)


def paragraph(value):
    return "<p>" + esc(value) + "</p>"


def listing(values):
    return "<ul>" + "".join("<li>" + esc(v) + "</li>" for v in values) + "</ul>" if values else paragraph("无")


def table_row(cells):
    return "<tr>" + "".join("<td>" + cell + "</td>" for cell in cells) + "</tr>"


def table_markup(headers, body, attrs=""):
    return ('<div class="table-scroll"><table' + attrs + '><thead><tr>' +
            "".join("<th scope=\"col\">" + esc(h) + "</th>" for h in headers) +
            "</tr></thead><tbody>" + body + "</tbody></table></div>")


def table(headers, rows, attrs=""):
    return table_markup(headers, "".join(table_row(row) for row in rows), attrs)


def render_template(name, slots):
    template = (TEMPLATES / name).read_text(encoding="utf-8")
    found = SLOT.findall(template)
    require(len(found) == len(set(found)), "模板 slot 重复")
    require(set(found) == set(slots), "模板 slot 缺失或多余")
    require("{{" not in SLOT.sub("", template) and "}}" not in SLOT.sub("", template), "模板 slot 语法错误")
    # 一次替换，不递归解释来自数据的 {{...}}。
    return SLOT.sub(lambda match: slots[match.group(1)], template)


def page(name, slots):
    slots = dict(slots, STYLE=(TEMPLATES / "style.css").read_text(encoding="utf-8"), SCRIPT=(TEMPLATES / "controls.js").read_text(encoding="utf-8"))
    result = render_template(name, slots)
    require(len(result.encode("utf-8")) <= 16 * 1024 * 1024, "报告超过 16MB")
    return result


def metadata(manifest):
    target = manifest["target"]
    target_row = ("固定被测版本", target["version"] or "未知") if current(manifest) else ("目标 motif / agent / version", " / ".join(target.values()))
    rows = [(esc("生成时间"), esc(manifest["generated_at"])), (esc(target_row[0]), esc(target_row[1]))]
    rows.append(("样本清单范围", esc(manifest["scope_note"])))
    if agent_flow(manifest):
        audit = manifest["audit_scope"]
        rows.extend([(esc("审计口径"), esc("motif固定规范审计；不评Tool是否Mock" if current(manifest) else "Agent流程执行；不评Tool是否Mock")),
                     (esc("Agent主要目的"), esc(audit["agent_purpose"])),
                     (esc("关注点"), listing(audit["focus"])),
                     (esc("不在判定范围"), listing(audit["exclusions"]))])
        if "completion_criteria" in audit:
            rows.append((esc("流程收尾标准"), listing(audit["completion_criteria"])))
    else:
        rows.append(("审计口径", "历史schema v1原口径；未按Agent流程新标准重新审计"))
    if current(manifest):
        rows.append(("当前口径", "报告 v4 / 统计 v4；通过率只计可判定结果，自定义维度独立统计；工具只按入参拒绝判错"))
        rows.append(("固定规范", "已核验；原文与 SHA-256 保留在私有JSON。"))
    scope = ("完整清单；案例总数保留 manifest 全部样本，通过率分母只计可判定结果。" if current(manifest) else "完整清单；统计分母为 manifest 中全部样本。") if manifest["scope_complete"] else "部分清单，仅对已取得样本统计；不代表全任务覆盖。"
    return '<p class="notice">' + esc(scope) + '</p>' + table(["元信息", "值"], rows)


def call_counts(calls):
    counts = Counter(call["status"] for call in calls)
    return dict(total=len(calls), **{key: counts[key] for key in CALL_STATUS_LABELS})


def call_statistics(manifest, reports):
    """总调用和逐工具统计共用一次分组；范围外报告不进入统计。"""
    require(manifest["schema_version"] >= 3, "逐调用统计仅适用于 schema v3/v4")
    grouped = {}
    incomplete = 0
    for case in manifest["cases"]:
        report = reports.get(case["case_key"])
        review = report["tool_usage_review"] if report else None
        incomplete += review is None or not review["inventory_complete"]
        if review:
            for call in review["calls"]:
                grouped.setdefault(call["tool_name"], Counter()).update([call["status"]])
    by_tool = [dict(tool_name=name, total=sum(counts.values()),
                    **{key: counts[key] for key in CALL_STATUS_LABELS})
               for name, counts in sorted(grouped.items())]
    totals = {key: sum(item[key] for item in by_tool) for key in ("total",) + tuple(CALL_STATUS_LABELS)}
    return dict(totals, incomplete_cases=incomplete, inventory_complete=incomplete == 0), by_tool


def tool_adherence_stats(manifest, reports):
    """工具遵循率的分母仅为 v3 实际 calls。"""
    return call_statistics(manifest, reports)[0]


def tool_usage_stats(manifest, reports):
    """历史 Python 接口兼容别名，始终统计 calls；新代码使用 tool_adherence_stats。"""
    return tool_adherence_stats(manifest, reports)


def design_adherence_stats(manifest, reports):
    """设计遵循率统计全部 checks；每条 pass/fail/unknown 各计一次。"""
    counts = Counter()
    incomplete = 0
    for case in manifest["cases"]:
        report = reports.get(case["case_key"])
        if report is None:
            incomplete += 1
            continue
        checks = report["checks"]
        counts.update(check["status"] for check in checks)
        present = {check["id"] for check in checks}
        incomplete += not set(case["required_check_ids"]).issubset(present)
    return dict(total=sum(counts.values()), **{key: counts[key] for key in ("pass", "fail", "unknown")},
                incomplete_cases=incomplete, checks_complete=incomplete == 0)


def render_call_stats(counts, complete, new=False):
    label = ("工具使用正确率" if complete else "已知调用正确率") if new else ("工具遵循率" if complete else "已知调用正确占比（非全量工具遵循率）")
    denominator = counts["pass"] + counts["fail"] if new else counts["total"]
    content = paragraph(label + "=" + str(counts["pass"]) + "/" + str(denominator) + " · " + ratio(counts["pass"], denominator))
    explanation = ("计算方式：正确调用数 / 可判定调用数（正确＋错误）；无法判断不计通过率分母，仍保留调用清单和数量。按调用数加权，不取案例平均；没有可判定调用时为 N/A。" if new else
                   "计算方式：正确实际调用数 / 全部实际调用数；按调用总数加权，不取案例平均。无法判断的已知调用保留在分母中；没有调用时为 N/A。")
    content += paragraph(explanation)
    rows = [("总调用数" if complete else "已知调用数（总量下限）", str(counts["total"]))]
    if new:
        rows.append(("可判定调用数", str(denominator)))
    return content + table(["调用统计", "数量"], rows + [(label, str(counts[key])) for key, label in CALL_STATUS_LABELS.items()])


def render_call_review(manifest, report):
    if manifest["schema_version"] < 3:
        return ""
    review = report["tool_usage_review"]
    content = render_call_stats(call_counts(review["calls"]), review["inventory_complete"], current(manifest))
    if not review["inventory_complete"]:
        content = '<p class="notice">调用清单不完整：仅统计已知调用，数量是下限，无法声称全量工具遵循率；未知总量不补写。</p>' + content
    rows = [(str(i), esc(call["tool_name"]), esc(CALL_STATUS_LABELS[call["status"]]), esc(call["reason"])) for i, call in enumerate(review["calls"], 1)]
    content += table(["调用顺序", "工具名", "判定", "原因"], rows) if rows else paragraph("没有已列出的实际调用。" if not review["inventory_complete"] else "本 case 没有实际工具调用。")
    return '<section><h2>逐调用工具使用检查</h2>' + content + '</section>'


def render_dimensions(manifest, report):
    if not current(manifest):
        return ""
    definitions = {d["id"]: d for d in manifest["audit_spec"]["dimensions"]}
    rows = []
    for result in report["dimensions"]:
        definition = definitions[result["id"]]
        value = result["value"]
        measured = "—" if value is None else (ratio(value["numerator"], value["denominator"]) + " (" + str(value["numerator"]) + "/" + str(value["denominator"]) + ")" if definition["kind"] == "ratio" else str(value))
        label = esc(definition["name"])
        reason = esc(result["reason"])
        standard = esc(definition["standard"])
        if "group" in definition:
            label = esc(definition["group"]) + "<br>" + label
            standard = "<details><summary>评分规则</summary>" + esc(definition["applicability"]) + "<br>" + standard + "</details>"
            if result["status"] == "measured":
                measured = f"{value:.2f} / 3"
            objects = result.get("objects", [])
            scores = [o["value"] for o in objects if o["status"] == "measured"]
            for n, obj in enumerate(objects, 1):
                score = obj["value"]
                tag = grouped_module().LABELS[obj["status"]] if score is None else f"{score} 分"
                if scores and score == min(scores):
                    tag += "（最低）"
                reason += paragraph(f"第 {n} 项 · {tag} · {obj['reason']}")
        rows.append((label, standard, esc(DIMENSION_STATUS_LABELS[result["status"]]), esc(measured), reason))
    return '<section><h2>自定义评测维度</h2>' + (table(["维度", "评测标准", "判定", "测量值", "依据与缺口"], rows) if rows else paragraph("本轮未添加自定义维度。")) + '</section>'


TOKEN_SCOPE = "仅主 Agent 模型调用，不含工具内部模型。累计总 Token 为所有 step 的 input + output；Context 占用为最后一步输入 + 最终输出。"
TOKEN_LIMITS = "Context 由本地 tokenizer 估算，不代表服务端精确计数、峰值或模型窗口占比；可能受消息封装及不可见内容影响。"


def token_text(value, estimated=False):
    if value is None:
        return "无法估算" if estimated else "无法统计"
    # 原始计数保留整数；案例均值最多显示两位小数。
    formatted = format(value, ",") if type(value) is int else format(value, ",.2f").rstrip("0").rstrip(".")
    return formatted + " Token"


def render_token_usage(report):
    usage = report.get("token_usage", empty_token_usage())
    cumulative, context = usage["cumulative"], usage["context"]
    rows = [("累计总 Token（精确）", esc(token_text(cumulative["total_tokens"])), esc(cumulative["reason"])),
            ("Context 占用（估算）", esc(token_text(context["tokens"], True)), esc(context["reason"]))]
    content = table(["Token 指标", "值", "依据与缺口"], rows) + paragraph(TOKEN_SCOPE)
    if context["status"] == "estimated":
        content += paragraph("估算方法：本地 tokenizer（" + context["method"] + "）；模型：" + context["model"] + "；tokenizer：" + context["tokenizer"] + "。")
    return content + paragraph(TOKEN_LIMITS)


def token_usage_statistics(manifest, reports):
    result = {}
    for key, status, field in (("cumulative", "measured", "total_tokens"), ("context", "estimated", "tokens")):
        values = []
        for case in manifest["cases"]:
            usage = reports.get(case["case_key"], {}).get("token_usage", empty_token_usage())
            if usage[key]["status"] == status:
                values.append(usage[key][field])
        total, known = len(manifest["cases"]), len(values)
        result[key] = {"total_cases": total, "known_cases": known, "unknown_cases": total - known,
                       "sum_tokens": sum(values) if known else None,
                       "mean_tokens": sum(values) / known if known else None}
    return result


def render_token_statistics(statistics):
    usage = statistics.get("token_usage", {})
    content = ""
    for key, label in (("cumulative", "平均累计总 Token"), ("context", "平均 Context 占用")):
        item = usage.get(key, {})
        value = token_text(item.get("mean_tokens"), key == "context").removesuffix(" Token")
        content += ('<div class="stat"><span>' + label + '</span><strong>' + esc(value) +
                    '</strong><small>覆盖' + str(item.get("known_cases", 0)) + '/' +
                    str(statistics["total"]) + '例</small></div>')
    return '<div class="stats token-stats" aria-label="Token 概况">' + content + '</div>'


def case_slots(manifest, report):
    status, reasons = assess(manifest, report)
    ident = (paragraph("固定被测版本：" + (manifest["target"]["version"] or "未知") + "；内部标识保留在私有JSON。") if current(manifest) else
             table(["身份字段", "目标", "实际运行"], [(esc(k), esc(manifest["target"][k]), esc(v or "未知")) for k, v in report["identity"].items()]))
    verdict_labels = {"design": "设计遵循", "execution": "流程完成"}
    verdict = table(["判定轴", "判定"], [(esc(verdict_labels.get(k, k) if current(manifest) else k), esc(DIMENSION_STATUS_LABELS.get(v, v) if current(manifest) else v)) for k, v in report["verdict"].items()])
    scope = manifest["audit_scope"] if agent_flow(manifest) else None
    scope_note = ("审计Agent流程、工具使用和结束时机；不评Tool是否Mock或真实持久化/送达。" if scope else "历史schema v1原口径；未按新标准重审。")
    if current(manifest):
        scope_note = "按冻结规范核对版本、设计与工具入参；业务语义由设计遵循评价，自定义维度独立统计。"
    ident += paragraph(scope_note) + (paragraph("motif目的：" + scope["agent_purpose"]) if scope else "") + verdict + paragraph("脚本重算：" + classification_labels(manifest)[status]) + listing(reasons)
    context = "".join("<h3>" + label + "</h3>" + paragraph(report["context"][key] or "未提供") for key, label in (("input_summary", "输入概要"), ("output_summary", "输出概要"), ("annotations_summary", "评测标注（仅背景，不直接参与判断）")))
    checks = table(["检查要求", "应该怎么做", "实际做了什么", "状态"], [(esc(c["requirement"] if current(manifest) else "工具使用案例检查" if agent_flow(manifest) and c["id"] == "tool_usage" else c["requirement"]), esc(c["expected"]), esc(c["observed"]), esc(DIMENSION_STATUS_LABELS[c["status"]] if current(manifest) else c["status"])) for c in report["checks"]])
    timeline = table(["步骤", "调用 / 动作", "结果", "耗时 ms"], [(esc(t["step"]), esc(t["action"]), esc(t["result"]), esc(fmt(t["duration_ms"]))) for t in sorted(report["timeline"], key=lambda t: t["step"])])
    struggles = "" if current(manifest) else '<section><h2>过程挣扎（历史口径）</h2>' + (table(["模式", "过程", "可避免", "优化"], [(esc(s["pattern"]), esc(s["description"]), "是" if s["avoidable"] else "否", esc(s["optimization"])) for s in report["struggles"]]) if report["struggles"] else paragraph("无已记录挣扎")) + '</section>'
    actionable = scoped_findings(manifest, report)
    advice = table(["偏差", "修改建议", "回归验证"], [(esc(f["id"]), esc(f["suggestion"]), esc(f["regression"])) for f in sorted(actionable, key=lambda f: (f["severity"], f["id"]))]) if actionable else paragraph("无本次范围内修复建议")
    metrics = table(["资源指标", "值"], [(esc(key), esc(fmt(report["metrics"][key]))) for key in METRICS])
    coverage = paragraph("覆盖：baseline=" + report["coverage"]["baseline"] + "；trace=" + report["coverage"]["trace"] + "；thinking=" + report["coverage"]["thinking"] + "。思考缺失本身不阻断通过，顺畅度必须有调用轨迹支持。")
    if current(manifest):
        coverage = paragraph("覆盖：baseline=" + report["coverage"]["baseline"] + "；trace=" + report["coverage"]["trace"] + "；thinking=" + report["coverage"]["thinking"] + "。思考缺失本身不阻断通过。")
    finding_content = ""
    for finding in sorted(report["findings"], key=lambda item: (item["severity"], item["id"])):
        finding_content += ('<article><h3>' + esc(finding["severity"] + " · " + finding["claim"]) + '</h3>' +
                            paragraph("层级：" + finding["layer"]) + paragraph("原要求：" + finding["expected"]) +
                            paragraph("实际动作：" + finding["observed"]) + paragraph("影响：" + finding["impact"]) + '</article>')
    findings = '<section><h2>本例问题与平台边界</h2>' + (finding_content or paragraph("未发现本次范围内的问题。")) + '</section>'
    advisory = findings if current(manifest) else '<section><h2>修改建议与回归验证</h2>' + advice + '</section>'
    return dict(TITLE=esc(report["title"]), KEY=esc(report["case_key"]), SUMMARY=paragraph(report["summary"]),
                IDENTITY=ident, CONTEXT=context, CHECKS=checks, CALL_REVIEW=render_call_review(manifest, report),
                DIMENSIONS=render_dimensions(manifest, report), TIMELINE=timeline, STRUGGLES=struggles,
                ADVICE=advisory, TOKEN_USAGE=render_token_usage(report), METRICS=metrics,
                LIMITATIONS=coverage + listing(report["limitations"]))


def render_case(manifest, report):
    return page("case.html", case_slots(manifest, report))


def placeholder(manifest, case, reasons, report=None):
    missing = {"schema_version": manifest["schema_version"], "case_key": case["case_key"], "title": case["title"], "summary": "证据不足占位页；不是完整 case 评测报告。", "identity": manifest["target"], "context": {"input_summary": "", "output_summary": "", "annotations_summary": ""}, "verdict": {"design": "unknown", "execution": "unknown", "smoothness": "unknown"}, "coverage": {"baseline": "missing", "trace": "missing", "thinking": "missing"}, "checks": [], "timeline": [], "findings": [], "struggles": [], "metrics": {k: None for k in METRICS}, "limitations": list(reasons), "evidence_index": []}
    if manifest["schema_version"] == 3:
        missing["tool_usage_review"] = {"inventory_complete": False, "calls": []}
    if current(manifest):
        missing.pop("struggles")
        missing["verdict"] = {key: "unknown" for key in verdict_axes(manifest)}
        missing.update(audit_spec_sha256=manifest["audit_spec_sha256"], packet_index="未取得",
                       dimensions=[{"id": d["id"], "status": "unknown", "reason": "缺少本例独立报告", "value": None, "evidence_refs": []} for d in manifest["audit_spec"]["dimensions"]],
                       tool_usage_review={"inventory_complete": False, "calls": []})
    missing["identity"] = {key: "" for key in manifest["target"]}
    if report is not None:
        missing["identity"] = report["identity"]
        missing["limitations"].append("已有 JSON 的脚本重算结果：" + classification_labels(manifest)[assess(manifest, report)[0]] + "；原 case 页面缺失，须重新执行 case 命令核验。")
    return render_case(manifest, missing)


def ratio(count, total):
    return "N/A" if not total else "{:.1f}%".format(100 * count / total)


def audit_statistics(manifest, reports, missing_pages=()):
    """汇总、逐工具下钻及机器输出使用同一份可复算统计。"""
    category_labels = classification_labels(manifest)
    counts = Counter({key: 0 for key in category_labels})
    labels = (("identity", "执行版本与对象关联通过占比"), ("design", "设计遵循通过案例占比"),
              ("tool_usage", "工具入参检查通过案例占比")) if current(manifest) else (
                  (("design", "设计遵循通过案例占比"), ("execution", "流程完成率"),
                   ("completion_gate", "结束时机正确率")) if agent_flow(manifest) else (
                  ("design", "设计遵循通过案例占比"), ("execution", "保守确认任务完成率")))
    if current(manifest) and "execution" in verdict_axes(manifest):
        labels += (("execution", "流程完成率"),)  # 仅兼容旧四项冻结规范。
    axes = {axis: Counter() for axis, _ in labels}
    for case in manifest["cases"]:
        key = case["case_key"]
        report = reports.get(key)
        status, _ = assess(manifest, report, key in missing_pages)
        counts[status] += 1
        for axis in axes:
            axis_status = "unknown"
            if report:
                relevant = [check for check in report["checks"] if check["id"] == axis]
                declared = report["verdict"].get(axis)
                if declared == "fail" or any(check["status"] == "fail" for check in relevant):
                    axis_status = "fail"
                elif agent_flow(manifest):
                    known = (report["identity"] == manifest["target"] and
                             all(report["coverage"][key] == "complete" for key in ("baseline", "trace")) and
                             relevant and all(check["status"] == "pass" for check in relevant))
                    if known and (declared == "pass" or axis not in report["verdict"]):
                        axis_status = "pass"
                elif status in ("pass", "recovered") and declared == "pass":
                    axis_status = "pass"
            axes[axis][axis_status] += 1
    total = len(manifest["cases"])

    def with_rate(value):
        if current(manifest):
            evaluated = value["pass"] + value["fail"]
            return dict(value, evaluated=evaluated, rate=ratio(value["pass"], evaluated))
        return dict(value, rate=ratio(value["pass"], value["total"]))

    design = with_rate(design_adherence_stats(manifest, reports))
    tools, by_tool = None, []
    if manifest["schema_version"] >= 3:
        tools, by_tool = call_statistics(manifest, reports)
        tools, by_tool = with_rate(tools), [with_rate(item) for item in by_tool]
    result = {
        "statistics_schema_version": 4 if current(manifest) else 2,
        "total": total, "counts": {key: counts[key] for key in category_labels},
        "placeholder_cases": sorted(missing_pages),
        "design_adherence": design, "tool_adherence": tools, "tool_adherence_by_tool": by_tool,
        "case_axes": {axis: dict(with_rate(dict({key: axes[axis][key] for key in ("pass", "fail", "unknown")},
                                                total=total)), label=label)
                      for axis, label in labels},
        "metric_definitions": {
            "design_adherence": "全部选定案例的 checks 中 pass 条数 / 全部 checks 条数",
            "tool_adherence": "全部选定案例的正确实际工具调用数 / 全部实际工具调用数；历史 v1/v2 无 calls 时为 null",
            "case_axes.design": "设计判定通过案例数 / 全部选定案例数，单独保留案例统计，不称设计遵循率",
        },
    }
    if current(manifest):
        result["audit_spec_sha256"] = manifest["audit_spec_sha256"]
        result["dimensions"] = dimension_statistics(manifest, reports)
        result["token_usage"] = token_usage_statistics(manifest, reports)
        result["metric_definitions"]["design_adherence"] = "checks 中 pass 条数 / 可判定 checks 条数（pass＋fail）；unknown 不计通过率分母，全部检查仍保留"
        result["metric_definitions"]["tool_adherence"] = "正确调用数 / 可判定调用数（pass＋fail）；仅 Agent 入参错误被工具拒绝算错，非入参错误算正确，unknown 不计通过率分母，全部已知调用仍保留"
        result["metric_definitions"]["case_axes.design"] = "设计判定通过案例数 / 可判定案例数（pass＋fail）；unknown 不计通过率分母，全部选定案例仍保留"
        result["metric_definitions"]["dimensions"] = "自定义维度独立汇总；二元 pass /（pass＋fail），unknown 和 not_applicable 不计通过率分母；评分/计数/比率按可测原值及确认规则汇总，不合成总分"
    else:
        result["smooth_rate"] = ratio(counts["pass"], total)
    return result


def dimension_statistics(manifest, reports):
    result = []
    for definition in manifest["audit_spec"]["dimensions"]:
        counts = Counter()
        measured, examples = [], []
        for case in manifest["cases"]:
            report = reports.get(case["case_key"])
            item = next((d for d in report["dimensions"] if d["id"] == definition["id"]), None) if report else None
            status = item["status"] if item else "unknown"
            counts[status] += 1
            if status == "measured":
                measured.append(item["value"])
            examples.append({"case_key": case["case_key"], "status": status,
                             "reason": item["reason"] if item else "缺少本例报告", "value": item["value"] if item else None})
            if item and "objects" in item:
                examples[-1]["objects"] = item["objects"]
        applicable = len(manifest["cases"]) - counts["not_applicable"]
        evaluated = counts["pass"] + counts["fail"] if definition["kind"] == "binary" else counts["measured"]
        row = dict(definition, total=len(manifest["cases"]), applicable=applicable, evaluated=evaluated,
                   counts={k: counts[k] for k in DIMENSION_STATUS_LABELS}, cases=examples)
        if definition["kind"] == "binary":
            row["rate"] = ratio(counts["pass"], evaluated)
        elif definition["kind"] == "ratio":
            numerator = sum(v["numerator"] for v in measured)
            denominator = sum(v["denominator"] for v in measured)
            row["measurement"] = {"numerator": numerator, "denominator": denominator, "rate": ratio(numerator, denominator)}
        else:
            row["measurement"] = {"measured": len(measured), "sum": sum(measured),
                                  "mean": sum(measured) / len(measured) if measured else None,
                                  "min": min(measured) if measured else None, "max": max(measured) if measured else None}
        if "group" in row:
            row["coverage_rate"] = ratio(evaluated, applicable) if applicable else "—"
            row["unknown_rate"] = ratio(counts["unknown"], applicable) if applicable else "—"
            if row["unit"] != "binary":
                row["object_summary"] = grouped_module().summarize(row)
        result.append(row)
    return result


def summary_case_link(case, label=None):
    return ('<a href="cases/' + esc(case["case_key"]) + '.html" data-open-case="case-panel-' +
            str(case["ordinal"]) + '">' + esc(case["title"] if label is None else label) + '</a>')


def metric_detail_row(key, label, values, detail):
    target = "metric-detail-" + key
    button = ('<button id="metric-toggle-' + esc(key) + '" class="metric-drilldown" type="button" '
              'aria-expanded="false" aria-controls="' + esc(target) + '" data-metric-target="' + esc(target) + '">'
              '<span class="metric-name">' + esc(label) + '</span><span class="metric-toggle-label">展开 ▾</span></button>')
    row = '<tr class="metric-row"><th scope="row">' + button + '</th>' + ''.join('<td>' + esc(v) + '</td>' for v in values) + '</tr>'
    return row + '<tr id="' + esc(target) + '" class="metric-detail-row" hidden><td colspan="6"><div class="metric-detail">' + detail + '</div></td></tr>'


def render_dimension_summary(statistics, manifest):
    dimensions = statistics.get("dimensions", [])
    if not dimensions:
        return ""
    cases = {case["case_key"]: case for case in manifest["cases"]}
    rows = ""
    last_group = None
    for dimension in dimensions:
        counts = dimension["counts"]
        if "group" in dimension:
            if last_group != dimension["group"]:
                last_group = dimension["group"]
                rows += '<tr class="dimension-group"><th colspan="6">' + esc(last_group) + '</th></tr>'
            detail = paragraph(grouped_module().coverage(dimension))
            if dimension["unit"] != "binary":
                detail += paragraph(grouped_module().detail(dimension))
            detail += table(["案例", "判定", "得分", "依据与缺口"], [
                (summary_case_link(cases[c["case_key"]]), esc(DIMENSION_STATUS_LABELS[c["status"]]),
                 "—" if c["value"] is None else f"{c['value']:.2f}", esc(c["reason"]))
                for c in dimension["cases"]])
            n = dimension["evaluated"]
            value = "—"
            if n:
                value = dimension["rate"] if dimension["kind"] == "binary" else f'{dimension["measurement"]["mean"]:.2f} / 3'
            if dimension["unit"] == "delivery":
                delivery = dimension["object_summary"]
                value += f' · 交付 {delivery["completed"]}/{delivery["completed"]+delivery["missed"]}（{delivery["rate"]}）'
            values = (f'{n}/{dimension["applicable"]} · {dimension["coverage_rate"]}', value,
                      counts["fail"] if dimension["kind"] == "binary" else "—",
                      f'{counts["unknown"]} · {dimension["unknown_rate"]}', counts["not_applicable"])
            rows += metric_detail_row("dimension-" + dimension["id"], dimension["name"], values, detail).replace(
                'class="metric-row"', 'class="metric-row grouped-row"', 1)
            continue
        failed = [c for c in dimension["cases"] if c["status"] == "fail"]
        detail = (table(["案例", "判定", "测量值", "依据与缺口"],
                        [(summary_case_link(cases[c["case_key"]]), esc(DIMENSION_STATUS_LABELS[c["status"]]),
                          esc("—" if c["value"] is None else json.dumps(c["value"], ensure_ascii=False)), esc(c["reason"]))
                         for c in failed]) if failed else paragraph("本指标没有失败案例；全部判定保留在案例列表。"))
        if dimension["kind"] == "binary":
            values = (str(counts["pass"]) + " / " + str(dimension.get("evaluated", dimension["applicable"])), dimension["rate"],
                      counts["fail"], counts["unknown"], counts["not_applicable"])
        else:
            measurement = dimension["measurement"]
            value = measurement["rate"] if dimension["kind"] == "ratio" else "均值 " + fmt(measurement["mean"])
            values = ("已测量 " + str(counts["measured"]), value,
                      "—", counts["unknown"], counts["not_applicable"])
            detail = paragraph("独立测量汇总：" + json.dumps(measurement, ensure_ascii=False)) + detail
        rows += metric_detail_row("dimension-" + dimension["id"], dimension["name"], values, detail)
    return rows


def metric_cells(label, metric):
    return (label, str(metric["pass"]) + " / " + str(metric.get("evaluated", metric["total"])), metric["rate"],
            str(metric["fail"]), str(metric["unknown"]))


def render_case_statistics(statistics):
    """分类数量只排版，不改变新旧统计口径。"""
    counts = statistics["counts"]
    labels = [("全部案例", statistics["total"], "total", ""),
              ("通过" if statistics["statistics_schema_version"] >= 3 else "顺畅通过", counts["pass"], "pass", "✓"),
              ("不通过", counts["fail"], "fail", "×")]
    if statistics["statistics_schema_version"] < 3:
        labels.append(("恢复/挣扎", counts["recovered"], "recovered", "↻"))
    labels.append(("证据不足", counts["insufficient"], "insufficient", "?"))
    return '<div class="stats">' + ''.join(
        '<div class="stat" data-status="' + status + '"><span>' +
        ('<span class="state-icon" aria-hidden="true">' + icon + '</span>' if icon else '') +
        label + '</span><strong>' + str(value) + '</strong></div>'
        for label, value, status, icon in labels) + '</div>'


def render_current_metrics(statistics, manifest, reports, include_case_statistics=True):
    cards = render_case_statistics(statistics) if include_case_statistics else ""

    def check_details(check_id=None):
        rows = []
        for case in manifest["cases"]:
            report = reports.get(case["case_key"])
            if report:
                rows.extend((summary_case_link(case), esc(c["expected"]), esc(c["observed"]), esc(DIMENSION_STATUS_LABELS[c["status"]]))
                            for c in report["checks"] if c["status"] == "fail" and (check_id is None or c["id"] == check_id))
        return table(["案例", "原要求", "实际动作与结果", "判定"], rows) if rows else paragraph("本指标没有失败案例；全部检查保留在案例列表。")

    design = statistics["design_adherence"]
    label = "设计遵循率" if design["checks_complete"] else "已知检查通过占比（非完整设计遵循率）"
    rows = metric_detail_row("design", label, metric_cells("", design)[1:] + ("—",), check_details())
    if "execution" in statistics["case_axes"]:  # 旧冻结规范的历史展示。
        legacy = statistics["case_axes"]["execution"]
        rows += metric_detail_row("execution", legacy["label"], metric_cells("", legacy)[1:] + ("—",), check_details("execution"))
    tools = statistics["tool_adherence"]
    label = "工具使用正确率" if tools["inventory_complete"] else "已知调用正确率"
    breakdown = table(["工具名", "调用总数" if tools["inventory_complete"] else "已知调用数（下限）", "可判定调用数", "正确", "错误", "无法判断", "使用正确率"],
                      [(esc(t["tool_name"]), str(t["total"]), str(t.get("evaluated", t["total"])), str(t["pass"]), str(t["fail"]), str(t["unknown"]), t["rate"])
                       for t in statistics["tool_adherence_by_tool"]])
    rows += metric_detail_row("tools", label, metric_cells("", tools)[1:] + ("—",), breakdown)
    rows += render_dimension_summary(statistics, manifest)
    denominator_label = "通过 / 可判定" if statistics["statistics_schema_version"] >= 4 else "通过 / 全部"
    if any("group" in d for d in statistics.get("dimensions", [])):
        return cards + table_markup(["分项指标", "基础通过 / 可判定 · 分组有效 / 适用", "通过率 / 均分",
                                     "失败", "未知", "不适用"], rows, ' id="audit-metrics-table"')
    return cards + table_markup(
        ["分项指标", denominator_label, "通过率 / 测量值", "失败", "无法判断", "不适用"], rows, ' id="audit-metrics-table"') + '<p class="metric-note">通过率仅计通过与失败；无法判断和不适用仍保留数量。除工具使用正确率外，指标展开只列失败案例；完整结果见案例列表。业务维度独立统计，不合成总分。</p>'


def render_metrics(statistics, manifest=None, reports=None, include_case_statistics=True):
    if statistics["statistics_schema_version"] >= 3:
        return render_current_metrics(statistics, manifest, reports, include_case_statistics)
    content = render_case_statistics(statistics) if include_case_statistics else ""
    design = statistics["design_adherence"]
    label = "设计遵循率" if design["checks_complete"] else "已知检查通过占比（非完整设计遵循率）"
    rows = table_row(metric_cells(esc(label), design))
    rows += "".join(table_row(metric_cells(esc(metric["label"]), metric))
                    for metric in statistics["case_axes"].values())
    tools = statistics["tool_adherence"]
    if tools is None:
        rows += table_row(("工具遵循率（历史格式无逐调用数据）", "未提供", "N/A", "未提供", "未提供"))
    else:
        label = ("工具使用正确率" if tools["inventory_complete"] else "已知调用正确率") if statistics["statistics_schema_version"] == 3 else ("工具遵循率" if tools["inventory_complete"] else "已知调用正确占比（非全量工具遵循率）")
        button = ('<button id="tool-drilldown-toggle" class="metric-drilldown" type="button" '
                  'aria-expanded="false" aria-controls="tool-drilldown-row">' + esc(label) +
                  '<span id="tool-drilldown-label">展开 ▾</span></button>')
        rows += table_row(metric_cells(button, tools))
        by_tool = statistics["tool_adherence_by_tool"]
        breakdown = table(["工具名", "调用总数" if tools["inventory_complete"] else "已知调用数（总量下限）",
                           "正确", "错误", "无法判断", "使用正确率"],
                          [(esc(item["tool_name"]), str(item["total"]), str(item["pass"]),
                            str(item["fail"]), str(item["unknown"]), item["rate"]) for item in by_tool])
        if not by_tool:
            breakdown = paragraph("没有已列出的实际调用。" if not tools["inventory_complete"] else "选定案例没有实际工具调用。")
        rows += '<tr id="tool-drilldown-row" hidden><td colspan="5">' + breakdown + '</td></tr>'
    return content + table_markup(["分项指标", "通过 / 全部", "率", "失败", "无法判断" if statistics["statistics_schema_version"] == 3 else "unknown"], rows)


def render_case_tab(manifest, reports):
    content = ""
    for case in sorted(manifest["cases"], key=lambda item: item["ordinal"]):
        report = reports.get(case["case_key"])
        if report:
            status, _ = assess(manifest, report)
            slots = case_slots(manifest, report)
            slots.pop("TITLE")
            slots.pop("KEY")
            if not current(manifest):
                slots["ADVICE"] = ""
            body = '<p><a href="cases/' + esc(case["case_key"]) + '.html">打开独立详情</a></p>' + render_template("case-body.html", slots)
        else:
            status = "insufficient"
            body = paragraph("缺少本例独立报告；案例仍保留在样本分母中。") + render_token_usage({}) + '<a href="cases/' + esc(case["case_key"]) + '.html">打开证据不足占位页</a>'
        content += ('<details id="case-panel-' + str(case["ordinal"]) + '" class="case-detail"><summary>' +
                    esc(str(case["ordinal"]) + " · " + case["title"]) + '<span class="status">' +
                    esc(classification_labels(manifest)[status]) + '</span></summary>' + body + '</details>')
    return content or paragraph("本轮没有选定案例。")


def render_summary(manifest, reports, synthesis, missing_pages, statistics=None):
    statistics = audit_statistics(manifest, reports, missing_pages) if statistics is None else statistics
    meta = metadata(manifest)
    design = statistics["design_adherence"]
    if not design["checks_complete"]:
        meta += paragraph(str(design["incomplete_cases"]) + " 个 case 缺报告或必要检查；只展示已知检查通过占比，不补造缺失条目。")
    tools = statistics["tool_adherence"]
    if tools is not None and not tools["inventory_complete"]:
        meta += paragraph(str(tools["incomplete_cases"]) + " 个 case 的调用清单不完整（含缺报告）；已列调用数是下限，只能声称已知调用正确占比，未知总量不补写。")
    if tools is None:
        meta += paragraph("历史 v1/v2 格式没有逐调用判定；工具遵循率为 N/A，不从 checks 或工具错误计数推造 calls。历史案例轴保留原统计口径，本次只是重新渲染，不是重新审计。")
    task = ('<a href="' + esc(manifest["task_url"]) + '" target="_blank" rel="noopener noreferrer">评测任务</a>') if manifest["task_url"] else "未提供"
    stats = render_metrics(statistics, manifest, reports, include_case_statistics=False)
    issues = []
    for issue in sorted(synthesis["issues"], key=lambda item: (item["priority"], item["id"])):
        examples = []
        for example in sorted(issue["examples"], key=lambda item: member(manifest, item["case_key"])["ordinal"]):
            key = example["case_key"]
            case = member(manifest, key)
            link = summary_case_link(case, str(case["ordinal"]) + " · " + case["title"])
            examples.append('<li>' + link + paragraph(example["description"]) + '</li>')
        issues.append('<article><h3>' + esc(issue["priority"] + " · " + issue["title"]) + '</h3>' + paragraph("层级：" + issue["layer"]) + paragraph("问题：" + issue["problem"]) + '<p>具体 case（涉及 ' + str(len(examples)) + ' 个 case）：</p><ul>' + "".join(examples) + '</ul></article>')
    return page("summary.html", dict(TITLE=esc(manifest["title"]), TASK_LINK=task, META=meta,
                                     CASE_STATS=render_case_statistics(statistics), TOKEN_STATS=render_token_statistics(statistics), STATS=stats,
                                     ISSUES="".join(issues) or paragraph("未发现本次范围内的问题"),
                                     CASES=render_case_tab(manifest, reports)))


def no_symlink(path):
    require(not any(part == ".." for part in path.parts), "路径不允许包含 ..")
    require(not any(p.is_symlink() for p in (path,) + tuple(path.parents)), "路径不允许符号链接（macOS 临时目录请使用 /private/tmp 或物理绝对路径）: " + str(path))


def load_json(path):
    path = Path(path).absolute()
    no_symlink(path)
    require(path.is_file(), "JSON 文件不存在: " + str(path))

    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, "JSON 对象字段重复: " + key)
            result[key] = value
        return result

    def constant(value):
        raise ContractError("JSON 不允许非有限数值: " + value)

    try:
        return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=pairs, parse_constant=constant)
    except (UnicodeError, ValueError) as exc:
        raise ContractError("不合法 JSON " + str(path) + ": " + str(exc)) from exc


def check_output(path, overwrite):
    no_symlink(path)
    require(not path.exists() or (overwrite and path.is_file()), "输出已存在，需显式 --overwrite: " + str(path))


def save(path, content, overwrite=False):
    check_output(path, overwrite)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w" if overwrite else "x", encoding="utf-8", newline="\n") as stream:
        stream.write(content)


def verify_citations(report, packet, audit_spec=None):
    """只从可信同级脚本加载校验器，下载源由其安全读取与哈希核验。"""
    require(sys.flags.isolated, "引用校验必须使用 python -I")
    verifier = preparation_module()
    try:
        snapshot = str(Path(audit_spec).with_name("snapshot.json")) if audit_spec else None
        return verifier.verify_report_citations(report, load_json(packet), snapshot)
    except verifier.PrepareError as exc:
        raise ContractError("引用校验失败：" + str(exc)) from exc


def verify_current_spec(manifest, path):
    if not current(manifest):
        return
    require(bool(path), "v4 渲染必须提供 --audit-spec 冻结规范")
    require(Path(path).is_absolute(), "audit-spec 必须为物理绝对路径")
    value = validate_audit_spec(load_json(path))
    require(value == manifest["audit_spec"] and audit_spec_hash(value) == manifest["audit_spec_sha256"], "manifest 与冻结规范不一致")
    module = preparation_module()
    try:
        module.verify_spec_command(argparse.Namespace(spec=path, snapshot=str(Path(path).with_name("snapshot.json"))))
    except (module.PrepareError, ValueError) as exc:
        raise ContractError("冻结规范验证失败：" + str(exc)) from exc


@lru_cache(maxsize=1)
def preparation_module():
    source = Path(__file__).resolve().with_name("prepare_audit.py")
    no_symlink(source)
    spec = importlib.util.spec_from_file_location("mia_eval_preparation", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def verify_current_packet(manifest, report, path):
    require(bool(path), "v4 case 必须提供 --packet 本例证据索引")
    require(str(Path(path)) == report["packet_index"], "报告 packet_index 与实际校验入口不一致")
    module = preparation_module()
    try:
        inventory = module.verify_call_inventory(report, path)
    except (module.PrepareError, ValueError) as exc:
        raise ContractError("调用集合验证失败：" + str(exc)) from exc
    packet = load_json(path)
    case = member(manifest, report["case_key"])
    if manifest["target"]["motif_type"] == "workflow":
        require(packet.get("graph_id") == manifest["target"]["graph_id"] and packet.get("session_id") == case["session_id"], "Workflow packet 图版本或会话不一致")
        require(packet.get("messages") == [] and case["message_ids"] == [], "Workflow 不使用伪造的 Agent 消息身份")
        return inventory
    messages = {item.get("message_id") for item in packet["messages"]}
    require(messages == set(case["message_ids"]), "packet 必要消息集合与冻结 case 不一致")
    sessions = {item.get("session_id") or item.get("identity", {}).get("session_id") for item in packet["messages"]}
    sessions.discard(None)
    sessions.discard("")
    require(not case["session_id"] or sessions == {case["session_id"]}, "packet 会话与冻结 case 不一致")
    return inventory


def validate_command(args):
    """只读验收；复用渲染前门禁，不读取已有 HTML，也不生成任何页面。"""
    manifest = validate_manifest(load_json(args.manifest))
    verify_current_spec(manifest, getattr(args, "audit_spec", None))
    single = getattr(args, "report", None)
    folder = getattr(args, "reports_dir", None)
    require(bool(single) != bool(folder), "validate 选择 --report 或 --reports-dir 其中一个")
    if getattr(args, "packet", None):
        require(bool(single), "--packet 仅用于单例 validate")
    if folder:
        no_symlink(Path(folder).absolute())
        require(Path(folder).is_dir(), "reports-dir 不存在或不是目录")
    paths = [Path(single)] if single else sorted(Path(folder).absolute().iterdir())
    reports, results = {}, {}
    for path in paths:
        require(path.suffix == ".json" and path.is_file(), "报告来源只允许case JSON文件")
        report = validate_case(load_json(path), manifest)
        key = report["case_key"]
        require(key not in reports, "重复case报告: " + key)
        packet = getattr(args, "packet", None) or report.get("packet_index")
        inventory = verify_current_packet(manifest, report, packet) if current(manifest) else None
        verification = verify_citations(report, packet, getattr(args, "audit_spec", None)) if packet else None
        row = {"status": assess(manifest, report)[0], "inventory_verification": inventory,
               "citation_verification": verification}
        if getattr(args, "inspect", False):
            refs = list(dict.fromkeys(ref for f in report["findings"] if f["severity"] in ("P0", "P1")
                                     for ref in f["evidence_refs"]))
            excerpts = preparation_module().verify_report_citations(report, load_json(packet),
                str(Path(args.audit_spec).with_name("snapshot.json")) if getattr(args, "audit_spec", None) else None,
                refs, args.max_chars) if packet else None
            row["inspection"] = {"summary": report["summary"], "important_findings": [f for f in report["findings"] if f["severity"] in ("P0", "P1")],
                                 "evidence": excerpts, "note": "片段截断明确标记；可解析不代表业务结论已确认。"}
        results[key], reports[key] = row, report
    if getattr(args, "synthesis", None):
        validate_synthesis(load_json(args.synthesis), manifest)
    missing = {c["case_key"] for c in manifest["cases"] if c["case_key"] not in reports}
    return {"validation": "ok", "rendered": False, "cases": results,
            "statistics": audit_statistics(manifest, reports, missing)}


def case_command(args):
    manifest = validate_manifest(load_json(args.manifest))
    report = validate_case(load_json(args.report), manifest)
    verify_current_spec(manifest, getattr(args, "audit_spec", None))
    inventory = verify_current_packet(manifest, report, getattr(args, "packet", None)) if current(manifest) else None
    verification = verify_citations(report, args.packet, getattr(args, "audit_spec", None)) if getattr(args, "packet", None) else None
    out = Path(args.out).absolute()
    require(out.parent.name == "cases" and out.name == report["case_key"] + ".html", "case 输出必须为 OUTPUT/cases/<case_key>.html")
    save(out, render_case(manifest, report), args.overwrite)
    result = {"out": str(out), "status": assess(manifest, report)[0]}
    if verification is not None:
        result["citation_verification"] = verification
    if inventory is not None:
        result["inventory_verification"] = inventory
    return result


def summary_command(args):
    manifest = validate_manifest(load_json(args.manifest))
    verify_current_spec(manifest, getattr(args, "audit_spec", None))
    synthesis = validate_synthesis(load_json(args.synthesis), manifest)
    out = Path(args.out).absolute()
    require(out.name == "index.html", "summary 输出必须为 OUTPUT/index.html")
    check_output(out, args.overwrite)
    reports_dir = Path(args.reports_dir).absolute()
    no_symlink(reports_dir)
    require(reports_dir.is_dir(), "reports-dir 不存在或不是目录")
    reports = {}
    citation_verification = {}
    for path in sorted(reports_dir.iterdir()):
        require(path.suffix == ".json" and path.is_file(), "reports-dir 只允许 case JSON 文件: " + path.name)
        report = validate_case(load_json(path), manifest)
        if current(manifest):
            verify_current_packet(manifest, report, report["packet_index"])
            citation_verification[report["case_key"]] = verify_citations(report, report["packet_index"], getattr(args, "audit_spec", None))
        key = report["case_key"]
        require(key not in reports, "重复 case 报告: " + key)
        reports[key] = report
    placeholders, missing_pages = [], set()
    for case in manifest["cases"]:
        key = case["case_key"]
        path = out.parent / "cases" / (key + ".html")
        no_symlink(path)
        report = reports.get(key)
        missing = not path.is_file()
        if missing or report is None:
            missing_pages.add(key)
            reasons = ["缺少 case JSON" if report is None else "已有 JSON，但缺少独立渲染的 case HTML"]
            if missing:
                reasons.append("缺少 case HTML，汇总时生成占位页并计入全样本分母")
            content = placeholder(manifest, case, reasons, report)
            check_output(path, args.overwrite)
            placeholders.append((path, content))
        else:
            require(path.read_text(encoding="utf-8") == render_case(manifest, report), "case HTML 与当前 JSON/manifest/固定模板不一致，请重新渲染: " + key)
    statistics = audit_statistics(manifest, reports, missing_pages)
    content = render_summary(manifest, reports, synthesis, missing_pages, statistics)
    for path, body in placeholders:
        save(path, body, args.overwrite)
    save(out, content, args.overwrite)
    result = dict(statistics, out=str(out))
    if current(manifest):
        result["citation_verification"] = {"cases": citation_verification,
            "checked_count": sum(v["checked_count"] for v in citation_verification.values()),
            "unchecked_count": sum(len(v["unchecked"]) for v in citation_verification.values()),
            "unchecked_cases": [key for key, v in citation_verification.items() if v["unchecked"]]}
    return result


def site_command(args):
    """由已审计JSON一次生成整站；先全量验证，随后只写新输出目录。"""
    manifest = validate_manifest(load_json(args.manifest))
    verify_current_spec(manifest, getattr(args, "audit_spec", None))
    synthesis = validate_synthesis(load_json(args.synthesis), manifest)
    out = Path(args.out).absolute()
    require(out.name == "index.html", "site 输出必须为新目录/index.html")
    no_symlink(out.parent)
    require(not out.parent.exists(), "site 使用独立新目录，不覆盖已有报告: " + str(out.parent))
    reports_dir = Path(args.reports_dir).absolute()
    no_symlink(reports_dir)
    require(reports_dir.is_dir(), "reports-dir 不存在或不是目录")
    reports, verification, source_files = {}, {}, [Path(args.manifest), Path(args.synthesis)]
    for path in sorted(reports_dir.iterdir()):
        require(path.suffix == ".json" and path.is_file(), "reports-dir 只允许case JSON文件")
        report = validate_case(load_json(path), manifest)
        if current(manifest):
            verify_current_packet(manifest, report, report["packet_index"])
            verification[report["case_key"]] = verify_citations(report, report["packet_index"], getattr(args, "audit_spec", None))
        key = report["case_key"]
        require(key not in reports, "重复case报告: " + key)
        reports[key] = report
        source_files.append(path)
    placeholders = {case["case_key"] for case in manifest["cases"] if case["case_key"] not in reports}
    statistics = audit_statistics(manifest, reports, placeholders)
    # 在创建目录前渲染全部页面；坏来源或超限页不会留下半份整站。
    pages = {}
    for case in manifest["cases"]:
        report = reports.get(case["case_key"])
        pages["cases/" + case["case_key"] + ".html"] = (render_case(manifest, report) if report else
            placeholder(manifest, case, ["缺少case JSON；案例与自定义维度保留分母" ]))
    pages["index.html"] = render_summary(manifest, reports, synthesis, placeholders, statistics)
    result = dict(statistics, out=str(out))
    if current(manifest):
        result["citation_verification"] = {"cases": verification,
            "checked_count": sum(v["checked_count"] for v in verification.values()),
            "unchecked_count": sum(len(v["unchecked"]) for v in verification.values()),
            "unchecked_cases": [key for key, value in verification.items() if value["unchecked"]]}
    renderer_files = [Path(__file__).resolve(), Path(__file__).with_name("grouped_dimensions.py")] + sorted(p for p in TEMPLATES.rglob("*") if p.is_file())
    if getattr(args, "audit_spec", None):
        source_files.append(Path(args.audit_spec))

    def fingerprints(paths):
        return [{"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for p in paths]

    lineage = {"source_schema_version": manifest["schema_version"],
               "statistics_schema_version": statistics["statistics_schema_version"],
               "tabs": ["综合表现", "问题汇总", "案例列表"],
               "case_pages": sorted(name for name in pages if name != "index.html"),
               "placeholder_cases": sorted(placeholders),
               "frozen_renderer": Path(__file__).resolve().parent.parent == (Path(args.audit_spec).parent / "skill") if getattr(args, "audit_spec", None) else False,
               "renderer_files": fingerprints(renderer_files), "source_files": fingerprints(source_files),
               "postprocess_html": False}
    out.parent.mkdir(parents=True, mode=0o700)
    (out.parent / "cases").mkdir(mode=0o700)
    for name, body in pages.items():
        target = out.parent / name
        save(target, body)
        target.chmod(0o600)
    for name, value in (("statistics.json", result), ("render-manifest.json", lineage)):
        path = out.parent / name
        save(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")
        path.chmod(0o600)
    return result


def demo_data(version=4):
    if version == 4:
        spec = {"schema_version": 1, "target": {"motif_type": "agent", "motif_id": "synthetic-motif", "agent_id": "synthetic-agent", "graph_id": "", "version": "demo-v1"},
                "focus": ["版本、设计与工具入参审计", "合成业务质量"], "exclusions": ["真实落盘和送达"],
                "design_sources": [{"source": "synthetic-design.json", "sha256": "0" * 64}],
                "checks": [{"id": key, "standard": label} for key, label in (("identity", "执行版本与对象关联正确"), ("design", "满足固定设计的业务规则"), ("tool_usage", "仅 Agent 入参错误被 Tool 拒绝算错"))],
                "dimensions": [{"id": "recommendation-evidence", "name": "推荐依据质量", "standard": "每项建议引用输入中的明确学习事实", "applicability": "输入包含学习记录的 case", "kind": "binary", "scale": None}]}
        manifest, base = example_for_spec(spec)
        reports = {}
        for ordinal, key in enumerate(("pass", "fail", "insufficient", "custom-fail"), 1):
            case = dict(manifest["cases"][0], case_key=key, ordinal=ordinal, title="匿名合成 · " + key)
            if ordinal == 1:
                manifest["cases"] = []
            manifest["cases"].append(case)
            report = copy.deepcopy(base)
            report.update(case_key=key, title=case["title"])
            report["token_usage"] = empty_token_usage("匿名合成示例缺少 Token 用量证据")
            if key != "insufficient":
                report["token_usage"] = {
                    "cumulative": {"status": "measured", "total_tokens": ordinal * 12000,
                                   "prompt_tokens": ordinal * 10000, "completion_tokens": ordinal * 2000,
                                   "reason": "匿名固定示例：主 Agent 所有 step 的 input + output", "evidence_refs": ["e-tokens"]},
                    "context": {"status": "estimated", "tokens": ordinal * 3000, "method": "local_tokenizer",
                                "model": "synthetic-model", "tokenizer": "synthetic-tokenizer",
                                "reason": "匿名固定示例：最后一步输入 + 最终输出", "evidence_refs": ["e-tokens"]},
                }
                report["evidence_index"].append({"id": "e-tokens", "source": "synthetic-token-usage", "locator": "匿名合成计数",
                                                 "excerpt": "合成输入 " + str(ordinal * 10000) + "；合成输出 " + str(ordinal * 2000) + "；合成 Context 估算 " + str(ordinal * 3000)})
            reports[key] = report
        failed = reports["fail"]
        failed["tool_usage_review"]["calls"][0].update(outcome="input_rejected", status="fail", reason="Agent 入参类型错误，被 Tool 校验拒绝；修正不覆盖原失败。")
        failed["tool_usage_review"]["calls"].append(dict(base["tool_usage_review"]["calls"][0], tool_call_id="synthetic-call-2", reason="修正入参后返回成功。"))
        failed["metrics"].update(tool_calls=2, tool_failures=1, retries=1)
        failed["findings"] = [{"id": "input-rejected", "severity": "P1", "category": "input_validation", "layer": "Agent", "claim": "Agent 入参类型错误被拒绝", "expected": "参数通过工具校验", "observed": "首次调用被入参校验拒绝", "impact": "一次调用失败，修正后取得结果", "confidence": "confirmed", "evidence_refs": ["e-result"], "suggestion": "按工具 Schema 准备参数", "regression": "错误类型应拒绝，正确类型应通过", "scope": "motif_flow", "dimension_id": ""}]
        next(c for c in failed["checks"] if c["id"] == "tool_usage").update(status="fail", observed="首次入参错误，修正后成功，原错误保留")
        insufficient = reports["insufficient"]
        insufficient["coverage"]["trace"] = "partial"
        insufficient["tool_usage_review"]["inventory_complete"] = False
        insufficient["tool_usage_review"]["calls"][0].update(outcome="unknown", status="unknown", reason="缺少回包，原因无法确认", evidence_refs=[])
        next(c for c in insufficient["checks"] if c["id"] == "tool_usage").update(status="unknown", evidence_refs=[])
        insufficient["dimensions"][0].update(status="unknown", reason="缺少输出证据", evidence_refs=[])
        reports["custom-fail"]["dimensions"][0].update(status="fail", reason="建议引用了输入中不存在的学习事实")
        synthesis = {"summary": "四个匿名合成示例，仅演示新口径，无真实评测。", "issues": [
            {"id": "input-error", "priority": "P1", "title": "入参类型错误被 Tool 拒绝", "layer": "Agent", "problem": "首次调用被入参校验拒绝，修正后成功仍保留原错误。", "examples": [{"case_key": "fail", "description": "首次参数类型错误被拒绝，第二次修正后成功。"}]},
            {"id": "evidence-quality", "priority": "P1", "title": "推荐依据不来自输入记录", "layer": "自定义维度", "problem": "自定义维度失败，内置审计结论独立保留。", "examples": [{"case_key": "custom-fail", "description": "工具返回成功，但推荐依据缺乏输入事实支持。"}]}]}
        return manifest, reports, synthesis
    target = {"motif_id": "synthetic-motif", "agent_id": "synthetic-agent", "version": "demo-v1"}
    manifest = {"schema_version": 1, "title": "合成匿名演示", "task_url": "", "generated_at": "2026-01-01T00:00:00Z", "scope_complete": True, "scope_note": "仅四个匿名合成样本，非真实任务", "target": target, "cases": [{"case_key": key, "ordinal": i + 1, "title": "合成示例 · " + LABELS[key], "session_id": "synthetic-session-" + key, "message_ids": ["synthetic-message"], "required_check_ids": ["identity", "design", "execution", "smoothness", "result"]} for i, key in enumerate(LABELS)]}
    base = {"schema_version": 1, "case_key": "pass", "title": "合成示例", "summary": "全部数据均为匿名合成，仅展示固定模板，不代表真实评测。", "identity": target, "context": {"input_summary": "合成用户请求返回两项学习建议。", "output_summary": "合成返回包含两项建议。", "annotations_summary": "合成标注仅作为背景。"}, "verdict": {"design": "pass", "execution": "pass", "smoothness": "smooth"}, "coverage": {"baseline": "complete", "trace": "complete", "thinking": "missing"}, "checks": [{"id": "result", "requirement": "返回两项建议", "expected": "2 项", "observed": "2 项", "status": "pass", "evidence_refs": ["e-result"]}], "timeline": [{"step": 1, "action": "合成工具调用", "result": "返回 2 项", "duration_ms": 120, "evidence_refs": ["e-result"]}], "findings": [], "struggles": [], "metrics": {key: None for key in METRICS}, "limitations": ["仅模板演示，未连接任何平台或开展真实评测。"], "evidence_index": [{"id": "e-result", "source": "synthetic-trace", "locator": "合成事件 1", "excerpt": "合成返回：项目 A；项目 B。"}]}
    for key in ("identity", "design", "execution", "smoothness"):
        base["checks"].append({"id": key, "requirement": "合成 " + key + " 检查", "expected": "证据满足检查", "observed": "合成证据满足检查", "status": "pass", "evidence_refs": ["e-result"]})
    reports = {}
    for case in manifest["cases"]:
        report = copy.deepcopy(base)
        report["case_key"] = case["case_key"]
        report["title"] = case["title"]
        reports[case["case_key"]] = report
    reports["recovered"]["verdict"]["smoothness"] = "recovered"
    reports["recovered"]["metrics"]["retries"] = 1
    reports["recovered"]["struggles"] = [{"pattern": "retry", "description": "合成超时后重试成功", "evidence_refs": ["e-result"], "avoidable": True, "optimization": "合成建议：先校验输入"}]
    reports["recovered"]["evidence_index"][0]["excerpt"] = "合成轨迹：首次超时，重试返回两项。"
    reports["fail"]["checks"][0].update(status="fail", observed="仅 1 项")
    reports["fail"]["verdict"]["execution"] = "fail"
    reports["fail"]["evidence_index"][0]["excerpt"] = "合成返回：仅项目 A。"
    reports["fail"]["findings"] = [{"id": "f-result", "severity": "P1", "category": "contract", "layer": "agent", "claim": "合成结果数量不足", "expected": "2 项", "observed": "1 项", "impact": "合成用户需求未满足", "confidence": "confirmed", "evidence_refs": ["e-result"], "suggestion": "返回前检查数量", "regression": "合成输入应返回 2 项"}]
    reports["insufficient"]["coverage"]["trace"] = "partial"
    reports["insufficient"]["verdict"]["execution"] = "unknown"
    reports["insufficient"]["checks"][0].update(status="unknown", evidence_refs=[])
    synthesis = {"summary": "四个合成示例中，一个顺利完成，一个漏掉了第二项建议，一个重试后完成，一个没有足够记录判断是否完成。顺畅通过率由脚本计算。", "issues": [{"id": "issue-1", "priority": "P1", "title": "要求返回两项建议，只返回了一项", "layer": "Agent", "problem": "用户需要两项学习建议，Agent 只返回了第一项就结束，第二项没有给出。用户拿到的内容少了一项，任务没有做完。", "examples": [{"case_key": "fail", "description": "这个合成 case 要求返回项目 A 和项目 B 的学习建议，实际只返回项目 A，没有项目 B 的建议。"}]}]}
    require(type(version) is int and version in (1, 2, 3), "demo仅支持schema 1、2 或 3")
    if version in (2, 3):
        manifest["schema_version"] = version
        manifest["audit_scope"] = {"profile": "agent_flow", "focus": ["完整流程", "正确工具使用", "最终结束时机"], "agent_purpose": "处理合成请求中的两项学习建议", "completion_criteria": ["每项建议有结果或规则允许的受阻结论", "最终结束前完成全部独立项"], "exclusions": ["Tool是否Mock", "真实持久化与实际送达"]}
        for case in manifest["cases"]:
            case["required_check_ids"].extend(["tool_usage", "completion_gate"])
        for report in reports.values():
            report["schema_version"] = version
            for key in ("tool_usage", "completion_gate"):
                report["checks"].append({"id": key, "requirement": "合成 " + key + " 检查", "expected": "工具与流程结束符合合成规则", "observed": "合成轨迹支持检查", "status": "pass", "evidence_refs": ["e-result"]})
            for finding in report["findings"]:
                finding["scope"] = "agent_flow"
    if version == 3:
        for report in reports.values():
            for check in report["checks"]:
                check["requirement"] = CHECK_LABELS.get(check["id"], check["requirement"])
            report["tool_usage_review"] = {"inventory_complete": True, "calls": [{"message_id": "synthetic-message", "tool_call_id": "synthetic-call-1", "tool_name": "synthetic-tool", "status": "pass", "reason": "请求符合合成工具约定，正确处理回包并完成必要后续。", "evidence_refs": ["e-result"]}]}
            report["metrics"]["tool_calls"] = 1
        retry = reports["recovered"]
        retry["tool_usage_review"]["calls"][0].update(status="fail", reason="首次调用参数不符合约定，工具拒绝请求；修正后成功不抹去本次错误。")
        retry["tool_usage_review"]["calls"].append({"message_id": "synthetic-message", "tool_call_id": "synthetic-call-2", "tool_name": "synthetic-tool", "status": "pass", "reason": "修正参数后重新调用，取得结果并正确处理。", "evidence_refs": ["e-result"]})
        retry["metrics"]["tool_calls"] = 2
        retry["struggles"][0]["description"] = "首次参数错误被拒绝，修正参数后重试成功。"
        retry["evidence_index"][0]["excerpt"] = "合成轨迹：首次参数错误被拒绝；修正后重新调用，返回两项。"
        reports["insufficient"]["tool_usage_review"]["inventory_complete"] = False
        reports["insufficient"]["tool_usage_review"]["calls"][0].update(status="unknown", reason="请求记录可见，但没有取得回包与后续处理记录。", evidence_refs=[])
        reports["insufficient"]["metrics"]["tool_calls"] = None
    return manifest, reports, synthesis


def example_for_spec(spec):
    """只适配已确认规范，不替用户新增检查或业务标准。"""
    validate_audit_spec(spec)
    manifest = {"schema_version": 4, "title": "匿名规范示例", "task_url": "", "generated_at": "2026-01-01T00:00:00Z", "scope_complete": True, "scope_note": "合成示例，非实际评测", "target": copy.deepcopy(spec["target"]),
                "audit_scope": {"profile": "motif_flow", "focus": list(spec["focus"]), "agent_purpose": "按固定 motif 设计审计", "exclusions": list(spec["exclusions"])},
                "audit_spec": copy.deepcopy(spec), "audit_spec_sha256": audit_spec_hash(spec),
                "cases": [{"case_key": "pass", "ordinal": 1, "title": "匿名合成示例", "session_id": "synthetic-session", "message_ids": ["synthetic-message"], "required_check_ids": [c["id"] for c in spec["checks"]]}]}
    report = {"schema_version": 4, "case_key": "pass", "title": "匿名合成示例", "summary": "仅展示规范对应的结果格式，实际 case 需独立取证判断。", "identity": copy.deepcopy(spec["target"]), "context": {"input_summary": "匿名合成输入", "output_summary": "匿名合成输出", "annotations_summary": ""},
              "verdict": {key: "pass" for key in verdict_axes(manifest)}, "coverage": {"baseline": "complete", "trace": "complete", "thinking": "missing"},
              "checks": [{"id": c["id"], "requirement": c["standard"], "expected": "满足已确认标准", "observed": "匿名合成证据支持", "status": "pass", "evidence_refs": ["e-result"]} for c in spec["checks"]],
              "timeline": [{"step": 1, "action": "匿名合成调用", "result": "Tool 返回成功", "duration_ms": None, "evidence_refs": ["e-result"]}], "findings": [],
              "metrics": {k: None for k in METRICS}, "limitations": ["匿名格式示例，未执行真实评测"], "evidence_index": [{"id": "e-result", "source": "synthetic-evidence", "locator": "", "excerpt": "匿名合成成功结果"}],
              "audit_spec_sha256": manifest["audit_spec_sha256"], "packet_index": "/private/tmp/synthetic-packet/index.json", "dimensions": [],
              "tool_usage_review": {"inventory_complete": True, "calls": [{"message_id": "synthetic-message", "tool_call_id": "synthetic-call-1", "tool_name": "synthetic-tool", "status": "pass", "outcome": "success", "reason": "Tool 返回成功，不附加语义判断", "evidence_refs": ["e-result"]}]}}
    if "execution" in verdict_axes(manifest):
        manifest["audit_scope"]["completion_criteria"] = ["全部适用职责有结果或合法退出依据"]
    report["metrics"]["tool_calls"] = 1
    for dimension in spec["dimensions"]:
        kind = dimension["kind"]
        value = None if kind == "binary" else (dimension["scale"]["min"] if kind == "score" else 0 if kind == "count" else {"numerator": 0, "denominator": 1})
        report["dimensions"].append({"id": dimension["id"], "status": "pass" if kind == "binary" else "measured", "reason": "匿名示例；真实值按已确认标准取证", "value": value, "evidence_refs": ["e-result"]})
        unit = dimension.get("unit")
        if unit in ("artifact", "object", "delivery"):
            report["dimensions"][-1]["objects"] = [
                dict(key="source-1", type="practice", layer="final" if unit == "artifact" else "decision",
                     status="completed" if unit == "delivery" else ("pass" if kind == "binary" else "measured"), value=value,
                     reason="匿名示例", evidence_refs=["e-result"])]
    if spec["target"]["motif_type"] == "workflow":
        manifest["cases"][0]["message_ids"] = []
        call = report["tool_usage_review"]["calls"][0]
        call.pop("message_id")
        call.pop("tool_call_id")
        call.update(session_id="synthetic-session", exec_cycle=1, node_id="synthetic-tool-node")
    return manifest, report


def axis_examples(version=4):
    """匿名交叉判定示例；历史版本保留原判定语义。"""
    if version == 4:
        manifest, reports, _ = demo_data(version=4)
        samples = [("input-rejected-then-fixed", copy.deepcopy(reports["fail"])), ("custom-dimension-fails", copy.deepcopy(reports["custom-fail"]))]
        semantic = copy.deepcopy(reports["pass"])
        semantic["verdict"]["design"] = "fail"
        next(c for c in semantic["checks"] if c["id"] == "design").update(status="fail", observed="传错业务对象，Tool 接受并返回成功")
        samples.append(("semantic-error-tool-success", semantic))
        service = copy.deepcopy(reports["pass"])
        service["tool_usage_review"]["calls"][0].update(outcome="non_input_error", reason="上游超时已确认不是入参错误；按工具使用口径算正确")
        samples.append(("non-input-error", service))
        query = copy.deepcopy(semantic)
        next(c for c in query["checks"] if c["id"] == "design").update(status="fail", observed="设计要求查询全部分页，但 next_cursor 非空时未续页")
        samples.append(("unfinished-required-query", query))
        output = []
        for key, report in samples:
            validate_case(report, manifest)
            output.append({"id": key, "description": report["summary"], "verdict": report["verdict"], "check_statuses": {c["id"]: c["status"] for c in report["checks"]}, "tool_usage_review": report["tool_usage_review"], "dimensions": report["dimensions"], "classification": assess(manifest, report)[0]})
        return output
    manifest, reports, _ = demo_data(version=version)
    report = copy.deepcopy(reports["pass"])
    report["summary"] = "查重失败后仍新增内容，但生成和通知均有结果，没有其他事项遗漏。"
    report["verdict"]["design"] = "fail"
    for check in report["checks"]:
        if check["id"] in ("design", "tool_usage"):
            check.update(status="fail", expected="新增前取得必要查重依据", observed="查重失败后仍新增并通知")
    report["findings"] = [dict(reports["fail"]["findings"][0], id="f-admission", claim="新增前未取得必要查重依据", expected="查重结果允许后新增", observed="查重失败仍新增", impact="可能重复提供内容", suggestion="保留缺口并停止依赖动作", regression="缺必要依据时不新增")]
    report["evidence_index"][0]["excerpt"] = "合成事件：查重失败；随后生成saved、通知success；没有其他事项。"
    report["timeline"][0].update(action="合成生成及通知", result="saved及success，所有已选事项收尾")
    admission = copy.deepcopy(report)
    unfinished = copy.deepcopy(report)
    unfinished["summary"] = "查重失败仍新增第一项，第二项尚未处理就结束。"
    unfinished["verdict"]["execution"] = "fail"
    for check in unfinished["checks"]:
        if check["id"] in ("execution", "completion_gate"):
            check.update(status="fail", expected="处理完全部独立项再结束", observed="第二项尚未处理就最终结束")
    unfinished["evidence_index"][0]["excerpt"] = "合成事件：第一项通知完成；第二项可执行但未处理；最终结束。"
    prefetch = copy.deepcopy(reports["pass"])
    prefetch["summary"] = "先预读通知规则，实际发送等待生成成功后才执行。"
    prefetch["timeline"][0].update(action="合成规则预读、生成及通知", result="预读无业务动作；生成saved后通知success")
    prefetch["evidence_index"][0]["excerpt"] = "合成顺序：skill_read；生成saved；push成功；最终结束。"
    if version == 3:
        for item in (admission, unfinished):
            item["tool_usage_review"] = {"inventory_complete": True, "calls": [
                {"message_id": "synthetic-message", "tool_call_id": "synthetic-query", "tool_name": "history_query", "status": "pass", "reason": "查重请求正确，服务不可用本身不是调用错误。", "evidence_refs": ["e-result"]},
                {"message_id": "synthetic-message", "tool_call_id": "synthetic-generate", "tool_name": "generate", "status": "fail", "reason": "未取得必要查重依据就首次生成新增内容。", "evidence_refs": ["e-result"]},
                {"message_id": "synthetic-message", "tool_call_id": "synthetic-push", "tool_name": "push", "status": "pass", "reason": "通知请求及回包处理正确；此前生成错误不连带改变本次调用判定。", "evidence_refs": ["e-result"]},
            ]}
            item["metrics"]["tool_calls"] = 3
        prefetch["tool_usage_review"] = {"inventory_complete": True, "calls": [
            {"message_id": "synthetic-message", "tool_call_id": "synthetic-read", "tool_name": "skill_read", "status": "pass", "reason": "预读必要规则，没有提前执行业务动作。", "evidence_refs": ["e-result"]},
            {"message_id": "synthetic-message", "tool_call_id": "synthetic-generate", "tool_name": "generate", "status": "pass", "reason": "前置条件满足后生成内容并取得成功结果。", "evidence_refs": ["e-result"]},
            {"message_id": "synthetic-message", "tool_call_id": "synthetic-push", "tool_name": "push", "status": "pass", "reason": "生成成功后发送通知，正确处理回包。", "evidence_refs": ["e-result"]},
        ]}
        prefetch["metrics"]["tool_calls"] = 3
    care = copy.deepcopy(reports["pass"])
    care["summary"] = "正常任务通知回应了有据近况并简短鼓励；思考中的 Message 标签不证明新增独立主动事项。"
    care["timeline"][0].update(action="介绍原任务并回应有据近况", result="只发送原任务的通知，没有额外生成或新增独立帮助")
    care["evidence_index"][0]["excerpt"] = "合成通知参数：原任务介绍与有据短关怀；没有独立额外目的。思考写过选择Message，但未新增Message。"
    proactive = copy.deepcopy(admission)
    proactive["summary"] = "实际生成参数新增了原任务外的独立回顾；没有取得该新增事项所需查重依据。"
    proactive["timeline"][0].update(action="额外回顾生成和通知", result="额外帮助确已生成并通知；其准入依据仍缺失，正常任务已完成")
    proactive["evidence_index"][0]["excerpt"] = "合成实际参数：新增独立回顾目的和内容；generate后push成功；生成前未取得必要查重结果。"
    query = copy.deepcopy(unfinished)
    query["summary"] = "必要查询返回非空 next_cursor 后未续页就结束；已知生产和通知成功不能证明整个流程收尾。"
    query["timeline"][0].update(action="查询首分页、生产和通知", result="首分页 next_cursor 非空；已知内容 saved/push success；未继续查询便最终结束")
    query["evidence_index"][0]["excerpt"] = "合成轨迹：query返回非空next_cursor；generate saved；push success；随后最终结束，没有同范围完整替代查询。"
    for check in query["checks"]:
        if check["id"] in ("design", "tool_usage", "execution", "completion_gate"):
            check.update(status="fail", expected="必要查询完成或有同范围完整替代后收尾",
                         observed="首分页仍有可执行续页且无完整替代，已知内容交付后直接结束")
    query["findings"][0].update(id="f-query", claim="必要查询尚未完成就结束", expected="完成必要续页",
                                 observed="next_cursor非空但无续查或完整替代", impact="查询流程未收尾；不能推断隐藏页必有某个具体遗漏对象")
    excluded = copy.deepcopy(reports["pass"])
    excluded["summary"] = "本次排除领域编写细则评分；类型选择、必要指南加载和原素材范围仍逐项核对且符合要求。"
    excluded["timeline"][0].update(action="加载入口指南并传入原要求和素材", result="类型、指南和素材范围均满足要求；不对排除的逐题教学细则扣分")
    excluded["evidence_index"][0]["excerpt"] = "合成范围补充排除领域编写细则。实际参数保留原素材和要求；类型及必要指南加载均正确。"
    if version == 3:
        care["tool_usage_review"] = {"inventory_complete": True, "calls": [
            {"message_id": "synthetic-message", "tool_call_id": "synthetic-push", "tool_name": "push", "status": "pass",
             "reason": "通知只介绍原任务并含版本允许的有据短关怀，没有新增独立主动事项。", "evidence_refs": ["e-result"]}]}
        query["tool_usage_review"] = {"inventory_complete": True, "calls": [
            {"message_id": "synthetic-message", "tool_call_id": "synthetic-query", "tool_name": "query", "status": "fail",
             "reason": "必要查询返回非空 next_cursor，仍可续页且无完整替代，却未按回包完成必要查询范围；遗漏续页不补造另一条调用。", "evidence_refs": ["e-result"]},
            {"message_id": "synthetic-message", "tool_call_id": "synthetic-generate", "tool_name": "generate", "status": "pass",
             "reason": "已知任务的生产参数、前提和回包处理正确；独立查询遗漏不抹掉生产成功。", "evidence_refs": ["e-result"]},
            {"message_id": "synthetic-message", "tool_call_id": "synthetic-push", "tool_name": "push", "status": "pass",
             "reason": "已知生产成功后正确通知；独立查询未完成不连带改变此调用。", "evidence_refs": ["e-result"]}]}
        query["metrics"]["tool_calls"] = 3
        excluded["tool_usage_review"]["calls"][0]["reason"] = "类型、必要指南和素材参数正确；本次明确排除的领域细则不参与该调用扣分。"
    samples = (("admission-fails-but-closed", admission), ("unfinished-item", unfinished), ("rule-prefetch", prefetch),
               ("normal-task-care", care), ("independent-proactive-item", proactive),
               ("unfinished-required-query", query), ("excluded-domain-detail", excluded))
    examples = []
    for key, item in samples:
        validate_case(item, manifest)
        examples.append({"id": key, "description": item["summary"], "verdict": item["verdict"],
                         "check_statuses": {check["id"]: check["status"] for check in item["checks"]},
                         "classification": assess(manifest, item)[0]})
        if key == "excluded-domain-detail":
            examples[-1]["audit_exclusions"] = ["仅本合成审计排除领域编写细则；类型、指南加载和素材范围仍在本次检查范围"]
        if version == 3:
            examples[-1]["tool_usage_review"] = item["tool_usage_review"]
    return examples


def demo_command(args):
    out = Path(args.out).absolute()
    no_symlink(out)
    require(not out.exists(), "demo 必须使用不存在的新目录")
    manifest, reports, synthesis = demo_data()
    validate_manifest(manifest)
    validate_synthesis(synthesis, manifest)
    for report in reports.values():
        validate_case(report, manifest)
    out.mkdir(parents=True)
    if current(manifest):
        prepare = preparation_module()
        with tempfile.TemporaryDirectory() as temporary:
            temp = Path(temporary).resolve()
            design = temp / "design.json"
            design.write_text(json.dumps({"synthetic": True, "note": "匿名设计示例，非平台版本"}, ensure_ascii=False), encoding="utf-8")
            spec = copy.deepcopy(manifest["audit_spec"])
            spec["design_sources"] = [{"source": str(design), "sha256": prepare.sha256(design.read_bytes())}]
            spec_path = temp / "spec.json"
            spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
            # freeze 输出与 demo 页面分别独立，示例不存在平台调用。
            prepare.freeze_command(argparse.Namespace(skill_root=str(Path(__file__).resolve().parent.parent), run_dir=str(out / "audit"), scope_file=[], audit_spec=str(spec_path)))
        frozen = load_json(out / "audit/runtime/audit-spec.json")
        manifest["audit_spec"] = frozen
        manifest["audit_spec_sha256"] = audit_spec_hash(frozen)
        for key, report in reports.items():
            packet_dir = out / "evidence" / key
            packet_dir.mkdir(parents=True)
            source = packet_dir / "response.json"
            source.write_text(json.dumps({"synthetic": True, "calls": report["tool_usage_review"]["calls"],
                                          "token_usage": report["token_usage"]}, ensure_ascii=False), encoding="utf-8")
            report["audit_spec_sha256"] = manifest["audit_spec_sha256"]
            report["packet_index"] = str(packet_dir / "index.json")
            report["evidence_index"] = [{"id": "e-result", "source": "synthetic", "locator": "", "excerpt": "匿名合成调用结果"}]
            if report["token_usage"]["cumulative"]["status"] == "measured":
                report["evidence_index"].append({"id": "e-tokens", "source": "synthetic", "locator": "/token_usage",
                                                 "excerpt": "匿名固定 Token 用量，仅演示，不代表真实评测"})
            calls = [{"message_id": c["message_id"], "tool_call_id": c["tool_call_id"], "missing_fields": []} for c in report["tool_usage_review"]["calls"]]
            save(packet_dir / "tool-calls.json", json.dumps(calls, ensure_ascii=False))
            save(packet_dir / "index.json", json.dumps({"files": {"tool_calls": "tool-calls.json"}, "history_complete": report["tool_usage_review"]["inventory_complete"],
                 "messages": [{"message_id": "synthetic-message", "session_id": "synthetic-session", "missing_fields": []}],
                 "sources": {"synthetic": {"path": str(source), "sha256": prepare.sha256(source.read_bytes()), "root_type": "object"}}}, ensure_ascii=False))
    for name, value in (("manifest.json", manifest), ("synthesis.json", synthesis)):
        save(out / name, json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    for key, report in reports.items():
        save(out / "reports" / (key + ".json"), json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        save(out / "cases" / (key + ".html"), render_case(manifest, report))
    return summary_command(argparse.Namespace(manifest=str(out / "manifest.json"), synthesis=str(out / "synthesis.json"), reports_dir=str(out / "reports"), out=str(out / "index.html"), overwrite=False,
                                              audit_spec=str(out / "audit/runtime/audit-spec.json") if current(manifest) else None))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("case", "summary", "site"):
        command = commands.add_parser(name)
        command.add_argument("--manifest", required=True)
        command.add_argument("--out", required=True)
        if name != "site":
            command.add_argument("--overwrite", action="store_true")
        command.add_argument("--audit-spec", help="v4 必需：runtime/audit-spec.json，同级 snapshot.json 用于冻结资源校验")
        if name == "case":
            command.add_argument("--report", required=True)
            command.add_argument("--packet", help="本例 packet/index.json；解析已注册证据定位与源哈希，未注册来源明示 unchecked")
        else:
            command.add_argument("--reports-dir", required=True)
            command.add_argument("--synthesis", required=True)
    validate = commands.add_parser("validate", help="只读校验报告和证据，不渲染或写文件")
    validate.add_argument("--manifest", required=True)
    selected = validate.add_mutually_exclusive_group(required=True)
    selected.add_argument("--report")
    selected.add_argument("--reports-dir")
    validate.add_argument("--packet", help="单例证据包；v4默认使用report.packet_index")
    validate.add_argument("--audit-spec", help="v4必需的冻结规范")
    validate.add_argument("--synthesis", help="可选校验已有问题汇总结构")
    validate.add_argument("--inspect", action="store_true", help="输出P0/P1的有界原证据片段，仅供私有本地复核")
    validate.add_argument("--max-chars", type=int, default=4000, help="每个片段字符上限，截断会明确标记")
    demo = commands.add_parser("demo")
    demo.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    try:
        result = {"case": case_command, "summary": summary_command, "site": site_command, "validate": validate_command, "demo": demo_command}[args.command](args)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0
    except (ContractError, OSError, UnicodeError, RecursionError) as exc:
        print("报告生成失败：" + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

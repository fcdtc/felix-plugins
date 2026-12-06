#!/usr/bin/env python3
"""离线汇总主模型用量，并用已核实的本地 tokenizer 估算最终上下文。"""
import argparse
import hashlib
import json
import os
from pathlib import Path


def unknown(reason):
    return {
        "cumulative": {"status": "unknown", "total_tokens": None, "prompt_tokens": None,
                       "completion_tokens": None, "reason": reason, "evidence_refs": []},
        "context": {"status": "unknown", "tokens": None, "method": "", "model": "",
                    "tokenizer": "", "reason": reason, "evidence_refs": []},
    }


def natural(value):
    return type(value) is int and value >= 0


def references(value):
    return isinstance(value, list) and bool(value) and all(isinstance(x, str) and x.strip() for x in value)


def cumulative(rows, complete):
    result = unknown("主模型全部 invocation 的终态用量或覆盖确认缺失。 ")["cumulative"]
    if complete is not True or not isinstance(rows, list) or not rows:
        return result
    seen, prompt, completion, refs = set(), 0, 0, []
    for row in rows:
        if not isinstance(row, dict):
            return result
        key = row.get("invocation_id")
        usage = row.get("usage")
        if not isinstance(key, str) or not key.strip() or key in seen:
            result["reason"] = "invocation 身份缺失或重复；累计快照不能叠加。"
            return result
        seen.add(key)
        if (row.get("scope") != "main_agent" or row.get("terminal") is not True
                or not references(row.get("evidence_refs")) or not isinstance(usage, dict)):
            return result
        p, c = usage.get("prompt_tokens"), usage.get("completion_tokens")
        if not natural(p) or not natural(c):
            return result
        if "total_tokens" in usage and (not natural(usage["total_tokens"]) or usage["total_tokens"] != p + c):
            result["reason"] = "平台累计输入、输出与总量不一致，保留未知。"
            return result
        prompt += p
        completion += c
        refs.extend(row["evidence_refs"])
    return {"status": "measured", "total_tokens": prompt + completion,
            "prompt_tokens": prompt, "completion_tokens": completion,
            "reason": "主 Agent 全部选定 invocation 的终态输入与输出之和；不含工具内部模型。",
            "evidence_refs": list(dict.fromkeys(refs))}


def text_messages(messages):
    if not isinstance(messages, list) or not messages:
        return False
    # 只支持已按真实模型协议还原的纯文本消息；不估算图像、音频或不透明推理块。
    allowed = {"role", "content", "name", "tool_call_id", "tool_calls", "reasoning_content"}
    for message in messages:
        if not isinstance(message, dict) or set(message) - allowed:
            return False
        if message.get("role") not in ("system", "developer", "user", "assistant", "tool", "function"):
            return False
        if not isinstance(message.get("content", ""), str):
            return False
        if "reasoning_content" in message and not isinstance(message["reasoning_content"], str):
            return False
    return messages[-1].get("role") == "assistant" and isinstance(messages[-1].get("content"), str)


def estimate(context, tokenizer=None, tokenizer_label=""):
    result = unknown("缺少完整的最后一步输入、最终输出或匹配的本地 tokenizer。 ")["context"]
    if not isinstance(context, dict):
        return result
    model = context.get("model")
    if isinstance(model, str):
        result["model"] = model
    if (not isinstance(model, str) or not model.strip() or context.get("tokenizer_model") != model
            or context.get("model_match_verified") is not True or context.get("template_fields_verified") is not True):
        result["reason"] = "模型与 tokenizer 的对应关系未核实。"
        return result
    if (context.get("complete") is not True or context.get("text_only") is not True
            or not text_messages(context.get("messages")) or not references(context.get("evidence_refs"))):
        result["reason"] = "最终输入／输出不完整，或包含当前估算器不支持的非文本内容。"
        return result
    if "tools" not in context or not isinstance(context["tools"], list):
        result["reason"] = "缺少实际工具定义；无工具时也需显式提供空数组。"
        return result
    if tokenizer is None or not tokenizer_label:
        return result
    try:
        kwargs = {"tokenize": True, "add_generation_prompt": False}
        if context["tools"]:
            kwargs["tools"] = context["tools"]
        ids = tokenizer.apply_chat_template(context["messages"], **kwargs)
        if not isinstance(ids, list) or not all(natural(x) for x in ids):
            raise ValueError("tokenizer 未返回一维 token ID 列表")
    except Exception:
        result["reason"] = "本地 tokenizer 无可用聊天模板或无法处理实际消息／工具格式。"
        return result
    return {"status": "estimated", "tokens": len(ids), "method": "local_tokenizer",
            "model": model, "tokenizer": tokenizer_label,
            "reason": "按匹配的本地聊天模板编码最后一步完整输入及最终输出；含已还原的系统提示与工具定义。服务端封装、隐藏推理及结束后裁剪可能不同，不是平台实测或峰值。",
            "evidence_refs": list(dict.fromkeys(context["evidence_refs"]))}


def local_tokenizer(directory):
    """仅加载已有本地资源，不下载、不执行仓库自定义 Python。"""
    root = Path(directory).absolute()
    if not root.is_dir() or root.is_symlink() or any(p.is_symlink() for p in root.parents):
        raise ValueError("tokenizer 必须是无符号链接的本地物理目录")
    paths = sorted(root.rglob("*"))
    if any(p.is_symlink() for p in paths):
        raise ValueError("tokenizer 文件不得通过符号链接指向目录外")
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    from transformers import AutoTokenizer
    tokenizer = AutoTokenizer.from_pretrained(str(root), local_files_only=True, trust_remote_code=False)
    digest = hashlib.sha256()
    for path in paths:
        if path.is_file():
            digest.update(str(path.relative_to(root)).encode())
            digest.update(b"\0")
            digest.update(path.read_bytes())
    return tokenizer, "local-sha256:" + digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", required=True, help="显式选定终态用量与最后一步完整消息的本地 JSON")
    parser.add_argument("--tokenizer-dir", help="已核实匹配模型的本地 tokenizer 目录；缺少时 Context 为未知")
    parser.add_argument("--out", required=True, help="新建私有 JSON；不覆盖现有文件")
    args = parser.parse_args()
    request = json.loads(Path(args.request).read_text(encoding="utf-8"))
    if not isinstance(request, dict):
        parser.error("request 必须为对象")
    tokenizer, label, error = None, "", ""
    if args.tokenizer_dir:
        try:
            tokenizer, label = local_tokenizer(args.tokenizer_dir)
        except Exception:
            error = "本地 tokenizer 或依赖不可用；未下载资源，未调用模型。"
    result = {"cumulative": cumulative(request.get("invocations"), request.get("usage_complete")),
              "context": estimate(request.get("context"), tokenizer, label)}
    if error:
        result["context"]["reason"] = error
    output = Path(args.out).absolute()
    if any(p.is_symlink() for p in (output,) + tuple(output.parents)):
        parser.error("输出路径不得包含符号链接")
    with output.open("x", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print(json.dumps({"output": str(output), "cumulative": result["cumulative"]["status"],
                      "context": result["context"]["status"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()

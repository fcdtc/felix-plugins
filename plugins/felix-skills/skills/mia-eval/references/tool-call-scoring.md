# 实际工具调用正确率

本文件是逐调用判定与工具统计的唯一口径。新报告使用 schema_version=4；旧 v1–3 保留历史规则，不自动重写。业务正确性属于 design，本指标只判断工具运行结果是否因 Agent 入参被拒绝。

## 全部已知调用

读取本例全部必要轮次及 packet 的 index.json/tool-calls.json，每个实际调用写入 tool_usage_review.calls。Agent 调用键为 `(message_id, tool_call_id)`，本例内唯一；start/end 与多份同调用证据合并一次，不同消息可有相同 tool_call_id，实际重新请求另计一次。按 packet 实际顺序保存，校验精确复合 ID 集合，不只比数量。

Workflow 使用 `(session_id, exec_cycle, node_id)` 原生复合键，字段取自明确查询上下文与官方debug节点；它是节点在该轮的定位，不冒充平台唯一执行ID。冻结workflow_packet仅从结合固定Graph确认的tool-map节点列calls；manifest.cases.message_ids=[]、packet.messages=[]，不伪造Agent message_id或tool_call_id。同轮重复节点保留原locator与歧义，只有唯一可认领项进入已知calls，库存不完整。LLM内部工具trace不可读时明确--internal-calls-unavailable，不把node当作已验证所有内部工具调用。详见[Workflow包](acquisition.md)。

- inventory_complete=true：必要轮次和调用索引完整，已知调用无缺项。
- inventory_complete=false：只列已知实际调用，未知总量不补写；身份或关联缺失保留缺口。
- 已知调用缺回包仍保留 status=unknown 和调用总数，不计可判定通过率分母。
- metrics.tool_calls 未知为 null；清单完整等于 calls 长度，不完整不得小于已知调用数。汇总只用 calls，不按 metrics 补未见调用。
- skill_read、skill_read_file 等读取也计实际调用。固定设计要求但未调用的动作归 design，不造 calls、不计调用分母。
- 缺报告视为清单不完整；零已知调用不等于已证实零调用。

## outcome 决定 status

| outcome | status | 判断证据 |
| --- | --- | --- |
| success | pass | 工具返回成功 |
| no_error | pass | 完整回包无错误，未必显式写成功 |
| input_rejected | fail | 工具拒绝明确归因 Agent 传入参数，如 schema、enum、missing、type 或字段结构校验错误 |
| non_input_error | pass | 服务超时、网络、权限/服务不可用等非入参运行失败，另记工具运行失败事实 |
| unknown | unknown | 错误原因不明、无回包，或无法确认拒绝是否源自 Agent 入参 |

fail 必须有拒绝证据并归因 Agent 实际入参，不能只因看到 error 就 fail。工程注入字段缺失或传输失真未定位到 Agent 时，记录平台背景/关联缺口，不冒认 Agent 入参错误。pass/fail 引用本报告 evidence_index；unknown 写清缺口，有可见记录仍引用。

业务语义（工具选择、业务前置、对象语义、数量边界、分页、重复动作与回包误读）均属于 design，不能改变上述 outcome/status。成功生成却跳过查重、成功查询却未续页、成功调用了业务上不该选的工具，调用仍 pass，业务违规另列。下游正确调用不连带判错。

### 初错与事实重试

初次 input_rejected 为 fail，修正后的实际调用另计 pass/unknown/fail；首次 fail 保留，不因最终成功改写。运行失败后必要重试同样逐次记 outcome；retry 次数、latency 和调用次数只记录事实，不设扣分或恢复/挣扎分类。一个调用有多处入参错误仍只计一次 fail。

例如初次错误 enum 被拒、修正成功：1 pass / 2 calls；服务超时后重试成功：2 pass / 2 calls，另记一次工具运行失败。原回包语义是否正确理解、固定设计要求的后续是否执行，由 design 判断。

## v4 调用字段

```json
{
  "tool_usage_review": {
    "inventory_complete": true,
    "calls": [
      {
        "message_id": "synthetic-message-1",
        "tool_call_id": "synthetic-call-1",
        "tool_name": "synthetic-tool",
        "outcome": "non_input_error",
        "status": "pass",
        "reason": "请求被服务超时中断，未发现 Agent 入参拒绝；另记工具运行失败。",
        "evidence_refs": ["e-result"]
      }
    ]
  }
}
```

上例为Agent调用。Workflow用session_id/exec_cycle/node_id替换message_id/tool_call_id，exec_cycle为整数，其余outcome/status/reason/evidence_refs一致。仅允许冻结report-contract注册字段，outcome/status必须一致，ID与工具名无损保存；引用必须存在且可解析。HTML显示顺序、工具名、中文判定与原因，原始ID、原文与敏感内容留私有JSON。

## 加权统计

**工具正确率 = 全部选定 case 的 calls 中 pass 数 / 可判定调用数（pass＋fail）。** unknown 不计通过率分母，仍保留在已知 calls 总数及逐调用详情中。先加调用数再算比率，不平均案例比例：一例 1 次 fail，另一例 9 次 pass 为 9/10=90%，不是 50%；另有未知调用也不改变这个可判定比例。没有可判定调用显示 N/A。

任何选定 case 的 inventory 不完整或缺报告时，只声称“已知调用正确率”，保存不完整 case 数与已知调用下限，不假造未知总量。逐工具从同一 calls 分组，pass/fail/unknown、总数及 evaluated=pass＋fail 分别可对账；工具指标展开保留全部逐工具统计，不只显示失败；服务运行失败单独列数，不能从 pass 数减掉。case 工具检查归纳及内置分类见[审计标准](audit-rubric.md)，检查/案例分母与历史统计见[检查统计](check-statistics.md)。

# Token 消耗与上下文占用

读取或汇报 MIA 原运行 Token 时使用本规则。只读已有运行；Token 属于资源事实，不进入设计遵循率或工具正确率。宿主审计模型的消耗单列，不计入被审计 case。

## 两种口径

| 指标 | 含义 | 可接受的证据 |
| --- | --- | --- |
| 模型调用累计消耗 | 本次 invocation 内各次模型请求的输入与输出之和；重复发送的历史在每次请求中都会再计入 | 覆盖明确的终态累计 usage，或完整、可按调用身份去重的逐请求 usage |
| 主会话最终上下文占用 | 主 session 在指定终点实际保留／送入模型的上下文大小，不是历次输入之和 | 主会话对应终点的显式上下文计数；只有最后一步 prompt_tokens 时，只能称“最后一次模型输入 Token” |

总消耗先声明范围：只含主 Agent 的模型调用，还是包含工具／子 Agent／子 Workflow 内部的模型调用。主 Agent 累计值与整条调用链总量分开；一份 case 可以有多个 invocation，依据原运行关联分别取终态后汇总，不能跨重跑或其他 case 混算。

最终占用要标明测量时点：最后一次输入、最后一次生成结束、或最终持久化上下文。最后一次输入不含该次新输出；简单相加最后一步输入输出也不证明生成后持久化占用，因为推理内容保留、裁剪、压缩和工具结果处理可能不同。用户只问能否取得时，先列明实测字段和缺口；用户要求采用估算或某个替代时点时，再确认影响结果的口径。

## 只读取证

1. 从 task/record 取得 case、真实 session/run/cycle 关联；按[取证规则](acquisition.md)读取全部必要消息和分页。维护时只验证能力，可抽样并声明样本数，不启动逐例审计。
2. 查看 `agent session history` 的实际结构。已见响应在消息及内嵌 debug 中都有 `runtime_usage_json`、`token_usage_json`；只解析这些明确 JSON 容器。`runtime_usage_json.token_usage` 可包含 `prompt_tokens`、`completion_tokens`、`total_tokens`，`model_call_count` 是调用次数。字段名称本身不证明覆盖子调用或最终上下文。
3. 分开查看工具终态的 `llm_usage`。已见入口为 `runtime_usage_json.tool_usage.calls[].llm_usage` 与原始事件 `payload.tool_payload.llm_usage`；两处可能是同一调用的副本。保留 `llm_call_count`、`reported_usage_count`、`complete` 和实际调用关联。没有 llm_usage 的工具既不能补零，也不能直接推断一定调用过模型；依可见契约核对是否存在未覆盖的模型用量。
4. 查主会话 `runtime_steps_json` 和 `raw_events_json` 是否存在逐请求 usage／上下文计数。`prompt_built.message_list` 只是输入内容，数组长度、文本长度及多次累计 prompt_tokens 均不是最终上下文 Token。history 缺少相关快照时才补 `agent session debug --offline`；完整重复副本不能增加可见性。
5. 必要时按官方 observation subskill，用已有关联查询 trace；未命中、字段未上报或权限受限就记录缺口。CLI 无入口写“CLI 暂不支持”；已有入口返回空值写“本次既有记录未提供”。二者不可混用。缺数不触发模型重跑或手写 HTTP。

**完成条件：**每个数都能说明所属 case/invocation、主／子调用范围、终点、来源与完整性；无法取得的指标明确为未知，不把一次抽样推广成全部 case 或平台永久能力。

## 去重与完整性

- 同一 invocation 的 message、debug、snapshot、observation、terminal 中的 usage 常为同一份累计快照，只选一份可信终态；不把所有快照相加，也不把累计总值与其明细再相加。
- packet 的 `usage.json` 当前保存每条消息的一份候选及 alternatives，不保证候选含 Token，也不证明它是最新终态。仅有耗时的 runtime 不能遮住另一个含 Token 的候选；结合真实 run、sequence、终态及来源核对，有冲突保留未知。
- 逐请求累加以真实调用身份去重，不按数值或内容哈希合并：不同调用可以恰好消耗相同 Token；同一调用的流式累计值也不是多次请求。实际重试单独计入其已上报消耗。
- 仅在确认主累计不含子调用且各子调用范围互不重叠时，才能计算“主累计＋子调用累计”。无法确认包含关系时分项列出，不给合计。仅覆盖已上报部分时写“已知消耗小计”，不声称精确全链路总量。
- `complete=true`、`reported_usage_count=llm_call_count` 只说明该回包声称完整；超时调用同时报告零 Token 时保留原值并注明计量限制，不能断言没有实际消耗。未返回的用量是 null，不是零。
- 缓存读写、推理 Token 是否包含在 prompt/completion/total 中依平台实际定义处理，不重复补加。累计 Token 不是费用，不能据此直接宣称账单消耗。
- Workflow 的节点统计遵守同样规则，但使用真实节点执行关联；没有主 session 的图，主会话最终占用不适用，不能借用 Agent 字段造值。

匿名例：主模型三次请求的输入依次为 100、150、200，输出为 10、20、30，则累计消耗为 510；最后一次输入为 200，而不是累计输入 450。生成后实际保留多少仍需独立证据。若某工具另报 50 且确认未包含在主累计中，已知小计为 560；其他可能包含模型的下游未上报时，全链路总量仍未知。

## 报告的两个资源指标

本模板固定展示以下口径，不另开业务评分维度：

- **累计总 Token**：本 case 全部选定 invocation 中，主 Agent 所有 step 的累计输入＋输出；只认完整终态，按平台已上报值精确求和，不包含工具内部另起的模型调用。不是全链路费用。
- **Context 占用量（估算）**：按匹配模型的本地 tokenizer 和聊天模板，对最后一步完整输入与最终输出一起编码。前面各步保留的输出已经在最后一步输入中，不再另加。生成结束后服务端是否保留推理、是否再次压缩可能不同，因此这是结束时上下文近似值，不是平台实测或运行峰值。

汇总页“案例概况”的两项平均数复用通过／不通过／证据不足的 `stat` 样式：标签“平均累计总 Token”“平均 Context 占用”加大数字，不附“精确／估算”括注或统计口径说明块；Context 数值不加“约”；估算属性仍保留在私有 JSON 的 status/method 中，不改变计算口径。各项以有值 case 数为独立分母，次要小字标明 `覆盖 n/N 例`，缺报告、未知不当零。无可用值分别显示“无法统计”“无法估算”。案例内嵌详情与独立页显示同样两项单例数值及口径／缺口。资源值不改变整体分类或任何通过率。

新 v4 report 顶层填写 `token_usage`，结构由冻结 report-contract/example 给出：`cumulative` 为 measured/unknown，`context` 为 estimated/unknown；数值均非负整数，unknown 数值全 null。已知结果必须有 evidence_refs，引用本报告 evidence_index 中的原始来源与派生计算依据。旧 v4 没有该字段时显示未知，不从旧 metrics 悄悄推导精确口径；v1–3 不迁移。现有 metrics.prompt_tokens/completion_tokens 若填写，保持与主累计一致。packet 的 usage.json 仍是原始候选导航，不因新增展示宣称它已自动判定终态和完整性。

## 本地计算入口

worker 先核对本例 run/消息与全部必要轮次，在私有目录新建 request JSON，再执行冻结 `scripts/token_usage.py`。它只做确定性计算，不请求平台、模型或 Token Counting API，不下载 tokenizer。

```bash
python3 -I -B "$FROZEN_SKILL_ROOT/scripts/token_usage.py" \
  --request "$RUN_DIR/evidence/<case_key>/token-request.json" \
  --tokenizer-dir "<已核实的本地物理目录>" \
  --out "$RUN_DIR/evidence/<case_key>/token-result.json"
```

`--tokenizer-dir` 可省略：累计值照常计算，Context 返回 unknown。已有可信 Python 环境需安装 transformers 及对应 tokenizer 的必要依赖；未安装或无匹配资源时如实留空，不为报表自动安装或下载。只加载本地、`trust_remote_code=False`；目录及子文件不得有符号链接。加载失败不会影响累计值。需要新增依赖或下载资源时先向用户说明并获得授权。

request 结构（下面全为匿名格式示例，不是实测数值）：

```json
{
  "usage_complete": true,
  "invocations": [{
    "invocation_id": "anonymous-run-a",
    "scope": "main_agent",
    "terminal": true,
    "usage": {"prompt_tokens": 450, "completion_tokens": 60, "total_tokens": 510},
    "evidence_refs": ["e-final-usage"]
  }],
  "context": {
    "model": "verified-model",
    "tokenizer_model": "verified-model",
    "model_match_verified": true,
    "template_fields_verified": true,
    "complete": true,
    "text_only": true,
    "messages": [
      {"role": "system", "content": "已还原的完整系统提示"},
      {"role": "user", "content": "已还原的最后一步完整输入"},
      {"role": "assistant", "content": "最终生成输出"}
    ],
    "tools": [],
    "evidence_refs": ["e-last-input", "e-final-output", "e-model-tokenizer"]
  }
}
```

- invocation_id 只用真实关联；每个 invocation 只取一份已核实的终态主累计。重复身份、总量不一致、缺输入／输出计数、覆盖未确认返回 unknown。所有 main invocation 都在本 case 范围内才设 usage_complete=true，不能把用户初始历史的旧运行算进去。
- model 来自运行快照或精确版本实际模型配置；tokenizer_model 来自该 tokenizer 的官方对应信息。核对模型版本、tokenizer 与聊天模板后才设 model_match_verified=true，不能仅把两个字符串填成一样。不要用其他模型、通用字符比例或累计输入/调用次数代替。
- messages 是最后一步实际模型请求的完整消息，再追加最终 assistant 输出一次。需按真实模型协议还原 role、tool_calls、tool_call_id；MIA 的 source/index 是调试元数据，不作为模型正文。完整系统提示与工具定义各包含一次，不能既从 message_list 保留又重复拼 prompt_parts。tools 必须显式给出，无工具为 []；若真实工具已编入 system，核对后不再重复传 tools。
- 先确认聊天模板确实渲染实际工具与推理字段，才设 template_fields_verified=true（有些模板会静默忽略这些字段）。缺少系统/工具定义、隐藏或加密推理不可还原、多模态输入、裁剪后的实际输入无法确认时，complete/text_only 保持 false，Context unknown。当前入口仅支持可还原的纯文本聊天，不把图片 URL 长度当视觉 Token。
- 输出 JSON 可直接填入 report.token_usage；将计算请求、结果和 tokenizer 资源 hash 留私有目录，evidence_index 同时引用原始数据及派生结果。派生文件未在 packet 注册时仍标 unchecked，并由主线程核对，不把数值格式通过冒充来源已验证。计算器不修改报告、packet 或原始证据。

**完成条件：**新增两项的数值、状态、来源、估算方法和未知原因一致；主线程可复算案例均值与覆盖。未知保持可见，不通过杜撰估算填满模板。

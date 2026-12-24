---
name: mia-eval
description: 根据 MIA 设计和关注点生成评估维度文档，审计单个评测任务，或横评两份单评报告。
disable-model-invocation: true
argument-hint: "生成维度 MIA目标 关注点 [输出.md] | 单评报告链接A 单评报告链接B | 评测任务URL [Agent或Workflow固定版本] [关注点或维度标准] [case范围] [输出目录]"
---

# MIA 维度生成、单评与横评

**生成维度** 用户要求设计、生成或更新评估维度文档时，按[维度生成流程](references/author-dimensions.md)读取 MIA 目标与关注点，交付 Markdown 后结束。即使输入是评测任务链接，也以用户要求的交付物选模式。

**横评**（含“横屏”）收到两份单评报告链接，按[横评流程](references/comparison.md)生成对比页后结束。明确要求横评但缺链接时只补齐缺项。

**单评** 收到评测任务 URL，或修订一份单评报告，执行下文。

回答：**固定版本要求什么；既有运行实际做了什么；工具调用是否发生入参错误。** 只读已有平台资源与运行，不重新评测、不运行模型、不修改 Agent/Workflow/Skill/Tool、不执行业务写入。工具 Mock 与否不改变可见契约判定；默认不查真实落盘、排程或送达。

每个 case 启动全新 subagent，一次评该例全部内置与自定义维度；返修复用原 worker。效率优先，主 Agent 自主调整并发、不询问用户选择并发数，在宿主实际可用容量内滚动填槽。缺子代理能力说明阻塞；容量或权限拒绝按[调度规则](references/dispatch.md)有界回退，保持案例分母与宿主限制。

已有报告先读[报告修订](references/revisions.md)，区分纯重渲染与重新判定。维护技能按[维护验收](references/acceptance.md)离线验证；用户明确要求查证既有平台字段时，仅做所需只读抽样，不启动案例审计。读取或汇报 Token 时先读[Token 口径](references/token-usage.md)，区分模型累计消耗、全链路覆盖与主会话最终上下文占用。

## 默认交付

从本次冻结 Skill 的 `render_report.py site` 一次生成最终报告、独立详情、统计和渲染来源清单，交付其 `index.html`。三个 Tab 固定为综合表现、问题汇总、案例列表；不另做 view 目录或生成后编辑 HTML。缺报告保留占位，格式问题修可信模板后按报告修订重渲染，不改冻结审计规范或判定。

## 报告表达

所有读者可见文字使用简短、连贯的中文。每个问题先写原要求、实际动作与影响，沿用固定设计的业务和工具用词；说明出问题的 Agent、Skill、Tool 或 Workflow 节点，未定位就写无法确认。每例有任务、关键动作、结果或遗漏及详情链接，缺证直说。内部 ID、证据原文、敏感身份与整段思考留在私有 JSON/证据中。

汇总使用三个 Tab：综合表现、问题汇总、案例列表。综合表现保留独立 MIA 链接、默认折叠元信息、分类数量；调用完整性只保留校验、私有统计及案例覆盖限制，不单列展示区块；设计遵循率、工具正确率及独立业务维度在同一指标表连续逐项展示，均可展开；平铺量表连续展示。带「口径」的分组量表按[分组量表](references/grouped-dimensions.md)编译、逐对象记录并分组展示。通过率的分母只计可判定结果（通过＋失败），无法判断、不适用及缺报告仍保留数量和完整详情。分组维度展开保留覆盖率、分布和逐例依据。其他指标除工具使用正确率外，展开只列失败案例及其失败检查；没有失败时显示空状态。工具指标保留全部逐工具统计。数值维度保留汇总和完整案例测量，不补造通过线；平铺维度展开不列无失败判定的测量案例。业务维度展开不重复维度名称或审核标准。identity、design、tool_usage 三项案例占比仅保留在私有统计，不展示。问题 Tab 按 P0/P1/P2 写环节、具体行为和每例经过；Case Tab 按序号展开完整详情，保留检查、维度、逐调用、时间线、覆盖与限制。点击案例链接切到该 Tab 并展开对应案例；独立详情页保留。所有问题仅写原要求、实际动作与影响，不写修改建议或验证办法。案例概况展示平均累计总 Token（主模型全部 step 输入＋输出）和平均 Context 占用量（最后一步输入＋最终输出的本地 tokenizer 估算），各标已知案例覆盖；单例详情展示对应两项。缺值不当零，估算条件及兼容规则见[Token 口径](references/token-usage.md)。

## 1. 固定目标与范围

从任务 URL 保留 task_id、space_id，用官方 `evaluation task get` 回读目标。Agent 与 Workflow 是平级 motif：Agent 固定 motif_id/agent_id/version；Workflow 固定 motif_id/graph_id/version。与用户定位交叉核对；能唯一补齐的关联自主查询，缺失、冲突或浮动版本才请求最小选择。精准草稿须与原运行及完整快照一致。

默认选取抓取截止时 ToEvaluate 数据项，每项一个 case，包含全部必要轮次；已评价、平台失败与运行中项按用户指定范围纳入。冻结后的缺证或分析失败保留占位。按[取证规则](references/acquisition.md)核对分页、状态、截止与私有路径。

**完成条件：**目标、固定版本、任务、环境、范围、顺序、截止与选定清单可核对；不把未知范围声称为全量。

## 2. 形成统一规范并冻结

加载官方 `miacli` 与目标形态的 subskill，仅使用已暴露 CLI。共享基线只读一次：Agent 完整 System/User、挂载 Skill 正文及 references、Tool 可见 Prompt/Schema；Workflow 固定 Graph 的节点、边、映射、节点可见契约及既有运行 snapshot。取得官方响应后按[准备入口](references/run-setup.md)执行 `prepare_audit.py inventory`，固化案例拆分、固定资源与哈希导航；脚本只处理已取得材料，业务标准和版本冲突仍由主 Agent 判断。保存精确版本原文，当前草稿不替代历史规则。

默认内置检查为 identity、design、tool_usage 三项，具体标准见[审计标准](references/audit-rubric.md)。用户给维度模板、自然语言关注点或文件时，先读[自定义维度](references/dimensions.md)；含编号和口径行时先用[分组量表编译器](references/grouped-dimensions.md)解析：主 Agent 可据实际完整设计拟定可执行标准，必要时集中确认，确认前不开跑 case；不代用户选择业务边界。没有额外维度或判定歧义时直接采用内置标准，不强行每轮提问。

将完整内部规范编译为 audit_spec，校验字段与注册项后，按[目录与分工](references/dispatch.md)用 `freeze --audit-spec` 冻结技能、用户原文、设计来源及规范。规范路径和 hash 显式传给每个 worker；audit-brief/design-summary 仅辅助阅读。冻结后执行 `prepare_audit.py init-run`，按显式选定清单与证据映射生成 manifest、brief、packet 和来源导航，不手写重复组装脚本。新 manifest/report 使用 schema_version=4，历史 v1–3 保持原号和原口径。

**完成条件：**本轮 focus/exclusions、设计来源、已注册 checks 与自定义 dimensions 统一且可执行；需要确认的标准已获确认，全部冻结 hash 可验证。

## 3. 独立审计与持续调度

分派前执行冻结 `prepare_audit.py worker`，生成本例任务指针与全 unknown 报告骨架，骨架放在独立准备目录，不作为已审计报告。使用冻结[统一 worker 模板](references/dispatch.md)，所有 subagent 只替换本例材料。每个 worker 首条回传 case_key+ordinal；完整本例输入与全部实际调用必读，history 完整就复用，仅缺项补 debug。引用复制 packet 的 source+locator，实际快照回答当时看到什么，固定设计回答应做什么。

worker 按冻结 audit_spec 与[审计标准](references/audit-rubric.md)评全部适用要求，业务语义及固定设计明确要求的阶段、分页、结果处理只归 design；逐调用 outcome 与 status 依[工具判定](references/tool-call-scoring.md)。retry/latency 只记录事实，不因次数或耗时扣分。

主线程串行记账 reserve → 首条身份核对 → started，初审、预占、返修共享槽位。报告交付仍占槽，实际宿主 completed/退出才 finished；按 available 立即补位。分析最多返修一次，原 worker 继续；启动拒绝不算分析重试，权限拒绝不绕过。

**完成条件：**全部选定例有独立结果或失败占位；已知调用无遗漏，必要消息、规范 hash、注册项与引用通过冻结校验。进度不是暂停点，完成通知后继续补位和核验。

## 4. 核验与汇总

v4 每例 JSON 保存 audit_spec_sha256、本例 packet_index 绝对路径、逐维度结果和逐调用 outcome。主线程执行冻结 `render_report.py validate --audit-spec` 校验精确调用集合、必要消息、注册 checks/dimensions、重复或未知项与证据引用，不为校验重复渲染 HTML。`--inspect` 输出重要问题有界原片段；其他引用用 `prepare_audit.py read-evidence` 定点读取。冻结文本由快照登记并校验行定位，未知来源仍为 unchecked。可解析不证明结论成立；P0/P1 和矛盾处仍需语义复核，只退原 worker 修受影响项。

归因使用 motif_flow、platform_context、custom_dimension，custom_dimension 带 dimension_id；其他 scope 的 dimension_id 为空。自定义结果独立展示，不混入设计 checks 分母或整体分类。统计依[检查统计](references/check-statistics.md)与[工具统计](references/tool-call-scoring.md)，由冻结脚本统一计算，不手写率或权重总分。整站 `site --audit-spec` 对每份 JSON 与 packet 再验证，直接生成最终页面与统计，不依赖中间 HTML；缺报告保留案例总数并生成可打开占位，不进入可判定通过率分母。

按“报告表达”归并同环节同具体问题，examples 覆盖受影响例且不重复；自定义问题保持独立归属。校验详情互链；浏览器可用时以合成/脱敏页检查桌面、手机、浅暗主题及折叠。宿主分析 usage 与 MIA 原运行 usage 分开去重，不叠加累计快照，不更换用户未要求的模型。

**完成条件：**统计可复算、内置与自定义不混算、正文与各项判定一致、全部详情可打开；删展示不删分母或证据。

## 5. 私有交付

交付汇总 HTML 绝对路径、详情目录、样本与分类数量、内置指标、自定义结果、主要问题及证据边界。默认仅私有本地保存；在线分享须用户明确要求并确认可分享的脱敏内容。

**完成条件：**用户拿到可浏览报告和实际统计，缺证与未执行项说明清楚。范围内仍有自主可做工作就继续，仅必要输入阻塞全部剩余工作时暂停；维护、重渲染或离线复核不宣称为模型运行或效果提升。

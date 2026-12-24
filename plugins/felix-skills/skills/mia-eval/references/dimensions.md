# 自定义维度与规范编译

## 用户输入

用户要建立或更新一份可复用的维度文档时走[维度生成流程](author-dimensions.md)。以下流程用于已有评测任务的规范编译。

有一级分组、编号和逐项「口径」时按[分组量表](grouped-dimensions.md)执行。分组定义额外含 group、unit、rules_sha256，逐对象结果额外含 objects。以下为共用基础格式。

用户只需写维度名称与评测标准，可给一个、多个、自然语言关注点或本地文件；不用写 JSON、内部 ID、kind、hash 或调用模板。

```markdown
### 素材忠实性
交付内容保留用户原始素材中的关键事实，改写不得新增未经支持的结论。

### 步骤清晰度
按 1–5 分评价操作步骤是否能直接照做：1 为无法操作，3 为基本可用，5 为完整清楚。
```

没有额外维度或影响判定的歧义时，直接采用 identity、design、tool_usage 三项内置标准。明确的用户标准原样保留；自然语言只有关注方向时，由主 Agent 读取实际固定 motif 的完整设计，拟定可执行标准，必要时一次集中确认。确认前可以只读取证、定位版本、整理资料，不开跑 case。业务边界、成功线、权重或分值含义由用户决定，主 Agent 不替用户补定。

## 从关注点形成可执行标准

1. 保留用户原文及文件来源。通过官方 miacli 读取实际被测 Agent/System/User/Skill/Tool 可见契约，或固定 Workflow Graph 的节点、边、映射、节点契约及既有运行 snapshot；不是拿技能摘要或猜测结构代替完整设计。
2. 将每个维度写成可复核的标准：看哪些行为或产物、适用条件、何时满足/违反、缺证如何处理。冲突、模糊业务边界、数值量表或适用条件尚未确认时集中提最小问题。
3. 标准已明确可直接编译；必要确认后保存完整内部 audit_spec，并冻结用户原文及精确设计源 SHA-256。所有 worker 使用同一规范，仅替换 case 材料。

标准变更走[报告修订](revisions.md)，另存新规范与判定版本，不在运行中只口头通知某个 worker。

## 内部 audit_spec

内部规范由主 Agent 生成，`scripts/audit_spec.py` 校验。字段为：

- schema_version=1。
- target：motif_type（agent/workflow）、motif_id、agent_id、graph_id、version；Agent 的 agent_id 非空、graph_id 为空，Workflow 相反。
- focus、exclusions：本轮关注与排除。
- design_sources：`{source, sha256}` 数组，指向精确固定版本原文；原始用户口径通过 freeze 的 scope 文件保存。
- checks：`{id, standard}` 数组，新规范含 identity/design/tool_usage 与全部已注册内置细项。每份报告恰好出现所有注册项，standard 可含明确条件；固定设计明确要求的阶段、分页及结果处理归 design，不另注册通用职责收尾检查。
- dimensions：`{id, name, standard, applicability, kind, scale}` 数组。kind 为 binary/score/count/ratio；score 的 scale 为 `{min, max}`，其余 scale=null。适用条件和数值含义来自已确认标准。

规范整体冻结为 `runtime/audit-spec.json`，hash 写入 manifest.audit_spec_sha256 和每份报告，manifest.audit_spec 保存完整规范。内部结构、路径与 hash 不增加用户输入负担。

## 判定与汇总

| kind | 结果 status | value 与统计 |
| --- | --- | --- |
| binary | pass/fail/unknown/not_applicable | value=null；通过率为 pass/（pass＋fail），unknown 和 not_applicable 排除通过率分母但保留数量与详情 |
| score | measured/unknown/not_applicable | measured 保存确认量表内原值；按确认量表汇总，不自定通过线 |
| count | measured/unknown/not_applicable | measured 保存确认计数；按确认单位汇总 |
| ratio | measured/unknown/not_applicable | measured 保存确认比例；按确认口径汇总，不强转案例通过率 |

每例 dimensions 恰好覆盖全部已注册 ID，结果字段为 id/status/reason/value/evidence_refs。pass、fail 或 measured 要有依据；unknown 说明缺失的规则、材料或适用证据。not_applicable 只用于有证据确认不适用，无法确认适用时必须 unknown；未知值不能填 0。缺报告的自定义维度同样 unknown，占位不删案例。

自定义维度各自独立统计和展示，不混入内置设计 checks 分母、不改变内置 pass/fail/insufficient 分类，不输出权重总分。score/count/ratio 只有用户明确要求时采用其确认量表，保留原值与缺证，不擅自二值化。finding 使用 scope=custom_dimension、dimension_id=已注册 ID；内置和平台背景发现不绑定自定义维度。

# 分组量表

## 主 Agent 编译

用户给出「统一评分规则」、二级标题分组、三级标题编号加名称、逐项「口径」行时，先读全文。在私有目录运行以下命令，输出作为 `audit_spec.dimensions`，再走正常冻结流程。保留用户原文作为 scope，供每位 worker 读取统一规则。普通 Markdown、旧平铺维度仍按[维度说明](dimensions.md)处理。

```bash
python3 -I -B "<SKILL_DIR>/scripts/grouped_dimensions.py" "<量表.md>" > dimensions.json
```

核对每组编号、类型、适用规则和分档均与原文一致。分组标题只用于展示，组内共用的类型检查表会并入该组各项标准。编译失败先检查标题、空行和口径格式，保留原文及缺口，不能悄悄改为平铺二元评分。Alfred 新巡检量表核对四组 24 个二元指标。交付统计附属于 A6。

## Workflow 判定

新图使用「通过」「不通过」分档，案例、对象、产物仍各自保留评价单位。先核对[裁剪与复核](evidence-routing.md)。下文的分数及逐例 worker 契约仅适用于历史归档。

## 历史逐例报告

读冻结的统一评分规则和维度 `applicability`。先按原始输入列应办、候选及合法免交付事项，再看实际执行和可见产物。所有项仍保留 id/status/value/reason/evidence_refs。未触发有证据才用 not_applicable，审计缺证用 unknown，两者 value 均为 null。已证实的 0 分是 measured。

| unit | 结果 |
| --- | --- |
| binary | 案例通过、失败、未知或不适用，沿用二元格式 |
| case | 逐例评一次，measured 为 0–3 整数 |
| object、artifact | 增加 objects 数组，逐对象评整数分，案例 value 填所有已评分对象的算术平均，不提前舍入。部分缺证保留未知对象，无分且有未知则案例未知，无适用对象且证据完整才记不适用 |
| delivery | 主项仍按二元规则判处置，另填 objects 记录每项义务的实际完成状态。确无应交付项用空数组并说明证据；无法建立清单用 unknown 和空数组，已知个别事项结果不明逐项记 unknown。漏做必需动作要判主项失败；下游失败且处置合理可通过，事项仍为 missed |

每个对象恰好包含以下字段。引用必须在本例证据索引和父维度 evidence_refs 内。reason 用读者可理解的内容说明对象和理由，不写内部标识。

```json
{"key":"task:source-2","type":"practice","layer":"final","status":"measured","value":2,"reason":"第二份巩固练习有一道干扰项偏弱","evidence_refs":["e-result"]}
```

- key 采用「配对」所指的共同输入锚点。优先用原任务、原记录、原目标的稳定标识或输入中的固定位置；按原问题合并的对象用原问题位置。固定周报可用 weekly-report。合组用排序后的原成员键。不能唯一对应时用 `local:本例唯一序号`，只参与单评。禁用新生成的制品 ID、两次模型输出各自的顺序或个人身份。
- type 为实际制品类型（如 practice、pdf、knowledge-review）、消息类型或稳定业务类别。layer 对 artifact 取 final（可核对实物）或 submitted（确认一致的提交正文），其余统一 decision。未见制品正文时用预期层级并记 unknown。相同 key 和 type 只保留一次，优先采用最终实物。
- status 对评分对象取 measured、unknown 或 not_applicable。交付事项取 completed、missed、unknown 或 not_applicable，按独立目的拆分，合组、重试都不重复计。仅 measured 填整数 value，其他填 null。

## 复核与展示

单评按一级维度分组。逐项核对有效数、未知数、不适用数、有效覆盖率和未知率。两率分母均为有效加未知；空分母显示「—」。展开核对分档分布、对象缺证、交付完成数与逐例理由。主项通过率和应交付完成率分别统计。

横评逐维度核对共同规则摘要、组、单位、标准、适用条件及量表。每例内按 key、type、layer 精确取双方有效交集，再按案例等权；交付按共同可判定的独立义务计完成比例。两侧原始覆盖见折叠表。无匹配时列零对，标准不同只展示原值。复核同例同目的的分歧键，缺证保留单侧，不按标题猜配。旧报告缺少逐对象记录时保留旧口径，重判须另建新审计。

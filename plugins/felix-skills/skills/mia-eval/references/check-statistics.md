# 检查、案例与自定义维度统计

本文件是检查和案例统计的唯一口径；逐调用统计见[工具统计](tool-call-scoring.md)，自定义量表见[自定义维度](dimensions.md)。所有数字由本轮冻结脚本统一计算，主线程不手填比率。

## 内置设计遵循率

**设计遵循率 = 全部选定 case 的真实报告 checks 中 pass 条数 / 全部真实报告 checks 条数。** 一条检查即详情“预期与实际检查”一行。

- 每份 v4 报告必须恰好包含 audit_spec.checks 全部 ID，新规范含 identity、design、tool_usage 三项与已注册细项；不按工具、ID 或类型筛行。
- pass/fail/unknown 各计一次，unknown 保留分母；跨 case 同 ID 分别计数。先加条数再算率，不平均案例率：一例 1 fail、另一例 9 pass 为 9/10=90%。
- 缺报告保留案例，但不伪造真实 checks 数；标 incomplete，只声称已知检查通过占比。占位页可显示规范注册项 unknown，不把占位当真实报告计 checks。
- 零检查或零 case 显示 N/A。新增检查对应真实明确要求，不为提高比例拆重复项；条件写进 standard，未触发时依实际条件证据判定，不凑动作。
- checks 状态只用 pass/fail/unknown；自定义 dimensions 完全独立，不参与此分母。

## 内置三项案例统计与整体分类

identity、design、tool_usage 各自统计 pass/fail/unknown，分母为全部选定 case，三项案例占比均仅保留在私有统计。缺报告或不可判断为 unknown，仍计案例分母。design 的案例通过比例名称为“设计遵循通过案例占比”，不能替代按检查条数的设计遵循率；tool_usage 的案例通过比例不能替代按 calls 的工具正确率。

整体 counts 只有 pass/fail/insufficient（通过/不通过/证据不足），互斥且总数等于 manifest 选定例数。明确内置失败为 fail；无失败但证据不够为 insufficient；内置要求均满足为 pass。具体判断见[审计标准](audit-rubric.md)。没有恢复/挣扎分类，也没有单独的顺畅率或收尾门槛维度。

初错与修正实际调用分别统计，已确认入参错误不抹去。服务运行失败、retry 次数与 latency 是事实，不因次数或耗时改变分类。各检查独立，design 的业务违规不连带调用 fail；自定义结果不改变内置分类。

## 自定义维度

逐 dimension_id 独立统计，不混设计 checks、内置 case_axes 或 counts：

- binary：pass/适用 case；unknown 保留适用分母，只有证据确认 not_applicable 才排除。无法确认适用仍 unknown。
- score/count/ratio：保存 measured 原值，按确认量表或单位汇总；unknown/not_applicable 分列，不把数值强转通过率或缺值填 0。
- 缺报告为 unknown，保留各维度的选定案例总数。量表与适用条件使用同一冻结 audit_spec。
- 无权重总分，也不平均不同 kind 的结果。自定义发现保持 scope=custom_dimension 与注册 dimension_id。

## 统计版本与历史

新 manifest/report 为 schema_version=4，新统计为 **statistics_schema_version=3**：design_adherence 来自 checks，tool_adherence 及逐工具表来自 calls，case_axes 为 identity、design、tool_usage 三项私有案例统计，counts 为三类，dimensions 独立汇总；metric_definitions 说明集合与分母。函数职责保持 design_adherence_stats=checks、tool_adherence_stats=calls，不从检查推算调用。同版本历史检查集合的兼容规则见[报告修订](revisions.md)。

旧 v1–3 报告及其冻结快照保持原号、原判定、原分类和原统计口径，历史统计仍为 statistics_schema_version=2；旧 v1/v2 没有调用判定时为 null，不伪造 calls。不能给历史报告改号或用同名字段认领新指标。真正迁移需确认新规范、独立重新判定及版本记录，见[报告修订](revisions.md)。

汇总主指标表仅列设计遵循率、工具正确率及自定义维度，设计先列，工具指标可折叠逐工具；三项内置案例占比不展示。完整性覆盖全部选定 case，保留校验、私有统计及案例覆盖限制，不单列展示区块；删展示不删分母、判定或证据。元信息和详情保留范围、缺报告、未知调用及限制。

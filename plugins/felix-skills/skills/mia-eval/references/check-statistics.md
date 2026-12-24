# 检查、案例与自定义维度统计

本文件是检查和案例统计的唯一口径；逐调用统计见[工具统计](tool-call-scoring.md)，自定义量表见[自定义维度](dimensions.md)。所有数字由本轮冻结脚本统一计算，主线程不手填比率。

## 可判定分母

**所有通过率 = pass /（pass＋fail）。** unknown、not_applicable 和缺报告不计通过率分母；没有可判定结果显示 N/A。统计按各指标自己的单位计算，设计用检查条数、工具用调用次数、案例指标和二元维度用案例数，不平均案例比例。

保留全部选定 case、真实 checks、已知 calls 及各状态数量。`total` 是原集合总数，`evaluated` 是可判定数量；二元维度的 `applicable` 仍仅排除明确不适用，包含未知适用性。缺证不改为通过、不适用或零，排除通过率分母不等于删除案例或认领完整覆盖。

## 内置设计遵循率

**设计遵循率 = 全部选定 case 的真实报告 checks 中 pass 条数 / 可判定 checks 条数（pass＋fail）。** 一条检查即详情“预期与实际检查”一行。

- 每份 v4 报告必须恰好包含 audit_spec.checks 全部 ID，新规范含 identity、design、tool_usage 三项与已注册细项；不按工具、ID 或类型筛行。
- pass/fail/unknown 各记录一次；跨 case 同 ID 分别计数。先加条数再算率，不平均案例率：一例 1 fail、另一例 9 pass 为 9/10=90%。
- 缺报告保留案例，但不伪造真实 checks 数；标 incomplete，只声称已知可判定检查通过占比。占位页可显示规范注册项 unknown，不把占位当真实报告计 checks。
- 新增检查对应真实明确要求，不为提高比例拆重复项；条件写进 standard，未触发时依实际条件证据判定，不凑动作。
- checks 状态只用 pass/fail/unknown；自定义 dimensions 完全独立，不参与此分母。

## 内置三项案例统计与整体分类

identity、design、tool_usage 各自统计 pass/fail/unknown，比例用可判定 case（pass＋fail），三项案例占比均仅保留在私有统计。缺报告或不可判断为 unknown，仍计案例总数。design 的案例比例名称为“设计遵循通过案例占比”，不能替代按检查条数的设计遵循率；tool_usage 的案例比例不能替代按 calls 的工具正确率。

整体 counts 只有 pass/fail/insufficient（通过/不通过/证据不足），互斥且总数等于 manifest 选定例数。明确内置失败为 fail；无失败但证据不够为 insufficient；内置要求均满足为 pass。具体判断见[审计标准](audit-rubric.md)。没有恢复/挣扎分类，也没有单独的顺畅率或收尾门槛维度。

初错与修正实际调用分别统计，已确认入参错误不抹去。服务运行失败、retry 次数与 latency 是事实，不因次数或耗时改变分类。各检查独立，design 的业务违规不连带调用 fail；自定义结果不改变内置分类。

## 自定义维度

逐 dimension_id 独立统计，不混设计 checks、内置 case_axes 或 counts：

- binary：pass/（pass＋fail）；unknown 和 not_applicable 分列并排除通过率分母。无法确认适用仍 unknown。
- score/count/ratio：只汇总 measured 原值，unknown/not_applicable 分列。数值比例使用可测记录的 numerator/denominator，不强转案例通过率，不自定通过线或缺值填 0。
- 缺报告为 unknown，保留各维度的选定案例总数。量表与适用条件使用同一冻结 audit_spec。
- 无权重总分，也不平均不同 kind 的结果。自定义发现保持 scope=custom_dimension 与注册 dimension_id。

## 指标展开

汇总主指标表仅列设计遵循率、工具正确率及自定义维度，设计先列，均可展开；三项内置案例占比不展示。

- 带 group 的维度按[分组量表](grouped-dimensions.md)展开覆盖率和全部案例，下面的失败筛选仅用于未分组指标。
- 除工具使用正确率外，展开只列失败案例；设计只列其失败 checks，二元维度只列 status=fail 的案例。通过、无法判断、不适用和缺报告不进入展开列表。
- 没有失败案例显示“本指标没有失败案例”，不把未知或无测量当失败。数值维度仍展示汇总，原值和依据保留在完整案例详情，不另立通过线。
- 工具指标保留全部逐工具统计及正确、错误、未知调用数，同时列可判定调用数。
- 案例列表及独立详情保留全部检查、维度、调用、原值和缺口。完整性保留校验、私有统计及案例覆盖限制，不单列展示区块。

## 统计版本与历史

manifest/report 保持 schema_version=4，audit_spec 保持 v1。维护版对 v4 报告计算 **statistics_schema_version=4**，新增 `evaluated`、排除未知和不适用的通过率分母；`total`、原判定和全部案例不变。函数职责保持 design_adherence_stats=checks、tool_adherence_stats=calls，不从检查推算调用。

已有冻结脚本及统计 v3 保留原口径，旧 v1–3 报告及统计 v2 也保持原号、原判定和原统计口径。用户要求按新口径重算 v4 报告时，用维护脚本写独立新目录，输出统计 v4，不修改旧 JSON、规范或冻结快照。工具无调用判定时保持 null，不补造 calls。版本和重渲染流程见[报告修订](revisions.md)。

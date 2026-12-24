---
name: mia-eval
description: 生成 MIA 评估维度、创建并运行独立评分 Workflow、把 Alfred 结果转换为评分数据集，或生成单评与横评报告。
disable-model-invocation: true
argument-hint: "生成维度 | 创建评测 Workflow | 转换数据集 | 生成单评 | 横评"
---

# MIA Workflow 评测

- **生成维度**。给出 MIA 固定设计与关注点时，按[维度生成流程](references/author-dimensions.md)交付可编译量表。
- **创建评测 Workflow**。按[评分 Workflow](references/workflow-evaluation.md#创建评分-workflow)冻结设计，把每个二级指标编译为独立并行节点。使用官方 miacli 保存、验证并在用户授权范围内发布。
- **转换数据集**。给出 Alfred 评测任务及可选的原始明细 CSV 时，按[证据转换](references/workflow-evaluation.md#转换-alfred-结果)生成可导入的数据集。按需导入到评分 Workflow。
- **单评**。按[批跑与报告](references/workflow-evaluation.md#批跑与报告)用固定 Workflow 批跑，或读取已有评分任务，交付 HTML 与统计文件。评分由 MIA Workflow 产生。
- **横评**。按[横评流程](references/comparison.md)配对两份本地单评和配套统计，保留逐指标可比范围。

需要完整链路时依序执行创建、转换、批跑与报告。维护技能按[维护验收](references/acceptance.md)验证。

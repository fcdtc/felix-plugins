---
name: mia-eval
description: 生成 MIA 评估维度、创建并运行独立评分 Workflow、把 Alfred 结果转换为评分数据集，或生成单评与横评报告。
disable-model-invocation: true
argument-hint: "生成维度 | 创建评测 Workflow | 转换数据集 | 生成单评 | 横评"
---

# MIA Workflow 评测

- **生成维度**。给出 MIA 固定设计与关注点时，按[维度生成流程](references/author-dimensions.md)交付可编译量表。
- **创建评测 Workflow**。按[评分 Workflow](references/workflow-evaluation.md#创建评分-workflow)冻结设计，先用 Python 按[各维度证据规则](references/evidence-routing.md)裁剪，再并行判定各二级指标。使用官方 miacli 保存、预检工作流顶层入参，再按授权发布。
- **转换数据集**。给出 Alfred 评测任务及可选的原始明细 CSV 时，按[证据转换](references/workflow-evaluation.md#转换-alfred-结果)交付可直接导入的 UTF-8 CSV，不用飞书 Sheet，不拆证据列。给出目标图时按固定发布版生成同名证据列。
- **单评**。按[批跑与报告](references/workflow-evaluation.md#批跑与报告)先预检固定 Workflow 和 CSV，再按授权批跑；也可读取已有评分任务，交付 HTML 与统计文件。Workflow 统一返回通过、不通过、未知、不适用。核对证据冲突后交付。
- **横评**。按[横评流程](references/comparison.md)配对两份本地单评和配套统计，保留逐指标可比范围。

需要完整链路时依序执行创建、转换、批跑与报告。维护技能按[维护验收](references/acceptance.md)验证。

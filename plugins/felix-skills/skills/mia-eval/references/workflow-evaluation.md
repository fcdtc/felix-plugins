# Workflow 评测链路

使用官方 miacli 的 Workflow、评测任务和数据集子技能。先核对当前空间、固定版本与命令帮助。中间材料放在私有目录，发布、运行和可见范围按用户授权处理。

## 创建评分 Workflow

1. 回读被测 Alfred 的精确发布版，核对 System、固定 Skill 与被引用的指南、工具 Schema、平台注入绑定。编译确认的分组量表。将共享设计及每指标所需证据摘录为私有 JSON。结构为 `{"source_version":"Alfred v240","common":"共享规则和来源","by_dimension":{"a1":"本项的固定规则和来源"}}`。by_dimension 覆盖量表全部 ID。自动注入的字段与实际必填入参分别写明。
2. 用 `workflow motif-create` 创建独立 motif，回读空白 Start / End 草稿，保存完整 `workflow get` 响应。由 `model list` 选择有权限的裁判模型，整理对应的 LLMV2 模型配置为 JSON。用以下命令生成节点文件。

   ```bash
   python3 -I -B <SKILL_DIR>/scripts/workflow_eval.py build --graph draft.json --rubric rubric.md --design design.json --model model.json --out nodes.json
   ```

3. 用 `workflow update --nodes-file` 保存到同一 WIP，再回读。验收 Start.user_input 到每个二级维度各一条边，每个维度到 End 各一条边。一级维度只用于报告分组。每个评分节点有独立提示、固定设计和独立输出。End 按指标编号收集评分，不再用模型汇总。
4. 用已授权样本调试，核对各评分节点实际收到的调用请求和回包、并发启动、缺证状态及可解析输出。修复字段注入和动作为事实证据的误判后再发布。发布前确认目标修订，发布后回读版本和业务场景绑定。实际输出数应等于量表二级指标数。

## 转换 Alfred 结果

1. 从源任务链接取 task_id，用 `evaluation task get` 回读任务，用 `evaluation task record-list` 拉齐全部页。接口取原始输入和来源标识，结果与调用优先用可见 API 字段，API 缺值时用原任务导出目录的 `评测明细.csv` 补齐。性能明细和旧指标列不进入裁判。两边都有时核对运行标识、输出与调用序列。取不到的原始证据保留缺口。
2. 命令支持多个结果页。转换以会话 ID 与轮次关联 CSV，保留原任务、数据、会话和固定版本。每例一行，`case_json` 包含 original_input、cycles 和 source。示例图片占位符只做序列化转义。

   ```bash
   python3 -I -B <SKILL_DIR>/scripts/workflow_eval.py convert --task alfred-task.json --records page*.json --export 评测明细.csv --out scoring.csv
   ```

3. 验收 CSV 行数与源案例一致，无重复或失配。缺 CSV 时省略 `--export`。若任务需要可见工具或产物而来源确实缺证，注明缺口，并按授权决定是否补查。导入时用 `dataset create --motif-id <评分motif> --file scoring.csv`，回读核对行数与字段。

## 批跑与报告

1. 用 `evaluation task create --eval-type graph --task-type 1` 绑定已核验的 Workflow 固定版本及转换数据集，`--mapping '{"user_input":"case_json"}'`。平台人工占位指标仅满足创建条件，实际判定从 End 结果读取。
2. 轮询任务状态直至终态，读取全部 `record-list` 页和 `task get` 响应。按数据和轮次核对分母、节点结果与发布版本。一项缺失或非法时保留该项为未知。取不到评分 JSON 时读取节点结果定位缺口，禁止用本地模型补打分。
3. 使用与发布图一致的量表生成报告。HTML 主表只保留维度、通过率或均分、有效数、覆盖率。逐例评分与依据可展开。报告与同名 `.workflow.json` 一起保管供横评，配套文件含原始输入，按私有评测证据处理。

   ```bash
   python3 -I -B <SKILL_DIR>/scripts/workflow_eval.py report --task score-task.json --records page*.json --rubric rubric.md --space-id <空间ID> --out report.html
   ```

4. 验收全部案例、维度、未知及不适用状态可复核。逐对象均分由代码重算。格式恢复和原判冲突在交付中具体说明。横评使用 `compare_reports.py`，对象键与证据层级齐备才做对象配对。

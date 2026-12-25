# Workflow 评测链路

使用官方 miacli 的 Workflow、评测任务和数据集子技能。先核对当前空间、固定版本与命令帮助。中间材料放在私有目录，发布、运行和可见范围按用户授权处理。

## 创建评分 Workflow

1. 回读被测 Alfred 的精确发布版，核对 System、固定 Skill 与被引用的指南、工具 Schema、平台注入绑定。编译确认的分组量表。将共享设计及每指标所需证据摘录为私有 JSON。结构为 `{"source_version":"Alfred v240","common":"共享规则和来源","by_dimension":{"a1":"本项的固定规则和来源"}}`。by_dimension 覆盖量表全部 ID。自动注入的字段与实际必填入参分别写明。
2. 按[证据裁剪与校验](evidence-routing.md)准备各指标的输入选择规则。用 `workflow motif-create` 创建独立 motif，回读空白 Start / End 草稿，保存完整 `workflow get` 响应。由 `model list` 选择有权限的裁判模型，整理对应的 LLMV2 模型配置为 JSON。用以下命令生成节点文件。

   ```bash
   python3 -I -B <SKILL_DIR>/scripts/workflow_eval.py build --graph draft.json --rubric rubric.md --design design.json --model model.json --out nodes.json
   ```

3. 用 `workflow update --nodes-file` 保存到同一 WIP，再回读。验收 Start → Python → N 个二级裁判 → End。共 N+3 个节点、2N+1 条边。Python 每个输出只接同编号的裁判。一级维度只用于报告分组。End 按指标编号收集各节点的独立输出，不再用模型汇总。
4. **发布门禁**：对刚回读的草稿执行 `python3 -I -B <SKILL_DIR>/scripts/workflow_eval.py preflight --graph draft-readback.json`。Start 的 `schema.output_params` 和工作流的 `graph_param.input_params` 必须各有一个同名字符串字段（本技能新建图用 `user_input`）。CLI 的 `--nodes-file` 不会同步顶层。若顶层缺失，保留 Start 和评分节点不动，在同一草稿经 MIA 网页保存后再回读重验；这是已验证的同步路径，不假定存在单独的顶层编辑入口。仍缺失就明确阻塞，不改 CSV 凑匹配。CLI 显式映射即使能运行也不证明页面可映射。
5. 用已授权样本调试，核对各评分节点收到的调用请求和回包、并发启动、缺证状态及可解析输出。修复误判并确认目标修订后再发布。发布后回读固定版本、业务场景绑定和顶层入参；需要页面跑批时另核对该版本的映射控件，不以 CLI 调试通过代替页面验收。实际输出数应等于量表二级指标数。

## 转换 Alfred 结果

1. 只需提供原始 Agent 任务链接。先按官方 miacli 查看版本和空间。用同一已登录的 pony-mia 可执行文件，从用户项目目录运行。链接整段加引号。默认输出 `.eval/mia-<task_id>-workflow.csv`。可选 `--cli` 指定可执行文件路径，`--out` 指定新的文件名，`--graph` 传目标固定图的回读文件。

   ```bash
   python3 -I -B <SKILL_DIR>/scripts/from_link.py '<评测任务链接>'
   ```

   脚本通过 doctor 校验空间，自动获取 task、motif 和全部结果页。执行记录齐全时直接生成。缺输出或工具记录时，调用 `evaluation task export --export-type 3`，从成功响应中提取当前任务的 MIA 下载地址，只读 ZIP 内的评测明细。若在线回包缺证，按时间倒序查找 Downloads 下同任务的 MIA 导出 ZIP 和解压目录，逐份按任务、会话和轮次核验。交付时引用脚本实际返回的 source，区分在线与本地。用户指定仅在线验证时加 `--online-only`。全部来源都缺证时只补缺失任务的原始 ZIP 或 CSV，重跑时传 `--export`。已有完整私有快照时可走下方离线路径。

2. 已有全量任务和分页快照时，按案例执行状态跳过整例 Failed，保留单项工具失败。运行 `convert` 生成 UTF-8 CSV。每例一行，只有 `case_id` 和一个字符串证据列。证据列储存完整 JSON，含 `case_id`、`original_input`、`cycles` 和 `source`；不转飞书 Sheet、不拆列。未指定目标图时证据列为 `user_input`；给出目标图时，先回读指定发布版本，把完整 `workflow get` 响应传给 `--graph`，使用核验过的同名入参。缺原始导出时省略 `--export`。示例图片占位符只做序列化转义。

   ```bash
   python3 -I -B <SKILL_DIR>/scripts/workflow_eval.py convert --task alfred-task.json --records page*.json --export 评测明细.csv --graph graph.json --out scoring.csv
   ```

3. 转换成功时脚本回读 CSV，逐值比对保留案例的 ID、顺序和 JSON 原文，并检查 MIA 单行 650,000 字节上限；长字段按 CSV 规则读写，不手动拆分。交付时报告转换数和跳过的失败数，两者之和须等于源案例总数。没有可转换案例时退出 2，不生成空 CSV。仅交付 CSV 时，不创建平台数据集；未给目标图时注明尚未核验目标映射。若发现源证据缺口，注明并按授权决定是否补查。

## 批跑与报告

1. **映射预检**：用指定发布版的完整 `workflow get` 响应和待导入的本地 CSV 执行下方命令。脚本只读，无需访问平台；成功输出 JSON（图、motif、版本、入参、行数和 `mapping`），失败退出 2 并定位字段、图声明、行或格式问题。接受目标同名列，以及历史 `case_json` 或默认 `user_input` 列；存在多列、拆列或字段不符时拒绝预检。顶层缺声明按[发布门禁](#创建评分-workflow)修图，不靠重传或改表头。

   ```bash
   python3 -I -B <SKILL_DIR>/scripts/workflow_eval.py preflight --graph graph.json --csv scoring.csv
   ```

   预检通过后，按授权执行 `dataset create --motif-id <评分motif> --file scoring.csv`，或复用已存在的数据集；回读字段和全部数据项，核对案例 ID、行数及证据列与本地 CSV 一致。用 `evaluation task create --eval-type graph --task-type 1` 绑定回读的数据集和预检确认的版本，`--mapping` 取预检返回的映射（左侧是 Workflow 入参，右侧是 CSV 列；`case_id` 不映射）。平台人工占位指标仅满足创建条件，实际判定从 End 结果读取。
2. 轮询任务状态直至终态，读取全部 `record-list` 页和 `task get` 响应。按数据和轮次核对分母、节点结果与发布版本。一项缺失或非法时保留该项为未知。取不到评分 JSON 时读取节点结果定位缺口，禁止用本地模型补打分。
3. 使用与发布图一致的量表生成报告。报告直接读取任务记录中的 `case_id` 和唯一证据列（`user_input`、历史 `case_json` 或生成时使用的目标同名列），逐例核对 JSON 内外案例 ID；缺列或多列时停止，不改原始记录来适配。HTML 主表只保留维度、通过率或均分、有效数、覆盖率。逐例评分与依据可展开。报告与同名 `.workflow.json` 一起保管供横评，配套文件含原始输入，按私有评测证据处理。

   ```bash
   python3 -I -B <SKILL_DIR>/scripts/workflow_eval.py report --task score-task.json --records page*.json --rubric rubric.md --space-id <空间ID> --out report.html
   ```

4. 验收全部案例、维度、未知及不适用状态可复核。多对象判定按实质违规优先、关键缺证其次、适用对象全通过再次、全部不适用最后的顺序复算。格式恢复和原判冲突在交付中具体说明。横评使用 `compare_reports.py`，对象键与证据层级齐备才做对象配对。

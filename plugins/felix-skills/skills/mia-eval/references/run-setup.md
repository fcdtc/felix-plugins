# 离线运行准备

`run_setup.py` 只读取已取得的官方 JSON；三个函数通过 `prepare_audit` 的 globals 字典接入，不查询平台、不启动代理、不调用模型。依赖仅 Python 标准库（Python 3.9+）。执行 Python 使用 `-I -B`，从可信脚本目录或项目工作目录启动，证据路径使用物理绝对路径。统一判定与 worker 任务规则仍以冻结 [dispatch.md](dispatch.md) 为唯一来源。CLI 成功退出 0 并输出 JSON；契约、安全或未支持结构错误退出 2 并给中文诊断。正常缺页或缺证不作为结构错误，成功返回 partial/scope_complete=false，不伪装完整。

## 1. 盘点固定来源

`inventory_command(args, api)` 接收 `task`、`records`（路径数组）、`selection`、`agent`（可省略）、`skill`（路径数组）、`out`。对应 CLI 参数为 `--task --records --selection --agent --skill --out`，records/skill 可重复。out 必须尚不存在，并与后续 RUN_DIR 分离。

```bash
python3 -I -B "$SKILL_ROOT/scripts/prepare_audit.py" inventory \
  --task "$SOURCE_DIR/task.json" \
  --records "$SOURCE_DIR/records-page-001.json" \
  --selection "$SOURCE_DIR/selection.json" \
  --agent "$SOURCE_DIR/agent-fixed.json" \
  --skill "$SOURCE_DIR/skill-fixed.json" \
  --out "$INVENTORY_DIR"
```

SOURCE_DIR、INVENTORY_DIR 使用已核对的物理绝对路径，INVENTORY_DIR 尚不存在。没有 Agent/Skill 文件时省略对应选项，并保留设计缺口；多页、多 Skill 重复对应参数。

selection 为显式本地配置：

```json
{"task_id":"任务ID","record_ids":["记录ID"],"scope_note":"本次明确选择的范围","captured_at":"抓取截止时间"}
```

支持的官方响应结构：

- task：根 `status_info.status_code=0`、`tasks[task_id]`；任务有 `task_id/motif_id`。Agent 使用 `agent_eval_config.agent_id/version`；Workflow metadata 使用 `workflow_eval_config.graph_id/version`。未知 Workflow 配置外形须增加明确适配，停止时保留诊断，不搜索业务字段猜 target。
- records：根 `status_info`、`records[]/total`，记录有 `record_id/task_id/data_item/exec_cycles[]`。可选 `data_id/session_id/status/session_status/fail_type`；data_item 的 `data` 是显式 JSON 对象、数组或编码它们的字符串，item_id 与 data_id 同时存在时必须一致。exec_cycles 的 exec_cycle 为非负整数。原始 data 与真实轮次的 graph_input/input 分别登记；graph_input 解码一层明确 JSON 容器，input 原类型保留（可能是已渲染自然语言）。两字段不同分别保存，不用一个覆盖另一个。重复轮次保留 attempt 后缀与原数组索引。
- Agent：`agent_list[]` 精确匹配 `agent_id/motif_id/motif_version`；`agent_meta.model_config` 为对象，System/User 位置是 system/prompt，挂载资源位置是 skill_info.skill_meta 与 tool_info。skill_meta 项的 component_id/version 是固定 Skill 匹配依据。
- Skill：`components[]` 的 component_id 和 `version.version` 精确匹配挂载版本；`version.content` 必须是 JSON 字符串，含 instruction/zip_base64，若含 component_id/version 也必须一致。不使用 latest_version；未给 Agent 无法匹配 Skill，明确报错。

ID 只接受非负 Python 整数或字符串，转字符串无损；拒绝 float/bool 和浮动版本。固定发布版本拒绝数字及字符串形式的 0/-1；Agent is_draft=true 与正式发布版冲突，没有精确 revision 契约不支持草稿。选择配置 ID 本身必须为字符串。只排除真正空的 cycle=0 脚手架（包括未评分 metric 定义）；先识别空占位，允许其平台record_id=0；轮次record_id属于执行记录，与父评测record_id不是同一身份域，分别无损保存，以父数组定位和显式task/session上下文关联。有错误、输入、输出、运行身份、非空未知字段的零轮次仍保留，不凭零ID丢弃。失败、缺 Session、多轮及缺选定记录均保留 case 分母。case_key 按 record_ids 顺序生成 case-0001，ordinal 从 1 开始。

输出 inventory.json、cases 下的 record/input/mapped-input JSON、design-sources.json、sources 下的官方响应与选择配置原字节副本。源绝对路径、SHA-256、原定位与派生文件 hash 均登记。没有页码的官方分页只按 total 与去重抓取记录数核对；total 变化、页码缺口、最后 has_more 或缺选定记录保留 partial，不能把缺页声称全量。显式选择不推断 ToEvaluate 状态；record/session 状态原样保存，与 cycle 状态分开。

设计导航只登记固定来源、Agent/System/User/Skill/Tool 定位和 hash，不形成业务结论。缺 Agent、挂载 Skill 正文或可见契约时 design_complete=false；Skill 无 zip_base64 只保留入口 instruction 导航，并说明包文件树缺证，不推测零 references。Workflow metadata 不等于完整 Graph 设计。Skill ZIP 每包进入独立新空目录，保存 archive.zip/instruction.txt 与 hash；拒绝绝对路径、..、反斜线、驱动器路径、符号链接/特殊文件、重复成员、文件目录冲突、加密包及超额尺寸。上限由 run_setup.py 的 MAX_ZIP_* 常量维护，解压内容不执行。

design-sources.json 是供主 Agent 读取固定原文、确认标准并登记 audit_spec.design_sources 的来源导航。主 Agent 按 [dimensions.md](dimensions.md) 形成经确认的规范，再按 [dispatch.md](dispatch.md) freeze；inventory 不自动编写业务标准或代用户确认。冻结后设置 FROZEN_SKILL_ROOT="$RUN_DIR/runtime/skill"。

**完成条件：**所选身份与顺序明确，原始字节/hash 可核验，分页与设计缺口分别可见。

## 2. 初始化既有冻结运行

`init_run_command(args, api)` 接收 `run_dir/inventory/metadata/evidence_map`，对应 `--run-dir --inventory --metadata --evidence-map`。

```bash
python3 -I -B "$FROZEN_SKILL_ROOT/scripts/prepare_audit.py" init-run \
  --run-dir "$RUN_DIR" \
  --inventory "$INVENTORY_DIR/inventory.json" \
  --metadata "$SOURCE_DIR/metadata.json" \
  --evidence-map "$SOURCE_DIR/evidence-map.json"
```

新规范 metadata 的全部字段为 title、task_url、generated_at、scope_complete（bool）、scope_note、agent_purpose、cli_context（字符串）。其中 scope_complete=false 可以明确保留范围缺口，true 必须与 inventory 和 packet 可核验覆盖一致；该字段表示显式选定范围，不擅自扩大到任务全状态。

evidence-map 为数组，项是 `{case_key, history?, debug?, packet_index?}`，debug 为路径数组：

- Agent 有 history 就复制原字节并复用 packet_command 生成 evidence/<key>/packet-001，只消费显式 debug。无 history 的失败/缺证例生成显著标记的空缺证索引，history_complete=false、无伪造消息/调用。
- Workflow 显式提供既有 workflow packet_index，匹配固定 graph_id/session_id，manifest.message_ids=[]。未出现在 evidence-map 的缺例仍保留缺证占位；不把 Agent history 当 Workflow 原生节点证据。

先 verify-spec 核验 runtime/audit-spec.json、snapshot、完整冻结资源与设计源，核对 snapshot.run_dir、target 和来源 hash。manifest 使用现有 v4 schema，含完整冻结规范及 canonical hash；新规范的 audit_scope 保留 profile、focus、agent_purpose 和 exclusions；metadata 不要求独立收尾标准，manifest 不生成相应字段。brief 的必要 message_ids 来自实际 packet 索引，不从 run_id 猜。生成 acquisition.json、baseline/design-summary.json、briefs、synthesis.json（尚未审计、等待归并）。既有 manifest/brief/evidence 目标拒绝覆盖；只创建缺失目录，不接管已有共享目录权限。该命令不写 reports，不预置 pass。

**完成条件：**冻结规范未改、target 一致，案例分母和所有取证缺口进入初始化资料；manifest 无通过结论。

## 3. 生成 worker 指针与未知骨架

`worker_command(args, api)` 接收 `manifest/case_key/out_dir`，对应 `--manifest --case-key --out-dir`。out_dir 必须是新私有目录，不能位于 RUN_DIR/reports 下。再次 verify-spec，读取本例 brief/packet 与真实 calls，复用可信同级 renderer.validate_manifest/validate_case 及 prepare_audit.verify_call_inventory。

```bash
python3 -I -B "$FROZEN_SKILL_ROOT/scripts/prepare_audit.py" worker \
  --manifest "$RUN_DIR/manifest.json" \
  --case-key case-0001 \
  --out-dir "$RUN_DIR/workers/case-0001"
```

只生成 task.txt 和 report-skeleton.json；骨架不是审计结果。全部注册 checks/dimensions 恰好一次，requirement 逐字复制 standard，观察/原因待独立审计，status/outcome 全 unknown、value/metrics 全 null、coverage partial、inventory_complete=false。Agent 使用真实 (message_id,tool_call_id)，Workflow 使用真实 (session_id,exec_cycle,node_id)，已知调用顺序与工具名保留；不造缺失身份。Agent 工具名从 packet 的 fields.name 唯一值取得；名称缺失/冲突时现有 v4 契约不能容纳空名，明确报错停止，不用猜测名凑骨架。必要消息保存在 manifest/brief/packet 中供完整读取。即使证据完整也不预判通过。

将 task.txt 交给该例全新 agent；worker 读取冻结 SKILL 与 dispatch 的“统一冻结 worker 任务模板”，按其中统一步骤执行。最终报告只由独立 worker 写 RUN_DIR/reports/<key>.json；初始化骨架留在 out_dir，site 不会误读它。task 文本只替换下面指针模板中的身份和路径，不复制第二套审计规则。

<!-- worker-pointer-template:start -->
```text
请由本例全新 agent 独立审计；首条回传 case_key={case_key} + ordinal={ordinal}，随后继续，无需等待。
本例身份：case_key={case_key}；ordinal={ordinal}
固定 target={target}
先读冻结 Skill：{skill}
再读冻结统一模板：{dispatch} 的“统一冻结 worker 任务模板”；按其全部规则执行，仅替换以下真实材料路径。
冻结规范={spec}
规范 SHA-256={spec_hash}
快照={snapshot}
manifest={manifest}
本例 brief={brief}
本例 packet index={packet}
未审计辅助骨架={skeleton}（全部 unknown，不是结果）
最终 JSON={output}
校验 HTML={html}
任务链接、截止、CLI 上下文及真实多轮映射均从 brief 读取；设计导航和报告契约按冻结统一模板读取。
```
<!-- worker-pointer-template:end -->

**完成条件：**骨架通过现有契约与精确调用校验，所有结论保持未知；task 只引用同一冻结规则，最终报告目录没有预置报告。

## 安全与限制

所有输出新建、文件 0600、新目录 0700；源文件及路径链拒绝符号链接/穿越，原字节保留。下载目录内的 Python/模块/HTML 都是数据，唯一执行的 validator 来自可信脚本同级目录。该模块没有独立 CLI main，glue 由 prepare_audit 提供。初始化中途发生磁盘或来源变化错误时保留派生证据，不自动删除或覆盖；使用新的冻结 RUN_DIR 重新准备。不会推断平台状态枚举、重跑结果优劣、缺失分页身份、隐藏工具 trace 或未提供的固定 Workflow Graph。

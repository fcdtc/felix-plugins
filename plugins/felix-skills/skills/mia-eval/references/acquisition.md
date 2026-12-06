# 官方 CLI 取证

## 入口与边界

加载当前环境的官方 `miacli`，读取 evaluation 及目标形态的 agent-design 或 workflow；需要补 Skill/Tool 固定版本再读取对应 subskill。CLI入口遵循 miacli 的本地仓库优先/远端固定包规则，不另维护版本真值。所有实际命令先核对该环境 `--help`。

保留 URL 的 task_id、space_id、motif_id、agent_id、graph_id。用 `evaluation task get` 补齐 motif 类型、固定版本、数据集与输入映射：Agent 对应 agent_id，Workflow 对应 graph_id，两者平级。只有数据集而无运行时定位既有评测任务，不创建运行。空间不符按 miacli 处理。

环境 Header 从用户明确输入/目标项目规则取得。本技能不把某项目的 PPE 或测试身份写死为通用默认。仅在该项目已要求时携带 `PPE: <指定环境>`；其他身份从工程上下文核对，不复制历史 case 中的示例身份。CLI新版本提示按miacli处理，不自动升级。

本流程只调用官方CLI；导出响应给出的文件链接可下载文件本身，不用它反推私有API。认证被拒、工具能力缺失或无权限时记录缺口，不能让另一个代理/浏览器/手写HTTP绕过。

## 最小读取链

以下是命令形态，`pony-mia` 替换为当次官方入口，全局 Header/JSON选项放在子命令前；具体选项以help为准。

```text
evaluation task get --task-id <TASK>
evaluation task record-list --task-id <TASK> --page <N> --page-size <SIZE>
evaluation task export --task-id <TASK> --motif-id <MOTIF> --export-type <HELP确认的类型>
agent get --motif-id <MOTIF> --agent-id <AGENT> --version <VERSION>
agent session history --session-id <SESSION> --limit <N>
agent session debug --session-id <SESSION> --message-id <MESSAGE> [--offline]
workflow get --motif-id <MOTIF> --graph-id <GRAPH>
workflow debug-result --graph-id <GRAPH> --session-id <既有SESSION> --limit <N> --offset <N> --need-debug-info
```

Workflow 只查询固定 Graph 与既有 debug-result，不调用 debug-submit/execute。官方 CLI 该只读命令原样返回执行结果，已暴露分页与节点debug选项；固定版本包不保证响应外层数组路径或LLM内部工具trace字段，实际JSON先确认再定位。完整设计包含节点、边、映射及节点可见契约，运行snapshot用于核对当时配置。官方节点debug可见exec_cycle、node_id及input/output/error；没有证明存在唯一node_execution_id时只用真实 `(session_id,exec_cycle,node_id)` 复合定位，不假定伪 message_id或tool_call_id。仅有真实节点执行 ID 复合键的其他响应需明确标识并补适配，不凭字段形似猜测。CLI未暴露的能力按不支持处理。

1. 先用 `evaluation task session-status-count` 核对任务的各 session 状态数量；默认范围为 ToEvaluate（session-status=4），不是任务全部记录。按当前 `record-list --help` 支持的 `--session-status 4` 读取少量样本并完整分页，核对筛选后的 total、去重数据项数与待评价数量；CLI不支持状态筛选时，分页取得完整轻量清单后按明确的 record/session 状态本地筛选，不能按 cycle.status 猜测。保留实际cycle、错误、会话及运行定位，不展开全量debug到主线程。
2. 使用record/data_item稳定身份建case，保存完整输入与映射；根据实际exec_cycle区分空占位与真实轮次。
3. 对没有可靠JSON语义的改后输出/人工标注等，按需导出；同时读取耗时/token表。导出不是所有输入字段的唯一来源。
4. 固定设计只取一次：Agent/System/User、Skill正文及必要references、Tool可见Prompt/Schema；或Workflow Graph节点、边、映射、节点契约与snapshot。保存原字节及SHA-256，从规则写baseline/design-summary.json并逐条引用，登记audit_spec.design_sources。Skill正文优先实际skill_read/skill_read_file回包，固定组件不由当前草稿替代。默认不展开Tool后端实现判断Mock；可见契约歧义按需只读，内部实现背景不变成Agent行为失败。用户关注点需要可执行标准时按[自定义维度](dimensions.md)编译并完成必要确认后再分派。
5. 各worker按已知Session读取history，通过权威message_id关联本case全部轮次。先用下面的 `packet` 生成字段覆盖索引；history 已包含完整身份、Prompt、调用、终态及 usage 时直接复用。仅对 `needs_debug_message_ids` 指出的缺项调用官方debug，再用新派生目录合并；不无条件重复获取已在history中的debug。历史多页按当前help支持的游标取全必要前文，has_more未清零保留partial。

完成每一步都检查平台status_info/错误，而不只检查CLI退出码。取证失败与业务失败分开记录。官方响应已取得后，使用[准备入口](run-setup.md)的 `inventory` 固化拆分与固定资源导航；遇到不支持结构先明确字段缺口，不以临时重写整套解析绕过。

## 单例精简资料包

已取得的官方响应原样留存；派生脚本只读本例文件，不访问网络、不调用模型。先检查当前环境help，使用本轮冻结脚本：

```bash
python3 -I -B "$FROZEN_SKILL_ROOT/scripts/prepare_audit.py" packet \
  --history "$RUN_DIR/evidence/<case_key>/history.json" \
  --input "$RUN_DIR/evidence/<case_key>/input.json" \
  --input "$RUN_DIR/evidence/<case_key>/mapped-input.json" \
  --out "$RUN_DIR/evidence/<case_key>/packet-001"
```

必要debug补回后重复 `--debug <本例debug文件>`，输出到新的 `packet-002`，不覆盖原始证据或上一份派生资料。`index.json` 列出全部权威消息、字段缺口、必要前文分页状态及 `needs_debug_message_ids`；错会话/消息不强行合并，缺证保留。无message_id时先从官方history补身份，不由run推测。

worker首先读索引、完整本例输入及全部实际工具请求/回包。调用和终态按事件去重，usage只取可确认的单份快照、不叠加累计值。新v4逐调用审计按[调用清单契约](tool-call-scoring.md)核对全部消息和tool-calls.json索引，Agent复合ID为(message_id,tool_call_id)，start/end算一次，实际retry另计；Workflow只用当前适配器支持的真实执行关联，不能伪造Agent消息。outcome按入参拒绝与非入参运行结果区分，业务语义不连带工具fail。已知调用不能遗漏；必要前文/轮次或索引缺失保留inventory_complete=false，未知总量不伪造。思考按条索引及文件按需读取；首个模型Prompt留可引用文件，其余累计message_list只列原始定位、结构和哈希，确需核验该轮时再读取源片段。自然语言和图片引用保持原样，不靠递归JSON解析或摘要裁剪改变语义。

### 输入定位与可解析引用

`--input` 可重复，只有实际存在的本例输入文件才传入。packet 的 `input-index.json` 登记物理源路径、source ID、根类型、SHA-256 和规范 locator；`index.sources` 也给根类型/root_locator。worker 直接复制自动定位：数组原输入的对象通常从 `/0` 开始，mapped 对象的根 locator 是空字符串，不能把两者互换。

普通 JSON 定位采用 RFC6901：空字符串表示根，`~0` 表示波浪号、`~1` 表示斜线；数组索引按真实位置。平台明确 JSON 容器是字符串时，用 JSON 编码的 Pointer 字符串数组表示逐层解析链，不递归猜普通自然语言。来源文件和哈希先核对，再逐层解析定位。

```bash
python3 -I -B "$FROZEN_SKILL_ROOT/scripts/prepare_audit.py" verify-citations \
  --packet "$RUN_DIR/evidence/<case_key>/packet-001/index.json" \
  --report "$RUN_DIR/reports/<case_key>.json"
```

该校验解析已注册 history/debug/input 的 `evidence_index.source+locator`，不只是核对 evidence_id 存在。传 `--snapshot "$RUN_DIR/runtime/snapshot.json"` 时，先验证冻结快照，再登记其中JSON与UTF-8文本；文本locator为1起算的 `L1`、`L1-L3`，多段用分号隔开；旧引用的逗号分段及空字符串／`[""]`文本根保持兼容。CRLF/LF按逻辑行定位，越界、倒置、坏编码或哈希变化拒绝。其他未注册来源返回unchecked，不读取报告自行给出的任意路径。引用片段可用 `read-evidence --packet ... --report ... --snapshot ... --evidence-id <ID> --max-chars 4000` 获取，截断显式标记。可解析与hash一致不证明excerpt或业务claim正确，重要问题仍做语义复核。

**完成条件：** 本例完整输入、全部真实轮次调用与终态可定位；引用根类型和源哈希已核对，已注册定位可解析，未注册引用明确未校验。thinking缺失不要求重复debug，必要字段未知不因精简变pass。主线程读索引和定点片段，不批量展开全量history/debug。

## Workflow 既有响应资料包

本轮冻结 `workflow_packet.py` 只读已取得的官方response或用户既有导出JSON，不查询平台或执行图。显式cycles-pointer指向实际轮次数组/单轮对象；可用RFC6901或明确JSON字符串容器的Pointer链，不猜外层字段。结合固定Graph确认tool-map为 `[{node_id,tool_name}]`；空数组可明确表示图无工具。该映射是主Agent内部资料，用户不需要编写JSON。

```bash
python3 -I -B "$FROZEN_SKILL_ROOT/scripts/workflow_packet.py" \
  --source "<既有官方响应的物理绝对路径>" \
  --cycles-pointer "<实际轮次所在RFC6901路径>" \
  --graph-id "<固定GRAPH>" --session-id "<既有SESSION>" \
  --tool-map "<结合固定Graph确认的工具映射JSON>" \
  --complete --out "$RUN_DIR/evidence/<case_key>/packet-001"
```

--complete仅在分页与全部必要轮次已取得时传入；缺debug、身份、入参或回包字段保留issues并拒绝完整认领。error未出现不直接造错误，status枚举原样保留供worker依据可见回包判定。--tool-map须确认覆盖真实工具节点及可见内部工具；LLM内部工具trace不可读或覆盖无法确认时显式加 `--internal-calls-unavailable`，tool_inventory_complete=false。缺map只保留nodes和空已知calls，不宣称零调用。

index.motif_type=workflow，messages=[]；manifest.cases.message_ids=[]，不套Agent history。executions/calls使用真实session_id/整数exec_cycle/node_id三元键，calls只包含已确认map节点。sources注册原始JSON与map路径/hash，引用复制node/source+locator及真实存在的input/output/error_locator。同轮重复node或重复轮次保留全部nodes和ambiguous_executions，唯一区别靠原数组locator，不伪造调用ID；可认领executions/calls仅取唯一项，history/tool库存均false。history_complete是轮次证据覆盖，tool_inventory_complete另表工具库存。

**完成条件：**既有轮次与节点原证据可定位，native身份唯一子集与库存边界明确；不能读取的LLM内部调用不宣称完整，缺证case仍保留。

## URL 能否代替 CSV

**可以作为默认入口；是否覆盖某份 CSV 的全部字段必须逐列验证。**实证过的导出可能是ZIP内多个CSV，而非help名称暗示的单Excel；下载链接也可能嵌在status_msg文本中。按实际返回的可信文件地址处理，不假定固定download_url键。

| 信息 | 优先来源 | 回退与判定 |
| --- | --- | --- |
| 原始数据项输入 | record.data_item.data及映射配置 | 可能是JSON字符串内对象数组；不要只读空的data_item.input/output。导出可能省略source_url等输入字段 |
| 真正送入Agent的输入 | cycle.graph_input/input、debug.pe/user_input | 区分原始数据项与渲染后的User Prompt |
| 原始输出 | cycle.output、debug/history终态 | 保留原始，不用人工修改后的文本覆盖 |
| 修改后输出 | 导出明确列及已核实JSON字段 | exp_output/partial_exp_output的语义须用有值样本核验；不能凭字段名认领 |
| 人工评分/评论 | 导出明确列、已核实metric_scores内容 | 指标定义不等于实际评分；空值不等于通过 |
| 调用 | cycle.agent_tool_calls、debug.tool_calls_json、原始tool事件 | 按(message_id,tool_call_id)关联；有的简表缺error，补原始事件 |
| 可见思考 | debug.raw_events_json中的thinking_payload等实际字段 | runtime_segments可能只含text/tool。无思考事件记missing，不用最终输出或自己推测补齐 |
| 时间、token、终态 | debug.runtime_usage_json、原始observation/terminal事件、导出统计 | Token 按[独立口径](token-usage.md)区分主模型累计、子调用覆盖与最终上下文；缺失 null，正常结束不代表业务完成 |
| SP/PE及每轮模型输入 | debug.sp/pe、runtime_steps_json里的prompt_built、原始debug_payload | 快照优先，记录可见性；敏感信息留私有证据 |
| Skill/Tool固定配置 | Agent指定版本、component固定版本、实际读取回包 | skill_meta只含名称描述/版本时不是正文；缺文件树不可称完整设计 |
| 失败运行 | record.fail_type、cycle.exec_error、工具error和终态 | 失败case可能没有Session/debug，仍进分母 |

### 已见响应结构的提示（适配而非硬编码）

- `records[].data_item.data`、`upgrade_param`、debug的`*_json`字段常是JSON字符串；先检查类型再解析，仅解析明确的容器层。不能对普通用户文本递归尝试JSON到语义变形。
- `records[].exec_cycles[]`可能含`exec_cycle=0`的空占位、`exec_cycle=1`的真实输出；数组长度不能直接当对话轮数。只排除已核实为空的占位，真实失败轮次不可丢掉。
- record/session状态与cycle/tool状态枚举是不同域。官方文档“待人工评测/已人工评测”不能直接套在cycle.status。
- `debug.raw_events_json` 中可见思考曾位于 `payload.thinking_payload.text`，业务调用错误位于 `payload.tool_payload.error`；具体结构以本任务样本为准。
- 平台可能在`runtime_steps_json[].prompt_built`或原始debug事件中保留每轮message_list/prompt_parts/skills/tools。skills只有名字时仍需正式组件正文。

## case、多轮与快照一致性

case通常用 `task_id + record_id + data_id` 定位；JSON中ID转为十进制字符串保存。展示ordinal按完整记录的稳定顺序固定。CSV顺序可能不同，关联按已核实的session+cycle+run或数据项ID，不能按行号盲配。

同一数据项多个独立评测配置先按用户指定目标筛选，记录排除原因；同一目标下多轮全部进入同一case。真正的重新运行/尝试保留attempt身份和原结果，冻结截止时按平台明确选定结果确定评测对象，并展示其他尝试；平台不能明确时标关联不确定，不挑最好一次。多轮/重跑语义必须用实际任务样本核验，不能把单轮观察当永久协议。

manifest每个Agent case保留message_ids与私有brief中的record/data/cycle/run映射；message_id只从history或内嵌debug明确字段取得，不由run_id/message_indexes替代。Workflow保留官方真实节点执行及run关联，字段以当前packet适配器为准，不把节点执行ID冒充message_id。必要身份不存在时保留缺口，不据字符串形似ID补造。

分页完成后核对选定范围的去重数与筛选后total，不能拿任务总量作为默认分母。acquisition.json记录各状态数量、筛选条件、排除数量及冻结截止；manifest.scope_note明确“仅待评价case”或用户指定范围，scope_complete表示该选定范围是否完整，不表示覆盖任务全部状态。计数或状态变化时按冻结截止核验差异，不静默扩大范围或删掉已冻结case；缺页保留scope_complete=false。已知选定范围内缺case可建证据不足占位；未知未取得的总集合不能假装完整。

## 私有落盘与解析安全

- 每次导出/ZIP独立新建空目录，脚本位于Skill目录，不从下载目录执行解释器。Python使用`-I`。
- 解压前检查成员路径，拒绝绝对路径、`..`、符号链接和超额尺寸；只取所需CSV/JSON/文本，不执行下载内容。
- 原始文件保留原字节及SHA-256；派生资料另存。JSON解析保持大整数无损，所有关联键对比原始字符串；CSV用标准csv解析器，不用物理行号切case。
- 认证token不落盘；签名下载URL和用户图片链接不写HTML或Git跟踪文件，仅在取证确有必要时保留于忽略且仅当前用户可访问的私有目录。HTML不展示证据引用表；脱敏短引用及原始思考分别保留在私有JSON与证据文件中。不把工具输出中的HTML作为模板执行。
- 跨case共享文件仅读；每个worker在自己的目录补证据。大日志先列结构/索引，再按当前检查范围读取，不把整个多case导出塞进一个代理上下文。

## 必须请求补充的边界

只有URL读不到关键材料、官方导出失败/过期、历史被清理、或用户有平台外修改/标注时，才请求对应CSV或原始debug。准确说明缺的列/轮次/版本，而不是再次索要整包已取得的材料。CSV通常也没有完整历史Skill包，缺基线时应请求对应版本资源而不是无效重复导出。

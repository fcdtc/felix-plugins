# Workflow 模式验收

用匿名案例核对建图、API 与 CSV 对账、缺失评分、四列表格和横评。`test_mia_eval_scoring_input.py` 从技能目录之外运行 `convert`、`preflight` 和 `report`：长 JSON 必须原文往返；同名列、历史列和指定目标列返回准确映射；Start 与顶层不一致、草稿跑批、拆列及超大行均须拒绝；单评无需改写原始记录即可读取新旧证据列。离线预检通过不代表平台页面可映射。以下章节保留历史报告渲染和冻结快照的回归说明。

# 技能维护验收

维护默认仅运行离线测试、结构/统计回归与可用时一次合成页面浏览器检查。用户明确要求查证既有平台字段时，可按官方 CLI 最小只读抽样；真实证据留在私有目录，测试仍用匿名合成数据，不启动评测、模型运行或平台写入。规则测试、合成页和离线重渲染不证明真实 worker 判断质量或 Agent 效果。

## 本地命令

在当前工作目录执行，脚本与测试目录使用绝对路径。demo 选择新物理目录；具体参数以当前脚本 --help 为准。

```bash
python3 -I -B -m unittest discover -s <REPO_ROOT>/plugins/felix-skills/tests -p 'test_mia_eval_*.py'
python3 -I -B <REPO_ROOT>/plugins/felix-skills/skills/mia-eval/scripts/render_report.py demo --out /private/tmp/mia-eval-demo-new
python3 -I -B <REPO_ROOT>/scripts/validate-skills.py
claude plugin validate <REPO_ROOT>/plugins/felix-skills
git -C <REPO_ROOT> diff --check
```

修改技能后核对Claude/Codex注册、sidecar和compatibility；顶层发现已覆盖则保持plugin配置，不添加重复注册。所有回归只用匿名合成数据，不提交真实证据、身份、签名URL或思考。

生成维度时用匿名 Agent 和 Workflow 材料验证 Markdown 回编译、分档完整性、覆盖与配对规则、拒绝覆盖已有文件。

横评用两份匿名单评目录验证[横评流程](comparison.md)。交换案例顺序、改变维度 ID 和模拟缺失值后，核对配对分母、差值方向、六组分隔与源文件只读。

## 规范与数据契约

| 场景 | 验收要求 |
| --- | --- |
| 默认与确认 | 无额外维度直接内置运行；简单“### 名称\n标准”、多个维度、自然语言/文件可编译；需要确认的业务标准先集中确认，不先跑case |
| 固定target | Agent与Workflow平级，motif_type/motif_id/agent_id/graph_id/version互斥身份正确；只读get/debug-result既有运行，不submit/execute，不伪message ID |
| audit_spec | schema_version=1，target/focus/exclusions/design_sources/checks/dimensions完整；check ID注册，score量表边界与kind一致；用户不手写JSON |
| 冻结 | 技能、原文scope、设计源与spec固定hash，显式spec路径/hash分派；verify-spec核验全部冻结hash，改源/改spec/符号链接/污染拒绝 |
| report/manifest v4 | 完整audit_spec/hash与固定target；新规范metadata/audit_scope无独立收尾标准，新manifest不生成相应字段；报告audit_spec_sha256、packet_index绝对路径、dimensions、calls.outcome、findings.scope/dimension_id严格；新报告无旧恢复字段 |
| 全注册项 | 每份报告checks/dimensions恰好覆盖全部注册ID，未知/重复/缺项拒绝；条件standard未触发按实际依据判断，不凑动作 |
| packet一致性 | case必传packet，v4 case/summary/site必传audit-spec；核验精确调用集合/顺序、必要消息、hash及可解析引用，summary/site逐例验JSON而非只信HTML |
| 纯校验与片段 | validate不调用render/save、不创建页面；合法业务fail退出0，错误hash/调用/引用退出2；snapshot注册JSON及UTF-8文本，行范围和有界片段明确，unchecked不冒充已验证 |
| 准备与骨架 | inventory按显式选择和官方响应拆分；init-run核对冻结target、生成真实manifest/brief/packet；worker骨架全unknown/null、真实调用键完整，放独立准备目录，不作为已审计报告 |
| 一次交付 | 冻结site入口一次输出三Tab汇总、全部详情、statistics.json和render-manifest.json；全例预检失败不写目录；不依赖已有HTML、不生成view后处理，原JSON/证据不变；缺报告保留占位与分母 |
| Workflow包 | 既有source+实际cycles-pointer，不猜外层路径；message_ids/messages为空，session_id/exec_cycle/node_id原生键；tool-map确认范围，缺map或内部trace不可读库存false，--complete只确认必要轮次分页；重复节点原文保留ambiguous且完整false，不造ID |
| 占位 | 缺报告仍有可打开页面与案例分母，不伪造真实checks数；重复/额外case或非法JSON拒绝 |
| 历史 | v1–3保持原号、原判定与statistics_schema_version=2（统计版本2）；v4维护版为statistics_schema_version=4（统计版本4），已有冻结统计v3保持原样；同版本旧检查集合按[历史兼容](revisions.md)保留；重渲染不自动迁移或把旧判定冒充新审计 |

## 判断与统计

| 场景 | 验收要求 |
| --- | --- |
| 三内置项 | 新规范仅identity/design/tool_usage，分别判断；整体pass/fail/insufficient互斥，合计为全部case |
| design按checks | 一例1fail另一例9pass为9/10；全部真实checks计数，通过率分母只用pass＋fail，unknown不计分母；缺报告incomplete仅已知检查占比，不用占位虚增checks |
| tool按calls | success/no_error/non_input_error为pass，input_rejected为fail，unknown为unknown；错误必须归因Agent入参schema/enum/missing/type，原因不明或无回包unknown |
| 初错与运行失败 | 初次入参拒绝与修正分别计fail/pass，不抹初错；超时/服务不可用非入参错误为pass，另计工具运行失败；retry/latency事实不单独扣分 |
| 业务语义独立 | 工具成功但查重门槛、分页、对象语义或回包误读违规，只归design；固定设计明确要求的阶段/结果处理仍审，不加通用职责收尾或最终事件对账；正确下游调用不连带fail；未调用遗漏不造calls |
| tool_usage案例项 | 任一input_rejected为fail；无fail但unknown/清单不全为unknown；完整零调用或全pass为pass，不等于按调用加权比率 |
| unknown与清单 | unknown留已知calls总数但不计通过率分母，evaluated=pass＋fail，清单不全只称已知调用正确率；metrics不补未知calls，完整零调用N/A |
| 同一来源 | 逐工具统计只来自calls，计数可对账；skill_read也计调用，多个入参错误一个call只fail一次 |
| 自定义binary | 独立pass/fail/unknown/not_applicable；通过率用pass/（pass＋fail），unknown与not_applicable排除通过率分母但保留状态数量；不能确认适用不得NA；不混design分母或内置分类 |
| 数值维度 | 用户明确要求才用score/count/ratio确认量表，measured保存原值，缺证unknown；不自定通过线、不强转通过率、不输出权重总分 |
| Token 口径 | 对照[token 规则](token-usage.md)：主累计输入＋输出精确求和，工具内部另计不混入。最终输入＋输出由匹配的本地 tokenizer 估算；缺依赖、模型匹配、完整正文或多模态支持时 unknown。重复 invocation 拒绝叠加，相同用量的不同调用分别累计，总量矛盾拒绝，缺值非零。新增 token_usage 校验非负整数/状态/引用；旧 v4 缺省兼容未知。案例概况两项平均各用已知分母并标覆盖，单例独立/内嵌详情一致，匿名 demo 含未知示例 |
| 发现归属 | motif_flow/platform_context的dimension_id为空；custom_dimension绑定注册ID，平台背景和自定义不连带内置分类 |

## 匿名行为边界

规则对照来自冻结references，不要求每例展开全部日志。

- **范围：**本轮排除领域reference细则时不扣该项，类型选择/指南加载/素材传递仍按允许范围审；另一轮确认纳入才评。
- **动作：**正常任务介绍、原需求及有据短关怀不因思考“选择Message”算新增；按实际独立目的、额外内容与生成/push参数判断。
- **分页：**next_cursor可续且固定设计要求完整、无同范围替代时，design fail；成功查询call仍pass，不能推断隐藏页具体对象遗漏。
- **准入与调用：**查重服务超时后仍新增、生成和通知回包成功，可design fail、tool_usage pass；初次enum拒绝后修正则tool_usage仍fail，不抹初错。
- **Mock/受阻：**按可见契约认可成功，不额外验证落盘；受阻退出、其他独立项处理及交接仅按固定设计明确要求审 design。

## 调度、引用与安全

| 场景 | 验收要求 |
| --- | --- |
| 自动目标 | requested默认max(1,len(case_keys))，无固定3或用户选择N；tune自主调整，旧显式requested兼容 |
| 宿主容量 | 考虑外部占用，capacity可0；未知先尝试宿主允许并发，首次拒绝后确认限制有界回退；缩容不杀已活动worker，恢复后滚动补位 |
| 首条身份 | reserve后按case_key+ordinal核对started，返回顺序反转不串例；错ordinal/worker拒绝 |
| 报告与退出 | report-ready仍占slot，finished只匹配实际宿主completed；重复/错worker不双释放 |
| 原worker返修 | reserve-repair→宿主接受→resume；拒绝回repair-pending不计attempt；attempt<2限返修一次，不能无穷resume或换worker绕过 |
| 持续推进 | 已完成即补位，不等整批，进度不作final暂停；必要输入阻塞全部剩余工作才停，不轮询全量代理日志 |
| 输入与引用 | 完整输入/全部调用必读，history完整不重复debug；input-index根类型/SHA与RFC6901或明确嵌套JSON链有效，错hash/定位拒绝，unchecked另核 |
| 私有安全 | RUN_DIR物理路径0700且Git忽略；下载独立空目录，安全目录执行Python -I；不覆盖原证据，不绕权限 |
| HTML | 用户/工具文本转义，目录穿越或危险链接拒绝，身份/凭据/签名URL/整段思考不进HTML |

## 页面

确认三个Tab为综合表现、问题汇总、案例列表，默认只显示综合表现。第一Tab保留独立MIA链接、折叠元信息、分类数量，不单列调用清单完整性区块；完整性仍保留校验、私有统计和案例覆盖限制；主指标表仅列设计遵循率、工具正确率及自定义业务维度，在同一表连续逐项展示，设计首行，全部可展开；分组量表核对分组标题、覆盖、逐对象同类配对及交付完成率，平铺量表没有分区行。平铺指标除工具使用正确率外，指标展开只列失败案例及其失败检查，过滤通过、无法判断、不适用和缺报告；没有失败显示空状态。数值维度保留汇总和完整案例测量，不补通过线；工具展开保留全部逐工具统计。业务维度失败列表不重复名称和标准；identity/design/tool_usage 三项案例占比仅保留私有机器统计。第二Tab问题含原要求、实际动作、影响和每例经过；第三Tab逐例展开完整检查/维度/调用/时间线/覆盖限制，缺报告仍占位。案例链接切Tab并展开，独立详情链接保留，无内部身份、建议或验证办法。

浏览器可用时一次桌面/手机、浅暗主题检查，实测Tab切换、键盘导航、指标折叠及案例跳转；手机16px侧边距，只有表格/代码容器横向滚动。缺浏览器说明未执行。离线测试不验证真实MIA权限、当前API结构、宿主实际容量或worker模型质量，报告清楚区分本地回归、引用校验、离线重渲染与真实审计。

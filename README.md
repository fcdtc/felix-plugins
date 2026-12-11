# felix-plugins

felix 的 Agent Skills 仓库。同一份 `SKILL.md` 可以通过 Claude Code plugin、Codex plugin，或标准 Agent Skills 目录分发；平台专属的展示和调用策略放在对应 sidecar 中。

## 安装

Marketplace 名为 `felix`，插件名为 `felix-skills`。远程安装适合日常使用，本地安装适合开发和调试当前工作区。

> 不要同时通过 plugin 和文件复制工具安装同一批 skill，否则客户端中可能出现重复项。

### Claude Code

远程安装：

```bash
claude plugin marketplace add fcdtc/felix-plugins
claude plugin install felix-skills@felix
```

本地安装时传入包含 `.claude-plugin/marketplace.json` 的仓库根目录：

```bash
claude plugin marketplace add /absolute/path/to/felix-plugins
claude plugin install felix-skills@felix
```

修改本地 skill 后，可以重启 Claude Code，或运行 `/reload-plugins`；必要时使用 `/reload-plugins --force`。通过 `claude plugin list` 和 `claude plugin details felix-skills` 检查安装状态。

Claude Code 中的 skill 使用 `felix-skills:<skill-name>` 命名空间。

### Codex CLI

远程安装：

```bash
codex plugin marketplace add fcdtc/felix-plugins
codex plugin add felix-skills@felix
```

远程更新时先刷新 marketplace，再重新安装插件：

```bash
codex plugin marketplace upgrade felix
codex plugin add felix-skills@felix
```

本地安装时同样传入 marketplace 仓库根目录：

```bash
codex plugin marketplace add /absolute/path/to/felix-plugins
codex plugin add felix-skills@felix
```

安装或更新后必须重新开启 Codex 会话，再通过 `/plugins` 和 `/skills` 检查实际加载结果。`show-me` 的完整调用名是 `felix-skills:show-me`，不是 `showme`；它只允许显式调用，但仍应出现在 `/skills` 列表中。

Codex IDE 扩展不使用 plugin marketplace 时，可以把所需 skill 安装到项目级 `.agents/skills/` 或用户级 `~/.agents/skills/`。

## 中文文本去 AI 味

`unslop` 仅显式调用，编辑中文及中英混排文本，去除套话、空话、模板化修辞和冗余格式，保留事实、作者声音与目标语气。先通读，再做最小改写，最后检查结构、阅读节奏和前后一致性；规则沿用原版编号，新规则追加，不机械禁用正常修辞或准确术语。

```text
/felix-skills:unslop 请改写下面的文本，保持技术文档语气：<文本>
/felix-skills:unslop docs/overview.md 保持原有语气，只返回改写稿
```

Codex 从技能列表显式调用 `unslop`，使用相同要求。默认只返回改写正文；明确要求修改文件时才写回。不编造数据、来源或个人经历，也不承诺通过 AI 检测。

可选的 [措辞检查脚本](plugins/felix-skills/skills/unslop/references/tone-lint.md) 使用 Python 3.9+ 标准库和固定规则，输出行号、规则编号与建议；不联网、不调用模型、不改文稿，也不判断 AI 来源。提示需结合语境复核，没有提示仍需通读。未安装 Python 不影响人工改稿。

```bash
# 在本仓库根目录运行；已安装的技能使用其实际目录下的脚本
python3 -I plugins/felix-skills/skills/unslop/scripts/tone_lint.py article.md
python3 -I plugins/felix-skills/skills/unslop/scripts/tone_lint.py --self-test
```

入口：[unslop](plugins/felix-skills/skills/unslop/SKILL.md)。

## 界面设计

`ui` 仅由用户显式触发，支持界面设计、改进和只读评审，按需比较设计方向、核对设计规范，并用真实截图和 UX 走查验收。

```text
/felix-skills:ui 设计一个产品介绍页，先给我比较三个方向
/felix-skills:ui 评审当前页面，只返回问题和建议
/felix-skills:ui 优化这个页面的动画与交互手感
```

Codex 从技能列表显式调用 `ui`。双平台只注册这一个入口；动效材料放在内部参考目录，不暴露为第二个技能。安装和更新随 `felix-skills` 插件管理，不运行上游独立安装或更新命令。

入口：[ui](plugins/felix-skills/skills/ui/SKILL.md)。核心文本流程不依赖其他 Skill；可选风格对比页生成器需 Python 3.10+，截图、素材、生图和动效工具需 Node.js 22+，截图与动效检查另需本机 Chrome、Chromium 或 Edge。外部素材和付费生图仅使用用户已授权的服务；看图或运行环境缺失时说明未验证项。

单入口、双平台发现、手动调用策略和内部链接的本地回归测试：

```bash
python3 -I -B -m unittest discover -s plugins/felix-skills/tests -p 'test_ui_contract.py'
```

## 会话总结

`session-summary` 仅由用户显式触发，按今天、昨天、指定日期、本周、上周或自定义时间区间，读取本机 Claude Code 与 Codex 全部项目会话，生成中文 Markdown。支持跨天续聊、压缩归档和跨平台主题归纳；系统／工具／子代理消息不作为提问。日报、周报统一采用“整体概览、重点工作、推进脉络”，时间线列为“时间、session_id、主要内容”；正文不展示日志来源、调用指令或扫描统计。读取缺口在交付回复中单独说明。

Claude Code 调用示例：

```text
/felix-skills:session-summary
/felix-skills:session-summary 昨天
/felix-skills:session-summary 本周
/felix-skills:session-summary 上周
/felix-skills:session-summary 2026-11-12
/felix-skills:session-summary 2026-11-01 至 2026-11-12
/felix-skills:session-summary --start 2026-11-12T09:00:00+08:00 --end 2026-11-12T18:00:00+08:00
/felix-skills:session-summary 本周 --output /absolute/path/to/summary.md
```

Codex 从技能列表中显式调用 `session-summary`，使用相同参数。所有时间统一为北京时间（UTC+08:00），无需指定时区，不受电脑系统时区影响；默认总结北京时间今天。自然周从周一开始，本周只覆盖截至扫描时间的部分。日期区间包含起止两天，精确时间区间开始含、结束不含。默认输出到当前目录 `session-summaries/`，文件名带单日日期或起止范围；已有文件保留，除非明确要求更新。也支持只返回 Markdown。记录仅在本地处理，不创建定时任务或自动上传。

入口：[session-summary](plugins/felix-skills/skills/session-summary/SKILL.md)，详细语义见[时间范围规则](plugins/felix-skills/skills/session-summary/references/time-ranges.md)。需要 Python 3.9+；读取 `.jsonl.zst` 需要本机 `zstd`，缺少时继续总结可读部分并标记覆盖不完整。

提取器的本地回归测试（不读取真实会话）：

```bash
python3 -I -B -m unittest discover -s plugins/felix-skills/tests -p 'test_collect_sessions.py'
```

## Skill 复盘

`skill-retro` 仅由用户显式触发。先用目标 Skill 执行真实任务，再在同一会话调用它；它依据工具调用、结果、用户纠正和产物，检查执行、表达、指令可执行性与确定性脚本固化机会，按影响排序提出带编号的修改建议，先交付清单，保持目标文件不变。

确定性脚本固化会检查反复编写的一次性脚本，也检查成功执行中规则稳定的解析、转换、批处理、生成与校验环节。优先复用已有脚本或 CLI；有缺口且收益值得维护时，才建议在目标 Skill 中固化参数化脚本，同时明确流程中的调用时机、命令、输入输出与失败处理。开放探索、语义理解和方案取舍仍由智能体判断；无合适候选时说明原因。

```text
/felix-skills:skill-retro
/felix-skills:skill-retro 复盘 <skill 名称或路径>，重点看一次性脚本的重复编写与确定性环节固化
```

收到建议后，在当前对话回复“只改第 1、3 项”“只调整交付表达”或“按建议全部修改”，明确选择后才实施；也可以回复“暂不修改”。调用中的“优化”或关注方向仅限定复盘范围，不代表批准未展示的改动。每项建议说明问题、证据、归因、拟改位置和预期行为；证据不足或当前版本已修复时说明本轮无需修改。

未指定目标且执行记录能唯一定位时自动选择，否则询问。Codex 从技能列表显式调用 `skill-retro`，使用相同要求。默认复用当前上下文，仅在必要时定向补读本次任务日志；不扫描无关会话，不自动重跑原任务或上传记录。选定后的修改按仓库规范校验，并对原问题和相邻场景做静态走查；静态检查与实跑结果分开报告。

入口：[skill-retro](plugins/felix-skills/skills/skill-retro/SKILL.md)，选定后的流程见[实施已选建议](plugins/felix-skills/skills/skill-retro/references/apply-selected.md)。借鉴 `retro` 的证据驱动复盘方法，聚焦目标 Skill，而非扩展成全局环境审计；写作方法复用 `writing-for-agents`。

## MIA Agent 链路设计

`mia-design` 仅显式调用，支持新建或优化 Agent，核对 System Prompt、User Prompt、Skill、Tool、Skill SP 与 Tool SP 六类配置。通过**交付模式（Delivery Mode）**参数 `--delivery chat|local|sync|unslop` 选择本轮交付方式：

- `chat`：只在对话中澄清需求、讨论方案与取舍，按需只读核对现状；不创建或修改本地文件，不生成 `.design/`、清单或 Diff，也不修改、运行或发布 MIA。方案讨论清楚后仍不自动执行，用户可随后明确选择 `local` 或 `sync` 应用已确认方案。
- `local`：只读获取平台基线，在项目 `.design/<agent_id>/<本轮唯一标识>/` 下仅交付改动文件，`baseline/` 放对应已取得的旧稿，`updated/` 放修改或新增文件的完整正文；`replacement-manifest.md` 为每个改动文件分别说明改了什么、为什么改、依据及预期效果。另生成可直接离线打开的分页 `diff.html`，每页一个文件的 Diff，下方附该文件的修改说明；对比 Prompt、Skill 与 SP，排除 Tool 定义（Tool SP 仍参与）；不生成 `packages/` 或 ZIP。由用户按清单应用，不修改、运行或发布 MIA。新建且暂无 Agent ID 时目录使用 `new-agent`。
- `unslop`：只读核对既有 motif，改写 System Prompt、Skill 及其引用说明、Skill SP 和 Tool SP，按 `local` 格式交付本地稿和 Diff。
- `sync`：直接保存目标范围内的 MIA 草稿、更新 Agent 挂载并回读核对；选择该模式即授权本轮范围内的草稿同步，运行、发布与部署仍需单独授权。

```text
/felix-skills:mia-design --delivery chat Agent=<Agent ID 或设计页URL> 先讨论工具调用规则的优化方案
/felix-skills:mia-design --delivery local Agent=<Agent ID 或设计页URL> 优化工具调用规则
/felix-skills:mia-design --delivery unslop Agent=<Agent ID 或设计页URL> 保留设计，整理 SP 和 Skill 文本
/felix-skills:mia-design --delivery sync Agent=<Agent ID 或设计页URL> 优化场景路由
/felix-skills:mia-design --delivery local 新建 Agent，目标=<业务职责>
```

没有默认模式：省略参数且未明确表达交付方式时，先询问用户选择；“先聊方案／只讨论，不改文件”“只出本地文档／我自行同步”与“直接改 MIA”分别等价于 `chat`、`local`、`sync`。冲突或无效参数先澄清，MIA 链接不代表写入授权，平台依赖或权限缺失不自动切换模式。`chat` 下认可方案不等于授权更新；后续明确选择 `local`／`sync` 时复用已确认方案，并补齐完整基线和改动正文后交付。Codex 从技能列表显式调用 `mia-design`，使用同一参数与规则。

入口与完整模式契约：[mia-design](plugins/felix-skills/skills/mia-design/SKILL.md)；本地文件命名、逐文件修改说明和应用规则见[本地交付与差异查看](plugins/felix-skills/skills/mia-design/references/local-delivery.md)。平台操作依赖官方 `miacli`；`chat` 可基于用户材料讨论，平台未核实时明确假设与缺口，不要求本地交付写权限或平台写权限；离线新建的 `local` 设计不要求平台访问，既有 Agent 的本地修改仍需只读基线。

Diff 工具使用 Python 3.9+ 标准库，直接比较两边同路径文件，并从清单的 `## 逐文件修改说明` 下按 `### 相对文件路径` 读取说明，生成单个分页 HTML；每个变化文件须有非空的 `- 为什么改：...`，缺失时明确报错。支持上一页／下一页、文件选择与左右方向键；不需要中间 diff 文件、服务或前端依赖。缺旧稿标为“无基线”，是否新增或删除以清单为准；源文件或清单变化后须重新生成。Skill 的改动文件需合入对应固定版本的完整目录后再打包上传，稀疏交付目录不能直接作为完整 Skill 上传。

```bash
python3 -I -B plugins/felix-skills/skills/mia-design/scripts/render_diff.py <本轮交付目录>
python3 -I -B -m unittest discover -s plugins/felix-skills/tests -p 'test_mia_design_diff.py'
```

默认生成交付目录下的 `diff.html`；更新既有页面时先检查目标，再使用 `--overwrite`。页面保持私有本地，不上传 Artifact 或其他服务。

## MIA 评测链路审计

`mia-eval` 仅显式调用，对照固定 MIA Agent 或 Workflow 设计审计既有评测。默认由官方 CLI 获取完整记录、精确版本与必要运行 snapshot；CSV 仅作缺口补充。只读已有运行，不重新评测、运行模型或修改平台；Workflow 只查询既有 get/debug-result，不 submit/execute。

```text
/felix-skills:mia-eval Agent=<固定设计页URL或motif_id/agent_id/版本> 评测=<含task_id的任务URL>
/felix-skills:mia-eval Workflow=<固定motif_id/graph_id/版本> 评测=<任务URL> case=1-10 输出=<私有目录>
/felix-skills:mia-eval 评测=<任务URL> 关注=<自然语言或维度标准文件>
```

每个 case 使用全新 subagent，一次评全部内置与自定义维度；返修原 worker。效率优先，主 Agent 自主调整并发、不问用户选并发数，在考虑外部占用的宿主实际容量内滚动填槽，容量拒绝有界回退，不绕权限或上限。分析消耗模型 tokens，环境/身份 Header 遵循目标项目规则。

默认三项为 identity/design/tool_usage；固定设计明确要求的阶段、分页及结果处理归 design，不另加独立流程维度。用户自定义只需“### 维度名称”下一行写标准，支持多个、自然语言和文件；主 Agent 可读取实际完整 motif 设计拟定可执行标准，必要时集中确认，确认前不开跑 case。无额外维度时直接用内置规则，不强行每轮询问。自定义独立统计，不混设计分母或整体分类；数值按用户确认量表保留，不强转通过率或输出权重总分。见[自定义维度](plugins/felix-skills/skills/mia-eval/references/dimensions.md)。

固定模板输出私有离线 `site/index.html` 和逐例详情。汇总含 MIA 链接、折叠元信息和内置分类；主指标表仅列设计遵循率、工具正确率及自定义维度，支持逐工具下钻。identity/design/tool_usage 三项案例占比仅保留私有统计；调用完整性保留校验、私有统计与案例覆盖限制，不单列展示区块。问题写环节、具体行为与每例经过，不写建议。设计遵循率按真实 checks 加权；工具正确率只按 calls outcome 判断入参拒绝，业务语义归 design。初错与实际重试分别保留，服务超时等非入参失败算调用 pass 并另记运行失败，unknown 留分母，清单不全只称已知调用正确率。retry/latency 只记事实，不设恢复/挣扎分类。权威[统计口径](plugins/felix-skills/skills/mia-eval/references/check-statistics.md)与[工具口径](plugins/felix-skills/skills/mia-eval/references/tool-call-scoring.md)集中维护。

每轮冻结统一 audit_spec、用户原文、完整设计来源、规则与模板。v4 manifest/report 显式保存规范/hash；worker 使用同一规范路径/hash、规则文件和模板，仅换 case 材料，不依赖隐式 Skill 继承。Agent packet保留真实消息；Workflow用既有官方JSON与明确轮次Pointer构造原生session/轮次/节点包，不伪造message ID。工具节点映射经固定Graph确认，LLM内部trace不可读或映射缺失不宣称完整库存；case/summary校验规范注册项、必要消息/节点、精确调用集合与证据，summary不只信HTML。缺报告保留案例分母；新统计版本3，历史 v1–3 与统计版本2保持原口径，不改号。

调度按实际 `case_key+ordinal` 绑定，报告交付仍占槽，宿主 completed 才释放；原 worker 分析返修最多一次，启动拒绝不算模型重试。辅助脚本不访问平台或启动模型。已有报告的[重渲染与规范修订](plugins/felix-skills/skills/mia-eval/references/revisions.md)分开处理，原版保留。入口：[mia-eval](plugins/felix-skills/skills/mia-eval/SKILL.md)；取证见[acquisition](plugins/felix-skills/skills/mia-eval/references/acquisition.md)，冻结与统一任务模板见[dispatch](plugins/felix-skills/skills/mia-eval/references/dispatch.md)。

纯合成模板预览与本地测试，不调用 MIA 或模型：

```bash
python3 -I -B plugins/felix-skills/skills/mia-eval/scripts/render_report.py demo --out /private/tmp/mia-eval-demo-new
python3 -I -B -m unittest discover -s plugins/felix-skills/tests -p 'test_mia_eval_*.py'
```

## 更新插件注册

新增 Skill 后，手动调用 `update-plugin`，补齐插件注册、Codex 展示与调用策略、兼容清单及版本，并运行本地校验；也支持已有 Skill 的更新、改名和删除。

```text
/felix-skills:update-plugin
/felix-skills:update-plugin in-your-own-words reframe
```

未指定目标时检查工作区全部尚未提交的 Skill 变更；指定名称或路径时仅处理目标及受影响配置。已有发现路径覆盖目标时不重复注册，无实际变化时不递增版本。Codex 从技能列表显式调用 `update-plugin`，使用相同要求。

仅维护源码仓库，不修改插件安装缓存，不自动安装、重载、提交或发布。校验失败、工具缺失与目录提交警告分别报告。

入口：[update-plugin](plugins/felix-skills/skills/update-plugin/SKILL.md)。双平台发现与仅用户触发契约的回归测试：

```bash
python3 -I -B -m unittest discover -s plugins/felix-skills/tests -p 'test_update_plugin_contract.py'
```

## 双平台 manifest

插件根同时维护两份原生 manifest：

- [`.claude-plugin/plugin.json`](plugins/felix-skills/.claude-plugin/plugin.json)：Claude Code manifest。Claude Code 默认发现顶层 `skills/<name>/SKILL.md`，并通过字符串数组追加嵌套 skill 容器。
- [`.codex-plugin/plugin.json`](plugins/felix-skills/.codex-plugin/plugin.json)：Codex manifest。Codex 使用单字符串根 `./skills/`，递归发现该根下的活动 skills。

两份 manifest 的 `name` 和 `version` 必须一致。新增、删除或修改发布内容时同步提升版本，避免客户端继续使用旧缓存。

## Skill 发现范围

### 顶层活动 skills

```text
plugins/felix-skills/skills/<skill-name>/SKILL.md
```

这是 Claude Code 的默认目录，也位于 Codex 的统一活动根中。新增普通顶层 skill 不需要逐项登记 manifest。

### 嵌套活动集合

当前包含：

```text
plugins/felix-skills/skills/mattpocock/engineering/<skill-name>/SKILL.md
plugins/felix-skills/skills/mattpocock/productivity/<skill-name>/SKILL.md
plugins/felix-skills/skills/pstack/<skill-name>/SKILL.md
```

Codex 从 `./skills/` 递归发现这些技能；Claude Code 则由 `.claude-plugin/plugin.json` 显式注册直接包含技能子目录的容器。

集合说明：

- [Engineering skills](plugins/felix-skills/skills/mattpocock/engineering/README.md)
- [Productivity skills](plugins/felix-skills/skills/mattpocock/productivity/README.md)

### 弃用 skills

```text
plugins/felix-skills/archive/deprecated-skills/<skill-name>/SKILL.md
```

弃用内容必须位于活动 `skills/` 根之外。`deprecated` 不是任何客户端通用的保留名称，不能依赖目录名阻止递归发现。

## 添加和组织 Skill

### 添加顶层 Skill

创建：

```text
plugins/felix-skills/skills/my-skill/SKILL.md
plugins/felix-skills/skills/my-skill/agents/openai.yaml
```

并同步更新 `compatibility.json`。顶层 skill 无需写入 Claude manifest；Codex 也会从统一根发现它。

### 添加到已有嵌套集合

例如：

```text
plugins/felix-skills/skills/mattpocock/engineering/my-skill/SKILL.md
```

已有容器已经注册到 Claude manifest，Codex 也会递归发现，无需再次修改 manifest。

### 添加新的嵌套集合

假设目录是：

```text
plugins/felix-skills/skills/vendor/category/my-skill/SKILL.md
```

Codex 会从 `./skills/` 递归发现。Claude Code 还需要把直接包含 `<skill-name>/SKILL.md` 子目录的容器 `./skills/vendor/category` 加入 `.claude-plugin/plugin.json` 的 `skills` 数组。

维护时注意：

- Claude manifest 的 `skills` 是字符串数组；Codex manifest 的 `skills` 是单字符串根，二者不可混用。
- 所有路径必须位于插件目录内。
- 远程发布时同步提升两份 manifest 的版本。
- 跨 Claude Code/Codex 使用的 skill 按项目约定提供 `agents/openai.yaml`；Claude-only skill 记录平台限制。
- 修改后运行 `python3 scripts/validate-skills.py`，确保两个平台 inventory 与 `compatibility.json` 完全一致。

## 弃用规则

弃用 skill 时：

1. 将完整技能目录移到 `plugins/felix-skills/archive/deprecated-skills/<skill-name>/`；
2. 从 `compatibility.json` 和活动文档中移除；
3. 同步提升两份 plugin manifest 的版本；
4. 验证 Claude Code 与 Codex 的实际 `/skills` 均不再显示它。

不要把归档放回 `skills/`，也不要让任何活动 manifest 指向归档目录。

## 仓库结构

```text
.
├── .claude-plugin/marketplace.json
├── AGENTS.md -> CLAUDE.md
├── plugins/felix-skills/
│   ├── .claude-plugin/plugin.json
│   ├── .codex-plugin/plugin.json
│   ├── compatibility.json
│   ├── archive/deprecated-skills/<skill-name>/
│   └── skills/
│       ├── <skill-name>/
│       │   ├── SKILL.md
│       │   └── agents/openai.yaml
│       ├── mattpocock/
│       │   ├── engineering/<skill-name>/
│       │   └── productivity/<skill-name>/
│       └── pstack/<skill-name>/
└── scripts/validate-skills.py
```

`SKILL.md` 是每个 skill 的主入口和行为契约。脚本、引用和资源可以放在同一 skill 目录的 `scripts/`、`references/`、`assets/` 等辅助目录中。`agents/openai.yaml` 提供 Codex/OpenAI 的展示和调用策略，不复制主工作流。

## 开发验证

修改 plugin、skill、平台 sidecar、安装说明或支持范围后，至少运行：

```bash
claude plugin validate ./plugins/felix-skills
python3 scripts/validate-skills.py
git diff --check
```

然后从本地 marketplace 重新安装或加载插件，并在 Claude Code 与全新 Codex 会话的实际 `/skills` 中确认：

- 顶层活动 skills 可见；
- Matt Pocock 和 pstack 嵌套 skills 可见；
- `archive/deprecated-skills/` 中的 skills 不可见；
- 两个平台均发现完整且无重复的活动 inventory。

`scripts/validate-skills.py` 会分别模拟 Claude Code 与 Codex 的发现规则，并校验两份 manifest、完整活动 inventory、名称唯一性、兼容性契约及 Codex sidecar。

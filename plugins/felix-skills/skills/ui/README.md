# ui

设计、改进和评审界面的技能，统一由 `felix-skills` 插件分发，仅由用户手动触发。

## 使用

按仓库根目录的 [安装说明](../../../../README.md) 安装或更新插件。Claude Code 调用：

```text
/felix-skills:ui 设计一个产品介绍页，先比较三个方向
/felix-skills:ui 评审当前页面，只返回问题和建议
/felix-skills:ui 优化这个页面的动画与交互手感
```

Codex 从技能列表显式调用 `ui`。双平台只发现 [SKILL.md](SKILL.md) 这一个入口；[动效指南](references/motion-effect/guide.md) 是内部参考，不另注册技能，也不自动触发。

`<skill>` 表示当前安装的 `ui/SKILL.md` 所在的绝对目录。脚本从该目录定位，候选、截图及素材等输出写目标项目；内部 `.oil-ui` 工作区名和 `oiloil-image.mjs` 等 API/脚本名保留兼容性，不是技能调用名。

## 依赖与验收

- 核心文本流程不依赖其他 Skill。真实视觉验收需要看图能力，交互验收需要可运行、可操作的环境。
- 可选风格对比页生成器需要 Python 3.10+ 标准库和现代浏览器。
- 截图、素材、生图和动效辅助脚本需要 Node.js 22+。截图与动效体检另需本机 Chrome、Chromium 或 Edge；录屏与部分素材处理另需 ffmpeg/ffprobe。
- 外部素材和付费生图只使用本轮已授权的服务；未授权或能力缺失时用已有素材、宿主能力或占位版本，并说明未验证项。

插件更新不使用上游独立安装器。`scripts/check_update.py` 和 `.sh` 仅保留旧入口的停用提示，不联网、不更新技能，也不写用户状态。

## 来源与许可

改编自 [oil-oil/oil-ui](https://github.com/oil-oil/oil-ui)，保留上游来源署名、资源许可与内部 API。技能调用名统一为 `ui`，不转交上游 Pro 技能。

- 动效资料与运行时保留 [MIT 许可证](references/motion-effect/LICENSE)。
- Instrument Serif 字体保留 [OFL 许可证](assets/fonts/instrument-serif/OFL.txt)。
- vendored Alpine.js 保留文件中的上游版本和 MIT 标记。
- 用户提供的主包未附完整主包许可证；上述局部许可不代表整个 `ui` 包的授权。对外再分发前需核实主包及其他资源的许可，不推定整个包为 MIT。

# 界面动效参考

这是 `ui` 随附的内部参考，不是独立技能。用户显式调用 `ui` 后，流程按需读取 [guide.md](guide.md)，用于网页与应用的按下反馈、状态切换、弹层、页面转场、首屏出场、列表增删、数字变化及滚动编排。

## 安装与使用

随 `felix-skills` 插件安装和更新，使用仓库根目录 README 中的插件命令；不另装上游技能。

```text
/felix-skills:ui 优化这个页面的动画与交互手感
```

Codex 从技能列表显式调用 `ui`。普通对话中的界面或动效需求不会自动触发技能。

## 工具与依赖

脚本路径以本目录为根：

- `scripts/spring.mjs`：生成 `snap`、`glide`、`flow`、`pop` 四种手感的变量与曲线，需要 Node.js 22+。
- `scripts/motion_check.mjs`：在真实浏览器中检查动效并输出逐帧截图，需要 Node.js 22+ 和本机 Chrome、Chromium 或 Edge，可用 `CHROME_PATH` 指定。检查本地页面不需要 Key；远程 URL 的访问按任务授权。
- `assets/motion-kit.js`：可复用的动效运行时；已有同类库时沿用项目库。

检查器只统计浏览器管理的动画（CSS 过渡、CSS 动画、Web Animations 及基于它们的动效库）；每帧脚本改样式、Canvas 与 WebGL 需结合逐帧图检查。角色动作、产品拆解等需生成视频画面的任务不在本参考范围内。

## 来源与许可

改编自 [oil-oil/oil-ui](https://github.com/oil-oil/oil-ui) 的 `oil-motion-effect`，保留 [MIT 许可证](LICENSE) 与原作者署名。上游名称仅标识来源，不作为本插件的调用名。

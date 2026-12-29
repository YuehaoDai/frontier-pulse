# Frontier Pulse 每日简报

ai · 2026-12-29 · 2026-12-29T08:23:48.964415Z

研判模式 llm_two_stage

初筛 0 条 · 注入拦截 0 条 · 低相关 0 条 · 规则降级 4 条

## 当日总评

当日两条候选分别涉及移动真机 Agent 控制与 Agent 桌面工作区。lusor 通过 CLI/SDK 把 Claude、ChatGPT、Cursor 等 Agent 接到真实 iPhone/Android 应用，扩展了真机自动化边界，但目前仅有 GitHub 热点线索，缺少审计与运行指标。Paseo v0.23.0 提供基于 GPUI 的原生桌面应用试用，相较 v0.22.0 的无项目工作区属于入口形态变化；两者都需补足权限、审计和可复现指标后再进入生产评估。

## 1. ZCode · FrontierHarness Eval

基准评测。FrontierHarness Eval 1.1 的独立最高得分为 61.9。（67.30 分）

[frontier\_harness\_eval](<https://raw.githubusercontent.com/frontier-harness-eval/eval/HEAD/README.md>)

## 2. lusor-ai/lusor 登上 GitHub 热点：CLI/SDK 可让 Agent 操控真实 iPhone/Android 应用

材料显示，lusor-ai/lusor 提供 CLI/SDK，使 Claude、ChatGPT、Cursor 等 Agent 可操控真实 iPhone/Android 应用，支持云端真机、本地 adb/Wi-Fi 连接、脚本自动化与 AI 回退。材料未给出任务成功率、延迟、成本、并发上限、权限模型或审计结果，当前仅见 GitHub 热点线索，证据边界有限。有条件判断：适合需要真机 UI 自动化的 Agent 原型验证；生产使用前需核验设备隔离、凭据管理和操作审计。（55.75 分）

受影响的是做移动端 Agent 自动化、测试和 RPA 的团队；它能覆盖模拟器难以复现的真机场景，但需验证真机并发容量、失败回退可控性，以及对敏感应用数据的访问边界。

[github\_trending](<https://github.com/lusor-ai/lusor>) · [github\_trending](<https://github.com/trending?since=daily>)

## 3. Paseo v0.23.0 提供基于 GPUI 的原生桌面应用试用

Paseo v0.23.0 的更新点是提供原生桌面应用（GPUI）试用，材料仅提及该入口。未给出平台覆盖、安装包大小、启动性能、与既有工作区能力对齐程度或权限模型。有条件判断：关注桌面端 Agent 工作区体验的团队可评估其交互与可观测性；在团队环境采用前需核验桌面端与既有工作区调度、归档恢复、凭据存储和安全审计的一致性。（52.50 分）

受影响的是依赖 Paseo 进行 Agent 工作区协作与任务调度的人员；原生桌面端可能改变日常入口和交互方式，但需先验证性能、功能对齐和凭据安全，才能判断是否适合团队生产使用。

演进脉络 · 2026-12-19 [Paseo v0.22.0 支持无项目独立工作区，可置顶、归档与恢复](<https://github.com/getpaseo/paseo/releases/tag/v0.22.0>) · 相较上次 v0.22.0 的无项目工作区，v0.23.0 可核实的变化是新增基于 GPUI 的原生桌面应用试用入口；材料未给出性能、资源占用或权限隔离数据。

[paseo\_repo](<https://github.com/getpaseo/paseo/releases/tag/v0.23.0>)

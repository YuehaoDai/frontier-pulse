# Frontier Pulse 每日简报

ai · 2026-12-05 · 2026-12-05T09:09:45.707422Z

研判模式 jev_plus_llm

初筛 13 条 · 注入拦截 0 条 · 低相关 0 条 · 规则降级 0 条

## 当日总评

当日最值得关注的是 Qwen4-35B-A3B（max）在 LiveBench 同口径下得分从 60.67 升至 61.13，任务成本从 USD 0.105941 降至 USD 0.0317559，显示低成本推理的性价比推进；同时 SGLang 1.0、Codex CLI 0.174.0、Cursor 插件规范与 Chrome DevTools MCP 等更新，正在把编码 Agent 的运行时、工具接入和浏览器控制标准化。整体看，Agent 工程重点从单点能力转向可编排、可审计的工作流，但多数条目缺少版本、权限和复现实验细节，落地前需核验。

## 1. SGLang 1.0：整合 0.5 系列能力并明确 1.x 兼容与升级规则

SGLang 1.0 发布，整合 0.5 系列已开发的能力，并以更清晰的兼容性与升级规则开启 1.x 线。材料未给出性能指标、API 变更清单或迁移成本，因此只能确认版本线与兼容策略层面的变化。运行 SGLang 的团队应先在测试环境核对升级规则和依赖兼容性，再决定生产迁移。（64.75 分）

影响自建推理服务的平台团队和运维人员，尤其关注 0.5 到 1.x 升级的兼容性、回滚与依赖锁定；需验证具体不兼容变更、性能回归和发布说明。

[sglang\_repo](<https://github.com/sgl-project/sglang/releases/tag/v1.0.0>)

## 2. Codex CLI 0.174.0：支持 codex --cloud 新建与恢复云端聊天，并按项目记住环境

Codex CLI 0.174.0 增加云端聊天入口：可用 codex --cloud 新建 Cloud chat，或用 codex resume --cloud 重新打开；新建聊天时用 --env 选择环境，终端还会按项目记住所选环境。材料未说明云端数据保留、权限边界或环境切换的审计方式；开发者若处理私有代码，应先确认项目级环境记忆与云端会话的访问控制。（64.25 分）

影响使用 Codex CLI 的开发者与平台管理员，涉及本地终端到云端会话的交接和项目环境选择；需验证环境隔离、凭据范围和会话恢复权限。

[codex\_repo](<https://github.com/openai/codex/releases/tag/rust-v0.174.0>)

## 3. Qwen4-35B-A3B（max）：LiveBench 同口径得分 60.67→61.13，任务成本降至 USD 0.0317559

该条目记录 Qwen4-35B-A3B（max）在 LiveBench 的同口径得分从 60.67 升至 61.13，任务成本从 USD 0.105941 降至 USD 0.0317559；分数仅小幅提升，主要变化是成本下降，但材料未给出取样日期、题目数量、子类分布与运行次数。若这些元数据与基线一致，它可作为低成本推理候选；在缺少版本与复现信息前，不宜直接外推为全面领先。（62.50 分）

对需要批量调用模型的研究与编码团队，任务成本降至 USD 0.0317559 值得复核，但需先确认取样版本、任务集和运行次数一致，并检查是否以更高推理档换取分数。

演进脉络 · 2026-11-28 [Gemini 4 Neon（xhigh）在 LiveBench 2.0（2026-11-06）记录最高分 87.44](<https://livebench.ai/data/20261106/table.csv>) · 2026-11-28 报道「Gemini 4 Neon（xhigh）在 LiveBench 2.0（2026-11-06）记录最高分 87.44」，本期记录「LiveBench 同口径得分 60.67 → 61.13，任务成本 USD 0.105941 → 0.0317559」。

[livebench](<https://livebench.ai/data/20261106/table.csv>) · [livebench](<https://livebench.ai/data/20261106/table.csv>)

## 4. ChromeDevTools/chrome-devtools-mcp：为编码 Agent 提供实时 Chrome 控制与检查的 MCP/CLI

ChromeDevTools/chrome-devtools-mcp 提供面向编码 Agent 的 MCP 服务器与 CLI，可控制并检查实时 Chrome 浏览器，用于自动化、调试与性能分析。材料未给出版本、权限模型、网络访问范围或审计记录；若授予浏览器控制权，应先在隔离配置中验证可访问的页面、凭据与数据边界。（60.25 分）

前端与 Web 自动化团队可用它把浏览器检查接入 Agent 工作流，但安全负责人需要确认 MCP 的权限最小化、敏感数据隔离和操作日志，否则不建议直接连接含登录态的生产浏览器。

[github\_trending](<https://github.com/ChromeDevTools/chrome-devtools-mcp>) · [github\_trending](<https://github.com/trending?since=daily>)

## 5. Qwen4-35B-A3B 本地运行指南：覆盖 GGUF、内存/显存需求与 llama.cpp、MLX、Unsloth 基准

Unsloth 文档给出 Qwen4-35B-A3B 的本地运行指南，覆盖 GGUF、内存/显存需求，以及 llama.cpp、MLX 与 Unsloth 的基准。材料未给出具体量化档位、上下文长度、硬件配置和基准数值，因此不能据此判断实际吞吐或质量。计划本地部署的团队应先按目标量化与硬件复现基准，再评估内存/显存余量和推理延迟。（57.00 分）

影响在本地或私有环境部署 Qwen4-35B-A3B 的工程团队，尤其是需要在 llama.cpp、MLX 与 Unsloth 之间选型的人；需验证量化版本、硬件门槛和基准方法一致。

[smol\_ai\_news](<https://unsloth.ai/docs/models/qwen4>) · [smol\_ai\_news](<https://latent.space/p/ainews-anthropic-joins-openai-and-mai-to-shows-its-pretraining-curve>)

## 6. cursor/plugins：Cursor 官方插件规范与插件集合，以 plugin.json 清单组织

cursor/plugins 提供 Cursor 官方插件规范与官方插件集合，每个插件以独立目录和 plugin.json 清单组织，用于把开发工具与 SaaS 集成进 Cursor。材料未给出插件权限模型、签名机制或审核流程；团队在安装第三方集成前，应检查清单声明的权限、网络访问和敏感数据范围。（57.00 分）

影响 Cursor 用户与插件开发者，涉及 IDE 内工具链扩展和 SaaS 凭据接入；需验证插件来源、更新供应链和权限最小化。

[github\_trending](<https://github.com/cursor/plugins>) · [github\_trending](<https://github.com/trending?since=daily>) · [github\_trending](<https://github.com/trending?since=weekly>) · [skills\_sh\_trending](<https://www.skills.sh/cursor/plugins/unslop>)

## 7. OpenAI 面向加州符合条件的州与地方机构：ChatGPT Enterprise 免每用户月度平台费、用量五折

OpenAI 面向符合条件的加州州与地方机构提供 ChatGPT Enterprise：每用户免月度平台费，使用量按 50% 折扣计费，机构需申请报价。材料未给出适用期限、资格细则、用量计费口径与数据处理条款；公共机构在采购前应核算总拥有成本并核对数据合规要求。（51.50 分）

影响加州公共部门的 IT 采购与合规负责人，可能降低试点门槛，但需验证资格、实际用量成本和敏感公民数据处理条款。

[openai\_sitemap](<https://openai.com/index/expanding-ai-access-california-government>)

## 8. stablyai/orca：在桌面、移动端与远程运行时编排多路编码 Agent 并生成可审阅 PR

stablyai/orca 在 GitHub 热点中出现，定位为在桌面、移动端和远程运行时中编排多路编码 Agent：把 Slack、Linear、GitHub 任务转为可审阅的 PR，并允许主 Agent 将任务拆分给独立工作区中的子 Agent。材料未给出版本、部署架构、权限模型或可复现用例；若用于团队协作，需要先验证工作区隔离、凭据管理和 PR 审计链路。（51.00 分）

影响希望把 issue 到 PR 流程自动化的工程团队，尤其是多 Agent 并行与人工复核交接；采用前应核对仓库活跃度、运行时权限和敏感数据处理方式。

[github\_trending](<https://github.com/stablyai/orca>) · [github\_trending](<https://github.com/trending?since=weekly>) · [skills\_sh\_leaderboard](<https://www.skills.sh/stablyai/orca/computer-use>)

## 9. TauricResearch/TradingAgents：先规划再调用数据与计算工具的金融研究 CLI 多 Agent

TauricResearch/TradingAgents 是一个面向金融研究的 CLI 多 Agent 项目，工作流先产生研究计划，再调用数据与计算工具，并为答案中的数字标注来源。材料未给出模型、数据源、回测结果或延迟指标；若用于投资研究，应把来源标注与实际数据核验结合，并限制其输出为辅助分析而非交易建议。（50.00 分）

影响金融研究、量化分析和投研工具链团队；需要验证数据许可、计算工具的可复现性、来源标注准确率以及合规边界。

[github\_trending](<https://github.com/TauricResearch/TradingAgents>) · [github\_trending](<https://github.com/trending?since=daily>)

## 10. GPT-6 Luna × mini-swe-agent（max）：Coding Agents 得分 25.054、任务成本 USD 0.16018 均持平

该条目记录 GPT-6 Luna 配合 mini-swe-agent（max）在 Artificial Analysis Coding Agents 上的同口径得分为 25.054，任务成本为 USD 0.16018；相较自身基线，分数与成本均未变化，因此不构成可核实的性价比突破。材料未给出任务集、耗时与运行次数；若用于选型，应与同榜单、同运行设置的其它条目比较，并先核实这些元数据。（27.00 分）

关注编码 Agent 成本效率的团队会看到该组合没有带来可量化改进，不能据此替换现有方案；需验证榜单版本、任务集和成本口径后再决策。

演进脉络 · 2026-11-28 [Gemini 4 Neon × Antigravity CLI（xhigh）在 Artificial Analysis Coding Agents 2.1 记录最高分 58.6396](<https://artificialanalysis.ai/agents/coding-agents>) · 2026-11-28 报道「Gemini 4 Neon × Antigravity CLI（xhigh）在 Artificial Analysis Coding…」，本期记录「Artificial Analysis Coding Agents 同口径得分 25.054 → 25.054，任务成本 USD 0.16018 → 0.16018」。

[artificial\_analysis\_coding\_agents](<https://artificialanalysis.ai/agents/coding-agents>)

## 关键异动

- **Qwen4-35B-A3B (max) · 性价比突破** LiveBench 同口径得分 60.67 → 61.13，任务成本 USD 0.105941 → 0.0317559。 基线 LiveBench · 2.0/2026-11-06 · 前次观测 2026-12-04T02:02:30.775998Z

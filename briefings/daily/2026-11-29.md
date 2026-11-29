# Frontier Pulse 每日简报

ai · 2026-11-29 · 2026-11-29T01:48:44.978491Z

研判模式 jev_plus_llm

初筛 26 条 · 注入拦截 0 条 · 低相关 3 条 · 规则降级 0 条

## 当日总评

当日的可核验信息以单点榜单分数为主：六个评测版本各自给出独立最高分，覆盖编程代理、终端任务和综合智能指数，但均未附成本、耗时或同版本对比基线，暂时无法据此判断性价比前沿。能力侧出现两条明确的产品化动向，即 ChatGPT 医疗场景的 computer-use 代理与插件，以及两个面向 Claude Code、Cursor 的 Skill/MCP 工具包（FFmpeg 42 工具、85 技能安全测试包），两者均缺少版本审计与权限说明。所有条目均为未审计状态，采用前需先确认版本、运行设置与数据边界。

## 1. kajisho5/ffmpeg-skill 将本地 FFmpeg 封装为 42 个带机器可读契约的 MCP/Skill 工具

该仓库把本地 FFmpeg 能力封装成 42 个带机器可读契约的工具，供 Claude Code、Cursor、Codex 等代理调用，覆盖剪辑、字幕、竖屏重构、响度处理和平台导出。已知规模指标为 42 个工具；原文未给出发布者身份核验、版本号、所需系统权限、是否发起网络请求，也未提供可复现的端到端用例或测试覆盖。有条件的判断：对批量视频处理流水线是低门槛切入点，但需先审计工具契约的输入校验与命令拼接方式，避免注入与越权。（56.90 分）

影响内容工程与媒体运维团队，以及为代理配置本地工具链的开发者。上线前需验证：每条工具契约的参数校验与 shell 转义、依赖的 FFmpeg 版本、处理敏感素材时的本地性与日志留存。

[github\_trending](<https://github.com/kajisho5/ffmpeg-skill>) · [github\_trending](<https://github.com/trending?since=weekly>) · [mcp\_toplist](<https://mcptoplist.com/server/io.github.kajisho5%2Fffmpeg-skill>)

## 2. ChatGPT for Healthcare 新增 computer-use 代理、临床回答改进与跨软件医疗插件

ChatGPT 医疗版本新增三类能力：computer-use 代理、改进的临床问答，以及可跨多个医疗软件执行任务的插件，目标是让代理在既有临床工作流中完成实际操作。原文未披露插件支持的软件清单、代理的权限边界、是否需要人工确认、涉及 PHI 数据的处理与留存方式，也未给出临床准确性指标或评测集。有条件的判断：自动化操作价值明确，但在缺少审计与合规细节前不适合直接接入含患者数据的生产流程。（54.90 分）

影响临床信息团队、医疗软件厂商与合规负责人。需要验证：computer-use 代理的操作授权范围与回滚机制、插件的数据流向、临床回答的评测基准与错误率，以及是否符合所在辖区的医疗数据法规。

[openai\_sitemap](<https://openai.com/index/more-ways-to-move-care-forward-with-chatgpt-for-healthcare>)

## 3. elementalsouls/Claude-BugHunter 发布 85 技能、681 条报告模式的安全测试包并集成 Burp MCP

该仓库为 Claude Code 提供安全测试技能包，内置 85 个技能、16 个斜杠命令、覆盖 24 类漏洞的 681 条公开报告模式，并集成 Burp MCP，定位为授权红队与漏洞赏金流程。指标均为数量口径（85 技能、16 命令、681 模式、24 类漏洞），原文未说明这些模式来自哪些公开报告、是否含去重与误报率评估，也未说明 MCP 连接 Burp 所需的网络与目标授权配置。有条件的判断：可作为红队流程的提示词与检查清单资产，但误报率与越权扫描风险需自行验证。（54.55 分）

影响安全团队与赏金猎人，也影响被扫描目标的合规边界。需验证：技能是否限定在书面授权范围内执行、Burp MCP 的连接权限与凭据管理、681 条模式的实际命中准确率与误报情况。

[github\_trending](<https://github.com/elementalsouls/Claude-BugHunter>) · [github\_trending](<https://github.com/trending?since=daily>)

## 4. GPT-6 展示内生蛋白质设计与序列生成能力，覆盖 5 个靶点结合证据

据称 GPT-6 通过推理与代码生成完成蛋白质结构与序列设计，实验室测试在 5 个靶点上发现结合证据。原文未给出结合亲和力数值、实验方法（如表达纯化、结合测定类型）、成功率基线或与专用设计模型的对照，也未说明序列可合成性与湿实验复现条件。有条件的判断：可作为「通用模型可介入蛋白设计」的早期信号，但不足以支撑任何设计成功率结论。（53.10 分）

影响结构生物学与生物设计团队的技术选型，以及相关双重用途风险评估。需要验证的是：具体靶点清单、测定方法与阈值、是否做过与 Rosetta/AlphaFold 类流程的对照，以及模型权重与使用条款是否允许该用途。

[openai\_sitemap](<https://openai.com/index/gpt-6-models-demonstrate-intrinsic-protein-design-capabilities>)

## 5. Copilot Fusion 搭配 GitHub Copilot（max）在 Terminal-Bench 4.1.0 取得 71.21

Terminal-Bench 4.1.0 版本上，Copilot Fusion 与 GitHub Copilot 在 max 档组合取得独立最高分 71.21。原文未披露任务数量、超时与容器环境、允许的网络访问，也未给出单任务成本、耗时与其他参与者的同版本分数。有条件的判断：该分数反映终端任务执行能力的一个观测点，但缺少设置细节时难以判断可迁移性。（50.70 分）

影响终端自动化与 CI 代理的选型判断。需验证：任务集是否含网络依赖、max 档的耗时与费用、以及失败模式（破坏性命令、权限越界）的记录情况。

[terminal\_bench](<https://www.tbench.ai/>)

## 6. Gemini 4 Neon 搭配 Antigravity CLI（xhigh）在 Artificial Analysis Coding Agents 2.1 取得 58.6396

Artificial Analysis Coding Agents 2.1 版本上，Gemini 4 Neon 与 Antigravity CLI 在 xhigh 档组合取得独立最高分 58.6396。原文给出四位小数精度，但未说明任务集范围、是否包含多轮修复、成本与耗时，也未提供同版本对照分数。有条件的判断：分数同时绑定模型、CLI Harness 与推理档位三者，不能单独用于模型选型。（49.90 分）

影响 Coding Agent 的模型与 CLI 组合评估。需验证：xhigh 档的实际预算、Harness 的工具权限差异、以及在该版本的重复运行方差。

[artificial\_analysis\_coding\_agents](<https://artificialanalysis.ai/agents/coding-agents>)

## 7. Claude Fable 5.2（max，default-fallback）在 Artificial Analysis Intelligence Index 5.0.2 取得 64.7656

Artificial Analysis Intelligence Index 5.0.2 版本上，Claude Fable 5.2 在 max 档、default-fallback 配置下取得独立最高分 64.7656。原文保留四位小数，但未说明指数由哪些子项加权、default-fallback 在何种条件下触发、采样时间与重复次数，也未给出成本或延迟数据。有条件的判断：可作为综合智能指数的一个版本内记录，因其为聚合指数，不宜直接推导具体任务表现。（48.30 分）

影响以单一综合分做模型筛选的团队。需验证：default-fallback 的触发比例与对分数的影响、指数构成、以及该分数是否伴随显著成本上升。

[artificial\_analysis\_models](<https://artificialanalysis.ai/leaderboards/models>)

## 8. Gemini 4 Neon（xhigh）在 LiveBench 2.0（2026-11-06）取得 87.44

LiveBench 2.0 的 2026-11-06 版本上，Gemini 4 Neon 在 xhigh 档取得独立最高分 87.44。该条目保留了取样时间，但未给出各子任务得分、题目更新机制对该分数的影响、运行次数与成本，也未提供同版本其他模型分数。有条件的判断：LiveBench 定期换题，跨日期分数不可直接比较，引用时必须同时标注版本日期。（48.30 分）

影响以 LiveBench 追踪能力漂移的团队。需验证：该分数对应的子项分布、xhigh 档的开销，以及换题后分数的历史可比性。

[livebench](<https://livebench.ai/data/20261106/table.csv>)

## 9. Claude Fable 5.2 搭配 Claude Code（xhigh）在 Cognition FrontierCode 2.0 取得 50.18

Cognition FrontierCode 2.0 版本上，Claude Fable 5.2 与 Claude Code 在 xhigh 设置下的组合取得独立最高分 50.18。原文未给出任务集构成、单任务成本、耗时、其他模型的同版本分数，也未说明 xhigh 具体指何种推理或预算档位。有条件的判断：该数值只对「模型＋Harness＋档位」这一组合成立，不能单独归因于模型能力。（47.50 分）

影响工程团队在 Coding Agent 配置上的选择，尤其是推理档位与成本权衡。需验证：xhigh 档位的 token 与时间开销、同版本基线与方差，以及在自有代码库上的复现结果。

[cognition\_frontiercode](<https://cognition.com/data/frontier-code-2.0/data.json>)

## 10. ZCode 在 FrontierHarness Eval 1.1 取得独立最高分 61.9

FrontierHarness Eval 1.1 版本上，ZCode 的独立最高得分为 61.9。原文仅给出单一分值，未提供同版本其他参与者的分数分布、任务集规模、运行设置（采样次数、超时、工具权限）或成本与耗时，因此无法判断该分数在版本内的相对位置。有条件的判断：可作为该 Harness 版本下的一个记录点，不构成与其他系统的能力比较。（44.25 分）

影响选型时对 Harness 分数的引用方式。需要验证：该 61.9 对应的具体运行配置、是否为单次运行、是否含重试，以及同版本基线分，否则不应写入横向对比表。

[frontier\_harness\_eval](<https://raw.githubusercontent.com/frontier-harness-eval/eval/HEAD/README.md>)

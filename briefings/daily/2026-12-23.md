# Frontier Pulse 每日简报

ai · 2026-12-23 · 2026-12-23T07:18:44.814839Z

研判模式 llm_two_stage

初筛 0 条 · 注入拦截 0 条 · 低相关 0 条 · 规则降级 13 条

## 当日总评

当日最实质的推进集中在 Agent 运行时控制面：Pydantic AI v2.84.0 把不可用工具从「报错给模型」推进到「记录、广播并拒绝对其调用」，Codex CLI 0.180.0 则把推理强度、冗长度与推理摘要暴露为命令行参数，二者都提升了长流程 Agent 的可控性与可复现性。另有 Anthropic OSS Scanner、OpenAI 金融服务版 ChatGPT 与 DeepMind Agent 安全监督代理三项能力公告，但材料均未给出可核验的量化指标或审计依据，证据边界需明确标注。

## 1. Pydantic AI v2.84.0：记录被移除工具、向所有模型广播并拒绝调用，压缩后仍保持撤回

Pydantic AI 发布 v2.84.0，新增对「一次运行中离场工具」的记录机制：被移除的工具写入 ToolAvailabilityDeltaPart.tools\_removed，该信息会告知每个模型，运行时对它们的调用会被拒绝，并且某个能力被卸载后即使经过上下文压缩（compaction），其工具仍保持撤回状态。材料未给出拒调用带来的失败率、延迟或 token 开销变化，也未说明广播内容是否包含工具的敏感元数据。有条件判断：对依赖动态工具集的长会话 Agent，这弥补了压缩后工具「复活」的一致性缺口，但需在自家工具卸载路径上验证拒绝行为是否符合预期。（64.70 分）

受影响的是构建长时运行、动态装载/卸载工具集的 Agent 开发者，以及负责工具权限审计的人。它把「工具不可用」从一次性异常升级为可观测的状态增量，便于排障与合规追溯；但拒绝调用的触发条件、压缩边界行为与元数据暴露面仍需自测验证。

演进脉络 · 2026-12-13 [Pydantic AI v2.81.0：新增 ReportToolErrors，将工具异常回传给模型](<https://github.com/pydantic/pydantic-ai/releases/tag/v2.81.0>) · 相较 v2.81.0 仅把工具异常回传给模型，本次可核实的推进是把工具离场记录为结构化增量、广播给所有模型并强制执行拒绝调用，且在压缩后维持撤回。

[pydantic\_ai\_repo](<https://github.com/pydantic/pydantic-ai/releases/tag/v2.84.0>)

## 2. Codex CLI 0.180.0：codex exec 与 codex review 支持 --effort，本地运行新增 --verbosity 与 --reasoning-summary

Codex CLI 发布 0.180.0，在 codex exec 与 codex review 中可用 --effort 设定推理强度；本地运行还支持 --verbosity 与 --reasoning-summary 两个参数。材料未给出不同 effort 档位对应的延迟、token 消耗或任务成功率数据，也未说明各档位的默认值与模型支持范围。有条件判断：这是把推理预算控制前移到脚本与 CI 流程的实用改动，便于按任务难度分层调用，但档位选择的成本—效果曲线仍需自行测量。（61.45 分）

受影响的是把 Codex 写入自动化脚本、CI 与评审流水线的团队，他们需要在无人值守场景下权衡成本、延迟与结果质量。采用前应确认所用模型是否支持各档位、默认 effort 是否变化，以及推理摘要是否会被写入日志而带来信息暴露。

演进脉络 · 2026-12-20 [Codex CLI 0.179.0：新增 Ctrl+X o 隐藏双侧边栏快捷键](<https://github.com/openai/codex/releases/tag/rust-v0.179.0>) · 相较 0.179.0 仅新增侧边栏隐藏快捷键的交互改动，本次可核实的推进是把推理强度、冗长度与推理摘要作为命令行参数暴露给非交互式运行。

[codex\_repo](<https://github.com/openai/codex/releases/tag/rust-v0.180.0>)

## 3. Google DeepMind 公布面向自主 AI Agent 的内置安全监督代理早期评估

Google DeepMind 分享其内置安全监督代理的早期评估，该代理将 AI 推理、基于代码的规则与 Google 安全工具三者结合，用于监督自主 AI Agent 的运行。材料未给出拦截率、误报与漏报水平、被测 Agent 的任务范围、监督带来的延迟开销，也未说明规则由谁维护与如何更新。有条件判断：把推理型判断与确定性规则组合是提升可审计性的合理方向，但缺乏量化评估前不能据此认定其可用于生产环境的 Agent 管控。（58.00 分）

受影响的是部署自主 Agent 的平台团队与安全运营人员，他们需要决定是否引入外部监督层。落地前应索取检测指标与规则版本管理方式，并验证在高并发与长任务下监督代理自身的延迟与失效模式。

演进脉络 · 2026-12-12 [DeepMind CANOS-PST 与 CANOS-Switch：物理约束机器学习用于毫秒级电网拥塞缓解](<https://deepmind.google/blog/canos-pst-and-canos-switch-easing-power-grid-congestion>) · 2026-12-12 报道「DeepMind CANOS-PST 与 CANOS-Switch：物理约束机器学习用于毫秒级电网拥塞缓解」，本期记录「Google DeepMind shares an early assessment of its built-in security oversight agent—combining AI…」。

[google\_deepmind\_sitemap](<https://deepmind.google/blog/bringing-real-time-security-oversight-to-ai-agents>)

## 4. Anthropic OSS Scanner：公布补丁率、准确率与补丁质量的早期结果，新增 GitHub 安全公告报告与依赖告警

Anthropic 介绍其免费、选择性加入的开源漏洞扫描工具 OSS Scanner，称可在开源项目中发现漏洞并建议补丁，本次公开补丁率、准确率与补丁质量方面的早期结果，并新增 GitHub Security Advisory 报告与依赖告警两项功能。材料未给出补丁率、准确率或质量评估的具体数值、样本规模、评测基线，也未说明补丁建议的误报处理与人工复核流程。有条件判断：可作为开源维护者筛查入口，但在拿到可核验指标前不宜据其结论评估该工具的实际检出能力。（57.30 分）

受影响的是开源项目维护者与依赖这些项目的下游团队，他们需要判断是否把自动补丁建议纳入修复流程。落地前应验证误报率、补丁可合并性、是否需要仓库读写权限以及扫描数据的留存策略。

演进脉络 · 2026-12-19 [FlashProve 更新：更快的证明器、更长上下文、架构隐藏与浮点证明探索](<https://www.anthropic.com/research/progress-on-flashprove>) · 2026-12-19 报道「FlashProve 更新：更快的证明器、更长上下文、架构隐藏与浮点证明探索」，本期记录「OSS Scanner is our free, opt-in tool for finding vulnerabilities in open-source projects and…」。

[anthropic\_sitemap](<https://www.anthropic.com/research/oss-scanner-dec-2026>)

## 5. OpenAI 推出面向金融服务的新版 ChatGPT，搭载 GPT-6.3 Astra

OpenAI 宣布面向金融服务的新版 ChatGPT，由 GPT-6.3 Astra 驱动，材料列出的变化包括更强的金融推理、改进的金融搜索、公司筛选工具以及扩充的金融数据。材料未给出任何基准分数、数据覆盖范围、数据授权来源、更新时延，也未说明输出是否附带引用或合规免责机制。有条件判断：若金融数据与筛选工具具备可追溯来源，该版本可承担初筛与信息汇总类任务；但涉及投资结论与合规披露的场景需要独立验证。（52.80 分）

受影响的是金融分析师、投研与合规团队，他们的决策依赖数据来源与可审计性。采用前需确认金融数据的授权与时效、筛选工具的覆盖市场范围、以及模型输出能否给出可核查的引用链。

演进脉络 · 2026-12-10 [OpenAI 与 Moonshot 合作，为 ChatGPT 引入聊天内警告与临时账户暂停以预防暴力相关危害](<https://openai.com/index/violence-interventions-in-chatgpt>) · 2026-12-10 报道「OpenAI 与 Moonshot 合作，为 ChatGPT 引入聊天内警告与临时账户暂停以预防暴力相关危害」，本期记录「Explore the new ChatGPT for Financial Services with GPT-6.3 Astra: stronger financial reasoning,…」。

[openai\_sitemap](<https://openai.com/index/chatgpt-financial-services-updates>)

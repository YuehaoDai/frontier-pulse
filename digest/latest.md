# Frontier Pulse 每日简报

ai · 2026-11-29 · 2026-11-28T16:19:20.646056Z

研判模式 jev_plus_llm

初筛 21 条 · 注入拦截 0 条 · 低相关 0 条 · 规则降级 0 条

## 当日总评

当日精选以基准榜单观测为主：Claude Fable 5.2、Gemini 4 Neon 与 Copilot Fusion 分别在 Cognition FrontierCode 2.0、LiveBench 2.0、Terminal-Bench 4.1.0 等不同评测中取得独立最高分，但评测版本、任务集与运行设置不同，分数不可直接横向比较。代码 Agent 工具侧仅有 opencode v2.4.0 和 openai/codex 0.174.0 的多个 alpha 版本号，缺少变更说明与审计证据。选型时应先补齐任务集、成本、耗时与权限边界，再决定是否采用。

## 1. Copilot Fusion × GitHub Copilot（max）在 Terminal-Bench 4.1.0 取得独立最高分 71.21

在 Terminal-Bench 4.1.0 上，Copilot Fusion 搭配 GitHub Copilot（max）的独立最高得分为 71.21。材料未提供任务数量、通过条件、运行次数、成本与耗时，且未标记审计。对于终端操作类 Agent 评估，这可作为该版本下的参考分数；是否可迁移到自有终端任务仍需实测。（52.50 分）

维护终端自动化或 CI 场景 Agent 的团队会受此结果影响；在替换现有工具前，需要验证任务分布、失败模式、权限隔离与执行可追溯性。

[terminal\_bench](<https://www.tbench.ai/>)

## 2. Claude Fable 5.2（max，default-fallback）在 Artificial Analysis Intelligence Index 5.0.2 取得独立最高分 64.7656

在 Artificial Analysis Intelligence Index 5.0.2 上，Claude Fable 5.2 以 max 档位和 default-fallback 设置取得独立最高分 64.7656。材料未给出各子项得分、运行成本、耗时与采样细节，也未标记审计。该分数可作为该指数版本下的能力观测，但不应脱离具体设置作跨版本比较。（50.75 分）

综合能力评估人员可把该分数作为同一指数版本下的参考；在模型选型前需确认子项构成、采样时间及 fallback 设置对结果的影响。

[artificial\_analysis\_models](<https://artificialanalysis.ai/leaderboards/models>)

## 3. ZCode 在 FrontierHarness Eval 1.1 取得独立最高分 61.9

在 FrontierHarness Eval 1.1 上，ZCode 的独立最高得分为 61.9。材料未提供任务集规模、运行次数、单任务成本与耗时，也未标记审计状态。若工作流锁定该评测版本，可将 61.9 作为候选基线；但不宜据此与其他版本或不同运行设置下的结果直接比较。（49.25 分）

关注编码 Agent 选型的团队可把该分数作为同一评测版本内的参考锚点，但需先核对采样时间、任务集、成本与可复现运行记录，才能用于采购或上线决策。

[frontier\_harness\_eval](<https://raw.githubusercontent.com/frontier-harness-eval/eval/HEAD/README.md>)

## 4. Claude Fable 5.2 × Claude Code（xhigh）在 Cognition FrontierCode 2.0 取得独立最高分 50.18

在 Cognition FrontierCode 2.0 上，Claude Fable 5.2 搭配 Claude Code（xhigh）的独立最高得分为 50.18。材料未说明任务集构成、运行次数、成本与耗时，且审计标记为否。该结果只适用于这一评测版本与运行设置，不能直接外推到其他 Harness 或推理档位。（49.25 分）

负责编码 Agent 评测与选型的人可将其作为同版本内的能力参照；若要据此选择 Claude Code 方案，需要补充成本、延迟与权限配置的验证证据。

[cognition\_frontiercode](<https://cognition.com/data/frontier-code-2.0/data.json>)

## 5. Gemini 4 Neon × Antigravity CLI（xhigh）在 Artificial Analysis Coding Agents 2.1 取得独立最高分 58.6396

在 Artificial Analysis Coding Agents 2.1 上，Gemini 4 Neon 搭配 Antigravity CLI（xhigh）的独立最高得分为 58.6396。材料未说明任务集范围、运行次数、成本、耗时和审计状态。该结果只代表这一评测版本与 xhigh 设置下的观测，不能直接推断其他 CLI 配置的表现。（49.25 分）

评估编码 Agent 组合（模型加 CLI）的团队可将其作为同版本内的候选基线；实际采用前需核对工具权限、网络访问和成本数据。

[artificial\_analysis\_coding\_agents](<https://artificialanalysis.ai/agents/coding-agents>)

## 6. Gemini 4 Neon（xhigh）在 LiveBench 2.0/2026-11-06 取得独立最高分 87.44

在 LiveBench 2.0/2026-11-06 上，Gemini 4 Neon（xhigh）的独立最高得分为 87.44。材料未给出各任务类别得分、运行次数、成本、耗时与审计信息。该分数可作为特定快照日期下的能力观测，但无法据此判断长期稳定性或跨版本表现。（44.25 分）

使用 LiveBench 做模型横向比较的人需注意该结果绑定 2026-11-06 快照；在用于模型选择前应确认该快照的任务覆盖范围与后续版本变化。

[livebench](<https://livebench.ai/data/20261106/table.csv>)

## 7. anomalyco/opencode 发布 v2.4.0

anomalyco/opencode 发布正式版本 v2.4.0。材料仅提供版本号，未说明变更内容、兼容性、性能、权限或安全影响，也未提供审计依据。若现有流程依赖该工具，应等待变更说明或自行比对版本差异后再升级。（37.75 分）

使用 opencode 的开发与运维团队会受版本升级影响；在升级前需要确认破坏性变更、依赖要求与权限边界，避免未经审计的升级进入生产流程。

[opencode\_repo](<https://github.com/anomalyco/opencode/releases/tag/v2.4.0>)

## 8. openai/codex 预发布 rust-v0.174.0-alpha.6

openai/codex 发布预发布版本 rust-v0.174.0-alpha.6。材料未提供变更日志、兼容性、性能或安全信息，也未标记审计。作为 alpha 预发布，其行为可能与稳定版不同；不建议在缺少回归验证的情况下用于生产。（30.50 分）

跟踪 codex 的团队需要区分 alpha 与稳定版；在采用前应核对变更说明、运行回归测试并确认权限与网络访问范围。

[codex\_repo](<https://github.com/openai/codex/releases/tag/rust-v0.174.0-alpha.6>)

## 9. openai/codex 预发布 rust-v0.174.0-alpha.9

openai/codex 发布预发布版本 rust-v0.174.0-alpha.9。材料未说明该版本相对 alpha.5、alpha.6 的具体变化，也未提供兼容性、性能或安全证据。该条目只能确认版本存在，无法支持能力或风险判断。（30.50 分）

依赖 codex 的团队在采用 alpha.9 前需要获取变更说明并验证兼容性；缺少审计信息时，应将其限制在隔离环境中测试。

[codex\_repo](<https://github.com/openai/codex/releases/tag/rust-v0.174.0-alpha.9>)

## 10. openai/codex 预发布 rust-v0.174.0-alpha.5

openai/codex 发布预发布版本 rust-v0.174.0-alpha.5。材料仅给出预发布版本号，缺少具体变更、兼容性与安全说明，审计状态未知。alpha 版本仅适合受控验证，不能据此判断稳定版能力。（30.50 分）

使用 codex 的开发者需评估预发布版本带来的行为差异；在升级或自动化集成前应补充变更日志核对与回归测试。

[codex\_repo](<https://github.com/openai/codex/releases/tag/rust-v0.174.0-alpha.5>)

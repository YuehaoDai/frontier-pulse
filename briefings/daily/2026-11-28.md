# Frontier Pulse 每日简报

ai · 2026-11-28 · 2026-11-28T12:27:17.123772Z

研判模式 jev_plus_llm

初筛 21 条 · 注入拦截 0 条 · 低相关 0 条 · 规则降级 0 条

## 当日总评

当日候选以评测榜单观测为主：FrontierHarness Eval 1.1、Cognition FrontierCode 2.0、Artificial Analysis Intelligence Index 5.0.2、Terminal-Bench 4.1.0、AA Coding Agents 2.1 与 LiveBench 2.0 各自记录了独立最高分，Claude Fable 5.2 与 Gemini 4 Neon 分别在不同榜单领先，说明单一榜单不足以判定模型整体强弱。生态侧仅有 opencode v2.4.0 正式版本与 openai/codex 0.174.0 的多个 alpha 预发布，均未附变更说明。所有条目均为未审计观测或发布记录，缺少任务集、运行次数、成本与耗时数据，成本与能力帕累托判断仍需原始榜单和复现信息支撑。

## 1. Copilot Fusion × GitHub Copilot（max）在 Terminal-Bench 4.1.0 记录最高分 71.21

该条目记录 Copilot Fusion 在 GitHub Copilot（max 档）下于 Terminal-Bench 4.1.0 取得独立最高分 71.21。Terminal-Bench 面向终端环境下的任务执行，分数与 Harness 的调度、工具调用和错误恢复强相关，因此该成绩应视为模型与 Harness 组合的结果，而非单一模型能力。材料未提供任务数量、重试策略、超时设置与运行成本。（50.50 分）

对关注命令行与自动化运维 Agent 的团队，这一成绩的可用性取决于 Harness 的重试与超时策略是否与生产一致，复现时须固定同一 4.1.0 版本与运行参数，否则分数不可比。

[terminal\_bench](<https://www.tbench.ai/>)

## 2. Claude Fable 5.2（max，default-fallback）在 Artificial Analysis Intelligence Index 5.0.2 记录最高分 64.7656

该条目记录 Claude Fable 5.2 在 max 档、default-fallback 配置下于 Artificial Analysis Intelligence Index 5.0.2 取得独立最高分 64.7656，数值保留四位小数，说明为聚合指数而非单一任务通过率。材料未披露该指数包含的子项权重、采样时间与运行次数，也未说明 fallback 触发条件对结果的影响。该分数仅在同一指数版本 5.0.2 内可比。（48.50 分）

聚合指数适合初筛模型而非终选，使用方需明确 fallback 行为是否会影响线上可用性，并要求拆解子项分数，避免用单一综合分替代自身任务集的实测。

[artificial\_analysis\_models](<https://artificialanalysis.ai/leaderboards/models>)

## 3. Gemini 4 Neon × Antigravity CLI（xhigh）在 Artificial Analysis Coding Agents 2.1 记录最高分 58.6396

该条目记录 Gemini 4 Neon 配合 Antigravity CLI（xhigh 档）在 Artificial Analysis Coding Agents 2.1 上的独立最高分为 58.6396。该榜单聚焦编码 Agent 场景，分数与 xhigh 算力档绑定；材料未给出任务集、耗时、单任务成本与是否为多轮平均。同一榜单版本 2.1 内可与其它组合横向比较，但不可与 Terminal-Bench 或 FrontierCode 的分数直接对照。（47.25 分）

对正在比较编码 Agent 组合的团队，该分数提示同一模型在不同 CLI 与算力档下差异明显，选型应保持榜单版本与算力档一致，并补测自家仓库任务。

[artificial\_analysis\_coding\_agents](<https://artificialanalysis.ai/agents/coding-agents>)

## 4. Gemini 4 Neon（xhigh）在 LiveBench 2.0（2026-11-06）记录最高分 87.44

该条目记录 Gemini 4 Neon 在 xhigh 档下于 LiveBench 2.0 的 2026-11-06 取样版本取得独立最高分 87.44。LiveBench 采用按时间更新的题集，因此分数与取样日期强绑定，材料未说明该日期的题目数量、子类分布与运行次数。xhigh 档意味着非默认推理预算，成本对照需以同版本其它条目为基准。（47.25 分）

对需要跟踪模型能力随时间变化的团队，LiveBench 分数只能与同一取样日期比较，跨日期对比会混入题集更替的影响，引用时应同时标注版本与日期。

[livebench](<https://livebench.ai/data/20261106/table.csv>)

## 5. ZCode 在 FrontierHarness Eval 1.1 记录独立最高分 61.9

该条目记录 ZCode 在 FrontierHarness Eval 1.1 上的独立最高得分为 61.9，属于已测量的榜单观测而非新版本发布。材料未给出任务集构成、运行次数、上下文设置、单任务成本与耗时，也未说明该分数相对上一版本或同场其他配置的差值。因此只能确认该版本评测下存在这一最高分记录，不能据此推导跨版本或跨 Harness 的能力提升幅度。（46.25 分）

对需要选型 Harness 的团队，这一数字可作为同一评测版本内的参照点，但决策前需补齐任务集、运行设置与成本数据，并确认该分数是否为多次运行的中位数或单次最好成绩。

[frontier\_harness\_eval](<https://raw.githubusercontent.com/frontier-harness-eval/eval/HEAD/README.md>)

## 6. Claude Fable 5.2 × Claude Code（xhigh）在 Cognition FrontierCode 2.0 记录最高分 50.2

该条目记录 Claude Fable 5.2 配合 Claude Code（xhigh 档）在 Cognition FrontierCode 2.0 上的独立最高得分为 50.2。xhigh 表示使用了更高的推理或算力档位，意味着该分数对应的成本与延迟高于默认档，但材料未给出具体 token 消耗、单任务成本或耗时。评测任务集、取样时间与运行次数均缺失，只能视为该版本下的一个分数锚点。（45.75 分）

对以代码任务为主的团队，这提示高分往往绑定高算力档位，选型时应同时核对同版本下默认档的分数与单任务成本，否则容易把算力堆叠误读为模型能力差距。

[cognition\_frontiercode](<https://cognition.com/frontiercode>)

## 7. anomalyco/opencode 发布 v2.4.0

anomalyco/opencode 仓库发布正式版本 v2.4.0，属于版本号层面的发布观测。材料未附变更日志、兼容性说明、权限或安全相关改动，也未说明是否影响配置格式或插件接口。因此目前只能确认版本号推进，无法判断该版本是否包含影响工作流的行为变化，证据边界限于版本记录本身。（36.75 分）

对已在生产中使用 opencode 的团队，升级前需自行核对 v2.4.0 的差异提交与配置变更记录，确认是否存在破坏性改动；在缺少变更说明的情况下不宜直接跟随主线升级。

[opencode\_repo](<https://github.com/anomalyco/opencode/releases/tag/v2.4.0>)

## 8. openai/codex 预发布 rust-v0.174.0-alpha.6

openai/codex 仓库出现预发布版本 rust-v0.174.0-alpha.6，属于 0.174.0 系列的 alpha 迭代之一。材料未提供变更内容、修复项或接口影响，也未说明与 alpha.5、alpha.9 之间的差异。alpha 预发布通常不具备稳定性承诺，证据边界限于版本存在这一事实。（27.75 分）

对跟踪 codex Rust 实现的开发者，alpha 序列频繁推进说明接口可能仍在变动，非必要不应将其作为生产依赖；若需评估具体改动，须比对相邻 alpha 的提交差异而非版本号本身。

[codex\_repo](<https://github.com/openai/codex/releases/tag/rust-v0.174.0-alpha.6>)

## 9. openai/codex 预发布 rust-v0.174.0-alpha.9

openai/codex 仓库出现预发布版本 rust-v0.174.0-alpha.9，为 0.174.0 alpha 序列中较新的一步。材料未附带变更日志、性能数据或安全修复说明，也未说明与 alpha.5、alpha.6 的具体差异。仅凭版本号无法判断该预发布是否修复了前序问题，证据边界限于发布记录。（27.75 分）

对关注 codex 迭代节奏的团队，alpha.9 可作为观察窗口判断 0.174.0 正式版临近，但在缺少变更说明时应等待正式版本再安排升级与回归测试。

[codex\_repo](<https://github.com/openai/codex/releases/tag/rust-v0.174.0-alpha.9>)

## 10. openai/codex 预发布 rust-v0.174.0-alpha.5

openai/codex 仓库出现预发布版本 rust-v0.174.0-alpha.5，是 0.174.0 alpha 序列中较早的一步。材料未给出该版本的变更内容与已知问题，也未说明其与后续 alpha.6、alpha.9 的关系。该条目仅能作为版本时间线上的节点，无法用于判断功能或性能增量。（24.50 分）

对需要锁定版本的集成方，较早的 alpha 通常已被后续预发布覆盖，实际参考价值有限；如需评估，应以最新 alpha 与正式版本为对象并核对变更记录。

[codex\_repo](<https://github.com/openai/codex/releases/tag/rust-v0.174.0-alpha.5>)

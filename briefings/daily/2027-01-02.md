# Frontier Pulse 每日简报

ai · 2027-01-02 · 2027-01-02T07:47:42.302194Z

研判模式 llm_two_stage

初筛 0 条 · 注入拦截 0 条 · 低相关 0 条 · 规则降级 0 条

## 当日总评

当日三条精选均为榜单观测，而非产品发布：Terminal-Bench 4.1.0 出现 71.21 的独立最高分，Artificial Analysis Intelligence Index 5.1.1 与 Coding Agents 2.1 上 Claude Opus 5.6（max）分别取得 65.2297 与 59.7973。其中两条相较上次里程碑在同口径下可核实明显上涨，但新一次运行的耗时与单任务成本未随材料披露，且三条均未经审计。共同影响是能力前沿继续上移，而成本侧的性价比判断仍缺少可比数据。

## 1. Claude Opus 5.6 × Claude Code (max) 在 Artificial Analysis Coding Agents 2.1 得分 59.7973

该观测记录显示，Claude Opus 5.6 搭配 Claude Code（max，default-fallback 配置）在 Artificial Analysis Coding Agents 2.1 上的独立最高得分为 59.7973。材料未披露本轮的任务集、耗时与单任务成本；上次里程碑显示同一 Coding Agents 口径得分由 49.9572 升至 51.2576，单任务成本由 USD 1.05433 降至 0.498838。分数继续上移可核实，但本轮是否维持低成本尚无法从材料判断，属于待复核的扩展观测。（57.75 分）

使用 Claude Code 作为编码 Agent 工作流的团队会据此评估 harness 与模型的组合上限；但该条目未经审计且缺少本轮成本数据，落地前需在同一评测版本与运行设置下复现，并核对权限范围与可观测性配置。

演进脉络 · 2026-12-22 [SubQ Savant 1.5 × Claude Code (max) · 性价比突破](<https://artificialanalysis.ai/agents/coding-agents>) · 相较上次里程碑，同口径 Coding Agents 得分由 51.2576 升至 59.7973，本轮单任务成本与耗时未披露，成本侧的延续性无法核实。

[artificial\_analysis\_coding\_agents](<https://artificialanalysis.ai/agents/coding-agents>)

## 2. Claude Opus 5.6 (max, default-fallback) 在 Artificial Analysis Intelligence Index 5.1.1 得分 65.2297

该观测记录显示，Claude Opus 5.6（max，default-fallback 配置）在 Artificial Analysis Intelligence Index 5.1.1 上的独立最高得分为 65.2297。材料未给出该次运行的耗时与单任务成本，也未标注取样时间与重复次数；作为参考，上次里程碑在同口径下的得分为 57.64 至 58.7071，并伴随单任务成本从 USD 2.39162 降至 1.44315。能力分数上移可核实，但性价比是否同步改善缺少本轮成本数据，不能直接外推。（56.50 分）

做模型选型与预算分配的团队会关注这一分数变化；但只有在同一 Index 版本、相同任务集下补齐本轮单任务成本与耗时，才能判断相对上次里程碑是纯能力提升还是同时具备成本优势，当前应先按能力信号使用、按未审计数据处理。

演进脉络 · 2026-12-22 [Claude Opus 5.6 (low, default-fallback) · 性价比突破](<https://artificialanalysis.ai/leaderboards/models>) · 相较上次里程碑，同口径 Intelligence Index 得分由 58.7071 升至 65.2297，但本轮单任务成本与耗时未披露，无法核实性价比是否延续改善。

[artificial\_analysis\_models](<https://artificialanalysis.ai/leaderboards/models>)

## 3. Copilot Fusion × GitHub Copilot (max) 在 Terminal-Bench 4.1.0 取得独立最高分 71.21

该观测记录显示，Copilot Fusion 搭配 GitHub Copilot（max）配置在 Terminal-Bench 4.1.0 上的独立最高得分为 71.21。材料只给出这一条榜单数值，未披露任务集规模、运行次数、耗时与单任务成本，也未说明是否为多次运行中的最佳值，因此该分数应视为单一榜单快照而非稳定性能下界。若需用于选型，应在同一评测版本与相同运行设置下复现，并补齐成本与耗时口径。（55.00 分）

关注终端类 Agent 选型的团队会把它当作 GitHub Copilot 侧能力上限的参考点；但该条目未经审计，且缺少成本与重复性证据，决策前需确认评测版本、运行设置与取样时间是否与自有工作负载一致。

[terminal\_bench](<https://www.tbench.ai/>)

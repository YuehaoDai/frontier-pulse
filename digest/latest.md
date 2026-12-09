# Frontier Pulse 每日简报

ai · 2026-12-09 · 2026-12-09T12:52:42.603611Z

研判模式 jev_plus_llm

初筛 12 条 · 注入拦截 0 条 · 低相关 0 条 · 规则降级 0 条

## 当日总评

当日最可核实的变化是 Muse Ember 1.1 在三条榜单上同时出现任务成本大幅下降、得分仅小幅提升；但三条的上次里程碑记录的都是其他模型组合，无法做同口径的跨期比较。可直接行动的一项是 Pydantic AI 修补 CVE-2026-148247：客户端可控的文件 URL 会以应用凭据读取模型供应商存储中的文件。其余生态条目（vLLM 对 Qwen4-35B-A3B 的 day-0 支持、Codex CLI 0.175.0、opencode v2.5.0 连接池）给出了明确机制但缺少运行数据与审计信息，宜先复核再纳入生产。

## 1. Pydantic AI v1.107.12 / v2.80.0：修复 CVE-2026-148247，客户端文件 URL 可借应用凭据读取供应商存储文件

GHSA-hhg5-78fg-8wp7（CVE-2026-148247，medium）披露：客户端提交的文件 URL 若能指向模型供应商存储中的文件（如 Gemini Files API 或 Cloud Storage URL），会绕过 sanitize\_messages 与 UI 适配器，使供应商以应用凭据读取该文件。受影响范围为 pydantic-ai 与 pydantic-ai-slim 2.0.0b6–2.79.0、1.106.0–1.107.11，以及 pydantic-ai-harness 0.65.0–0.79.0（AskUser）；v1 线在 1.107.12、v2 线在 2.80.0 修复。材料未说明利用前置条件与是否存在在野利用；升级前应先盘点是否将用户可控 URL 传入消息。（69.75 分）

影响所有把用户输入 URL 交给多模态 Agent 的应用：这是以应用凭据进行的越权读取，而非普通提示注入，泄露面在供应商存储侧。需核对自身版本、URL 白名单与凭据作用域，并在升级后回归验证 sanitize\_messages 与 UI 适配器对文件 URL 的处理。

演进脉络 · 2026-12-06 [Pydantic AI v2.79.0：新增 FileSystem(max\_media\_bytes=) 限制 read\_file 返回媒体大小](<https://github.com/pydantic/pydantic-ai/releases/tag/v2.79.0>) · 2026-12-06 报道「Pydantic AI v2.79.0：新增 FileSystem(max\_media\_bytes=) 限制 read\_file 返回媒体大小」，本期记录「GHSA-hhg5-78fg-8wp7 (CVE-2026-148247, medium): a client-submitted file URL that names…」。

[pydantic\_ai\_repo](<https://github.com/pydantic/pydantic-ai/releases/tag/v1.107.12>)

## 2. Muse Ember 1.1 × Muse Code (max)：Coding Agents 同口径得分 45.3517→45.9441，任务成本降至 USD 0.0774127

Artificial Analysis Coding Agents 同口径记录显示，Muse Ember 1.1 搭配 Muse Code (max) 的得分由 45.3517 升至 45.9441，单任务成本由 USD 0.571786 降至 USD 0.0774127，按所给两值计算约为原成本的 13.5%。材料未给出任务集版本、取样时间、运行次数与耗时，也未说明 Harness 配置差异；若这些元数据与基线一致，该组合可作为高性价比编码 Agent 候选，否则只能视为待复核记录。（62.50 分）

影响在成本约束下选择编码 Agent 与 Harness 的团队：分数几乎持平而单价大幅下降，会直接改变批量调用的预算分配。替换前需核对任务集版本、运行次数、限流与延迟，并确认低价是否伴随上下文或工具调用限制。

演进脉络 · 2026-12-08 [GPT-6 Luna × Codex (max)：Coding Agents 同口径得分 25.8938、任务成本 USD 0.192171 均未变化](<https://artificialanalysis.ai/agents/coding-agents>) · 2026-12-08 报道「GPT-6 Luna × Codex (max)：Coding Agents 同口径得分 25.8938、任务成本 USD 0.192171…」，本期记录「Artificial Analysis Coding Agents 同口径得分 45.3517 → 45.9441，任务成本 USD 0.571786 →…」。

[artificial\_analysis\_coding\_agents](<https://artificialanalysis.ai/agents/coding-agents>) · [artificial\_analysis\_coding\_agents](<https://artificialanalysis.ai/agents/coding-agents>)

## 3. vLLM 宣布对 Qwen4-35B-A3B 提供 day-0 支持：混合 Gated DeltaNet、Qwen Sparse Attention 与 NVFP4 KV cache

vLLM 宣布对 Qwen4-35B-A3B 实现 day-0 支持，涵盖混合 Gated DeltaNet 与 Qwen Sparse Attention、NVFP4 KV cache、驻留主机内存的 N-gram embeddings 以及 MTP。材料同时给出「514 tok」这一数字，但未给出单位全称、batch 大小、硬件与量化配置，也没有可对比的吞吐基线。部署前需在自有硬件上复现吞吐与显存占用，再判断该数字对应的是单请求还是聚合吞吐。（61.35 分）

影响准备在自建推理栈上部署 Qwen4-35B-A3B 的团队：混合注意力与 NVFP4 KV cache 决定显存上限，N-gram embeddings 放主机内存会影响长上下文场景的延迟。需验证 day-0 支持是否覆盖目标量化格式、MTP 是否默认开启，以及多卡张量并行下的稳定性。

[smol\_ai\_news](<https://vllm.ai/blog/2026-12-04-qwen4-35b-a3b>) · [smol\_ai\_news](<https://latent.space/p/ainews-nano-banana-3-editability-is-all-you-need>)

## 4. Muse Ember 1.1 (max)：LiveBench 同口径得分 66.11→69.88，任务成本降至 USD 0.0253545

LiveBench 同口径记录显示，Muse Ember 1.1 (max) 的得分由 66.11 升至 69.88（+3.77），任务成本由 USD 0.115965 降至 USD 0.0253545，按所给两值计算约为原成本的 21.9%。材料未给出取样日期、题目数量、子类分布与运行次数，也未说明 max 档的解码与采样设置；在补齐这些元数据前，只能把它当作低成本推理候选，不能直接外推到自有任务集。（61.30 分）

影响用 LiveBench 类比自家推理负载、并据此选择模型档位的团队：分数提升有限而成本降幅更大，价值主要体现在高频调用场景。需先在自有题目分布上复测准确率与耗时，确认成本下降不是以截断或降采样换来的。

演进脉络 · 2026-12-05 [Qwen4-35B-A3B（max）：LiveBench 同口径得分 60.67→61.13，任务成本降至 USD 0.0317559](<https://livebench.ai/data/20261106/table.csv>) · 2026-12-05 报道「Qwen4-35B-A3B（max）：LiveBench 同口径得分 60.67→61.13，任务成本降至 USD 0.0317559」，本期记录「LiveBench 同口径得分 66.11 → 69.88，任务成本 USD 0.115965 → 0.0253545」。

[livebench](<https://livebench.ai/data/20261106/table.csv>) · [livebench](<https://livebench.ai/data/20261106/table.csv>)

## 5. Llama 文档新增 MoE cache（RAM + disk）：从磁盘流式加载专家以运行超出内存的 MoE 模型

Llama 文档新增 MoE cache（RAM + disk）说明：把专家权重放在磁盘上按需流式加载，从而运行总参数规模超过本机内存的 MoE 模型。材料未给出磁盘带宽要求、每 token 专家换入次数、精度损失与吞吐影响，也未说明适用的模型格式与最小内存配置。若随机读性能不足，收益可能被 I/O 抵消，需用目标模型实测 tokens/s 与首 token 延迟。（60.50 分）

影响显存与内存受限、想本地跑大 MoE 的团队：它把内存上限换成磁盘带宽上限，改变了硬件采购与部署形态的判断依据。采用前需确认所用客户端是否支持该缓存路径，以及 SSD 随机读能否支撑目标并发。

[smol\_ai\_news](<https://llama.app/docs/moe-cache>) · [smol\_ai\_news](<https://latent.space/p/ainews-nano-banana-3-editability-is-all-you-need>)

## 6. opencode v2.5.0：远程 MCP 服务器改为跨目录共享单一连接，可用 pool: false 退出

opencode v2.5.0 把远程 MCP 服务器的连接方式从「每个打开的目录一条连接」改为所有打开目录共用一个连接池；材料称多目录同时打开时会累积到数百条连接，并新增 pool: false 让单个服务器退出共享。未给出复用后的超时、断线重连与并发隔离行为，也未说明连接共享是否影响工具调用顺序。多项目并行且 MCP 服务端有状态时需做回归验证。（59.75 分）

影响同时打开多个仓库、并依赖远程 MCP 工具的开发者：连接数从数百降到一条会减轻服务端限流与本地句柄压力，但共享连接可能带来会话串扰。需验证 pool: false 在哪些服务器上必须启用，并观察断线重连后的工具可用性。

演进脉络 · 2026-11-28 [anomalyco/opencode 发布 v2.4.0](<https://github.com/anomalyco/opencode/releases/tag/v2.4.0>) · 2026-11-28 报道「anomalyco/opencode 发布 v2.4.0」，本期记录「One connection per remote MCP server: Remote MCP servers now share one connection across all your…」。

[opencode\_repo](<https://github.com/anomalyco/opencode/releases/tag/v2.5.0>)

## 7. Codex CLI 0.175.0：codex exec --cloud 支持脚本发起云端任务并流式输出 JSON

Codex CLI 0.175.0 增加 codex exec --cloud，可从脚本运行 Cloud 任务、恢复已有 Cloud 线程，并把结果以 JSON 流式返回。相较上一里程碑的交互式 codex --cloud 与 codex resume --cloud 入口，本次把云端会话接入了无头执行路径，可用于流水线集成。材料未说明鉴权方式、并发限制、云端数据保留与审计日志；接入 CI 前需确认凭据作用域、失败重试语义与流式 JSON 的稳定性。（59.75 分）

影响希望把云端 Codex 任务放进自动化流水线的开发者与平台团队：脚本化加 JSON 流是从人工操作走向可编排的关键一步。需先确认云端会话对私有代码的保留策略与权限边界，否则自动化会放大数据外发面。

演进脉络 · 2026-12-05 [Codex CLI 0.174.0：支持 codex --cloud 新建与恢复云端聊天，并按项目记住环境](<https://github.com/openai/codex/releases/tag/rust-v0.174.0>) · 相较 0.174.0 仅提供交互式的 codex --cloud 与 codex resume --cloud 入口，0.175.0 增加了脚本化的 codex exec --cloud 与 JSON 流式输出，可纳入自动化流程。

[codex\_repo](<https://github.com/openai/codex/releases/tag/rust-v0.175.0>)

## 8. Muse Ember 1.1 (max)：Artificial Analysis Intelligence Index 得分 40.5525→40.7613，任务成本降至 USD 0.077273

Artificial Analysis Intelligence Index 同口径记录显示，Muse Ember 1.1 (max) 的得分由 40.5525 升至 40.7613（+0.21），任务成本由 USD 0.183585 降至 USD 0.077273，按所给两值计算约为原成本的 42%。材料未披露该聚合指数包含的子项权重、采样时间与运行次数，也未说明 fallback 配置；因此只能确认记录值变化，无法判断是哪些子能力带来的差异。（55.10 分）

影响把聚合指数当作通用能力代理指标的选型决策：本条几乎只是成本改善，能力基本持平。若工作负载需要更高上限，需注意上一里程碑在同一指数上记录的 Claude Fable 5.2（max，default-fallback）为 64.7656；两者版本与配置不同，不能直接并列比较，但提示本条并非高能力档。

演进脉络 · 2026-11-28 [Claude Fable 5.2（max，default-fallback）在 Artificial Analysis Intelligence Index 5.0.2 记录最高分 64.7656](<https://artificialanalysis.ai/leaderboards/models>) · 2026-11-28 报道「Claude Fable 5.2（max，default-fallback）在 Artificial Analysis…」，本期记录「Artificial Analysis Intelligence Index 同口径得分 40.5525 → 40.7613，任务成本 USD 0.183585 → 0.077273」。

[artificial\_analysis\_models](<https://artificialanalysis.ai/leaderboards/models>) · [artificial\_analysis\_models](<https://artificialanalysis.ai/leaderboards/models>)

## 9. tt-a1i/archify：把想法、计划或代码库转成交互式 HTML 图表与单页答案的 Agent Skill

archify 以 Agent Skill 形式提供 10 种图表、架构诊断、PR/MR 导览与 1080p 故事视频，输入可以是想法、计划或代码库，声明可接入 Claude Code、Codex、Cursor 等。条目来自 GitHub 热点异动，未附版本号、许可证、所需权限、网络访问与数据外发说明，也没有可复现的示例产物。在私有代码库使用前应先审计读取范围、渲染产物的存放位置与是否调用外部服务。（43.00 分）

影响需要把架构或 PR 变更讲清楚的工程与评审场景：图表与导览能降低沟通成本，但 Skill 会读取代码库并可能外发内容。建议先在脱敏仓库试跑，确认权限清单与产物落盘位置后再进入团队工作流。

[github\_trending](<https://github.com/tt-a1i/archify>) · [github\_trending](<https://github.com/trending?since=weekly>) · [skills\_sh\_leaderboard](<https://www.skills.sh/tt-a1i/archify/archify>) · [skills\_sh\_trending](<https://www.skills.sh/tt-a1i/archify/archify>)

## 10. OpenAI 介绍用 Codex 协调关键漏洞响应：跨产品评估风险并在补丁可用前测试防御

OpenAI 发布说明性文章，介绍其用 Codex 协调漏洞响应、跨软件产品评估风险，并在补丁可用前测试防御。材料只有摘要式描述，未给出响应时长、覆盖产品数量、所用模型配置或可复现流程，也没有任何量化效果数据。因此该条目只能作为安全运营流程的参考思路，不能作为 Codex 在漏洞响应上能力或效率的证据。（33.25 分）

影响安全团队评估是否把编码 Agent 纳入漏洞响应流程：文章给出的是思路而非可核验指标。若要落地，需自行定义响应时长、误报率与补丁前验证的判定标准，并明确 Agent 在无补丁阶段的权限边界。

演进脉络 · 2026-12-06 [OpenAI 与 Anthropic 联合声明：部分在线密码学存在弱点，支持加快采用 NIST 后量子标准](<https://openai.com/index/joint-statement-recent-advances-cryptography>) · 2026-12-06 报道「OpenAI 与 Anthropic 联合声明：部分在线密码学存在弱点，支持加快采用 NIST 后量子标准」，本期记录「Learn how OpenAI uses Codex to coordinate vulnerability response, assess risks across software…」。

[openai\_sitemap](<https://openai.com/index/vulnerability-response-with-ai>)

## 关键异动

- **Muse Ember 1.1 × Muse Code (max) · 性价比突破** Artificial Analysis Coding Agents 同口径得分 45.3517 → 45.9441，任务成本 USD 0.571786 → 0.0774127。 基线 Artificial Analysis Coding Agents · 2.1 · 前次观测 2026-12-08T11:54:53.810362Z

# Frontier Pulse

Frontier Pulse 是个人前沿技术情报雷达。从 AI 模型、Harness、Skill、MCP 和插件起步，持续追踪更广泛的技术与工具。系统将有来源和时间戳的信号整理为可比较的快照、可读的简报和可复用的工具实测记录。

## 核心模块

- **榜单追踪**汇集模型和 Harness 的评测、排名变化与成本数据。
- **Skill、MCP 和插件目录**按用途、增速与安全信号整理生态工具。
- **工具雷达**跟踪新工具、官方发布与观察清单，去重后生成日报和周报。
- **情报看板与个人工具库**支持浏览、筛选、推送、实测归档和 Agent 查询。

## 路线图

| 里程碑 | 目标 |
| --- | --- |
| M0 | 仓库治理、项目脚手架与核心配置 |
| M1 | 模型与 Harness 榜单采集、排名异动与能力成本比较 |
| M2 | Skill、MCP 和插件分类、趋势与安全信号 |
| M3 | 工具雷达、官方观察清单与 GitHub Actions 日更、周更 |
| M3.5 | Jev 决策降本、注入拦截、扩展补分类与离线对比评估 |
| M4 | 交互式情报看板与 GitHub Pages |
| M5 | 简报推送与个人工具实测归档 |
| M6 | 面向 Agent 的本地 MCP Server 与 `ai-radar` Skill |

## 本地开发

使用 Git、Python 3.13 和 `uv`。Windows 上由 Manager 用 `fp-wt new` 分配任务目录，Worker 在分配的 Worktree 内开发并通过 PR 交付。

从任务目录运行以下命令安装锁定依赖、执行检查并查看默认配置摘要。

```sh
uv sync
uv run ruff check .
uv run pytest -v
uv run frontier-pulse validate-config
uv run frontier-pulse summary-config
```

两个配置命令支持 `--config-dir`。CI 同时检查关键 Markdown 和工作流 YAML。`main` 保存研发文件，`data` 用于归档 GitHub Actions 生成的快照、日报和 SQLite 产物。 [项目架构](docs/ARCHITECTURE.md)

开发约定见 [AGENTS.md](AGENTS.md) 和 [Git 与 Worktree 工作流](docs/GIT_WORKFLOW.md)。

## 榜单采集

```sh
uv run frontier-pulse collect-benchmarks
uv run frontier-pulse report-benchmarks
```

`collect-benchmarks` 默认读取 `config/` 的全部八个榜单源，支持 `--config-dir`、`--db`、`--out-dir` 及逗号分隔的 `--sources`。数据库和导出默认位于 `.frontier-pulse/`。输出包含 `benchmarks/latest.md`、`benchmarks/latest.json` 及按 UTC 日期命名的 JSON。单源失败会写入运行清单，整批均失败时保存清单并以退出码 1 结束。

`report-benchmarks` 从 SQLite 离线重建最新批次，支持 `--db`、`--out` 和 `--json-out`。 [榜单数据契约](docs/ARCHITECTURE.md#m1-榜单契约)

## 生态雷达与发布

```sh
uv run frontier-pulse collect-pulse --cadence weekly
uv run frontier-pulse publish
uv run frontier-pulse validate-publish
```

`collect-pulse` 使用同一个 SQLite 数据库采集榜单、扩展、生态与观察清单。默认 `daily` 采集日更信源，`weekly` 同时采集日更和周更信源。`ecosystem collect` 可独立采集生态与观察清单，`ecosystem report` 离线重建生态 JSON，`digest build` 可单独生成 Markdown 简报。命令支持 `--db` 和 `--config-dir`。`publish` 可重复指定 `--config-dir`，首个配置对应默认领域。

默认数据库为 `.frontier-pulse/radar.db`，发布目录为 `.frontier-pulse/published/`，可用 `--out-dir` 指定目录。发布包含运行清单、四模块不可变快照、`latest.json` 别名及按日期归档的 Markdown 简报。`validate-publish` 独立检查 schema v1、别名和文件引用。 [看板数据契约](docs/DASHBOARD_DATA_CONTRACT.md)

| 环境变量 | 用途 |
| --- | --- |
| `GITHUB_TOKEN` | 可选。用于 GitHub API 的公开仓库元数据读取与限流额度。 |
| `LLM_API_KEY` | 可选。启用 `publish --llm` 或 `digest build --llm` 时从环境读取。 |
| `LLM_BASE_URL` | OpenAI 兼容接口基址，含版本路径，默认 `https://api.openai.com/v1`。 |
| `LLM_MODEL` | 第二阶段结构化评分与中文精研旗舰模型。显式设置优先；未显式设置时按端点自动选用旗舰模型（百炼 DashScope `qwen4-max`、OpenAI `gpt-6.3-astra`、Anthropic `claude-fable-5-2`、Gemini `gemini-4-carbon`、OpenRouter `anthropic/claude-fable-5.2`、Moonshot `kimi-k3.1-pro`、智谱 `glm-5.4`、MiniMax `MiniMax-M4`、DeepSeek `deepseek-v4-pro`；其他未知兼容网关回退 `deepseek-v4.1-flash-1017`）。 |
| `LLM_FILTER_MODEL` | 可选。轻模型初筛与评估用的高速 LLM；已识别端点未设置时自动匹配对应轻量模型（如百炼 `qwen3.8-flash`、OpenAI `gpt-6.1-terra`、Gemini `gemini-4-hydrogen`）。 |
| `LLM_PRESET` | 可选。设为 `fast` 时第二阶段改用端点对应的轻量高速模型，默认使用旗舰模型。 |
| `LLM_FALLBACK_MODELS` | 可选。逗号分隔的故障转移模型链（如 `qwen3.8-max,deepseek-v4-pro,glm-5.4`）；设为 `none` 可关闭自动多模型降级。 |
| `LLM_REASONING_EFFORT` | 可选。推理档位（`low`、`medium`、`high`、`xhigh`、`max`）。 |
| `LLM_MAX_RETRIES` | 可选。瞬态 HTTP 或网络错误的退避重试次数（0–4，默认 `2`）。 |
| `TYPESAFE_API_KEY` | 可选。原厂 Jev 密钥，优先于 OpenRouter。 |
| `JEV_BASE_URL` | TypeSafe 基址，默认 `https://api.typesafe.ai`。 |
| `JEV_MODEL` | TypeSafe 模型，默认 `jev-latest`。 |
| `OPENROUTER_API_KEY` | 可选。未配置 TypeSafe 密钥时通过 OpenRouter 调用 Jev。 |
| `JEV_OPENROUTER_MODEL` | OpenRouter 模型，默认 `typesafe/jev-1.13`。 |

简报的 `analysis_mode` 记录实际运行模式。

| 模式 | 启用条件 |
| --- | --- |
| `rules_only` | 零密钥或本批仅获得规则结果。 |
| `jev_stage1` | Jev 完成生态候选初筛，使用结构化评分排简报。 |
| `jev_plus_llm` | 另启用 `--llm` 且强模型成功处理通过初筛的高分项。 |

旧版仅配置 LLM 的两阶段路径仍使用 `llm_two_stage`。Jev 启用后，`collect-extensions` 和 `collect-pulse` 仅为规则未覆盖的扩展补分类，每轮默认最多提交 32 个新条目。用 `--jev-max-items 0` 可以只读缓存。在 Jev 模式下，同一批次修改 `config/preferences.md` 的评分权重与条目上限时，简报复用已有评分重新排序。 [M3.5 决策架构](docs/ARCHITECTURE.md#m35-jev-决策降本)

Daily Pulse 每日 00:15 UTC 运行。Weekly Pulse 每周一 00:30 UTC 补采周更源。两者共用只读采集、可写发布和可选通知作业。发布作业复核暂存产物，以单个提交更新 `data` 的快照与 `state/` 下的 SQLite。手动 `dry_run` 仅执行采集、生成和校验。把 `LLM_API_KEY`、`TYPESAFE_API_KEY`、`OPENROUTER_API_KEY` 配为仓库 Secrets，接口基址和模型标识配为 Variables。决策模型参数只在只读采集作业的暂存步骤注入。 [Git 工作流](docs/GIT_WORKFLOW.md)

`Daily Pulse` 或 `Weekly Pulse` 在 `main` 成功完成后，`Dashboard Pages` 会自动刷新，无需配置 `PAGES_DISPATCH_TOKEN`。也可以在 Actions 中手动运行 `Dashboard Pages`。如需保留 `repository_dispatch` 通知，可配置 `PAGES_DISPATCH_TOKEN`，使用仅授权本仓库、具备 `Contents: Read and write` 权限的细粒度 PAT。 [GitHub Dispatch 权限](https://docs.github.com/en/rest/repos/repos#create-a-repository-dispatch-event)

## 决策对比评估

```sh
uv run frontier-pulse eval-decision --db .frontier-pulse/radar.db --count 100 --seed 42
uv run frontier-pulse eval-decision --fixture samples.json --out decision-report.md
uv run frontier-pulse eval-decision --db .frontier-pulse/radar.db --live-jev --live-llm --out live.md
```

默认离线比较词表规则、Jev mock 和廉价 LLM mock，输出 Markdown 和同名 JSON。评估从相同的去重样本统计赛道覆盖、置信度、生态提示词注入拦截、冷暖缓存命中、估计费用和延迟。使用 `--jev-replay` 或 `--llm-replay` 可指定之前的 JSON 报告回放对应结果。真实 API 只由 `--live-jev` 和 `--live-llm` 显式开启。廉价 LLM 使用 `LLM_FILTER_MODEL` 或 `--llm-baseline-model`。 [语料格式与评估口径](docs/ARCHITECTURE.md#m35-jev-决策降本)

## 情报看板

使用 Node 24.15 或更新的 Node 24.x。从仓库根目录运行以下命令。

```sh
cd dashboard
npm ci
npm run typecheck
npm test
npm run build
npm run preview
```

`npm run dev` 提供本地开发服务器。视图支持深链（例如 `?domain=ai#benchmarks`）、全局跨模块检索（`Ctrl+K` 或 `/`）、数字键 `1`–`5` 快速切换视图及 `[` / `]` 翻阅往期归档。总览支持一键导出本期 Markdown 简报，榜单实验室支持矩阵即时筛选与钉住基线差值对比。主题偏好和个人工具状态保存在当前浏览器。内置初始快照来自公开榜单、目录及官方发行记录，页面显示真实采集与生成时点。 [看板设计](docs/UI_DESIGN_SPEC.md) · [数据契约](docs/DASHBOARD_DATA_CONTRACT.md)

GitHub Pages 使用 **Settings → Pages → Source → GitHub Actions**。从 `main` 运行 **Dashboard Pages** 即可构建预览同款站点。工作流收到 `frontier-pulse-data-published` 仓库事件后，会校验并发布 `data` 的快照。首份清单发布前，工作流沿用内置快照。 [部署与归档同步](docs/ARCHITECTURE.md#m4-情报看板与-pages)

## 简报推送

`deliver` 从已发布目录读取 `manifest.json` 和 `digest/latest.json`，默认选择清单中的领域。用 `--domain <标识>` 选择其他已发布领域，以重复的 `--channel` 筛选渠道。`--dry-run` 输出四路或所选渠道的完整脱敏预览，全程离线，跳过台账和文件写入。

| 渠道 | 配置 | 消息 |
| --- | --- | --- |
| 飞书 | `FEISHU_WEBHOOK_URL`，开启签名时再设 `FEISHU_WEBHOOK_SECRET` | 富文本，可包含签名 |
| 企业微信 | `WECOM_WEBHOOK_URL` | UTF-8 Markdown，每段至多 4096 字节 |
| Telegram | `TELEGRAM_BOT_TOKEN` 和 `TELEGRAM_CHAT_ID` | 转义的 HTML，每段至多 4096 字符 |
| Heptabase | `HEPTABASE_EXPORT_DIR` 或 `--heptabase-dir <目录>` | 带日期和标签的 Markdown 笔记 |

在本地将渠道配置注入环境变量。在 GitHub Actions 中使用同名仓库 Secrets 启用前三条渠道。Daily Pulse 和 Weekly Pulse 仅在新简报随 `data` 提交推送成功后运行通知。未配置的渠道记录为 `skipped_unconfigured`。

```sh
uv run frontier-pulse deliver --out-dir .frontier-pulse/published --dry-run
uv run frontier-pulse deliver --out-dir .frontier-pulse/published --channel feishu
uv run frontier-pulse deliver --channel heptabase --heptabase-dir .frontier-pulse/heptabase
```

本地默认台账为 `.frontier-pulse/delivery.sqlite3`。用 `--ledger <文件>` 共享同一台账，按渠道、领域和快照 ID 去重。部分送达时再次运行会继续未确认的分段，`--force` 从第一段重发。在线推送失败会返回退出码 1，其余配置有效的渠道仍独立处理。

已启动 Heptabase 桌面应用且本地 CLI 可用时，可显式运行 `uv run frontier-pulse deliver --channel heptabase --heptabase-cli` 创建笔记。Markdown 导出和 CLI 共享 Heptabase 的快照投递台账，改用另一种方式时可显式重发。 [推送和隐私设计](docs/ARCHITECTURE.md#m5-推送与个人实测卡)

## 个人工具实测卡

```sh
uv run frontier-pulse arsenal upsert example-tool --name "Example Tool" --category cli --notes "本地实测记录"
uv run frontier-pulse arsenal status example-tool tried
uv run frontier-pulse arsenal list --domain ai --status tried --category cli --keyword example
uv run frontier-pulse arsenal show example-tool
uv run frontier-pulse arsenal export-dashboard --out .frontier-pulse/dashboard-status.json
uv run frontier-pulse arsenal import-dashboard --in .frontier-pulse/dashboard-status.json
```

实测卡默认写入 `.frontier-pulse/arsenal/<domain>/<tool_id>.md`。看板同步只交换工具状态和更新时间，实测笔记留在本地。 [模板、状态流转与看板导入导出](knowledge/arsenal/README.md)

## 本地 MCP 与 ai-radar

MCP 提供本地情报概览、同口径榜单对比、扩展安全查询、生态事件和个人实测卡。仓库根目录下可直接检查内置快照和 `arsenal upsert` 写入的实测卡。

```sh
uv run --offline --locked frontier-pulse mcp check
```

在 Cursor、Codex 或 Paseo 中配置 `frontier-pulse mcp serve`，再用 `ai-radar` 查询快照、一手证据和实测笔记。 [客户端接入和端到端联调](docs/MCP_AND_SKILL_GUIDE.md) · [ai-radar Skill](skills/ai-radar/SKILL.md)

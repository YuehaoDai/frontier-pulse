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

`npm run dev` 提供本地开发服务器。四个视图支持深链，例如 `?domain=ai#benchmarks`。主题偏好和个人工具状态保存在当前浏览器。内置初始快照来自公开榜单、目录及官方发行记录，页面显示真实采集与生成时点。 [看板设计](docs/UI_DESIGN_SPEC.md) · [数据契约](docs/DASHBOARD_DATA_CONTRACT.md)

GitHub Pages 使用 **Settings → Pages → Source → GitHub Actions**。从 `main` 运行 **Dashboard Pages** 即可构建预览同款站点。M3 将快照写入 `data` 后发送 `frontier-pulse-data-published` 仓库事件，工作流会校验并发布该提交里的数据。首份清单发布前，工作流沿用内置快照。 [部署与归档同步](docs/ARCHITECTURE.md#m4-情报看板与-pages)

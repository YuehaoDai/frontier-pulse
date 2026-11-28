# MCP 参数和查询示例

所有参数可省略。`limit` 默认 10，允许 1–50。公开快照工具的 `domain` 默认使用本地清单的 `default_domain`，武器库默认搜索已配置目录中的全部领域。关键词按 Unicode 不区分大小写匹配。

| 工具 | 参数 | 返回 |
| --- | --- | --- |
| `get_pulse_overview` | `domain`, `limit` | 清单与简报生成时间、模块状态和期限、四类信源计数、`items` 与 `alerts`。 |
| `compare_benchmarks` | `domain`, `layer`（`model` / `model_harness` / `harness`）, `benchmark`（榜单名或 ID 片段）, `cohort_id`（精确 ID）, `query`, `entities`（最多 20 个关键词，任一命中）, `limit` | 各 cohort 的比较口径、已发布或计算排名、百分位、成本前沿和甜点。每组分别截取行数。统计使用同一 cohort 的全量样本。发布的合成组保留各组件的百分位、样本数和覆盖，覆盖不足时合成值为 `null`。 |
| `search_extensions` | `domain`, `ranking`（`rising` / `top`）, `type`（`skill` / `mcp` / `plugin` / `cli`）, `category`（含 `uncategorized`）, `security_status`（`reviewed` / `needs_review` / `unreviewed` / `blocked`）, `query`, `limit` | 匹配扩展、权限和一手证据。`top` 对应存量分组 `established`，`rising` 对应同源七日增量。榜型内按组保留指标、范围、名次和观察时点，每组最多 `limit` 条。省略榜型时搜索所有记录，含未上榜条目。 |
| `query_ecosystem` | `domain`, `category`, `query`, `limit` | 生态工具、关系类型及其目标和证据，以及按一手证据时点排序的近期事件。AI 领域在无类目筛选或使用 `agent_interaction_surfaces` 时附浏览器方案对照及官方链接。 |
| `query_arsenal` | `domain`, `status`（`to_try` / `tried` / `daily_driver` / `dropped`）, `query`, `limit` | 本地卡片、状态、YAML `notes` 与 Markdown 正文。关键词可匹配笔记和正文。目录缺失时 `available: false` 且 `warning.code: arsenal_missing`。卡片不可读时按原因计数。 |

## 典型问答

- 「今天有什么值得关注？」查询 `{"domain":"ai","limit":3}`。给出快照生成时间、信源成功与失败数，以及三条精选和可验证的异动。
- 「把 GLM 与 DeepSeek 放在同一模型榜看。」查询 `{"layer":"model","benchmark":"LiveBench","entities":["GLM","DeepSeek"]}`。逐 cohort 比较，带上 `cost_basis`。缺成本时保留名次和缺测标记。
- 「最近增长最快的 MCP 有哪些？」查询 `{"ranking":"rising","type":"mcp","limit":5}`。按分组展示窗口及增量。安全状态和权限以每条返回为准。
- 「Paseo 和 Playwright MCP 分别适合什么？」查询 `{"category":"agent_interaction_surfaces"}`。用 `browser_comparison` 说明入口、可观察性和场景，另引快照中的事件及关系。
- 「我试过哪些浏览器方案？」查询 `{"domain":"ai","status":"tried","query":"浏览器"}`。从授权卡片的笔记和正文摘要实测情况。

## 终端查询

在已运行 `uv sync --locked` 的仓库根目录执行。将最后一条消息的 `params` 换成所需工具和参数。PowerShell 5.1 可直接复制。

```powershell
& {
    $OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    @'
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"local-check","version":"1.0"}}}
{"jsonrpc":"2.0","method":"notifications/initialized"}
{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"get_pulse_overview","arguments":{"domain":"ai","limit":3}}}
'@ | uv run --offline --locked --no-sync frontier-pulse mcp serve
}
```

Bash 或 Zsh 使用同样三行 JSON，将它们放在 `uv run --offline --locked --no-sync frontier-pulse mcp serve <<'JSONL'` 与单独的结束行 `JSONL` 之间。读取对应请求 ID 的 `result.structuredContent`。`isError: true` 时查看其中的 `error.code`。

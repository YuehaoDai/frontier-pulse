# Frontier Pulse 本地 MCP 与 ai-radar

MCP 从本机 v1 快照读取简报、榜单、扩展和生态数据，也可查询用户指定的 Markdown 实测卡。服务使用 Python 标准库及标准输入输出，查询只读取本地文件。 [快照数据契约](DASHBOARD_DATA_CONTRACT.md)

## 自检与数据目录

在检出 M6 代码的仓库根目录准备依赖并执行离线检查。

```powershell
uv sync --locked
uv run --offline --locked --no-sync frontier-pulse mcp check
uv run --offline --locked --no-sync frontier-pulse mcp check --data-dir ./dashboard/public/data --arsenal-dir ./knowledge/arsenal
```

- 数据根目录优先使用 `--data-dir`，其次使用 `FRONTIER_PULSE_DATA_DIR`，最后从当前工作目录的 `dashboard/public/data`、当前目录和源码检出目录的 `dashboard/public/data` 查找 `manifest.json`。可以指向本机已有的 `data` 分支归档副本。仓库内置数据带有 `publication: "bootstrap"` 标记。
- 武器库优先使用 `--arsenal-dir`，其次使用 `FRONTIER_PULSE_ARSENAL_DIR`。默认依次查找当前工作目录下的 `.frontier-pulse/arsenal`（M5 `arsenal upsert` 的默认写入位置）、当前工作目录下的 `knowledge/arsenal`、源码检出目录下的 `knowledge/arsenal`。
- 支持根目录下的 `<tool_id>.md` 和一级非隐藏领域目录下的 `<domain>/<tool_id>.md`。根目录的 `README.md` 和 `TEMPLATE.md` 按大小写不敏感的文件名跳过。符号链接、Windows 目录联接等重解析点报告 `unsafe_path`，破损卡片报告 `invalid_card`。
- 卡片识别 `domain`、`tool_id`、`status` 三个必填 YAML 标量，读取 `updated_at`、`title` 或 `name`、`category_id` 或 `category`、`version`、`tested_at`、`verdict`、`source_url`、`notes` 和 Markdown 正文。`query_arsenal` 会搜索 YAML `notes` 和 Markdown 正文，正文为空时仍可命中笔记。
- `check` 输出数据根、可用领域、四模块状态、工具及卡片计数。退出码 `0` 表示可读，缺少可选武器库仍算可读。退出码 `1` 表示数据、引用或卡片存在读取错误，或有模块不可用。参数错误由 CLI 返回 `2`。

## Cursor

在所打开的 Frontier Pulse 工作区创建或合并 `.cursor/mcp.json`。客户端的 `PATH` 需要能找到 `uv`，也可将 `command` 换成本机 `uv` 的绝对路径。 [Cursor MCP 配置](https://cursor.com/docs/mcp)

```json
{
  "mcpServers": {
    "frontier-pulse": {
      "type": "stdio",
      "command": "uv",
      "args": [
        "--directory", "${workspaceFolder}", "run", "--offline", "--locked", "--no-sync",
        "frontier-pulse", "mcp", "serve"
      ]
    }
  }
}
```

## Codex

将下列配置合并进用户的 `~/.codex/config.toml` 或受信任的项目 `.codex/config.toml`。把 `cwd` 改成检出 M6 的本机仓库路径。启动新会话，用 `/mcp` 查看已加载的工具。 [Codex MCP 配置](https://developers.openai.com/codex/mcp)

```toml
[mcp_servers.frontier-pulse]
command = "uv"
cwd = "F:/AI情报"
args = ["run", "--offline", "--locked", "--no-sync", "frontier-pulse", "mcp", "serve"]
```

## Paseo

在 Paseo daemon 所在主机配置 Codex，使用上面的 `config.toml` 片段。Paseo 的 Codex provider 使用该主机上的 Codex 安装和配置。选中检出 M6 的工作区和 Codex provider，启动新的 Agent 会话。也可从仓库根目录运行以下命令。 [Paseo Codex provider](https://paseo.sh/docs/supported-providers/codex)

```powershell
paseo run --provider codex --cwd (Get-Location).Path '用 ai-radar 调用 get_pulse_overview，列出快照时间和前三条精选'
```

在任一客户端配置中，在 `serve` 后追加 `"--data-dir", "F:/path/to/public-data"` 或 `"--arsenal-dir", "F:/path/to/private-cards"` 可指定数据位置。配置中的路径和 `uv` 可执行文件都由运行 Agent 的主机解析。

## 安装 ai-radar Skill

将完整的 [`skills/ai-radar`](../skills/ai-radar/SKILL.md) 目录连同 `references/` 复制到客户端加载的目录。项目目录示例如下。

| 客户端 | 项目目录 |
| --- | --- |
| Cursor | `.cursor/skills/ai-radar/` |
| Codex / Paseo 中的 Codex | `.agents/skills/ai-radar/` |
| Claude Code / Paseo 中的 Claude Code | `.claude/skills/ai-radar/` |

在 Agent 会话提问「用 ai-radar 看今天有哪些值得关注的 AI 情报，每条附证据」。Cursor、Codex 和 Claude Code 的技能查找路径见对应文档。 [Cursor Skills](https://cursor.com/docs/skills) · [Codex Skills](https://developers.openai.com/codex/skills) · [Claude Code Skills](https://code.claude.com/docs/en/skills)

## 端到端联调

```powershell
uv run --offline --locked --no-sync pytest -v tests/test_m6_mcp.py tests/test_m6_skill.py
```

测试启动真实 `uv run frontier-pulse mcp serve` 子进程，通过 `initialize`、`notifications/initialized`、`ping`、`tools/list`、五次 `tools/call`、`resources/list` 和五次 `resources/read` 走完一轮。子进程禁用 Python Socket，测试持续检查 `stdout` 的每个应答帧。终端直查示例见 [工具参考](../skills/ai-radar/references/mcp-tools.md#终端查询)。

服务协商 `2025-11-25`、`2025-06-18`、`2025-03-26` 和 `2024-11-05`，使用 UTF-8 逐行 JSON-RPC。诊断通道为 `stderr`。工具返回相同的 `structuredContent` 和 JSON 文本 `content`，旧客户端可使用文本字段。 [MCP stdio 规范](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) · [MCP 工具响应](https://modelcontextprotocol.io/specification/2025-06-18/server/tools#structured-content)

资源 URI 固定为 `pulse://manifest`、`pulse://digest/latest`、`pulse://benchmarks/latest`、`pulse://extensions/latest`、`pulse://ecosystem/latest`。四模块资源读清单默认领域。工具可用 `domain` 读其他已发布领域。工具读取报错见 `result.structuredContent.error`，资源打开失败见 JSON-RPC 错误，数据错误码位于 `error.data.code`。

公开模块按清单的不可变相对路径读取。读取边界拒绝目录穿越、绝对引用、符号链接、Windows 目录联接和版本或身份不符的快照。扩展资源和查询统一剔除 `blocked`、`unreviewed` 条目的安装命令。请为个人武器库配置允许该 Agent 会话读取的目录。MCP 的离线属性适用于此服务进程。Agent 客户端另有自己的数据处理和模型连接设置。

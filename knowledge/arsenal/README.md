# 个人工具实测卡

把 [模板](TEMPLATE.md) 复制到 `.frontier-pulse/arsenal/<domain>/<tool_id>.md`，也可用 `frontier-pulse arsenal upsert <tool_id>` 建卡。使用看板中同一工具的 `domain` 和 `tool_id`，浏览器状态才能与本地卡片关联。个人内容保存在被 Git 忽略的 `.frontier-pulse/` 下。需要换目录时，在子命令前传 `arsenal --cards-dir <目录>` 并使用自己的本地目录。

| 字段 | 填写方式 |
| --- | --- |
| `tool_id`、`domain` | 与卡片路径一致的标识。`tool_id` 使用 ASCII 字母、数字、下划线、连字符或点，以字母或数字开头。 |
| `name`、`category` | 工具名称和类目。类目可沿用看板中的 ID。 |
| `status` | `to_try` 待试，`tried` 已试，`daily_driver` 主力，`dropped` 淘汰。 |
| `verdict`、`pros`、`cons` | 一句话结论、优点列表、缺点列表。 |
| `tested_at`、`version`、`source_url` | 实测日期 `YYYY-MM-DD`、版本字符串、公开 HTTPS 来源链接。未填写时用 `null`。 |
| `tags`、`notes` | 标签列表和个人笔记。Frontmatter 后也可以继续写 Markdown。 |
| `updated_at` | 最后一次状态变更的 UTC 时间。CLI 和看板同步维护到毫秒。手填模板可用 `null`。 |

新建时可指定当前状态，默认待试。已有卡片按下列路径更新。淘汰保留实测记录，将状态切回待试可重新评估。

| 当前状态 | 可切换到 |
| --- | --- |
| 待试 | 已试、淘汰 |
| 已试 | 待试、主力、淘汰 |
| 主力 | 已试、淘汰 |
| 淘汰 | 待试 |

## 与看板交换状态

`arsenal export-dashboard --out <文件>` 和 `arsenal import-dashboard --in <文件>` 使用看板原生 `localStorage` 键值。键为 `frontier-pulse.arsenal.v1.<domain>.<tool_id>`，值为包含 `domain`、`tool_id`、`status`、`updated_at` 的 JSON 字符串。示例使用合成状态。

```json
{
  "frontier-pulse.arsenal.v1.ai.example-tool": "{\"domain\":\"ai\",\"tool_id\":\"example-tool\",\"status\":\"tried\",\"updated_at\":\"2026-11-28T00:00:00.000Z\"}"
}
```

导入应用时间较新的有效状态。看板允许直接修正任意状态，CLI 导入保留这类修正。时间相同时保留本地状态。只有看板中存在的工具会创建待补充的卡片，实测日期与笔记继续由本地卡片管理。

在看板页面的开发者工具控制台运行以下代码，复制当前站点的状态 JSON，保存到本地文件后交给 `import-dashboard`。

```js
copy(JSON.stringify(Object.fromEntries(
  Object.entries(localStorage).filter(([key]) =>
    key.startsWith("frontier-pulse.arsenal.v1.")),
), null, 2))
```

把 CLI 导出的状态写回同一看板时，将本地 JSON 内容赋给下方的 `entries`，执行后刷新页面。已有条目的时间较新或相同时保留当前浏览器状态。无法解析或缺少更新时间的导入条目会跳过，控制台会显示警告。

```js
const entries = {} // 用 export-dashboard 的 JSON 对象替换 {}
const prefix = "frontier-pulse.arsenal.v1."
for (const [key, value] of Object.entries(entries)) {
  if (!key.startsWith(prefix)) continue
  let incoming
  try { incoming = JSON.parse(value) } catch {
    console.warn("跳过无法解析的状态 JSON", key)
    continue
  }
  if (typeof incoming?.updated_at !== "string" || !incoming.updated_at) {
    console.warn("跳过缺少更新时间的状态条目", key)
    continue
  }
  let current
  try { current = JSON.parse(localStorage.getItem(key)) } catch { current = null }
  if (!current?.updated_at || incoming.updated_at > current.updated_at) {
    localStorage.setItem(key, value)
  }
}
location.reload()
```

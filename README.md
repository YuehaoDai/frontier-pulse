# Frontier Pulse 数据归档

此分支是独立的自动化归档历史，与 `main` 的研发历史解耦。

仅允许 GitHub Actions 在此写入采集快照、日报和 SQLite 产物。归档任务显式检出 `data`，使用专用的并发组串行化写入。项目源码、PR 和研发 CI 保留在 `main`。

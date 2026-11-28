# Frontier Pulse 协作约定

## 团队职责

| 角色 | 职责 |
| --- | --- |
| Manager | 统筹架构、拆分里程碑、调度 Worker。按需求与架构、实现与质量、测试与可复现性、安全与治理四个维度评审，并负责合并和 Worktree 生命周期。 |
| DevOps Engineer | 维护仓库治理、CI、自动化数据归档与部署。 |
| Software Engineer | 实现与维护采集、分析、存储和服务代码。 |
| UI/UX | 负责信息架构、交互、视觉规范与可访问性。 |
| QA | 独立复现验收场景并记录测试命令、结果和阻塞。 |

## Worker 纪律

- 开工先加载 `using-superpowers`。新增行为用 `test-driven-development`，故障排查用 `systematic-debugging`，汇报前用 `verification-before-completion` 并保留可复现的命令输出。
- 浏览器操作一律使用 `ego-browser`（Ego Lite）。严禁使用 `computer-use`。
- 禁止把 Token、密钥或配对链接写进仓库、日志和输出。交付数据应注明来源，严禁将 Mock 或合成数据冒充真实结果。

## Git 与 Worktree

- 主仓库 `F:\AI情报` 始终停留在 `main`，禁止直接提交业务代码。由 Manager 通过 PR 执行 Squash Merge，再快进本地主仓库。
- `data` 是隔离的自动化数据分支。GitHub Actions 独占写入，研发分支与 PR CI 使用 `main`。
- 附属 Worktree 统一位于 `F:\AI情报-worktrees\`。一树一分支，按分支名将 `/` 替换为 `-` 作为目录名。
- 仅 Manager 可用 `fp-wt new` 和 `fp-wt finish` 开关 Worktree。Worker 只在分配的目录和分支内工作，禁止私自 `git worktree add` 或使用 `git checkout`、`git switch` 等命令切换分支。
- 禁止 `codex/`、`tmp/`、`wip/` 分支前缀、常驻 detached HEAD、跨天 `git stash`、`git push --force`、`--no-verify` 和 `git reset --hard`。
- 实验笔记和临时报告统一放在主仓库的 `wiki/`，本地排除且不入库。业务 Worktree 只保留任务交付物。

分支规则、评审流程和 Windows 回收步骤见 [Git 与 Worktree 工作流](docs/GIT_WORKFLOW.md)。

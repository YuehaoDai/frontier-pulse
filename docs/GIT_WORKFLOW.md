# Git 与 Worktree 工作流

## 三层治理

| 层 | 入口 | 约束 |
| --- | --- | --- |
| 调度 | `fp-wt` | Manager 统一创建、检查和回收 Worktree。每次状态变更更新主仓库的 `wiki/worktree-registry.md`，重建时保留“用途/备注”。 |
| Git | 共享 `.git/hooks/` | `pre-commit` 拦截主仓库 `main`、detached HEAD 和禁用前缀上的提交。`post-checkout` 对主仓库偏离 `main` 或附属目录映射错位发出纠偏警告。 |
| 协作 | 入库的 `AGENTS.md` 与本机 Cursor 规则 | 跨工具共享角色、权限边界和审查流程。Worktree 获取其基线中的 `AGENTS.md`，本机 Cursor 规则位于主仓库 `.cursor/rules/git-worktree-governance.mdc`。 |

台账与本机 Cursor 规则由 `.git/info/exclude` 排除。附属 Worktree 共享主仓库的 Git 元数据和本机 Hooks。新克隆需安装本机 CLI、Hooks 和本地排除规则。

## 分支和目录

| 分支 | 用途 |
| --- | --- |
| `main` | 研发主干。主仓库 `F:\AI情报` 始终停留在该分支，日常更新由 Manager 在 PR 合并后执行 `git pull --ff-only`。 |
| `data` | 独立根提交的自动化数据归档分支，只允许 GitHub Actions 写入。数据任务显式检出并推送 `data`，对同一数据分支的写入使用 Actions 并发组串行化。PR CI 只读且以 `main` 为目标。 |
| 短线任务分支 | 匹配 `^(feat\|fix\|chore\|ci\|docs\|ui\|exp)/[a-z0-9][a-z0-9._-]*$`，同时必须是合法的 Git 分支名。禁止 `codex/`、`tmp/`、`wip/`。 |

短线分支对应一个附属 Worktree，其目录位于 `F:\AI情报-worktrees\`。例如 `feat/m0-scaffold` 对应 `F:\AI情报-worktrees\feat-m0-scaffold`。Windows 路径按绝对路径和文件系统大小写规则判定。最多有六个登记的 Worktree，含主仓库。

## 创建与交付

Manager 对项目整体方向、架构、产品体验、质量门槛和最终交付负总责。实现与评审严格分离，单行改动也适用。Manager 不亲自编写或修改任何入库文件，也不代 Worker 执行 `git add`、`git commit`、`git push` 或 `gh pr create`。独立 Worker 在分配的 Worktree 内完成所有入库改动并提交 PR，经独立评审后由 Manager 合并。Manager 可直接维护 `wiki/` 笔记、本机治理规则等非入库产物。

1. Manager 执行 `fp-wt audit` 并确认治理状态，随后执行 `fp-wt new feat/m0-scaffold --from main --purpose "M0.2 项目脚手架"`。CLI 先 `git fetch --prune origin`，优先使用 `origin/<base>`，没有对应远端跟踪引用时使用本地 `<base>`。建树始终使用 `git worktree add --no-track -b`，防止任务分支继承基线的 upstream。
2. Worker 在分配目录运行 `git status`，加载 `using-superpowers` 并验证任务。提交后推送自己的同名任务分支，例如 `git push -u origin feat/m0-scaffold`。使用 `git stash` 解阻时须当天处理完毕，交付前清空。
3. Worker 发起目标为 `main` 的 PR，填写里程碑、改动摘要、验证命令与结果，以及 Superpowers、QA 和安全自检。CI 运行后由 QA 独立验收。填写位置见 [PR 模板](../.github/PULL_REQUEST_TEMPLATE.md)。
4. Manager 审查需求与架构、实现与质量、测试与可复现性、安全与治理。确认 CI 通过、QA 留证并处理评审意见后执行 **Squash Merge**。

## Windows 安全回收

1. 确认 PR 已合并以及工作区的 `git status --porcelain --untracked-files=all` 为空。先关闭 Paseo Workspace、进入任务目录的终端、编辑器和后台进程。回到 `F:\AI情报` 后执行 `fp-wt finish <branch>`。
2. CLI 先检查 worktree 路径、脏文件和提交祖先关系，再移除 Worktree，删除本地分支，最后按需执行 `--delete-remote` 并更新台账。普通回收要求任务尖端为 `main` 或 `data` 本地或远端跟踪引用的祖先。长线分支和主仓库均受硬保护。
3. Squash Merge 常生成不同的提交 SHA。此时 Manager 核对 PR 的已合并状态、目标分支、已审查的头提交和 Squash 提交，再在确认工作区干净后用 `fp-wt finish <branch> --force`。`--force` 同时允许删除脏工作区，使用前再次确认修改已交付或备份。需要删除远端分支时显式加 `--delete-remote`。
4. Windows 文件锁可能阻止 Git 完成目录移除。CLI 会报告错误并保留本地分支。关掉占用目录的进程后检查 `fp-wt status` 和剩余文件，再重试。回收后运行 `fp-wt audit` 确认没有残留。

## 日常检查

- `fp-wt status` 按分支显示 SHA、提交日期和 `[synced]`、`[ahead]`、`[behind]`、`[local-only]`、`[gone]`。优先比较已配置的 upstream，否则比较同名 `origin` 引用。分叉时同时显示 `[ahead]` 和 `[behind]`。目录视图显示 `clean`、`M:n` 和 `??:n`。
- `fp-wt audit` 检查七项治理规则，健康退出 `0`，发现违规退出 `1`。短线孤儿指本机存在分支但无绑定 Worktree。`[gone]` 指本机分支配置的 upstream 引用已不存在。
- `fp-wt sync-registry` 根据当前 Worktree 列表重建本地台账。可在台账的“用途/备注”列编辑说明，下一次同步会保留对应记录。
- `fp-wt check-hook pre-commit` 和 `fp-wt check-hook post-checkout` 可在当前 Worktree 手动确认钩子行为。`WT_SKIP_HOOK=1` 跳过本机钩子，`WT_ALLOW_MAIN_COMMIT=1` 仅放行主仓库 `main` 的提交。两项仅由 Manager 在明确授权的维护中单次使用。

Windows 安装入口位于 `C:\Users\dyh9\.local\bin\fp-wt.cmd`，同目录有仅依赖 Python 标准库的 `fp-wt.py`。

## 关联里程碑

填写 M0–M6 编号、任务或 Issue。

## 改动摘要

说明变更、影响范围与需要评审的决策。

## 验证命令与结果

列出运行目录、命令、退出码及关键输出。标明待验收项。

## Superpowers 与 QA 自检

- [ ] 已加载 `using-superpowers`，并按需应用 TDD 和 `systematic-debugging`。
- [ ] 已按 `verification-before-completion` 复跑并记录验证证据。
- [ ] 已覆盖任务验收条件和关键边界情况，QA 可按所列步骤独立复现。

## 安全自检

- [ ] Diff、日志和输出无硬编码 Token、密钥或配对链接。
- [ ] 数据和结果标注来源，未将 Mock 或合成数据当作真实结果。
- [ ] PR 目标为 `main`，交付范围遵循分支、Worktree 和 `data` 写入约定。

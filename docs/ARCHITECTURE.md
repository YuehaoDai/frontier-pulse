# Frontier Pulse 架构

Frontier Pulse 将公开的前沿技术信号整理为可比较的快照、简报和个人工具实测记录。首个领域是 `ai`。M0.2 提供可离线验证的配置契约，后续里程碑按下列接口接入。

## 五层流水线

```mermaid
flowchart LR
    A[Collectors] --> B[Pipeline] --> C[Curators] --> D[Storage] --> E[Surfaces]
```

| 层 | 输入与职责 | 输出契约 |
| --- | --- | --- |
| Collectors | 读取 `FrontierConfig`，按来源与频率采集官方榜单、公共目录、Sitemap 和仓库元数据。每个适配器记录抓取时间及失败状态。 | 原始信号携带 `domain`、`source_id`、`source_url`、`observed_at` 及来源提供的 `external_id`、`published_at`。 |
| Pipeline | 归一化时间和 URL，在领域内按来源记录标识及规范 URL 去重，保留各条证据。 | 版本化的信号记录，保留原始出处、采集时间及归一化结果。 |
| Curators | 使用 `module`、分类和偏好解释信号。榜单核对版本和运行口径，扩展核对来源与权限，生态更新过滤噪声。 | 榜单快照、扩展观察、生态事件，以及按五维权重排序的简报候选。每条记录保留证据和复核状态。 |
| Storage | 以领域和日期组织 JSON 快照、简报及 SQLite 查询产物。每次运行记录来源状态与产物版本，使用稳定标识支持复跑。 | 版本化归档及运行清单，供读取方区分有效快照、过期数据与来源失败。 |
| Surfaces | 按领域和日期读取归档，供看板、简报推送、个人工具库和本地 MCP 查询使用。 | 带来源链接与时间戳的展示和查询结果。个人实测记录由用户维护。 |

## M0 配置契约

`frontier_pulse.config.load_config(config_dir)` 接收配置目录，返回 `FrontierConfig`。无效配置会抛出 `ConfigError`，诊断包含文件名、字段路径或 YAML 行列。CLI 默认从工作目录的 `config/` 加载，允许通过 `--config-dir` 指定其他目录。两个配置命令均离线执行，校验配置文件格式和引用关系。退出码 `0` 表示有效，`1` 表示配置错误，`2` 表示命令用法错误。

| 文件 | 主要字段与约束 |
| --- | --- |
| `sources.yaml` | `schema_version: 1`，`default_domain`、活跃 `sources` 和 `excluded_sources`。来源记录包含 `id`、`name`、`url`、`tier`、`module`、`cadence`、`description`，可显式填写 `domain`。排除项记录 ID、名称、URL 和理由。 |
| `watchlist.yaml` | `schema_version: 1`，`sitemaps` 和 `repositories`。Sitemap 使用官方 XML 地址，可按 `path_prefixes` 过滤解开索引后的页面地址。GitHub 仓库以 `owner/name` 标识，显式声明 `module`、`category`、`domain` 和布尔值 `track_releases`。 |
| `taxonomy.yaml` | `schema_version: 1`，声明领域、扩展类型、扩展分类、生态分类和工具库状态。两组分类使用相同的 ID、中文名、英文名、描述和关键词结构。 |
| `preferences.md` | 需要四个非空二级章节「关注重点」「降噪规则」「评分权重」「每日简报」。权重逐行使用 `- 前沿性 30%` 格式，五项权重总计 100%。简报使用 `- 每日条目上限 10` 格式，允许 1 至 10 条。 |

`tier` 支持 `T1` 官方一手、`T1.5` 优质媒体或聚合、`T2` 社区发现信号。基准维护者和自行运行并发布测试的评测机构属于一手来源。`cadence` 支持 `daily` 和 `weekly`。`module` 固定为 `benchmarks`、`extensions` 或 `ecosystem`，用于分派处理流程。

`domain` 以小写字母开头，后续字符可使用小写字母、数字和下划线。每个配置目录对应一个领域及其分类。活跃来源继承 `default_domain`，显式的来源和观察记录领域必须与 `taxonomy.yaml` 一致。仓库的 `category` 必须引用其 `module` 对应的分类。评测仓库可归入生态评测类目。来源、排除项及观察记录共用唯一 ID 空间，分类 ID 在同一套 taxonomy 内唯一。仓库名按不区分大小写去重。排除项的完整主机名及子域会被活跃来源和 Sitemap 的校验拒绝。

新增领域时创建第二套配置目录，为信源、观察清单和分类登记同一个 `domain`，用 `--config-dir` 加载。信号、快照和查询均保留 `domain`，同一个 `source_id` 可用于不同领域的归档。

### 信源核验

配置的首批公开地址于 2026-11-28 核查。AINews 的 `news.smol.ai` 入口重定向至 Latent Space 的新闻页面。Smithery Skills 地址核验时返回 JSON，MCP 服务目录使用 Arcade 运营的页面。后续采集按各入口独立记录可用性。 [AINews](https://latent.space/news/) · [Smithery Skills JSON](https://registry.smithery.ai/skills) · [Smithery 迁移公告](https://www.smithery.ai/future)

四家官方网站的 Sitemap 均可读取。OpenAI 提供 Sitemap 索引，其余三家返回 URL 集合。GitHub 观察清单保留七个仓库，FrontierHarness Eval 的结果由默认分支维护，核查时 GitHub Releases 为空。 [Anthropic](https://www.anthropic.com/sitemap.xml) · [OpenAI](https://openai.com/sitemap.xml) · [Google DeepMind](https://deepmind.google/sitemap.xml) · [Cognition](https://cognition.com/sitemap.xml) · [FrontierHarness Eval](https://github.com/frontier-harness-eval/eval)

未来的扩展采集器只读取公共目录元数据。简报以发布者、固定版本、权限和传输范围为审计依据，发现信号经人工复核后可进入个人工具库。配置和归档保留公开地址及来源标识，凭据由运行环境提供。

## M1 榜单契约

采集层按 `model`、`coding_agent`、`harness` 记录分层榜单。评分单位、成本分母和时间口径随记录保存。人工复核可按 `source_url` 打开榜单，按 `raw_metadata.data_url` 查看实际采集入口。

| 来源 | 发布数据与口径 |
| --- | --- |
| FrontierHarness Eval / Arena | README 的聚合通过率、每次通过成本、缓存命中率及每次通过耗时。Arena Lite 采用完整评测的任务子集。 |
| Cognition FrontierCode | 当前榜单 HTML 表格的得分、通过率、每次 rollout 成本和输出 token。 |
| Terminal-Bench | Next.js Flight 的公开排行与分数。成本以试验总成本除以试验数，另存上游总成本。 |
| Artificial Analysis | Next.js Flight 的模型 Intelligence Index 与 Coding Agent Index。两榜分别保存各自公布的每任务成本与耗时。 |
| LiveBench | 按应用发布的 CSV 和 JSON 权重重建对应发布日的 Overall。每任务成本由总支出及任务数计算。 |
| Benchmark Almanac | 模型目录的 Epoch Capabilities Index，保留 Epoch AI 原始指数链接。目录未声明评分方法版本，该榜跳过版本对比。 |

SQLite 用一笔事务写入 `runs`、`source_runs` 和 `benchmark_entries`。重复写入相同观测批次使用同一批次 ID。读取端可以按领域、信源及基准版本查询最近两次成功观测，也可以单独查询最新尝试。

JSON 的 `schema_version` 为 `1`，包含 `run_id`、`domain`、`observed_at`、`summary`、`sources` 和 `analytics`。每个信源的 `attempt` 含本次状态和条数，`latest_successful` 含最近有效完整榜单，`previous_successful` 含同版上一有效观测的摘要。失败且存在历史榜单时，`is_stale` 为 `true`。快照覆盖本批选定的信源，日文件保留当日最新批次。Markdown 展示每个原始榜的前十条。

合成指数按层计算。模型键统一分隔符、带版本的 Claude 简称以及已核实的 Muse Wonder 别名，历史键在对比时采用相同规则。每个实体在各榜取最佳配置，按并列平均名次换算为 0–100 百分位，单实体榜取 50。实体至少出现在两个不同信源时，取各榜百分位中位数。

帕累托前沿在每个榜单的相同版本、得分单位和成本分母内计算，保留得分和成本均相同的并列点。最高分点标为「最强旗舰」，所有最低成本点标为「最低成本」。计算「性价比甜点」时，按不同的得分与成本坐标合并并列点，将得分和美元成本各自线性归一化至 [0, 1]。连接最低成本与最高分两端，在内部点中选取到该连线垂直距离最大的点。距离并列时取成本较低的点。在旗舰或甜点坐标有多个配置时，按实体键、推理强度和变体排序取第一条。不同坐标不足三个或全部共线时省略甜点，距离判断容差为 1e-12。合成指数与帕累托前沿使用本批成功观测。

异动比较同源、同基准版本的相邻成功观测，并按实体、推理强度和其他明确配置对齐。`unversioned` 或带 `:unversioned` 后缀的版本标记在去除首尾空白后按不区分大小写识别，跳过异动计算。得分相对提升至少 2%，或绝对变动达到 2 个百分点、2 指数点或 25 Elo，即记为得分异动。成本异动要求同口径的正成本下降至少 20%。

## `main` 与 `data`

`main` 保存应用代码、四类配置、测试、文档和工作流。研发 Worktree 从 `main` 基线开始，PR 向 `main` 提交。CI 使用只读仓库权限，运行锁定依赖下的 Ruff、pytest、配置校验，以及关键 Markdown 和 workflow YAML 检查。

`data` 是独立根提交的自动化归档分支，由 GitHub Actions 独占写入。后续归档工作流在 `main` 的代码上下文运行，显式检出 `data`，生成并校验完整批次后提交。对同一归档分支的写入使用并发组串行化，写权限限制在归档作业。看板及其他读取端按数据版本消费已发布的批次。 [Git 与 Worktree 工作流](GIT_WORKFLOW.md)

## M0–M6 模块接口

| 里程碑 | 从上游读取 | 向下游提供 |
| --- | --- | --- |
| M0 配置 | 一个领域的四个 UTF-8 文件。 | 当前可用的 `FrontierConfig`、校验与摘要 CLI、`collectors`、`pipeline` 和 `storage` 包入口。 |
| M1 榜单追踪 | `benchmarks` 信源与抓取结果。 | 带基准版本、模型、Harness、运行设置、得分、成本和证据的快照。同版本、同任务口径的快照可计算排名变化及帕累托前沿。 |
| M2 扩展目录 | `extensions` 信源与类型、类别分类。 | 带扩展类型、类别、发布者、上游版本、趋势与安全证据的记录，标明未审计或已复核状态。 |
| M3 工具雷达与归档 | `ecosystem` 信源、Sitemap、仓库观察清单及 M1/M2 快照。 | 去重的生态事件、运行清单、日更与周更归档及查询产物。来源失败时保留上次有效快照和失败状态。 |
| M4 看板 | 已归档的版本化快照及分类。 | 通过 GitHub Pages 按领域、日期、模块和分类筛选的读视图，并呈现时间与一手出处。 |
| M5 推送与工具库 | 简报候选、偏好与用户实测记录。 | 每日最多 10 条的简报、按简报标识去重的推送记录，以及以 `arsenal_statuses` 管理的本地工具实测条目。 |
| M6 Agent 接口 | 已归档情报与用户授权的工具库读视图。 | 本地 MCP 查询和 `ai-radar` Skill，按领域、类型和日期返回结构化数据及来源。 |

## M4 情报看板与 Pages

`dashboard/` 使用 Vite、严格 TypeScript、原生 CSS 和 SVG，基址为 `./`，静态资源与数据均从站点自身目录加载。浏览器先重验证清单，再并发读取选定领域的四个模块。各模块检查契约版本、不可变路径、领域、快照 ID 和时点。模块失败时其余数据继续显示。浏览器缓存覆盖已校验的快照，应用打开后遇到网络故障时可继续读取缓存，并显示原生成时间、缓存及过期状态。 [数据契约](DASHBOARD_DATA_CONTRACT.md) · [界面规范](UI_DESIGN_SPEC.md)

发布方以 `config/taxonomy.yaml` 的 ID 和名称为准。更新分类时同步 `dashboard/src/taxonomy.ts`，并在清单声明对应领域的 `taxonomy_version`。新增的分类 ID 在旧站点仍可浏览。简报读取快照中的五维权重和算法版本，汇编方从 `config/preferences.md` 取值。

`dashboard/public/data/` 自带 `publication: "bootstrap"` 的 v1 清单和只读快照。榜单记录取自 Artificial Analysis、LiveBench 与 FrontierHarness Eval 的公开结果。固定模型评测采用发布方的有效尝试与按任务平均报价口径。扩展与工具保留公开目录及官方发行证据。初始化简报评分由人工策展，缺少同口径基线时省略异动和七日增量。页面持续标记内置初始快照。

每次 Pages 构建锁定一个 `main` 代码提交和一个 `data` 提交。 `npm run stage-data -- ../published-data` 在构建区验证根清单、每个快照和字节一致的 `latest.json` 别名，仅复制这些数据及有效归档引用。若归档分支没有清单，保留并再次验证内置快照。发布清单已存在但数据无效时，作业失败，保留线上版本。

历史发现索引 `data/archive-index.json` 由站点构建生成，形如 `{"schema_version":1,"domains":{"ai":["2026-11-28"]}}`。归档源仍按契约使用 `archives/{domain}/{snapshot_date}/manifest.json`。面板按需加载最近 30 个归档日期，以同一对象及口径连线，缺测或口径变化保留间隔。

Pages workflow 可在 `main` 手动触发。推送到 `main` 的看板或 Pages workflow 改动会触发构建。`data` 是只存放归档的孤儿分支。M3 成功推送快照后，通过 `repository_dispatch` 发送 `frontier-pulse-data-published` 事件，由默认分支的 Pages workflow 读取新提交。发起事件的归档作业使用仓库内容写入权限。Pages 部署权限只授予部署 Job。初次部署前由仓库管理员启用 GitHub Actions 发布来源，并按仓库访问策略确认静态快照允许发布。 [GitHub Actions 触发规则](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#repository_dispatch)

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

扩展采集器读取公共目录元数据。简报以发布者、固定版本、权限和传输范围为审计依据，发现信号经人工复核后可进入个人工具库。配置和归档保留公开地址及来源标识，凭据由运行环境提供。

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

## M3 采集与发布

`collect-pulse` 以同一 UTC 批次采集 M1 榜单、M2 扩展和 M3 生态及观察清单。`ecosystem collect` 支持独立采集，`ecosystem report` 从 SQLite 重建生态报告。Sitemap 展开同站索引和 gzip 分片，按页面路径筛选，保存完整基线。首次仅报告最近的五个匹配页面，后续报告新增 URL 和已变化的 `lastmod`。索引部分失败时保留上次完整基线。观察仓按配置读取公开 Releases 或默认分支最新提交。

社区信源产生 `discovery`。生态流水线按规范 URL、仓库或工具标识及标题 64-bit SimHash 合并证据。`--simhash-distance` 控制报告和发布的汉明距离阈值。生态分类由领域 taxonomy 动态读取，无法归类的记录进入 `uncategorized`。热点帖和新锐仓默认等待十二小时，再检查热度或星标增速以及可追溯的一手证据。`ecosystem collect --rescan-hours` 可调整等待时间。来源失败独立记录，后续批次继续处理其他信号。

`digest build` 和 `publish` 使用相同的简报构建器。评分权重和条目上限来自 `preferences.md`。`analysis_mode` 记录实际运行模式。精选和三类异动须有一手证据，异动进一步要求相同的评测口径或同源七天计数。七天增量要求两次真实观测时点恰好相距七天。若调度抖动导致缺少对应时点，该组留空。

`publish` 将 SQLite 的现有数据适配为 schema v1。M1 口径或上游实体版本无法核实的记录保留在 M1 报告中，统一榜单标记 `partial`。M2 的目录扫描信号进入复核状态，无法验证精确版本的安装命令为空。日更批次沿用未到期的周更结果，模块全失败时复用上个清单的原快照标识、时间和过期阈值。零结果的有效观测仍可生成快照，首次无可用数据时模块标记 `unavailable`。 [看板数据契约](DASHBOARD_DATA_CONTRACT.md)

公开说明和摘要中的邮箱会在采集、导出和归档历史 SQLite 时替换为 `[redacted-email]`。发布门禁检查 JSON、Markdown 和 SQLite 中是否残留明文邮箱，并校验公开 HTTPS、敏感字段、清单引用、领域时间和模块语义。`validate-publish` 验证已写入的归档。每个最新别名与其不可变文件逐字节一致。相同 SQLite 状态与领域配置可在不同 Python 哈希种子下离线重建相同批次。生态分类逐字段匹配关键词。默认领域使用根模块目录，其他领域写入 `domains/{domain}/`。

## M3.5 Jev 决策降本

`DecisionBackend` 接受领域元数据和结构化题目。TypeSafe 和 OpenRouter 都使用 `POST /v1/systemone`，OpenRouter 基址为 `https://openrouter.ai/api`。题型包括二元概率 `Noul`、带置信度的枚举 `Choice` 和带置信度的有序刻度 `Score`。模型回答须与题目 ID、类型、选项和分值范围相符。429、529 和瞬态网络错误最多退避重试两次，401 或 422 直接降级。启用方式和模型环境变量见 README。 [TypeSafe 协议](https://docs.typesafe.ai/api/system-one) · [OpenRouter 接入](https://openrouter.ai/docs/guides/community/typesafe-sdk)

M2 先应用词表，再按既有去重逻辑合并同一扩展的多目录观测。只有整组词表未命中才按 taxonomy 请求 Jev。默认 AI 领域含八个赛道，加一个弃权选项。置信度至少 0.65 且选择有效赛道时采用，否则保留 `uncategorized`。`collect-extensions` 和 `collect-pulse` 的 `--jev-max-items` 限制每轮新推理，缓存命中与规则命中均不占预算。

M3 初筛只读取有一手证据的生态候选。每条合并询问相关性、领域赛道、信息增量、重要性和提示词注入风险。规则门禁先拦截明显的注入指令，Jev 风险达到 0.60 时剔除条目，相关性低于 0.55 时不入选。信息增量和重要性的 0–4 档分别换算为前沿性和实用性。用 `--llm` 时，相关性至少 0.70 且两项换算分均值至少 65 的候选可进入强模型，每批最多 36 条。Jev 失败的候选保留规则分且不发送给强模型。简报记录 `rules_only`、`jev_stage1` 或 `jev_plus_llm` 及初筛计数。仅配置 LLM 时继续支持原有 `llm_two_stage`。

`decision_cache` 将规范化状态、题目、模型和 rubric 版本组成 JSON 数组，按键排序后计算 SHA-256。每行只保存摘要值、校验过的题型结果、模型、版本、输入 token 和估算美元费用。用于推理的描述先脱敏，表内无原始描述。默认每百万输入 token 估算 0.042 美元，输出 0 美元，本地可设置 `JEV_INPUT_USD_PER_MILLION` 和 `JEV_OUTPUT_USD_PER_MILLION`。同批次初筛与强模型产出的原始分另存于既有 `digest_evaluations`，仅改权重和条目上限时直接用原始分重排，两个阶段均零调用。SQLite 归档核对缓存列与题型，再用 `VACUUM INTO` 生成紧凑文件并复检邮箱残留。老库按需创建缓存表。

`eval-decision` 只读本地 M2/M3 SQLite，从每源最近一次成功或部分成功的观测中读取记录，抽样时尽量平衡扩展与有一手证据的生态事件。默认抽 100 条，种子为 42。语料不足时按实际数量评估。三种方法使用相同的公开元数据和领域 taxonomy，赛道覆盖率按已归类条目计算。生态样本包含人工注入标签时，报告同时给出混淆矩阵。冷跑计时包括决策处理，热跑只查临时 SQLite。采集与共用语料准备时间不计入。费用基于返回的 token 与配置单价，mock 的 token 和分类均为模拟值。回放保留原运行类型。

离线语料可使用 `--fixture`。JSON 顶层含 `source`、`provenance`（`recorded` 或 `synthetic`）和 `samples`。样本包含 `id`、`kind`（`extension` 或 `ecosystem`）、`title`，可提供 `summary`，生态样本可额外提供布尔值 `injection_label`。使用 `--live-jev` 和 `--live-llm` 才会发送真实 API 请求。可用 `--llm-input-usd-per-million` 与 `--llm-output-usd-per-million` 设置 LLM 估算单价。真实运行生成的 JSON 可直接用作对应模型的回放输入。

## `main` 与 `data`

`main` 保存应用代码、四类配置、测试、文档和工作流。研发 Worktree 从 `main` 基线开始，PR 向 `main` 提交。CI 使用只读仓库权限，运行锁定依赖下的 Ruff、pytest、配置校验，以及关键 Markdown 和 workflow YAML 检查。

`data` 是独立根提交的自动化归档分支，由 GitHub Actions 独占写入。Daily Pulse 与 Weekly Pulse 共享并发组和作业定义。`collect_and_stage` 使用 `contents: read` 检出 `main` 的触发版本和 `data` 的基线，收集、校验并暂存有改动的快照及 SQLite。`publish_data` 使用 `contents: write` 下载产物，核对 `data` 基线及契约，再将快照和 `state/frontier-pulse.sqlite3` 原子提交。状态文件保留近十天观测及每源最近尝试和有效基线。手动 `dry_run` 仅运行只读作业。 [Git 与 Worktree 工作流](GIT_WORKFLOW.md)

推送新提交后，发布作业使用可选 Secret `PAGES_DISPATCH_TOKEN` 调用 GitHub REST API，发送 `frontier-pulse-data-published` 事件。请求元数据包括采集频率、数据提交 SHA 和默认领域简报的快照 ID。待发布内容无变化时，流程在只读作业结束。未配置 Token 时，Pages 仍可通过手动 `workflow_dispatch` 刷新。看板及其他读端从固定数据提交读取公开快照。 [GitHub Dispatch API](https://docs.github.com/en/rest/repos/repos#create-a-repository-dispatch-event)

## M0–M6 模块接口

| 里程碑 | 从上游读取 | 向下游提供 |
| --- | --- | --- |
| M0 配置 | 一个领域的四个 UTF-8 文件。 | 当前可用的 `FrontierConfig`、校验与摘要 CLI、`collectors`、`pipeline` 和 `storage` 包入口。 |
| M1 榜单追踪 | `benchmarks` 信源与抓取结果。 | 带基准版本、模型、Harness、运行设置、得分、成本和证据的快照。同版本、同任务口径的快照可计算排名变化及帕累托前沿。 |
| M2 扩展目录 | `extensions` 信源与类型、类别分类。 | 带扩展类型、类别、发布者、上游版本、趋势与安全证据的记录，标明未审计或已复核状态。 |
| M3 工具雷达与归档 | `ecosystem` 信源、Sitemap、仓库观察清单及 M1/M2 快照。 | 去重的生态事件、运行清单、日更与周更归档及查询产物。来源失败时保留上次有效快照和失败状态。 |
| M3.5 决策降本 | 领域 taxonomy、公网上游元数据与一手证据。 | Jev 的缓存化初筛、注入拦截、扩展补分类及可复现评估。 |
| M4 看板 | 已归档的版本化快照及分类。 | 通过 GitHub Pages 按领域、日期、模块和分类筛选的读视图，并呈现时间与一手出处。 |
| M5 推送与工具库 | 已发布的清单及简报、用户实测记录。 | 按渠道、领域、快照去重的简报推送和以 `arsenal_statuses` 管理的本地实测卡。 |
| M6 Agent 接口 | 已归档情报与用户授权的工具库读视图。 | 本地 MCP 查询和 `ai-radar` Skill，按领域、类型和关键词检索，返回快照时点及证据。 |

## M4 情报看板与 Pages

`dashboard/` 使用 Vite、严格 TypeScript、原生 CSS 和 SVG，基址为 `./`，静态资源与数据均从站点自身目录加载。浏览器先重验证清单，再并发读取选定领域的四个模块。各模块检查契约版本、不可变路径、领域、快照 ID 和时点。模块失败时其余数据继续显示。浏览器缓存覆盖已校验的快照，应用打开后遇到网络故障时可继续读取缓存，并显示原生成时间、缓存及过期状态。 [数据契约](DASHBOARD_DATA_CONTRACT.md) · [界面规范](UI_DESIGN_SPEC.md)

发布方以 `config/taxonomy.yaml` 的 ID 和名称为准。更新分类时同步 `dashboard/src/taxonomy.ts`，并在清单声明对应领域的 `taxonomy_version`。新增的分类 ID 在旧站点仍可浏览。简报读取快照中的五维权重和算法版本，汇编方从 `config/preferences.md` 取值。

`dashboard/public/data/` 自带 `publication: "bootstrap"` 的 v1 清单和只读快照。榜单记录取自 Artificial Analysis、LiveBench 与 FrontierHarness Eval 的公开结果。固定模型评测采用发布方的有效尝试与按任务平均报价口径。扩展与工具保留公开目录及官方发行证据。初始化简报评分由人工策展，缺少同口径基线时省略异动和七日增量。页面持续标记内置初始快照。

每次 Pages 构建锁定一个 `main` 代码提交和一个 `data` 提交。 `npm run stage-data -- ../published-data` 在构建区验证根清单、每个快照和字节一致的 `latest.json` 别名，仅复制这些数据及有效归档引用。若归档分支没有清单，保留并再次验证内置快照。发布清单已存在但数据无效时，作业失败，保留线上版本。

历史发现索引 `data/archive-index.json` 由站点构建生成，形如 `{"schema_version":1,"domains":{"ai":["2026-11-28"]}}`。归档源仍按契约使用 `archives/{domain}/{snapshot_date}/manifest.json`。面板按需加载最近 30 个归档日期，以同一对象及口径连线，缺测或口径变化保留间隔。

Pages workflow 可在 `main` 手动触发。推送到 `main` 的看板或 Pages workflow 改动会触发构建。`data` 是只存放归档的孤儿分支。配置 `PAGES_DISPATCH_TOKEN` 后，M3 成功推送快照会发送 `frontier-pulse-data-published` 事件，由默认分支的 Pages workflow 读取数据快照。Pages 部署权限只授予部署 Job。初次部署前由仓库管理员启用 GitHub Actions 发布来源，并按仓库访问策略确认静态快照允许发布。 [GitHub Actions 触发规则](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#repository_dispatch)

## M5 推送与个人实测卡

推送端检查已发布的领域、快照 ID、日期及生成时间，沿用发布验证对简报条数、权重、异动与一手证据的约束。消息包含简报日期、关键异动、至多十条精选、每条的一手证据及清单中的信源健康计数。飞书富文本支持 HMAC-SHA256 签名。企业微信 Markdown 和 Telegram HTML 按通道上限分段，链接与标记保持完整。Heptabase 写入带 YAML frontmatter 的 Markdown，显式请求 CLI 模式时创建本地卡片。 [飞书自定义机器人](https://open.feishu.cn/document/client-docs/bot-v3/add-custom-bot) · [企业微信群机器人](https://developer.work.weixin.qq.com/document/path/91770) · [Telegram Bot API](https://core.telegram.org/bots/api#sendmessage)

凭据由进程环境注入。HTTP 发送使用 HTTPS、禁用重定向，在日志记录生成时清除 `httpx` 和 `httpcore` 的传输细节。HTTP 失败只显示状态码或固定错误摘要。台账保存渠道、领域、快照 ID、已确认分段与脱敏布局摘要。普通重试从上次确认的位置继续，SQLite 保证同一台账中的并发发送串行确认。若上游接收成功但确认丢失，重试可能重复当时正在发送的一段。

Daily Pulse 的 `notify_digest` 在 `collect_and_stage` 和 `publish_data` 之后运行，要求成功推送的提交 SHA、新简报产物且 `dry_run` 关闭。Weekly Pulse 通过复用 Daily Pulse 运行同一尾部。采集作业先校验数据，再为通知单独暂存公开清单与默认领域简报，以及从同一代码提交构建的 wheel 和锁定依赖清单。通知作业使用 `permissions: {}`，从当前运行下载该产物，按提交绑定的依赖哈希安装。缺少目的地时跳过下载和发送。仅通知发送步骤读取渠道凭据，自动重跑使用独立的临时台账。 [复用工作流](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows) · [下载当前运行产物](https://github.com/actions/download-artifact)

实测卡以领域和工具 ID 定位本地 Markdown。卡片保留个人结论、来源、版本、优缺点和笔记。看板桥接按 `localStorage` 原生键值导出状态，导入仅以较新的有效状态覆盖已有的状态和时间。`publish` 只组装显式契约中的公开路径，`apply-staged-publication` 拒绝清单外文件，SQLite 归档验证固定的公共采集表。卡片和投递台账各自写入 `.frontier-pulse/` 的独立本地路径。 [实测卡规范](../knowledge/arsenal/README.md)

## M6 本地 MCP 与 ai-radar

`mcp serve` 使用 stdio JSON-RPC 暴露五个查询工具和五个固定资源。每次公开查询先读清单，再独立读取领域下所需的不可变模块路径。读端校验路径、v1 版本与快照身份并保留发布状态及原始时点。模块加载失败时返回结构化错误，其余模块可继续查询。资源 URI 使用默认领域。

榜单的排名、帕累托前沿、甜点和最低成本在各自 `cohort_id` 内计算。跨榜结果仅来自已发布的百分位合成定义，保留组件、样本数和覆盖情况。扩展查询和资源应用相同的安装字段过滤。个人卡片默认优先从 M5 写入的 `.frontier-pulse/arsenal` 读取，可显式配置本地目录。服务仅通过 stdio 返回查询结果。 [数据契约](DASHBOARD_DATA_CONTRACT.md) · [接入与验证](MCP_AND_SKILL_GUIDE.md)

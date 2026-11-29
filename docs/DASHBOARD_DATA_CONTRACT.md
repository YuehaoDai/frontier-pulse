# Frontier Pulse 看板快照数据契约

M4.1 接口草案 · `schema_version: 1` · [架构](ARCHITECTURE.md) · [看板设计](UI_DESIGN_SPEC.md)

M1 和 M2 提供归一化榜单与扩展记录，M3 组装模块快照、简报与运行清单，M4.2 从静态站点只读消费。本文的结构是发布接口。采集器内部模型可以通过导出适配器映射到该接口。

## 路径与发布

下表路径相对于 `data` 分支根目录，也是打包后相对于站点数据根目录的路径。

| 路径 | 内容 |
| --- | --- |
| `manifest.json` | 支持的领域、各领域的最新模块、信源健康与刷新期限 |
| `benchmarks/latest.json` | 默认领域的榜单快照 |
| `extensions/latest.json` | 默认领域的扩展观察 |
| `ecosystem/latest.json` | 默认领域的工具和发布事件 |
| `digest/latest.json` | 默认领域的精选简报和关键异动 |
| `pipeline.json` | 默认领域对应简报批次的 Jev 与 Stage 2 遥测 |
| `domains/{domain}/{module}/latest.json` | 非默认领域的模块入口 |
| `snapshots/{domain}/{snapshot_date}/{snapshot_id}/{module}.json` | 由清单引用的不可变模块快照 |
| `archives/{domain}/{snapshot_date}/manifest.json` | 该领域当日发布清单，引用不可变模块快照 |

1. M3 从 [GitHub Actions 管理的 data 分支](GIT_WORKFLOW.md) 发布。每批先写完整快照和别名并验证引用，再在同一次提交更新清单。已有不可变路径的字节一经发布即固定。相同内容的重试可复用标识，更新内容使用新标识。
2. M4.2 打包时从一个固定 `data` 提交读取资料，随站点导出到同源数据目录，例如项目子路径下的 `./data/`。私有仓库凭据仅供构建读取。站点的访问范围由仓库部署设置决定，公开部署时只复制获准公开的快照。
3. 读端先以重新验证缓存的方式读取 `manifest.json`，再按当前领域各 `modules.*.path` 独立读取并校验。文件的 `domain`、`snapshot_id` 和 `generated_at` 必须与对应描述符匹配。`latest.json` 是给其他静态读取端的别名，其字节与清单引用一致。回退到旧快照时仍指向旧不可变路径。
4. 同源基址从应用配置解析，所有清单路径必须是受限的相对路径。重试先更新清单再取文件。缓存中已完整验证的旧模块可离线使用，界面标注真实时间和缓存状态。切换领域或收到新清单时取消或忽略旧请求，避免晚到的响应覆盖当前视图。

每次发布更新该领域当天的归档清单。同一天重新发布时清单可更新，已发布的模块快照保持原字节。归档沿用 `Manifest` v1，`default_domain` 等于路径中的 `domain`，`domains` 仅含该领域，`generated_at` 按清单时区换算后等于路径中的 `snapshot_date`。模块回退时保留实际快照日期，读取历史以 `modules.*.path` 为准。

发布时从已有不可变快照补齐缺失的往期清单。每个日期依次比较有效精选条目数、研判模式优先级和生成时点，选择有效简报批次。缺失模块可沿用同日更早批次或更早日期的有效快照，并标为 `stale`。无有效精选的历史日期跳过。补齐清单以选中简报的生成时点为准，信源覆盖所引用模块的来源 ID 和证据；无法恢复的信源运行状态标为缺失或不完整。仪表盘打包时校验各归档清单及引用，并生成按领域列出日期的 `archive-index.json`。

## 通用字段与版本

- JSON 使用 UTF-8、`snake_case` 与标准 JSON 数值。下列 TypeScript 类型声明约束 JSON，字段均必有，`?` 表示允许省略，`| null` 表示确实未知或不适用。列表无结果用 `[]`，未知数值用 `null`，零保留为零。实体列表通过相应 ID 去重，证据按来源 ID、地址与外部 ID 的组合去重。
- `Id` 是在对应领域和实体类型内稳定的非空字符串，使用 ASCII 字母、数字、`_`、`-`、`.`，起始字符为字母或数字。领域 ID 沿用配置的 `^[a-z][a-z0-9_]*$`。相同实体 ID 跨快照复用，改标题或排名不改变 ID。归一化版本 ID 对应实际上游版本，显示名保持上游拼写。
- `UtcTime` 为 RFC 3339 UTC 时间，包含秒和 `Z`，可含小数秒。`DateKey` 为 `YYYY-MM-DD`，按领域 IANA 时区计算。首次发布的 AI 领域使用 `Asia/Shanghai`。`generated_at` 表示原数据生成时点，`observed_at` 表示采集证据时点，`published_at` 表示上游发布时点。
- `schema_version` 是整数主版本。向 v1 添加可选字段允许同版发布并由老读端忽略。改变类型、删除必填字段、改变既有枚举语义或加入旧读端无法处理的必需枚举值时升主版本。清单主版本不支持时显示版本错误，单个模块不支持时仅降级该模块。各算法的版本独立，有变更时与快照一起保存。
- `taxonomy_version` 对应 [分类配置](../config/taxonomy.yaml) 的整数版本。前端随站点打包各领域分类字典。新增分类可由同版读端显示为「未识别分类」并保留记录。更换分类含义或删除 ID 时更新分类版本并提供映射。
- `HttpsUrl` 是可分享的公开 HTTPS 地址。必须剔除 URL 中的凭据、私有配对链接、敏感查询及运行诊断。标题、摘要、命令和证据说明按纯文本处理；缺失或无效 URL 时省略链接。每条记录以 `Evidence` 追溯来源，至少一条。`discovery` 证据只能支撑发现；进入精选及正式告警的事实需有 `primary` 证据覆盖。

```ts
type Id = string
type HttpsUrl = string
type UtcTime = string
type DateKey = string
type Module = "benchmarks" | "extensions" | "ecosystem" | "digest"
type Evidence = {
  source_id: Id                      // sources.yaml 或 watchlist.yaml 的 ID
  source_url: HttpsUrl                // 可查到此条证据的页面，优先固定版本或提交
  observed_at: UtcTime
  published_at: UtcTime | null
  external_id: string | null          // 来源提供的记录标识
  kind: "primary" | "discovery"
}
type Snapshot = {
  schema_version: 1
  domain: Id
  snapshot_id: Id                     // 同批次模块共享生成 ID，回退模块保留原 ID
  snapshot_date: DateKey              // 按领域时区从此文件 generated_at 得到
  generated_at: UtcTime
}
```

来源 ID 按 [信源配置](../config/sources.yaml) 与 [观察清单](../config/watchlist.yaml) 定义。新信源先登记再贯通发布。样本原型直接嵌入样本数据并明确标注；生产数据根目录只发布通过验证的归档快照。

## `manifest.json`

```ts
type Manifest = {
  schema_version: 1
  generated_at: UtcTime              // 清单发布批次时点
  default_domain: Id                 // 必须存在于 domains
  domains: DomainEntry[]
}
type DomainEntry = {
  domain: Id
  label: string                       // Domain Switcher 的文字，如 AI
  timezone: string
  taxonomy_version: number          // 正整数
  source_health: SourceHealth[]
  modules: Record<Module, ModuleFile>
  pipeline_telemetry?: PipelineTelemetry
  pipeline_path?: string | null       // 同一简报目录下的不可变 pipeline.json
}
type SourceHealth = {
  source_id: Id
  label: string
  source_url: HttpsUrl
  cadence: "daily" | "weekly"
  status: "ok" | "degraded" | "failed" | "not_run"
  attempted_at: UtcTime | null       // 最近一次实际尝试
  last_success_at: UtcTime | null    // 最近一次完整成功
  next_due_at: UtcTime | null        // 调度已知时填写
  issue: Issue | null
}
type Issue = {
  code: "upstream_unavailable" | "rate_limited" | "parse_error" |
        "incomplete" | "no_snapshot" | "other"
  message: string                     // 已脱敏、可供界面直接展示
}
type ModuleFile = {
  status: "fresh" | "partial" | "stale" | "unavailable"
  path: string | null                // 不可变快照相对路径
  snapshot_id: Id | null
  generated_at: UtcTime | null
  stale_after: UtcTime | null        // 旧快照沿用原过期时点
  source_ids: Id[]                    // 本批次该模块依赖的信源，引用 source_health
  issue: Issue | null
}
```

| 状态 | 发布约束 | 读端表现 |
| --- | --- | --- |
| `fresh` | 本批发布有效结果，完整性符合模块政策，`issue: null`。 | 当前快照，包含零条的有效结果。 |
| `partial` | 本批发布有效结果，至少一项依赖未成功或口径未完整覆盖，必填 `issue`。 | 标记部分信源未更新，保留可用结果和时间。 |
| `stale` | 发布方选择沿用最后有效快照，保持原路径、生成时间和过期时点，必填 `issue`。 | 显示「沿用上次快照」和实际日期。 |
| `unavailable` | 当前无可用快照，`path`、`snapshot_id`、`generated_at`、`stale_after` 均为 `null`，填 `issue`。 | 只在该模块给出暂不可用提示与重试。 |

前三种状态的四个可空时点和指针字段必有值。按模块预定刷新周期和允许延迟生成 `stale_after`，不得早于 `generated_at`。即使清单仍为 `fresh` 或 `partial`，浏览器当前时点达到过期阈值也显示已过期。发布失败导致清单未更新时仍适用该判断。信源 `degraded` 表示最近一次返回部分可用，`failed` 表示无可用结果，两者须附 `issue`。未到期的周更源保留最近结果；`not_run` 只用于从未尝试，尝试与成功时间为 `null`。

`pipeline_telemetry` 记录本领域对应发布批次的实际观测。各计数组可以独立省略。

简报决策通道以该批 `digest` 自带的模式、模型和计数为准。`pipeline_path` 指向按同一份简报生成的 `pipeline.json`。其他领域的别名为 `domains/{domain}/pipeline.json`。这份文件随简报回退，并保留当时的生成时间。

```ts
type PipelineTelemetry = {
  observed_at: UtcTime
  observations?: { total: number; deduplicated: number }
  decisions?: {
    rules: number
    system_one: number
    stage_two: number
    system_one_status?: "ready" | "fallback" | "not_run"
  }
  rejections?: { prompt: number; non_https: number; command_injection: number }
}
```

观测时点等于或早于清单生成时点。计数使用非负安全整数，去重后观测数小于或等于总观测数。三项决策计数使用互斥的最终路由，三项拦截计数按各自原因登记。观测总数或决策总数为零时，相应比率显示为空。缺少采集观测时，前端展示已加载快照主体记录的证据引用收敛。缺少决策或拦截计数时，相应遥测显示「未上报」。

例如，`modules.benchmarks` 可引用上次成功的榜单快照：

```json
{
  "status": "stale",
  "path": "snapshots/ai/2026-11-27/20261127T002000Z/benchmarks.json",
  "snapshot_id": "20261127T002000Z",
  "generated_at": "2026-11-27T00:20:00Z",
  "stale_after": "2026-11-28T02:20:00Z",
  "source_ids": ["cognition_frontiercode"],
  "issue": { "code": "upstream_unavailable", "message": "上游评测入口暂时不可用" }
}
```

## `benchmarks/latest.json`

```ts
type BenchmarksFile = Snapshot & {
  cohorts: Cohort[]
  composites: Composite[]
  coverage?: { status: "complete" | "incomplete"; mapped_source_ids: Id[]; unmapped_source_ids: Id[] }
}
type Layer = "model" | "model_harness" | "harness"
type VersionedEntity = { id: Id; name: string; version: string }
type Cohort = {
  id: Id
  layer: Layer
  benchmark: VersionedEntity
  label?: string
  description?: string
  metric_label?: string
  category?: string
  task_set: { id: Id; version: string; task_count: number | null }
  protocol: {
    evaluator_version: string
    environment_id: Id
    settings_id: Id
    budget_id: Id
    description: string
  }
  fixed_model: VersionedEntity | null
  fixed_harness: VersionedEntity | null
  evaluation_models?: string | null  // 发布方声明的汇总模型集合
  metric: {
    id: Id
    label: string
    unit: "percentage_points" | "points" | "seconds"
    better: "higher" | "lower"
    scale_min: number | null
    scale_max: number | null
  }
  cost_basis: {
    unit: "usd_per_task" | "usd_per_trial" | "usd_per_rollout" | "usd_per_pass" | "usd_per_1m_tokens"
    scope: string                     // 纳入的开销、汇总方法
    metering_id: Id                    // 计量口径 ID
    pricing_at: UtcTime | null
    input_token_share: number | null   // 每百万 token 计价时必填，[0,1]
  } | null
  runs: BenchmarkRun[]
}
type BenchmarkRun = {
  subject_id: Id                     // 层内实体版本或组合版本的稳定标识
  model: VersionedEntity | null
  harness: VersionedEntity | null
  display_name?: string
  effort?: string | null
  variant?: string | null
  evaluation_set?: string | null
  rank: number | null                // 正整数；并列允许相同名次
  score: number | null
  cost: number | null                // 非负；cost_basis 缺失时必须为空
  started_tasks: number | null       // 非负整数
  runtime_seconds: number | null     // 非负，统计口径由 protocol 描述
  evidence: Evidence[]
}
type Composite = {
  id: Id
  label: string
  layer: Layer
  method: "weighted_midrank_v1"
  components: { cohort_id: Id; weight_pct: number }[]
}
```

- 一个发布版本对应一个 cohort，年鉴按子基准单独组榜。任务集、环境、计分或计价口径改变时换 ID。运行级的 `effort`、`variant` 和已知组件保留在其行内。`task_count` 未公布时可为空。`coverage` 描述参与投影的来源，采集缺失仍由清单信源状态记录。
- `model` 层的运行包含模型，可记录统一的 `fixed_harness`。组合层每条运行包含模型和 Harness。`harness` 层通常填写 `fixed_model`。FrontierHarness Eval 与 Arena 发布汇总口径，保留已公布的 `evaluation_models`，固定单模型和未公布的信息为空。
- `subject_id` 在比较层内唯一，重跑同一实体与口径后保留 ID。原榜提供可验证排名时保留原排名；否则填 `null`，UI 可按得分方向排序并标注计算排序。百分数单位约定 `62.4` 显示为 `62.4%`，其他单位按原值显示。已知的边界校验所有非空得分。
- 图只绘制同 cohort 的有限得分和成本，空字段的运行留在表中。根据 `metric.better` 判断能力优劣。点 A 的成本不高、能力不低且一项严格占优时支配 B。浮点比较使用原始归档数值，舍入只用于显示。相同权衡的运行在支配关系上相同，界面可合并坐标并列出记录。
- 合成至少选两个不同组件榜，所有权重为正且合计 100%。每个组件引用文件内同层 cohort，`harness` 层组件还需同一固定模型及推理配置。组件集合与权重变化时更新 `id`。使用同一 `subject_id` 联结成员，记录覆盖数、组件版本和样本数。组件按有效得分方向计算并列中位秩 `r`。若有效样本数 `N ≥ 2`，百分位为 `100 × (N − r) / (N − 1)`。并列记录占用相邻位置并共享其平均名次。合成值为 `sum(百分位 × weight_pct / 100)`。缺席任一组件、得分未知或组件不足两项有效成绩时，合成值为空。
- 历史通过归档清单按快照日期取相同 cohort 和 subject。每个口径单独绘制，保留缺测日期。新版本从新 cohort 开始。

## `extensions/latest.json`

```ts
type ExtensionsFile = Snapshot & {
  extensions: Extension[]
  ranking_groups: ExtensionRanking[]
}
type Extension = {
  id: Id
  name: string
  type: "skill" | "mcp" | "plugin" | "cli"
  category_ids: Id[]                  // 至少一项，取 extension_categories
  publisher: string | null
  version: string | null
  summary: string
  upstream_url: HttpsUrl | null
  evidence: Evidence[]
  security: SecurityReview
  has_verified_metric?: boolean
  popularity_score?: number
  popularity_metric?: { kind: "installs" | "stars" | "trending" | "rank"; value: number; source_id: Id } | null
  install: {
    command: string                  // 非空单行纯文本
    version: string
    upstream_url: HttpsUrl
    verified_at: UtcTime
  } | null
}
type SecurityReview = {
  status: "reviewed" | "needs_review" | "unreviewed" | "blocked"
  summary: string
  reviewed_at: UtcTime | null
  reviewed_version: string | null
  permissions: string[] | null
  data_access: string[] | null
  network_targets: string[] | null
  evidence: Evidence[]
}
type ExtensionRanking = {
  id: Id
  kind: "rising" | "established"
  label: string
  source_id: Id
  metric: "installs" | "stars" | "downloads"
  scope: string                      // 同源、同指标和统计对象
  observed_at: UtcTime
  window_start: UtcTime | null
  entries: { extension_id: Id; value: number; rank: number }[]
  evidence: Evidence[]
}
```

分类和形态按 [taxonomy](../config/taxonomy.yaml) 解释。七天黑马组必须填 `window_start`，与 `observed_at` 相距七个 UTC 日，值为两次同口径非负计数之差，允许负值，不能用缺失基线补零。存量组 `window_start: null`，值为该时点的累计计数，非负。值与名次都是整数，名次为正、值同分可并列，按值降序。同一榜型可包含多个统计组，前端分组显示，未上榜候选保留可搜索的记录。

默认热门视图先展示带来源指标的扩展。排序分取 `log10(1 + 计数)` 或 `1 / 官方名次` 的最大值。`popularity_metric` 保留实际安装量、星标、近期安装量或排行位次，来源须在条目证据中出现。

复核时间、范围和复核版本已知时填写。权限、数据流或网络目标未知填 `null`，经核对没有用到时填 `[]`。已复核必须填复核时间、精确版本、三组范围与证据。已阻止需有可指向规则或风险的证据。任何安装命令必须来自已查证的上游分发路径并锁定有效版本，`install.version` 须与条目版本一致。只有已复核或待复核且存在有效安装信息时可复制。未审计或已阻止时 `install` 必须为 `null`。页面不执行命令。

## `ecosystem/latest.json`

```ts
type EcosystemFile = Snapshot & { tools: Tool[]; events: ToolEvent[] }
type Tool = {
  id: Id
  name: string
  category_id: Id                    // 取 ecosystem_categories
  summary: string
  upstream_url: HttpsUrl
  evidence: Evidence[]
  relations: ToolRelation[]
}
type ToolRelation = {
  type: "alternative_to" | "integrates_with" | "related_to"
  target_tool_id: Id                 // 引用同快照 tools.id
  criterion: string                  // 比较维度，例如浏览器操控和接管
  summary: string
  evidence: Evidence[]
}
type ToolEvent = {
  id: Id
  tool_id: Id
  category_id?: Id | null             // 独立于工具类别的事件主题
  kind: "release" | "capability" | "compatibility" | "security"
  version: string | null
  title: string
  summary: string
  evidence: Evidence[]
}
```

把关系当作带条件的证据展示。`alternative_to` 表示在指定使用场景可比较，可由前端双向索引。`integrates_with` 保留方向。发布事件锚定原始版本或能力变动。工具的「待试 / 已试 / 主力 / 淘汰」来自本地条目，不进入共享 JSON。M5 本地记录最小字段为 `domain`、`tool_id`、`status`、`updated_at`，状态枚举使用分类配置的 `arsenal_statuses`。

## `digest/latest.json`

```ts
type DigestFile = Snapshot & {
  digest_id: Id
  scoring_version: Id
  analysis_mode?: string | null
  model?: string | null               // Jev 决策模型
  llm_model?: string | null           // 实际调用 Stage 2 的模型
  decision_stats?: {
    evaluated: number; fallback: number; irrelevant: number; injection_blocked: number;
    stage2_candidates: number; stage2_evaluated?: number | null;
  } | null
  executive_summary?: string | null
  daily_limit: number                // 配置值，整数 1–10
  weights_pct: Dimensions
  items: DigestItem[]
  alerts: DigestAlert[]
}
type Dimensions = {
  novelty: number
  utility: number
  authority: number
  value: number
  safety: number
}
type DigestItem = {
  id: Id
  rank: number
  module: "benchmarks" | "extensions" | "ecosystem"
  title: string
  summary: string
  title_zh?: string | null
  summary_zh?: string | null
  why_it_matters?: string | null
  category_id?: Id | null
  scores: Dimensions
  score: number
  related: {
    snapshot_id: Id
    record_id: Id                   // subject_id、extension.id 或 ToolEvent.id
    cohort_id: Id | null            // 榜单引用必须存在
  } | null
  evidence: Evidence[]
  evolution?: DigestEvolution | null
}
type DigestEvolution = {
  subject_key: Id                    // 跨批次稳定的产品、项目、基准或扩展 ID
  subject_label: string
  stage: "debut" | "major_release" | "capability_update" | "breakthrough" | "milestone"
  stage_label: string
  delta_note?: string | null         // 一句可核实的推进说明，无历史锚点时为 null
  previous?: DigestMilestoneRef | null
  history_count: number              // 正整数，含当期和所有已识别的往期里程碑日期
  recent_milestones?: DigestMilestoneRef[] // 省略时视作 []，最多五条
}
type DigestMilestoneRef = {
  date: DateKey
  snapshot_id: Id                    // 该历史简报的 snapshot_id
  item_id: Id                        // 历史简报中的 DigestItem.id
  title: string
  summary: string                    // 单段纯文本，最多 180 字符
  evidence_url?: HttpsUrl | null      // 历史条目的一手证据
}
type DigestAlert = {
  id: Id
  kind: "new_leader" | "value_breakthrough" | "rising_extension"
  digest_item_id: Id
  title: string
  summary: string
  baseline: string                  // 指定比较窗口和上次快照或统计组
  evidence: Evidence[]
}
```

条目数量最多 `daily_limit`。顺位为连续正整数，按综合分降序，平分以 ID 升序稳定排序。五个分项及总分使用 [0,100]，权重合计 100%，合成得分为 `sum(分项值 × 分项权重 / 100)`，排序使用未舍入值。权重读取 [个人偏好](../config/preferences.md)。完整简报随 `digest_id` 去重，对同一领域同日的重发使用同一标识，并用 `snapshot_id` 指示修订版本。

每类异动最多一条并指向精选条目。「新榜首」须在相同 cohort 的前次有效快照有不同单独榜首。「性价比突破」须有可比基线和成本口径；在满足等能力或更高能力时成本严格降低，或等成本及以下能力严格更高。「本周黑马」引用同源七天组及可验证增幅。缺少适当证据时省略异动。原数据模块回退或缺失时，简报仍能通过自己的原始证据独立展示；模块内跳转仅在 `related.snapshot_id` 和目标记录匹配时提供。

Stage 2 完成后，每条精选提供中文标题、技术摘要和实用判断，并提供两到三句当日总评。`pipeline.json` 的 `jev.evaluated` 统计已获得有效决策的条目。`stage_two.candidates` 为候选数，`stage_two.evaluated` 为通过输出校验的条目数。历史快照中缺失的模型名称保留为空。

演进字段为 v1 的可选扩展。`subject_key` 可跨官方文章和仓库发布复用，例如 `repo.openai-codex`、`product.chatgpt`、`bench.terminal_bench` 和 `ext.<id>`。同一实体每个历史日期选一条最高分里程碑，近五条按日期严格降序排列，每条均早于当前简报日期。`previous` 等于数组首条，数组为空时为 `null`，且 `history_count >= 1 + recent_milestones.length`。定位上次重大更新时，可用领域、`date` 和 `snapshot_id` 读取对应不可变 `digest.json`，再按 `item_id` 查找原条目。

预发布、无实质变更的补丁和重复静态观测不计入演进里程碑。最近七天内已展示过的同口径榜首或扩展排名，核心数值一致时从当天候选中排除。整期无可用精选时最多保留两条有一手证据的基线观测。Stage 2 可基于上次里程碑给出 `delta_note`，缺少可用文案时由规则复述有来源的历史与本期事实。

## 联调验收

| 输入场景 | 可观察结果 |
| --- | --- |
| 部分采集成功，榜单沿用前日数据 | 扩展区显示新版本，榜单显示前日时点，信源健康反映本轮尝试。 |
| 清单引用不存在或跨领域的模块 | 标记该模块加载失败或使用验证过的缓存，其余模块正常。 |
| 两个榜单口径版本不同，同一运行缺成本 | 两版独立选择。该运行留在当前表格，图例披露遗漏数。 |
| 合成成员只出现在两个必选榜之一 | 展示已知百分位和 `1/2`，合成值为空。 |
| 扩展为已阻止或安装命令版本不匹配 | 风险披露仍可读，复制入口隐藏。 |
| 同源站点位于 GitHub Pages 项目子路径 | 清单与各快照均从项目下的数据目录加载，网络请求无需浏览器私有凭据。 |

import { z } from "zod";
import { count, dateKey, distinct, evidence, id, near, number, percent, positiveInteger, primaryEvidence,
  publicLink, requiredEvidence, snapshot, text, utcTime } from "./primitives.ts";
import { installCommand } from "./security.ts";

const layer = z.enum(["model", "model_harness", "harness"]);
const entity = z.object({ id, name: text, version: text });
const run = z.object({
  subject_id: id, model: entity.nullable(), harness: entity.nullable(), rank: positiveInteger.nullable(),
  score: number.nullable(), cost: number.nonnegative().nullable(), started_tasks: count.nullable(),
  runtime_seconds: number.nonnegative().nullable(), evidence: requiredEvidence,
  display_name: text.nullish(), effort: text.nullish(), variant: text.nullish(), evaluation_set: text.nullish(),
});

const cohort = z.object({
  id, layer, benchmark: entity,
  label: text.nullish(), description: text.nullish(), metric_label: text.nullish(), category: text.nullish(),
  evaluation_models: text.nullish(),
  task_set: z.object({ id, version: text, task_count: positiveInteger.nullable() }),
  protocol: z.object({
    evaluator_version: text, environment_id: id, settings_id: id, budget_id: id, description: text,
  }),
  fixed_model: entity.nullable(), fixed_harness: entity.nullable(),
  metric: z.object({
    id, label: text, unit: z.enum(["percentage_points", "points", "seconds"]), better: z.enum(["higher", "lower"]),
    scale_min: number.nullable(), scale_max: number.nullable(),
  }),
  cost_basis: z.object({
    unit: z.enum(["usd_per_task", "usd_per_trial", "usd_per_rollout", "usd_per_pass", "usd_per_1m_tokens"]),
    scope: text, metering_id: id,
    pricing_at: utcTime.nullable(), input_token_share: number.min(0).max(1).nullable(),
  }).refine((item) => item.unit !== "usd_per_1m_tokens" || item.input_token_share !== null).nullable(),
  runs: z.array(run),
}).superRefine((board, ctx) => {
  const { layer: kind, fixed_model, fixed_harness, metric, cost_basis, runs } = board;
  const harnessAggregate = ["frontier_harness_eval", "frontier_harness_arena"].includes(board.benchmark.id);
  const validFixed = kind === "harness" ? (fixed_model !== null || harnessAggregate) && fixed_harness === null :
    fixed_model === null && (kind === "model" || fixed_harness === null);
  if (!validFixed) ctx.addIssue({ code: "custom", path: ["layer"], message: "层级固定条件不匹配" });
  if (!distinct(runs, (item) => item.subject_id)) {
    ctx.addIssue({ code: "custom", path: ["runs"], message: "运行 ID 重复" });
  }
  const { scale_min: min, scale_max: max } = metric;
  if (min !== null && max !== null && min > max) {
    ctx.addIssue({ code: "custom", path: ["metric"], message: "得分边界倒置" });
  }
  runs.forEach((item, index) => {
    const validLayer = (item.model !== null) === (kind !== "harness") &&
      (item.harness !== null) === (kind !== "model");
    const validScore = item.score === null || ((min === null || item.score >= min) &&
      (max === null || item.score <= max));
    if (!validLayer || !validScore || (item.cost !== null && !cost_basis)) {
      ctx.addIssue({ code: "custom", path: ["runs", index], message: "运行层级、得分或成本口径不匹配" });
    }
  });
});

const composite = z.object({
  id, label: text, layer, method: z.literal("weighted_midrank_v1"),
  components: z.array(z.object({ cohort_id: id, weight_pct: percent.positive() })).min(2),
}).refine(({ components }) => distinct(components, (item) => item.cohort_id) &&
  near(components.reduce((total, item) => total + item.weight_pct, 0), 100), "组件或权重不一致");

export const benchmarksSchema = snapshot.extend({
  cohorts: z.array(cohort).refine((items) => distinct(items, (item) => item.id)),
  composites: z.array(composite).refine((items) => distinct(items, (item) => item.id)),
  coverage: z.object({ status: z.enum(["complete", "incomplete"]),
    mapped_source_ids: z.array(id), unmapped_source_ids: z.array(id) }).nullish(),
}).superRefine(({ cohorts, composites }, ctx) => {
  const lookup = new Map(cohorts.map((board) => [board.id, board]));
  composites.forEach((item, index) => {
    const components = item.components.map(({ cohort_id }) => lookup.get(cohort_id));
    const first = components[0];
    if (components.some((board) => !board || board.layer !== item.layer ||
      (item.layer === "harness" && (!board.fixed_model || board.fixed_model.id !== first?.fixed_model?.id ||
        board.fixed_model?.version !== first?.fixed_model?.version ||
        board.protocol.settings_id !== first?.protocol.settings_id)))) {
      ctx.addIssue({ code: "custom", path: ["composites", index], message: "组件榜层级或固定配置不一致" });
    }
  });
});

const securityReview = z.object({
  status: z.enum(["reviewed", "needs_review", "unreviewed", "blocked"]), summary: text,
  reviewed_at: utcTime.nullable(), reviewed_version: text.nullable(),
  permissions: z.array(text).nullable(), data_access: z.array(text).nullable(),
  network_targets: z.array(text).nullable(), evidence,
}).superRefine((review, ctx) => {
  if ((review.status === "blocked" && !review.evidence.length) ||
      (review.status === "reviewed" && (!review.reviewed_at || !review.reviewed_version ||
        review.permissions === null || review.data_access === null || review.network_targets === null ||
        !review.evidence.length))) {
    ctx.addIssue({ code: "custom", message: "安全状态缺少复核范围或证据" });
  }
});

const verifiedInstall = z.object({
  command: z.string().min(1), version: text, upstream_url: publicLink, verified_at: utcTime,
});
const extension = z.object({
  id, name: text, type: z.enum(["skill", "mcp", "plugin", "cli"]),
  category_ids: z.array(id).min(1).refine((items) => new Set(items).size === items.length),
  publisher: text.nullable(), version: text.nullable(), summary: text,
  upstream_url: publicLink, evidence: requiredEvidence, security: securityReview, install: z.unknown(),
  popularity_score: number.nonnegative().nullish(), has_verified_metric: z.boolean().nullish(),
  popularity_metric: z.object({ kind: z.enum(["installs", "stars", "trending", "rank"]),
    value: count, source_id: id }).nullish(),
}).refine(({ has_verified_metric, popularity_metric, evidence }) => {
  if (has_verified_metric != null && has_verified_metric !== Boolean(popularity_metric)) return false;
  return !popularity_metric || (evidence.some((item) => item.source_id === popularity_metric.source_id) &&
    (popularity_metric.kind !== "rank" || popularity_metric.value > 0));
}).transform((item) => {
  const candidate = verifiedInstall.safeParse(item.install);
  const install = candidate.success ? candidate.data : null;
  return { ...item, install: installCommand({ ...item, install }) ? install : null };
});

const ranking = z.object({
  id, kind: z.enum(["rising", "established"]), label: text, source_id: id,
  metric: z.enum(["installs", "stars", "downloads"]), scope: text,
  observed_at: utcTime, window_start: utcTime.nullable(),
  entries: z.array(z.object({ extension_id: id, value: number.int(), rank: positiveInteger })),
  evidence: requiredEvidence,
}).superRefine((group, ctx) => {
  const days = group.window_start === null ? null :
    (Date.parse(group.observed_at) - Date.parse(group.window_start)) / 86_400_000;
  const validWindow = group.kind === "rising" ? days === 7 : days === null;
  const validEntries = distinct(group.entries, (item) => item.extension_id) &&
    group.entries.every((item, index) => {
      const prev = group.entries[index - 1];
      return (group.kind === "rising" || item.value >= 0) &&
        (!prev || (prev.value >= item.value && prev.rank <= item.rank));
    });
  if (!validWindow || !validEntries || !group.evidence.some((item) => item.source_id === group.source_id)) {
    ctx.addIssue({ code: "custom", message: "统计窗、排名或来源不一致" });
  }
});

const extensionBriefStats = z.object({
  total_extensions: count,
  extra_evidence_observations: count,
  extra_unique_evidence: count,
  security_counts: z.object({
    unreviewed: count,
    blocked: count,
    needs_review: count,
    reviewed: count,
  }),
});

export const extensionsSchema = snapshot.extend({
  extensions: z.array(extension).refine((items) => distinct(items, (item) => item.id)),
  ranking_groups: z.array(ranking).refine((items) => distinct(items, (item) => item.id)),
  brief_stats: extensionBriefStats.nullish(),
}).superRefine(({ extensions, ranking_groups }, ctx) => {
  const ids = new Set(extensions.map((item) => item.id));
  if (ranking_groups.some((group) => group.entries.some((item) => !ids.has(item.extension_id)))) {
    ctx.addIssue({ code: "custom", path: ["ranking_groups"], message: "榜单引用未知扩展" });
  }
});

const relation = z.object({
  type: z.enum(["alternative_to", "integrates_with", "related_to"]), target_tool_id: id,
  criterion: text, summary: text, evidence: requiredEvidence,
});
const tool = z.object({
  id, name: text, category_id: id, summary: text, upstream_url: publicLink, evidence: requiredEvidence,
  relations: z.array(relation).refine((items) => distinct(items,
    (item) => JSON.stringify([item.type, item.target_tool_id, item.criterion]))),
  repository: text.nullish(), stars: count.nullish(), stars_delta: number.int().nullish(),
  delta_window: z.enum(["day", "week", "snapshot"]).nullish(),
  forks: count.nullish(), language: text.nullish(), license: text.nullish(), topics: z.array(text).nullish(),
  pushed_at: utcTime.nullish(), verdict: text.nullish(), why_trending: text.nullish(),
  highlights: z.array(text).nullish(), momentum_score: percent.nullish(),
  verification_status: z.enum(["verified_hot", "verified_tool", "official_release", "community_signal"]).nullish(),
});
const toolEvent = z.object({
  id, tool_id: id, kind: z.enum(["release", "capability", "compatibility", "security"]),
  version: text.nullable(), title: text, summary: text, evidence: requiredEvidence,
  category_id: id.nullish(),
  signal_kind: z.enum(["trending_surge", "official_update", "release_highlight", "community_buzz"]).nullish(),
  highlights: z.array(text).nullish(), metrics_summary: text.nullish(),
});

export const ecosystemSchema = snapshot.extend({
  tools: z.array(tool).refine((items) => distinct(items, (item) => item.id)),
  events: z.array(toolEvent).refine((items) => distinct(items, (item) => item.id)),
}).superRefine(({ tools, events }, ctx) => {
  const ids = new Set(tools.map((item) => item.id));
  if (events.some((item) => !ids.has(item.tool_id)) ||
      tools.some((item) => item.relations.some((link) => !ids.has(link.target_tool_id)))) {
    ctx.addIssue({ code: "custom", message: "事件或关系引用未知工具" });
  }
});

const dimensions = z.object({ novelty: percent, utility: percent, authority: percent, value: percent, safety: percent });
const digestMilestoneRef = z.object({
  date: dateKey, snapshot_id: id, item_id: id, title: text,
  summary: text.refine((value) => !/[\r\n]/.test(value) && [...value].length <= 180),
  evidence_url: publicLink.nullish().transform((value) => value ?? null),
});
const digestEvolution = z.object({
  subject_key: id, subject_label: text,
  stage: z.enum(["debut", "major_release", "capability_update", "breakthrough", "milestone"]),
  stage_label: text, delta_note: text.nullish(), previous: digestMilestoneRef.nullable().default(null),
  history_count: positiveInteger, recent_milestones: z.array(digestMilestoneRef).max(5).default([]),
});
const digestItem = z.object({
  id, rank: positiveInteger, module: z.enum(["benchmarks", "extensions", "ecosystem"]), title: text, summary: text,
  scores: dimensions, score: percent, evidence: primaryEvidence,
  title_zh: text.nullish(), summary_zh: text.nullish(), why_it_matters: text.nullish(), category_id: id.nullish(),
  related: z.object({ snapshot_id: id, record_id: id, cohort_id: id.nullable() }).nullable(),
  evolution: digestEvolution.nullish(),
}).refine((item) => !item.related || item.module !== "benchmarks" || item.related.cohort_id !== null);
const digestAlert = z.object({
  id, kind: z.enum(["new_leader", "value_breakthrough", "rising_extension"]), digest_item_id: id,
  title: text, summary: text, baseline: text, evidence: primaryEvidence,
});

const analysisMode = z.enum(["deterministic_fallback", "llm_two_stage", "rules_only", "jev_stage1", "jev_plus_llm"]);

export const digestSchema = snapshot.extend({
  digest_id: id, scoring_version: id, daily_limit: positiveInteger.max(10), weights_pct: dimensions,
  items: z.array(digestItem).max(10), alerts: z.array(digestAlert).max(3),
  analysis_mode: analysisMode.nullish(), mode: analysisMode.nullish(),
  model: text.nullish(), llm_model: text.nullish(), executive_summary: text.nullish(),
  decision_stats: z.object({
    evaluated: count.default(0), injection_blocked: count.default(0), irrelevant: count.default(0),
    fallback: count.default(0), stage2_candidates: count.default(0), stage2_evaluated: count.nullish(),
  }).nullish(),
}).superRefine(({ snapshot_date, daily_limit, weights_pct, items, alerts }, ctx) => {
  const keys = Object.keys(weights_pct) as (keyof typeof weights_pct)[];
  const ids = new Set(items.map((item) => item.id));
  const validItems = items.length <= daily_limit && ids.size === items.length && items.every((item, index) => {
    const prev = items[index - 1];
    const calculated = keys.reduce((total, key) => total + item.scores[key] * weights_pct[key] / 100, 0);
    return item.rank === index + 1 && near(item.score, calculated) &&
      (!prev || prev.score > item.score || (prev.score === item.score && prev.id < item.id));
  });
  if (!near(keys.reduce((sum, key) => sum + weights_pct[key], 0), 100) || !validItems) {
    ctx.addIssue({ code: "custom", path: ["items"], message: "精选顺位、数量或评分不一致" });
  }
  items.forEach(({ evolution }, index) => {
    if (!evolution) return;
    const { history_count, previous, recent_milestones: recent } = evolution;
    const inOrder = recent.every(({ date }, index) => date < (recent[index - 1]?.date ?? snapshot_date));
    // Both references have been parsed into the same field order with normalized optional evidence.
    if (history_count < 1 + recent.length || !inOrder ||
        JSON.stringify(previous) !== JSON.stringify(recent[0] ?? null)) {
      ctx.addIssue({ code: "custom", path: ["items", index, "evolution"], message: "演进里程碑数量、日期或上次更新不一致" });
    }
  });
  if (!distinct(alerts, (item) => item.id) || !distinct(alerts, (item) => item.kind) ||
      alerts.some((item) => !ids.has(item.digest_item_id))) {
    ctx.addIssue({ code: "custom", path: ["alerts"], message: "异动类型或精选引用不一致" });
  }
});

export type Benchmarks = z.infer<typeof benchmarksSchema>;
export type Cohort = z.infer<typeof cohort>;
export type BenchmarkRun = z.infer<typeof run>;
export type Layer = z.infer<typeof layer>;
export type Composite = z.infer<typeof composite>;
export type Extensions = z.infer<typeof extensionsSchema>;
export type Extension = z.infer<typeof extension>;
export type ExtensionRanking = z.infer<typeof ranking>;
export type Ecosystem = z.infer<typeof ecosystemSchema>;
export type Tool = z.infer<typeof tool>;
export type ToolRelation = z.infer<typeof relation>;
export type Digest = z.infer<typeof digestSchema>;
export type Evidence = z.infer<typeof evidence>[number];

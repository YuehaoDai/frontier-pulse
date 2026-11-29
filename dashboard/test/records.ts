import { evidence, extension, fixture, generated } from "./fixtures.ts";

const benchmark = { id: "board", name: "公开测试榜单", version: "1.0" };
const metric = { id: "accuracy", label: "任务通过率", unit: "percentage_points", better: "higher",
  scale_min: 0, scale_max: 100 };
const protocol = { evaluator_version: "eval 1", environment_id: "linux", settings_id: "standard",
  budget_id: "default", description: "固定运行配置" };
const costBasis = { unit: "usd_per_task", scope: "每任务模型费用", metering_id: "task-cost", pricing_at: null,
  input_token_share: null };
const entity = (id: string) => ({ id, name: id.toUpperCase(), version: "1" });

export function run(id: string, score: number | null, cost: number | null, rank: number | null = null) {
  return { subject_id: id, model: entity(id) as ReturnType<typeof entity> | null,
    harness: null as ReturnType<typeof entity> | null, rank, score, cost,
    started_tasks: null, runtime_seconds: null, evidence };
}

export function board(id: string, runs: ReturnType<typeof run>[], fields = {}) {
  return { id, layer: "model", benchmark, task_set: { id: "tasks", version: "1", task_count: 10 },
    protocol, fixed_model: null, fixed_harness: null, metric, cost_basis: costBasis, runs, ...fields };
}

export function records() {
  const sample = fixture();
  const pairRuns = [
    { ...run("pair-a", 82, 3, 1), harness: entity("atlas") },
    { ...run("pair-b", 75, 1, 2), harness: entity("forge") },
    { ...run("pair-c", 40, 0, 4), harness: entity("forge") },
    { ...run("pair-d", 70, 2, 3), harness: entity("atlas") },
    { ...run("pair-e", 65, null, 5), harness: entity("atlas") },
  ];
  const modelA = board("model-a", [run("a", 90, 3, 1), run("b", 80, 1, 2), run("c", 80, null, 2)]);
  const modelB = board("model-b", [run("a", 71, 2, 2), run("b", 75, 1, 1)]);
  const tool = (id: string, name: string) => ({
    id, name, category_id: "agent_interaction_surfaces", summary: "公开浏览器入口",
    upstream_url: evidence[0].source_url, evidence, relations: [] as object[],
  });
  const ego = { ...tool("ego-lite", "Ego Lite"), relations: [{
    type: "alternative_to", target_tool_id: "playwright-mcp", criterion: "页面操作",
    summary: "对照浏览器操作入口", evidence,
  }] };
  const cli = extension("reviewed");
  const files = {
    benchmarks: {
      ...sample.files.benchmarks,
      cohorts: [board("pair-board", pairRuns, { layer: "model_harness" }), modelA, modelB,
        board("harness-board", [{ ...run("harness-a", 62, 2), model: null, harness: entity("atlas") }],
          { layer: "harness", fixed_model: entity("fixed-model") })],
      composites: [{ id: "model-composite", label: "模型综合", layer: "model", method: "weighted_midrank_v1",
        components: [{ cohort_id: "model-a", weight_pct: 50 }, { cohort_id: "model-b", weight_pct: 50 }] }],
    },
    extensions: {
      ...sample.files.extensions,
      extensions: [
        { ...cli, name: "<strong data-injected>Fixture CLI</strong>", upstream_url: "http://example.com" },
        { ...extension("needs_review"), id: "mcp-tool", name: "Fixture MCP", type: "mcp",
          popularity_score: 1.63, has_verified_metric: true,
          popularity_metric: { kind: "stars", value: 42, source_id: "upstream" },
          category_ids: ["future_category", "uncategorized"] },
        { ...extension("blocked"), id: "blocked-tool", name: "Blocked Tool", category_ids: ["meta_skills"] },
      ],
      ranking_groups: [{ id: "total", kind: "established", label: "单一目录", source_id: "upstream",
        metric: "stars", scope: "GitHub Stars", observed_at: generated, window_start: null,
        entries: [{ extension_id: "mcp-tool", value: 42, rank: 1 }], evidence }],
    },
    ecosystem: { ...sample.files.ecosystem,
      tools: [ego, tool("playwright-mcp", "Playwright MCP"), tool("paseo-browser", "Paseo 内置浏览器")],
      events: [],
    },
    digest: {
      ...sample.files.digest,
      items: [{
        id: "new", rank: 1, module: "benchmarks", title: "首个榜单记录", summary: "榜单口径复核",
        scores: { novelty: 90, utility: 90, authority: 90, value: 90, safety: 90 }, score: 90,
        related: { snapshot_id: "batch-one", record_id: "pair-a", cohort_id: "pair-board" }, evidence,
      }],
      alerts: [{
        id: "alert", kind: "new_leader", digest_item_id: "new", title: "榜首换手",
        summary: "回看两次同口径归档", baseline: "2026-11-27 同一评测", evidence,
      }],
    },
  };
  sample.entry.source_health.push({
    source_id: "pending", label: "待运行来源", source_url: "https://example.com/upstream", cadence: "weekly",
    status: "not_run", attempted_at: null, last_success_at: null, next_due_at: null, issue: null,
  });
  return { ...sample, files };
}

export function archiveEditions() {
  const latest = fixture("ai", "current", "2026-11-29");
  const older = fixture("ai", "archive", "2026-11-28");
  const earlier = fixture("ai", "earlier", "2026-11-27");
  const { digest } = records().files;
  const article = { ...digest.items[0], related: null };
  const previous = {
    date: older.files.digest.snapshot_date, snapshot_id: older.files.digest.snapshot_id, item_id: "previous",
    title: "上期发布", summary: "上期主要变化", evidence_url: evidence[0].source_url,
  };
  const evolution = {
    subject_key: "repo.fixture", subject_label: "Fixture", stage: "major_release", stage_label: "重大版本",
    delta_note: "本次支持批量导出", previous, history_count: 3, recent_milestones: [previous, {
      ...previous, date: earlier.files.digest.snapshot_date, snapshot_id: earlier.files.digest.snapshot_id,
      item_id: "earlier", title: "首次发布",
    }],
  };
  Object.assign(latest.files.digest, { items: [{ ...article, evolution }] });
  Object.assign(older.files.digest, {
    executive_summary: "往期研判正文", items: [{ ...article, id: previous.item_id, title: previous.title }],
  });
  return { latest, older, earlier, article, evolution };
}

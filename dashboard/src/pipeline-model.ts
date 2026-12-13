import { runName } from "./analytics.ts";
import { isExpired, modules } from "./data/contract.ts";
import type { Module, ModuleFile, SourceHealth } from "./data/contract.ts";
import { digestPipeline } from "./data/digest-pipeline.ts";
import type { DashboardState } from "./data/loader.ts";
import type { Evidence } from "./data/module-schemas.ts";
import type { View } from "./navigation.ts";

export const pipelineStages = [
  { id: 1, key: "SOURCES", label: "全球信源", title: "全球信源脉冲矩阵", pulse: "信源", icon: "radar" },
  { id: 2, key: "GATEWAY", label: "清洗与安全", title: "清洗与安全网关", pulse: "去重安全", icon: "shield" },
  { id: 3, key: "DECISION", label: "智能决策", title: "分级智能决策引擎", pulse: "智能决策", icon: "branch" },
  { id: 4, key: "ARCHIVE", label: "快照封存", title: "不可变快照封存", pulse: "快照封存", icon: "ext" },
  { id: 5, key: "OUTPUT", label: "多端分发", title: "多端输出分发", pulse: "精选输出", icon: "broadcast" },
] as const;

export const pipelineModules = {
  benchmarks: { name: "榜单实验室", source: "基准评测", unit: "组运行", view: "benchmarks", icon: "bench" },
  extensions: { name: "扩展库", source: "扩展目录", unit: "项扩展", view: "extensions", icon: "ext" },
  ecosystem: { name: "工具雷达", source: "生态观察", unit: "款工具", view: "ecosystem", icon: "radar" },
  digest: { name: "总览简报", source: "简报引用", unit: "条精选", view: "briefing", icon: "brief" },
} as const;

export const healthNames = {
  ok: "正常", degraded: "部分 / 降级", failed: "失败", not_run: "未运行", stale: "沿用快照", unavailable: "未上报",
} as const;
export const snapshotNames = { fresh: "新鲜", partial: "部分", stale: "陈旧", unavailable: "不可用" } as const;

export type PipelineStage = typeof pipelineStages[number]["id"];
export type PipelineHealth = keyof typeof healthNames;
export type PipelineTone = "teal" | "blue" | "gold" | "red" | "warn";
type Metric = { label: string; value: number | string | null };
type PublishedRecord = { label: string; evidence: Evidence[] };
type Funnel = { observations: number; retained: number; rate: number | null };

export type PipelineNode = {
  id: string;
  stage: PipelineStage;
  title: string;
  count: number | null;
  unit: string;
  health: PipelineHealth;
  tone: PipelineTone;
  caption?: string | null;
  facts?: Metric[];
  description?: string;
  examples?: string[];
  sources?: SourceHealth[];
  module?: Module;
  view?: View;
};

export type PipelineEdge = {
  id: string; from: string; to: string; stage: PipelineStage; weight: number | null; tone: PipelineTone;
  health: PipelineHealth; quiet: boolean; memberFailed: boolean;
};

export type PipelineEvent = {
  id: string; stage: PipelineStage; time: string | null; module: Module | null;
  label: string; count: number | null; unit: string; health: PipelineHealth;
};

// Policy mirrored from config/sources.yaml (default AI domain). Exclusions are
// collection boundaries, and carry no observed rejection count of their own.
const aiExclusions = [{ id: "clawhub", name: "ClawHub", host: "clawhub.ai",
  reason: "社区技能可携带可执行代码和提示指令。恶意上传、凭据读取和供应链替换超出自动采集范围。" }];
const gateLabels = { prompt: "prompt 提示指令", non_https: "非公开 HTTPS 地址", command_injection: "命令注入语法" } as const;
const routeLabels = { rules: "确定性规则", system_one: "Jev System One", stage_two: "Stage 2 强 LLM" } as const;
const systemOneNames = { ready: "就绪", fallback: "规则兜底", not_run: "未运行" } as const;
const stageTwoNames = { completed: "已完成", fallback: "规则兜底", not_run: "未运行", not_reported: "未上报" } as const;
const routeKeys = ["rules", "system_one", "stage_two"] as const;
const routeTones = { rules: "teal", system_one: "blue", stage_two: "gold" } as const;
const snapshotHealth: Record<ModuleFile["status"], PipelineHealth> = {
  fresh: "ok", partial: "degraded", stale: "stale", unavailable: "unavailable",
};
const edgeHealthPriority: PipelineHealth[] = ["failed", "unavailable", "not_run", "stale", "degraded", "ok"];

function healthCounts(sources: SourceHealth[]) {
  const counts = { ok: 0, degraded: 0, failed: 0, not_run: 0 };
  for (const source of sources) counts[source.status] += 1;
  return counts;
}

function sourceHealth(sources: SourceHealth[]): PipelineHealth {
  const counts = healthCounts(sources);
  if (!sources.length) return "unavailable";
  if (counts.failed === sources.length) return "failed";
  if (counts.not_run === sources.length) return "not_run";
  return counts.ok === sources.length ? "ok" : "degraded";
}

function latest(values: (string | null | undefined)[]) {
  return values.reduce<string | null>((recent, value) =>
    value && (!recent || Date.parse(value) > Date.parse(recent)) ? value : recent, null);
}

function fraction(numerator: number, denominator: number) {
  return denominator > 0 ? numerator / denominator : null;
}

function funnel(observations: number, retained: number): Funnel {
  return { observations, retained, rate: fraction(retained, observations) };
}

function evidenceFunnel(records: PublishedRecord[][], coverage: number) {
  if (!coverage) return null;
  const keys = new Set<string>();
  let observations = 0;
  let unkeyed = 0;
  for (const rows of records) for (const { evidence } of rows) for (const entry of evidence) {
    observations += 1;
    if (entry.source_url === null && !entry.external_id) unkeyed += 1;
    else keys.add(JSON.stringify([entry.source_id, entry.source_url, entry.external_id]));
  }
  return { ...funnel(observations, keys.size + unkeyed), modules: coverage };
}

export function derivePipeline(state: DashboardState, now: number) {
  const { domain, manifest, manifestCached, modules: entries } = state;
  const telemetry = domain?.pipeline_telemetry;
  const { benchmarks, extensions, ecosystem, digest } = entries;
  const exclusions = domain?.domain === "ai" ? aiExclusions : [];
  const sources = (domain?.source_health ?? []).filter((source) => !exclusions.some(({ id, host }) =>
    id === source.source_id.toLowerCase() || (source.source_url && isExcludedHost(source.source_url, host))));
  const sourceCounts = healthCounts(sources);
  const records: Record<Module, PublishedRecord[]> = {
    benchmarks: benchmarks.snapshot?.cohorts.flatMap(({ runs }) =>
      runs.map((run) => ({ label: runName(run), evidence: run.evidence }))) ?? [],
    extensions: extensions.snapshot?.extensions.map(({ name, evidence }) => ({ label: name, evidence })) ?? [],
    ecosystem: [
      ...(ecosystem.snapshot?.tools.map(({ name, evidence }) => ({ label: name, evidence })) ?? []),
      ...(ecosystem.snapshot?.events.map(({ title, evidence }) => ({ label: title, evidence })) ?? []),
    ],
    digest: digest.snapshot?.items.map(({ title, title_zh, evidence }) => ({ label: title_zh ?? title, evidence })) ?? [],
  };
  const snapshots = modules.map((module) => {
    const { snapshot, status, cached, issue, descriptor } = entries[module];
    const freshness: ModuleFile["status"] = !snapshot ? "unavailable" : status === "stale" ||
      (descriptor && !state.isHistorical && isExpired(descriptor, now))
      ? "stale" : status === "partial" ? "partial" : "fresh";
    const extTotal = module === "extensions" && extensions.snapshot?.brief_stats
      ? extensions.snapshot.brief_stats.total_extensions
      : null;
    return {
      module, count: snapshot ? module === "ecosystem" ? ecosystem.snapshot!.tools.length
        : extTotal ?? records[module].length : null,
      status: freshness, health: snapshotHealth[freshness],
      pending: status === "loading", cached, issue, id: snapshot?.snapshot_id ?? null,
      time: snapshot?.generated_at ?? null, schema: snapshot?.schema_version ?? null,
    };
  });
  const available = snapshots.filter((item) => item.id !== null);
  const snapshotIds = [...new Set(available.map(({ id }) => id!))];
  const snapshotTime = latest(available.map(({ time }) => time));
  const digestHealth = snapshots.find(({ module }) => module === "digest")!.health;
  const extensionStatus = snapshots.find(({ module }) => module === "extensions")!.status;
  const snapshotState = available.length === 0 ? "unavailable"
    : available.length !== modules.length || snapshots.some(({ status }) => status === "partial") ? "degraded"
      : snapshots.some(({ status }) => status === "stale") ? "stale" : "ok";
  const rawEvidence = evidenceFunnel(Object.values(records), available.length);
  const extBrief = extensions.snapshot?.brief_stats;
  const evidence = rawEvidence && extBrief
    ? {
        ...funnel(
          rawEvidence.observations + extBrief.extra_evidence_observations,
          rawEvidence.retained + extBrief.extra_unique_evidence,
        ),
        modules: rawEvidence.modules,
      }
    : rawEvidence;
  const inputs = telemetry?.observations;
  const measured = inputs ? funnel(inputs.total, inputs.deduplicated) : null;
  const currentFunnel = measured ?? evidence;
  const decisions = telemetry?.decisions;
  const analysis = digest.snapshot ? digestPipeline(digest.snapshot) : null;
  const jev = analysis?.jev;
  const stageTwo = analysis?.stage_two;
  const systemOneStatus = jev && jev.status !== "not_reported" ? jev.status : decisions?.system_one_status ?? null;
  const counts = { rules: decisions?.rules ?? null, system_one: jev?.evaluated ?? decisions?.system_one ?? null,
    stage_two: stageTwo?.evaluated ?? decisions?.stage_two ?? null };
  const digestRoute = { rules: false, system_one: jev?.evaluated != null, stage_two: stageTwo?.evaluated != null };
  const routed = decisions && !digestRoute.system_one && !digestRoute.stage_two
    ? decisions.rules + decisions.system_one + decisions.stage_two : null;
  const scored = digest.snapshot?.items.length ?? null;
  const channels = routeKeys.map((key) => ({
    key, count: counts[key], share: decisions && routed ? decisions[key] / routed : null,
  }));
  const reviews = extensions.snapshot?.brief_stats
    ? { ...extensions.snapshot.brief_stats.security_counts }
    : extensions.snapshot?.extensions.reduce((counts, { security }) => {
        counts[security.status] += 1;
        return counts;
      }, { unreviewed: 0, blocked: 0, needs_review: 0, reviewed: 0 }) ?? null;
  const rejections = telemetry?.rejections ?? null;
  const gateWarnings = (reviews && (reviews.blocked || reviews.unreviewed || reviews.needs_review)) ||
    rejections && Object.values(rejections).some((count) => count > 0);
  const gateHealth = !reviews && !rejections ? "unavailable"
    : manifestCached || (!rejections && extensionStatus === "stale") ? "stale"
      : gateWarnings || extensionStatus === "partial" ? "degraded" : "ok";

  const groups = modules.map((module) => {
    const ids = new Set(domain?.modules[module]?.source_ids ?? entries[module].descriptor?.source_ids);
    return { module, rows: sources.filter(({ source_id }) => ids.has(source_id)) };
  });
  const grouped = new Set(groups.flatMap(({ rows }) => rows.map((row) => row.source_id)));
  const unassigned = sources.filter(({ source_id }) => !grouped.has(source_id));
  function sourceNode(id: string, title: string, rows: SourceHealth[], module?: Module): PipelineNode {
    const counts = healthCounts(rows);
    const health = sourceHealth(rows);
    return { id, stage: 1, title, module, count: domain ? rows.length : null, unit: "个信源", health,
      tone: health === "failed" ? "red" : "blue", sources: rows,
      facts: Object.entries(counts).map(([key, value]) => ({ label: healthNames[key as keyof typeof counts], value })) };
  }
  const sourceNodes = groups.map(({ module, rows }) => sourceNode("source:" + module, pipelineModules[module].source, rows, module));
  if (unassigned.length) sourceNodes.push(sourceNode("source:unassigned", "未分组信源", unassigned));
  const firewall: PipelineNode[] = exclusions.length ? [{
    id: "firewall", stage: 1, title: exclusions.map(({ name }) => name).join(" / "), count: exclusions.length,
    unit: "项排除策略", health: "not_run", tone: "red", caption: "隔离 · 不采集",
    description: "来源策略 · config/sources.yaml",
    facts: exclusions.map(({ host, reason }) => ({ label: host, value: reason })),
  }] : [];
  const flowHealth: PipelineHealth = measured ? (manifestCached ? "stale" : "ok") : snapshotState;
  const inputUnit = measured ? "条采集观测" : "条证据引用";
  const retainedUnit = measured ? "条去重观测" : "条唯一证据";
  const funnelFacts = [
    { label: "观测总数", value: measured?.observations ?? null },
    { label: "去重收敛", value: measured?.retained ?? null },
    { label: "采集保留率", value: measured ? percentLabel(measured.rate) ?? "—" : null },
    { label: "快照证据引用", value: evidence?.observations ?? null },
    { label: "快照唯一证据", value: evidence?.retained ?? null },
    { label: "快照证据保留率", value: evidence ? percentLabel(evidence.rate) ?? "—" : null },
  ];
  const routeNodes: PipelineNode[] = channels.map(({ key, count, share }) => {
    const fallback = key === "rules" && count === null;
    const unit = {
      rules: fallback ? "条可复算评分" : "条决策",
      system_one: digestRoute.system_one ? "条已评估" : "条决策",
      stage_two: analysis?.mode ? "条已精研" : "条决策",
    }[key];
    const routeStatus = key === "system_one" ? systemOneStatus : key === "stage_two" ? stageTwo?.status : null;
    const status = key === "system_one" && systemOneStatus ? systemOneNames[systemOneStatus]
      : key === "stage_two" && stageTwo && stageTwo.status !== "not_reported" ? stageTwoNames[stageTwo.status] : null;
    const model = key === "system_one" ? jev?.model : key === "stage_two" ? stageTwo?.model : null;
    const stale = manifestCached || (key !== "rules" && analysis?.mode != null && digestHealth === "stale");
    const health = routeStatus === "fallback" ? "degraded" : routeStatus === "not_run" ? "not_run"
      : count !== null || status ? stale ? "stale" : "ok" : fallback && scored !== null ? digestHealth : "unavailable";
    return { id: "route:" + key, stage: 3, title: routeLabels[key], count: fallback ? scored : count, unit,
      health, tone: routeTones[key],
      caption: fallback && scored !== null ? "本地复算 · 无需模型" :
        [status, model, percentLabel(share)].filter(Boolean).join(" · ") || (count === null ? "执行量未上报" : null),
      description: key === "rules" ? "综合分等于五维分项与发布权重的加权和。"
        : key === "system_one" ? "统计简报初筛收到有效 Jev 决策的候选。"
          : "统计简报精选中通过强模型结构校验的条目。",
      facts: [{ label: "执行条数", value: count }, { label: "占已上报决策", value: routed === 0 ? "—" : percentLabel(share) },
        ...(key === "rules" ? [{ label: "评分版本", value: digest.snapshot?.scoring_version ?? null },
          { label: "已发布可复算评分", value: scored }] : []),
        ...(key === "system_one" ? [{ label: "通道状态", value: status ?? "未上报" },
          { label: "模型", value: model ?? null }, { label: "规则兜底", value: jev?.fallback ?? null },
          { label: "低相关", value: jev?.irrelevant ?? null }, { label: "注入拦截", value: jev?.injection_blocked ?? null },
          { label: "本地规则评分", value: scored === null ? null : "可用" }] : []),
        ...(key === "stage_two" ? [{ label: "运行状态", value: status ?? "未上报" },
          { label: "模型", value: model ?? null }, { label: "候选条数", value: stageTwo?.candidates ?? null }] : [])],
      examples: key === "rules" ? records.digest.slice(0, 3).map(({ label }) => label) : undefined,
    };
  });
  const outputs: PipelineNode[] = [...snapshots].sort((a, b) => Number(b.module === "digest") - Number(a.module === "digest"))
    .map(({ module, count, health, id, issue, status }) => ({
      id: "output:" + module, stage: 5, title: pipelineModules[module].name, module, count, health,
      unit: pipelineModules[module].unit, tone: module === "digest" ? "gold" : "blue", view: pipelineModules[module].view,
      description: issue ?? undefined,
      facts: [{ label: "快照状态", value: snapshotNames[status] }, { label: "snapshot_id", value: id },
        ...(module === "ecosystem" ? [{ label: "生态事件", value: ecosystem.snapshot?.events.length ?? null }] : [])],
      examples: records[module].slice(0, 3).map(({ label }) => label),
    }));
  const nodes: PipelineNode[] = [
    ...sourceNodes, ...firewall,
    { id: "ingest", stage: 2, title: "观测接入", count: currentFunnel?.observations ?? null,
      unit: inputUnit, health: flowHealth, tone: "blue", caption: measured ? "采集遥测" : "发布快照内", facts: funnelFacts,
      description: "快照证据覆盖已加载的 " + available.length + " / " + modules.length +
        " 个模块的主体记录，包括评测运行、扩展、工具与事件和精选条目。" },
    { id: "gateway", stage: 2, title: "去重收敛", count: currentFunnel?.retained ?? null,
      unit: retainedUnit, health: flowHealth, tone: "teal", caption: percentLabel(currentFunnel?.rate ?? null),
      description: "快照证据按来源、公开网址与外部标识合并引用。无可辨识标识的证据保留为独立引用。", facts: funnelFacts },
    { id: "security", stage: 2, title: "安全门禁", count: reviews?.unreviewed ?? null, unit: "项未审计",
      health: gateHealth, tone: "red", caption: reviews ? reviews.blocked + " 项已阻止" : "审计未上报",
      description: "采集只保留公开目录元数据，丢弃提示指令。展示链接须为公开 HTTPS。安装信息按安全状态、版本与危险语法校验。",
      facts: [
        { label: "未审计扩展", value: reviews?.unreviewed ?? null },
        { label: "已阻止扩展", value: reviews?.blocked ?? null },
        { label: "待复核扩展", value: reviews?.needs_review ?? null },
        { label: "已复核扩展", value: reviews?.reviewed ?? null },
        ...Object.entries(gateLabels).map(([key, label]) => ({ label: label + "拦截", value: rejections?.[key as keyof typeof gateLabels] ?? null })),
      ],
      examples: extensions.snapshot?.extensions.filter(({ security }) => security.status === "unreviewed" || security.status === "blocked")
        .slice(0, 3).map(({ name, security }) => name + " · " + (security.status === "blocked" ? "已阻止" : "未审计") + " · " + security.summary),
    },
    ...routeNodes,
    { id: "archive", stage: 4, title: "不可变快照", count: manifest ? available.length : null, unit: "/ 4 份",
      health: snapshotState, tone: "blue", caption: (manifest?.publication === "bootstrap" ? "bootstrap" : "data") +
        " · schema " + (manifest?.schema_version ?? "—"),
      facts: [{ label: "发布来源", value: manifest ? manifest.publication === "bootstrap" ? "内置初始快照" : "data 分支" : null },
        ...(snapshotIds.length === 1 ? [{ label: "snapshot_id", value: snapshotIds[0] }] : []),
        ...snapshots.map(({ module, id, status, cached, issue }) => ({ label: pipelineModules[module].name,
          value: (id && snapshotIds.length > 1 ? id + " · " : "") + snapshotNames[status] +
            (cached ? " · 浏览器缓存" : "") + (issue ? " · " + issue : "") }))] },
    ...outputs,
  ];
  const nodeById = new Map(nodes.map((node) => [node.id, node]));
  const edges: PipelineEdge[] = [];
  function connect(from: string, to: string, stage: PipelineStage, weight: number | null, tone: PipelineTone) {
    const start = nodeById.get(from)!;
    const end = nodeById.get(to)!;
    // The archive fan-out carries each module's own file status.
    const startHealth = start.id === "archive" ? end.health : start.health;
    const health = edgeHealthPriority.find((state) => state === startHealth || state === end.health)!;
    const quiet = !weight || health === "failed" || health === "unavailable" || health === "not_run";
    const memberFailed = start.sources?.some((source) => source.status === "failed") ?? false;
    const signal = health === "failed" ? "red" : health === "stale" || health === "degraded" ? "warn" : tone;
    edges.push({ id: from + ">" + to, from, to, stage, weight, health, quiet, memberFailed, tone: signal });
  }
  for (const node of sourceNodes) {
    const activeSources = node.sources?.filter(({ status }) => status === "ok" || status === "degraded").length;
    connect(node.id, "ingest", 1, activeSources ?? null, node.tone);
  }
  connect("ingest", "gateway", 2, currentFunnel?.retained ?? null, "teal");
  connect("gateway", "security", 2, reviews?.blocked ?? null, "red");
  for (const node of routeNodes) {
    connect("gateway", node.id, 3, node.count, node.tone);
    connect(node.id, "archive", 4, node.count, node.tone);
  }
  for (const node of outputs) connect("archive", node.id, 5, node.count, node.tone);

  const events: PipelineEvent[] = [];
  function event(id: string, stage: PipelineStage, time: string | null, module: Module | null,
    label: string, count: number | null, unit: string, health: PipelineHealth) {
    events.push({ id, stage, time, module, label, count, unit, health });
  }
  const sourceModules = new Map(sources.map((source) =>
    [source.source_id, groups.find(({ rows }) => rows.includes(source))?.module ?? null]));
  for (const source of [...sources].sort((a, b) => Date.parse(b.attempted_at ?? "") - Date.parse(a.attempted_at ?? "") ||
    Number(!!b.attempted_at) - Number(!!a.attempted_at))) {
    event("attempt:" + source.source_id, 1, source.attempted_at, sourceModules.get(source.source_id) ?? null,
      source.label, source.attempted_at ? 1 : null, "次记录", source.status);
  }
  if (!sources.length) event("no-sources", 1, null, null, "信源健康清单", null, "个信源", "unavailable");
  const flowTime = measured ? telemetry!.observed_at : snapshotTime;
  event("ingest", 2, flowTime, null, measured ? "采集观测" : "快照证据引用", currentFunnel?.observations ?? null, inputUnit, flowHealth);
  event("gateway", 2, flowTime, null, measured ? "采集去重" : "快照证据收敛", currentFunnel?.retained ?? null, retainedUnit, flowHealth);
  event("security", 2, extensions.snapshot?.generated_at ?? null, "extensions", "扩展审计门禁",
    reviews?.blocked ?? null, "项已阻止", gateHealth);
  if (rejections) for (const [key, label] of Object.entries(gateLabels)) {
    const count = rejections[key as keyof typeof gateLabels];
    event("gate:" + key, 2, telemetry!.observed_at, null, label + "拦截", count, "项", count ? "degraded" : "ok");
  }
  for (const [index, node] of routeNodes.entries()) {
    const { key, count } = channels[index];
    const fromDigest = digestRoute[key] || (count === null && key === "rules");
    const time = fromDigest ? digest.snapshot?.generated_at ?? null : count !== null ? telemetry?.observed_at ?? null : null;
    event(node.id, 3, time, fromDigest ? "digest" : null, node.title, node.count, node.unit, node.health);
  }
  for (const item of snapshots) {
    const name = pipelineModules[item.module];
    event("archive:" + item.module, 4, item.time, item.module, "快照封存", item.id ? 1 : null, "份", item.health);
    event("output:" + item.module, 5, item.time, item.module, "输出分发", item.count, name.unit, item.health);
  }

  return {
    stages: pipelineStages, nodes, edges, telemetry: events.sort((a, b) => a.stage - b.stage), sources, sourceCounts,
    snapshots, snapshotIds,
    publishedAt: manifest?.generated_at ?? null, publication: manifest?.publication ?? null, manifestCached,
    domain: domain?.label ?? null, zone: domain?.timezone ?? "UTC",
    funnel: { run: measured, evidence },
    routing: { scored, routed, channels, systemOneStatus },
    security: { reviews, rejections, exclusions },
    pulse: [
      { count: domain ? sources.length : null, unit: "个信源", health: sourceHealth(sources) },
      { count: currentFunnel?.retained ?? null, unit: retainedUnit, health: flowHealth },
      { count: routed ?? scored, unit: routed !== null ? "条决策" : "条可复算评分",
        health: routed !== null ? manifestCached ? "stale" : "ok" : scored === null ? "unavailable" : "degraded" },
      { count: manifest ? available.length : null, unit: "/ 4 份", health: snapshotState },
      { count: scored, unit: "条精选", health: digestHealth },
    ] satisfies { count: number | null; unit: string; health: PipelineHealth }[],
  };
}

function isExcludedHost(url: string, host: string) {
  const actual = new URL(url).hostname.replace(/\.$/, "");
  return actual === host || actual.endsWith("." + host);
}

export function percentLabel(value: number | null) {
  return value === null ? null : new Intl.NumberFormat("zh-CN", { style: "percent", maximumFractionDigits: 1 }).format(value);
}

export type PipelineModel = ReturnType<typeof derivePipeline>;

export function pipelineLineage(edges: PipelineEdge[], id: string) {
  const linked = new Set<string>();
  const nodes = new Set([id]);
  // Walk separately so paths never spill from an ancestor into a sibling branch.
  for (const [start, end] of [["from", "to"], ["to", "from"]] as const) {
    const seen = new Set([id]);
    const queue = [id];
    for (const current of queue) {
      for (const edge of edges) if (edge[start] === current) {
        linked.add(edge.id);
        const next = edge[end];
        if (seen.has(next)) continue;
        seen.add(next);
        nodes.add(next);
        queue.push(next);
      }
    }
  }
  return { nodes, edges: linked };
}

type ReplayMode = "overview" | "playing" | "paused" | "complete";
type ReplayState = { mode: ReplayMode; stage: 0 | PipelineStage; speed: 1 | 2 };
export type ReplayAction = "play" | "pause" | "restart" | "step" | "tick" | "speed";
export const initialReplay: ReplayState = { mode: "overview", stage: 0, speed: 1 };

export function reduceReplay(state: ReplayState, action: ReplayAction): ReplayState {
  const next = pipelineStages.at(state.stage)?.id;
  switch (action) {
    case "speed": return { ...state, speed: state.speed === 1 ? 2 : 1 };
    case "restart": return { ...state, mode: "playing", stage: 1 };
    case "play": return { ...state, mode: "playing", stage: state.mode === "complete" ? 1 : state.stage || 1 };
    case "pause": return state.mode === "playing" ? { ...state, mode: "paused" } : state;
    case "step": return next ? { ...state, mode: "paused", stage: next } : state;
    case "tick": return state.mode !== "playing" ? state : next
      ? { ...state, stage: next } : { ...state, mode: "complete" };
  }
}

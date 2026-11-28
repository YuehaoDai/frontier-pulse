import { cohortName } from "../analytics.ts";
import { dateInZone } from "../data/primitives.ts";
import type { Digest } from "../data/module-schemas.ts";
import type { ViewContext } from "./context.ts";
import { hero, moduleNotice, unavailable } from "./context.ts";
import { action, empty, evidenceLinks, externalLink, focusAndScroll, html, icon, panel, timestamp } from "./dom.ts";

type DigestItem = Digest["items"][number];
const kinds = {
  new_leader: ["↑", "新榜首", "accent"],
  value_breakthrough: ["↘", "性价比突破", "info"],
  rising_extension: ["✦", "本周黑马", "caution"],
} as const;
const labels = { benchmarks: "榜单", extensions: "扩展", ecosystem: "生态" };
const categories = { model: "Model", model_harness: "Model×Harness", harness: "Harness" };
const dimensions = {
  novelty: "前沿性", utility: "实用性", authority: "信源权威性", value: "性价比", safety: "安全性",
} as const;
const healthLabels = {
  ok: ["●", "正常", "good"], degraded: ["▲", "降级", "caution"],
  failed: ["×", "失败", "bad"], not_run: ["○", "未运行", "muted"],
} as const;

function health(context: ViewContext) {
  const sources = context.domain?.source_health ?? [];
  const zone = context.domain?.timezone ?? "UTC";
  const counts = html("span", { class: "health-stat" });
  for (const [status, [mark, label, tone]] of Object.entries(healthLabels)) {
    counts.append(html("span", { class: tone }, html("span", { "aria-hidden": "true" }, mark + " "),
      sources.filter((source) => source.status === status).length + " " + label));
  }
  const attempted = sources.filter((source) => source.status !== "not_run");
  const highlights = [...attempted].sort((a, b) => {
    const severity = { failed: 0, degraded: 1, ok: 2, not_run: 3 };
    return severity[a.status] - severity[b.status];
  }).slice(0, 3);
  const displaySources = html("span", { class: "health-sources muted" },
    ...highlights.map((source) => html("span", { class: "source-short" },
      html("span", { class: healthLabels[source.status][2], "aria-hidden": "true" }, healthLabels[source.status][0]),
      source.label)),
    attempted.length > highlights.length ? "+" + (attempted.length - highlights.length) : null);
  const published = context.state.manifest?.generated_at;
  const summary = html("summary", {}, html("span", { class: "health-title" }, icon("pulse"), "信源健康"),
    counts, displaySources, published ? html("span", { class: "small muted health-date" }, "清单 ", timestamp(published, zone)) : null,
    icon("chevron", "icon chevron"));

  function group(title: string, entries: typeof sources) {
    if (!entries.length) return null;
    return html("div", { class: "health-group" }, html("h2", { class: "health-group-title" }, title),
      html("ul", { class: "health-list" }, ...entries.map((source) => {
        const [mark, label, tone] = healthLabels[source.status];
        const cadence = source.cadence === "weekly" ? "周更" : "日更";
        const scheduled = source.next_due_at ? html("span", {}, "下次预计 ", timestamp(source.next_due_at, zone)) : null;
        return html("li", {}, html("div", {}, externalLink(source.source_url, source.label) ?? source.label,
          html("span", { class: "muted" }, " · " + cadence)),
        html("div", {}, html("strong", { class: tone }, mark + " " + label),
          html("div", { class: "muted" }, "最近尝试 ", timestamp(source.attempted_at, zone))),
        html("div", { class: "muted health-times" }, html("span", {}, "上次成功 ", timestamp(source.last_success_at, zone)),
          scheduled, source.issue ? html("span", {}, source.issue.message) : null));
      })));
  }

  return html("details", { class: "health" }, summary, group("已运行信源", attempted),
    group("未运行", sources.filter((source) => source.status === "not_run")),
    sources.length ? null : empty("当期暂无信源记录"));
}

function matchingTarget(context: ViewContext, item: DigestItem) {
  if (!item.related) return false;
  const { snapshot_id, record_id, cohort_id } = item.related;
  if (item.module === "benchmarks") {
    const data = context.state.modules.benchmarks.snapshot;
    return data?.snapshot_id === snapshot_id &&
      data.cohorts.some((cohort) => cohort.id === cohort_id && cohort.runs.some((run) => run.subject_id === record_id));
  }
  if (item.module === "extensions") {
    const data = context.state.modules.extensions.snapshot;
    return data?.snapshot_id === snapshot_id && data.extensions.some((entry) => entry.id === record_id);
  }
  const data = context.state.modules.ecosystem.snapshot;
  return data?.snapshot_id === snapshot_id && data.events.some((entry) => entry.id === record_id);
}

export function briefing(context: ViewContext, openRelated: (item: DigestItem) => void, openBoard: (id: string) => void,
  pipelinePulse: HTMLElement) {
  const entry = context.state.modules.digest;
  const snapshot = entry.snapshot;
  const zone = context.domain?.timezone ?? "UTC";
  const sources = context.domain?.source_health ?? [];
  const lead = hero("前沿简报", "Briefing", "digest", context);
  const children: HTMLElement[] = [];
  if (context.domain) children.push(health(context));
  children.push(pipelinePulse, lead);
  if (!snapshot) return [...children, unavailable(entry, context)];
  const notice = moduleNotice(entry, context);
  if (notice) children.push(notice);

  const cards = html("section", { class: "alerts", "aria-label": "关键异动" },
    ...Object.entries(kinds).map(([kind, [mark, label, tone]]) => {
      const event = snapshot.alerts.find((item) => item.kind === kind);
      const body = event ? action("", () => focusAndScroll(document.getElementById("brief-" + event.digest_item_id)),
        { class: "alert-action", "data-alert": kind }) : html("div", { class: "alert-action" });
      body.append(html("span", { class: "alert-mark " + tone, "aria-hidden": "true" }, mark),
        html("span", {}, html("span", { class: "small " + tone }, label),
          html("strong", {}, event?.title ?? "暂无同口径基线")));
      if (event) body.append(icon("arrow", "icon muted"));
      return html("article", { class: "alert" }, body, event ? html("div", { class: "alert-evidence small muted" },
        html("p", {}, event.summary), html("p", {}, "比较基线 · " + event.baseline),
        html("div", { class: "byline" }, ...evidenceLinks(event.evidence, sources, true))) : null);
    }));
  const crossDay = snapshot.snapshot_date !== dateInZone(context.now(), zone);
  const headline = crossDay ? snapshot.snapshot_date + " 精选" : "今日精选";
  const listed = snapshot.items.slice(0, snapshot.daily_limit);
  const feed = listed.length ? html("ol", { class: "brief-list" }, ...listed.map((item) =>
    html("li", { id: "brief-" + item.id, tabindex: -1 },
      html("span", { class: "mono brief-rank", "aria-label": "顺位 " + item.rank }, String(item.rank).padStart(2, "0")),
      html("div", {}, html("h3", {}, item.title_zh ?? item.title), html("p", {}, item.summary_zh ?? item.summary),
        item.why_it_matters ? html("p", { class: "small muted" }, item.why_it_matters) : null,
        html("div", { class: "byline" }, html("span", { class: "info" }, labels[item.module]),
          ...evidenceLinks(item.evidence, sources, true),
          matchingTarget(context, item) ? action("查看对应记录", () => openRelated(item),
            { class: "text-action", "data-related": true }) : null)),
      html("div", { class: "brief-score mono" }, html("strong", {}, item.score.toFixed(1)),
        html("span", { class: "small muted" }, "评分"))))) : empty();

  const boardModule = context.state.modules.benchmarks;
  const boards = boardModule.snapshot?.cohorts ?? [];
  const versionNotice = moduleNotice(boardModule, context);
  const versions = html("div", {}, versionNotice,
    boards.length ? html("ul", { class: "version-list" }, ...boards.map((board) => {
      const button = action("", () => openBoard(board.id), { class: "version-button", "data-open-board": board.id });
      button.append(html("span", {}, html("strong", {}, cohortName(board)),
        html("span", { class: "small muted" }, board.category ?? categories[board.layer])),
        icon("arrow", "icon muted"));
      return html("li", {}, button);
    })) : boardModule.snapshot ? empty() : unavailable(boardModule, context));
  const weights = html("ul", { class: "weights" },
    ...(Object.keys(dimensions) as (keyof typeof dimensions)[]).map((key) => {
      const value = snapshot.weights_pct[key];
      const marker = html("span");
      marker.style.width = value + "%";
      return html("li", {}, dimensions[key], html("span", { class: "meter", "aria-hidden": "true" }, marker),
        html("span", { class: "mono num" }, value + "%"));
    }));
  children.push(cards, html("div", { class: "split" },
    panel(headline, snapshot.executive_summary ? html("div", {},
      html("p", { class: "panel-body" }, snapshot.executive_summary), feed) : feed,
    html("span", { class: "mono small muted" }, listed.length + " / " + snapshot.daily_limit + " 条")),
    html("aside", { class: "stack", "aria-label": "简报背景" },
      panel("版本观察", versions, boardModule.snapshot ? timestamp(boardModule.snapshot.generated_at, zone) : null),
      panel("简报评分权重", weights, html("span", { class: "mono small muted" }, snapshot.scoring_version)))));
  return children;
}

import { rankRuns, representativeBoards } from "../analytics.ts";
import { dateInZone } from "../data/primitives.ts";
import type { Cohort, Digest } from "../data/module-schemas.ts";
import type { ViewContext } from "./context.ts";
import { hero, moduleNotice, unavailable } from "./context.ts";
import { action, empty, evidenceLinks, externalLink, focusAndScroll, html, icon, summarize, svg, timestamp } from "./dom.ts";

import { benchmarkBrand, brandIcon, brandStyle, runBrand } from "./brands.ts";
import { formatScore, scoreRuler } from "./chart.ts";
import { extensionHighlights } from "./extensions.ts";

type DigestItem = Digest["items"][number];
const kinds = {
  new_leader: ["bench", "新榜首", "accent"],
  value_breakthrough: ["radar", "性价比突破", "info"],
  rising_extension: ["spark", "本周黑马", "caution"],
} as const;
const labels = { benchmarks: "榜单", extensions: "扩展", ecosystem: "生态" };
const dimensions = {
  novelty: "前沿性", utility: "实用性", authority: "信源权威性", value: "性价比", safety: "安全性",
} as const;
const healthLabels = {
  ok: ["正常", "good"], degraded: ["降级", "caution"],
  failed: ["失败", "bad"], not_run: ["未运行", "muted"],
} as const;

function health(context: ViewContext) {
  const sources = context.domain?.source_health ?? [];
  const zone = context.domain?.timezone ?? "UTC";
  const counts = html("span", { class: "health-stat" });
  for (const [status, [label, tone]] of Object.entries(healthLabels)) {
    counts.append(html("span", { class: tone }, html("i", { class: "health-dot", "aria-hidden": "true" }),
      html("span", { class: "mono" }, sources.filter((source) => source.status === status).length), " " + label));
  }
  const attempted = sources.filter((source) => source.status !== "not_run");
  const highlights = [...attempted].sort((a, b) => {
    const severity = { failed: 0, degraded: 1, ok: 2, not_run: 3 };
    return severity[a.status] - severity[b.status];
  }).slice(0, 3);
  const displaySources = html("span", { class: "health-sources muted" },
    ...highlights.map((source) => html("span", { class: "source-short" },
      html("i", { class: "health-dot " + healthLabels[source.status][1], "aria-hidden": "true" }),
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
        const [label, tone] = healthLabels[source.status];
        const cadence = source.cadence === "weekly" ? "周更" : "日更";
        const scheduled = source.next_due_at ? html("span", {}, "下次预计 ", timestamp(source.next_due_at, zone)) : null;
        return html("li", {}, html("div", {}, externalLink(source.source_url, source.label) ?? source.label,
          html("span", { class: "muted" }, " · " + cadence)),
        html("div", {}, html("strong", { class: tone }, label),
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

function story(item: DigestItem, context: ViewContext, openRelated: (item: DigestItem) => void, cover = false) {
  const sources = context.domain?.source_health ?? [];
  return html("article", { id: "brief-" + item.id, class: cover ? "cover-story" : "brief-story", tabindex: -1 },
    html(cover ? "h2" : "h3", { class: "story-title" }, item.title_zh ?? item.title),
    html("div", { class: "story-meta" },
      html("span", { class: "story-section" }, cover ? "头版 · " + labels[item.module] : labels[item.module]),
      html("span", { class: "muted" }, "精选分 ", html("span", { class: "mono" }, item.score.toFixed(1)))),
    html("p", { class: "story-summary" }, item.summary_zh ?? item.summary),
    item.why_it_matters ? html("p", { class: "story-why" }, html("strong", {}, "选型判断"), item.why_it_matters) : null,
    html("div", { class: "byline story-links" }, ...evidenceLinks(item.evidence, sources, true),
      matchingTarget(context, item) ? action("查看对应记录", () => openRelated(item),
        { class: "text-action", "data-related": true }) : null));
}

function ruler(board: Cohort, score: number, style: string) {
  const marker = 1 + 98 * scoreRuler(board)(score);
  return svg("svg", { class: "leader-ruler", viewBox: "0 0 100 9", preserveAspectRatio: "none", style, "aria-hidden": "true" },
    svg("path", { class: "ruler-track", d: "M1 5.5H99M1 3v5M25.5 3v5M50 3v5M74.5 3v5M99 3v5" }),
    svg("path", { class: "ruler-score", d: "M1 5.5H" + marker.toFixed(2) }),
    svg("path", { class: "ruler-marker", d: "M" + marker.toFixed(2) + " 1v8" }));
}

function leaders(context: ViewContext, openBoard: (id: string) => void) {
  const entry = context.state.modules.benchmarks;
  const boards = representativeBoards(entry.snapshot?.cohorts ?? []);
  return html("section", { class: "leader-section", "aria-labelledby": "leader-title" },
    html("header", { class: "rule-head" }, html("h2", { id: "leader-title" }, "榜首阶梯"),
      html("span", { class: "mono small muted" }, boards.length, " 榜")),
    moduleNotice(entry, context),
    boards.length ? html("ul", { class: "leader-list" }, ...boards.map((board) => {
      const run = rankRuns(board).find(({ run }) => run.score !== null)?.run;
      const league = benchmarkBrand(board.benchmark.id);
      const brand = run ? runBrand(run) : league;
      const url = new URL(location.href);
      url.hash = "benchmarks";
      url.searchParams.set("board", board.id);
      const link = html("a", { class: "leader-link", href: url.href, "data-open-board": board.id, style: brandStyle(brand) },
        html("span", { class: "leader-label" }, html("span", {}, league.id === board.benchmark.id
          ? league.label : board.benchmark.name), icon("arrow")),
        html("span", { class: "leader-reading" }, html("span", { class: "leader-name" }, brandIcon(brand),
          html("span", {}, html("strong", {}, run?.model?.name ?? run?.harness?.name ?? "暂无得分"),
            run?.model && run.harness ? html("span", { class: "leader-harness" }, " · ", run.harness.name) : null)),
        html("span", { class: "mono leader-score" }, formatScore(run?.score ?? null, board))),
        run?.score != null ? ruler(board, run.score, brandStyle(brand)) : null);
      link.addEventListener("click", (event) => {
        if (event.button !== 0 || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
        event.preventDefault();
        openBoard(board.id);
      });
      return html("li", {}, link);
    })) : entry.snapshot ? empty() : unavailable(entry, context),
    boards.length ? html("p", { class: "small muted leader-note" }, "标尺按各榜量表绘制，得分限同榜比较。") : null);
}

function hotExtensions(context: ViewContext) {
  const snapshot = context.state.modules.extensions.snapshot;
  const top = snapshot ? extensionHighlights(snapshot, context.domain?.source_health ?? []) : [];
  if (!top.length) return null;
  const url = new URL(location.href);
  url.hash = "extensions";
  url.searchParams.delete("board");
  return html("section", { class: "skills-brief", "aria-labelledby": "skills-brief-title" },
    html("header", { class: "rule-head" }, html("h2", { id: "skills-brief-title" }, "热门 Skills / MCP"),
      html("a", { href: url.href, class: "text-action" }, "扩展库", icon("arrow"))),
    html("ol", { class: "skill-list" }, ...top.map(({ item, value, metric }, index) => html("li", {},
      html("span", { class: "mono small muted" }, String(index + 1).padStart(2, "0")),
      externalLink(item.upstream_url, item.name) ?? item.name,
      html("span", { class: "mono", title: metric }, value))),
    ));
}

function briefAlerts(snapshot: Digest, context: ViewContext) {
  if (!snapshot.alerts.length) return null;
  const sources = context.domain?.source_health ?? [];
  return html("section", { class: "brief-alerts", "aria-labelledby": "brief-alerts-title" },
    html("div", { class: "rule-head" }, html("h2", { id: "brief-alerts-title" }, "关键异动")),
    ...snapshot.alerts.map((event) => {
      const [symbol, label, tone] = kinds[event.kind];
      const jump = action("", () => focusAndScroll(document.getElementById("brief-" + event.digest_item_id)),
        { class: "alert-action", "data-alert": event.kind });
      jump.append(icon(symbol), html("strong", {}, event.title), icon("arrow"));
      return html("article", { class: "brief-alert" }, html("span", { class: "small " + tone }, label),
        jump, html("p", {}, event.summary), html("p", { class: "muted small" }, "比较基线 · " + event.baseline),
        html("div", { class: "byline" }, ...evidenceLinks(event.evidence, sources, true)));
    }));
}

export function briefing(context: ViewContext, openRelated: (item: DigestItem) => void, openBoard: (id: string) => void,
  pipelinePulse: HTMLElement) {
  const entry = context.state.modules.digest;
  const snapshot = entry.snapshot;
  if (!snapshot) return [hero("头版简报", "digest", context), unavailable(entry, context), pipelinePulse];
  const zone = context.domain?.timezone ?? "UTC";
  const isToday = snapshot.snapshot_date === dateInZone(context.now(), zone);
  const [cover, ...more] = snapshot.items.slice(0, snapshot.daily_limit);
  const editorial = snapshot.executive_summary ? html("section", { class: "editorial", "aria-labelledby": "editorial-title" },
    html("header", { class: "editorial-header" },
      html("h2", { id: "editorial-title" }, isToday ? "今日研判" : "本期研判"),
      snapshot.llm_model ? html("span", { class: "mono" }, snapshot.llm_model) : null),
    html("p", {}, snapshot.executive_summary)) : null;
  const feed = more.length ? html("section", { class: "brief-feed", "aria-labelledby": "brief-feed-title" },
    html("div", { class: "rule-head" }, html("h2", { id: "brief-feed-title" }, "本期精选")),
    html("ol", { class: "brief-list", start: 2 }, ...more.map((item) =>
      html("li", {}, html("span", { class: "mono brief-rank" }, String(item.rank).padStart(2, "0")),
        story(item, context, openRelated))))) : null;
  const weights = html("details", { class: "brief-weights" }, summarize(html("span", {}, "简报评分权重 ",
      html("span", { class: "small mono muted" }, snapshot.scoring_version))),
    html("dl", {}, ...(Object.keys(dimensions) as (keyof typeof dimensions)[]).map((key) => html("div", {},
      html("dt", {}, dimensions[key]), html("dd", { class: "mono" }, snapshot.weights_pct[key], "%")))));
  return [
    html("h1", { class: "sr-only" }, "头版简报"),
    moduleNotice(entry, context),
    html("div", { class: "front-page" }, html("div", { class: "editorial-column" }, editorial,
      cover ? story(cover, context, openRelated, true) : empty()),
    html("aside", { class: "editorial-aside", "aria-label": "榜单与扩展速览" },
      leaders(context, openBoard), hotExtensions(context))),
    html("div", { class: "front-continuation" }, feed, briefAlerts(snapshot, context)),
    html("div", { class: "brief-notes" }, context.domain ? health(context) : null, pipelinePulse, weights),
  ];
}

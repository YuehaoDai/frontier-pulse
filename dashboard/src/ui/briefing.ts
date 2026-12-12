import { rankRuns, representativeBoards } from "../analytics.ts";
import { dateInZone } from "../data/primitives.ts";
import type { Cohort, Digest } from "../data/module-schemas.ts";
import { publicHttps } from "../data/security.ts";
import { writeRoute } from "../navigation.ts";
import type { ViewContext } from "./context.ts";
import { hero, moduleNotice, unavailable } from "./context.ts";
import { action, empty, evidenceLinks, externalLink, focusAndScroll, html, icon, summarize, svg, timestamp } from "./dom.ts";

import { benchmarkBrand, brandIcon, brandStyle, runBrand } from "./brands.ts";
import { formatScore, scoreRuler } from "./chart.ts";
import { extensionHighlights } from "./extensions.ts";

type DigestItem = Digest["items"][number];
type Milestone = NonNullable<NonNullable<DigestItem["evolution"]>["previous"]>;
type BriefingNavigation = {
  targetItem: string | null;
  returnLatest: () => void;
};
const kinds = {
  new_leader: ["bench", "新榜首", "accent"],
  value_breakthrough: ["radar", "性价比突破", "info"],
  rising_extension: ["spark", "本周黑马", "caution"],
} as const;
const labels = { benchmarks: "榜单", extensions: "扩展", ecosystem: "生态" };
const shortDimensions = {
  novelty: "前沿", utility: "实用", authority: "权威", value: "性价比", safety: "安全",
} as const;

function scoreBreakdown(scores: DigestItem["scores"]) {
  const parts = (Object.keys(shortDimensions) as (keyof typeof shortDimensions)[])
    .map((key) => shortDimensions[key] + " " + Math.round(scores[key]));
  return html("span", { class: "story-scores mono small muted", "data-story-scores": true }, parts.join(" · "));
}

function formatBriefingMarkdown(snapshot: Digest) {
  const lines = ["# Frontier Pulse 每日简报 · " + snapshot.snapshot_date, ""];
  if (snapshot.executive_summary) {
    lines.push("## 当日研判", "", snapshot.executive_summary, "");
  }
  for (const item of snapshot.items.slice(0, snapshot.daily_limit)) {
    lines.push("### " + item.rank + ". " + (item.title_zh ?? item.title) + " (" + item.score.toFixed(1) + " 分)");
    lines.push("", item.summary_zh ?? item.summary);
    if (item.why_it_matters) lines.push("", "- 选型判断：" + item.why_it_matters);
    const urls = item.evidence
      .filter((ev) => ev.kind === "primary")
      .map((ev) => publicHttps(ev.source_url))
      .filter((url): url is string => Boolean(url));
    if (urls.length) lines.push("- 一手证据：" + urls.join(" · "));
    lines.push("");
  }
  return lines.join("\n").trim() + "\n";
}

function copyBriefingAction(snapshot: Digest, context: ViewContext) {
  if (!snapshot.items.length) return null;
  const markdown = formatBriefingMarkdown(snapshot);
  const field = html("textarea", { readonly: true, rows: 4, class: "mono copy-text",
    "aria-label": "本期简报 Markdown 原文" });
  field.value = markdown;
  const fallback = html("div", { class: "command-fallback", hidden: true }, field,
    html("p", { class: "small muted" }, "选择原文并用系统快捷键复制。"));
  const button = action("", () => {
    void (async () => {
      try {
        if (!navigator.clipboard) throw new Error("Clipboard unavailable");
        await navigator.clipboard.writeText(markdown);
        if (!button.isConnected) return;
        label.textContent = "已复制简报";
        context.announce("本期简报 Markdown 已复制");
      } catch {
        if (!button.isConnected) return;
        fallback.hidden = false;
        field.focus();
        field.select();
        context.announce("剪贴板不可用。已显示本期简报 Markdown 原文");
      }
    })();
  }, { class: "control brief-copy", "data-copy-briefing": true, "aria-label": "复制本期简报 Markdown" });
  const label = html("span", {}, "复制简报 Markdown");
  button.append(icon("copy"), label);
  return html("div", { class: "brief-export" },
    html("div", { class: "brief-export-bar" },
      html("span", { class: "small muted mono" }, "收录 " + Math.min(snapshot.items.length, snapshot.daily_limit) + " 条一手情报"),
      button),
    fallback);
}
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

function milestoneLink(milestone: Milestone, domain: string, label: string) {
  const url = new URL(location.pathname, location.href);
  writeRoute(url, domain, "briefing", milestone.date, milestone.item_id);
  return html("a", { class: "text-action", href: url.search + url.hash, "data-edition-link": true },
    label, icon("arrow"));
}

function storyHistory(evolution: NonNullable<DigestItem["evolution"]>, domain: string) {
  const { previous, recent_milestones, history_count } = evolution;
  if (!previous) return null;
  const date = (milestone: Milestone) => html("time", { class: "mono", datetime: milestone.date }, milestone.date);
  return html("div", { class: "story-evolution" },
    html("p", { class: "evolution-reference" }, html("strong", {}, "上次重大更新"), date(previous),
      html("span", {}, "「" + previous.title + "」")),
    html("div", { class: "evolution-links" }, milestoneLink(previous, domain, "查看该期报道"),
      externalLink(previous.evidence_url, "一手原文")),
    recent_milestones.length >= 2 ? html("details", { class: "evolution-trail" },
      summarize("查看全部 " + (history_count - 1) + " 条历史里程碑"),
      history_count - 1 > recent_milestones.length ? html("p", { class: "small muted" },
        "此处列出最近 " + recent_milestones.length + " 条") : null,
      html("ol", {}, ...recent_milestones.map((milestone) => html("li", {},
        html("p", { class: "evolution-reference" }, date(milestone), html("strong", {}, milestone.title)),
        html("p", { class: "muted" }, milestone.summary), milestoneLink(milestone, domain, "直达该期"))))) : null);
}

function story(item: DigestItem, context: ViewContext, openRelated: (item: DigestItem) => void,
  navigation: BriefingNavigation, cover = false) {
  const { state, domain } = context;
  const sources = domain?.source_health ?? [];
  const evolution = item.evolution;
  const located = state.isHistorical && navigation.targetItem === item.id;
  return html("article", { id: "brief-" + item.id, class: cover ? "cover-story" : "brief-story", tabindex: -1 },
    located ? html("div", { class: "archive-return" },
      html("span", {}, "已定位至 ", html("time", { class: "mono", datetime: state.selectedDate }, state.selectedDate), " 期报道"),
      action("返回最新一期（" + state.latestDate + "）", navigation.returnLatest,
        { class: "text-action", "data-return-latest": true })) : null,
    html(cover ? "h2" : "h3", { class: "story-title" }, item.title_zh ?? item.title),
    html("div", { class: "story-meta" },
      html("span", { class: "story-section" }, cover ? "头版 · " + labels[item.module] : labels[item.module]),
      html("span", { class: "muted" }, "精选分 ", html("span", { class: "mono" }, item.score.toFixed(1))),
      evolution ? html("span", { class: "story-stage" }, evolution.subject_label, " · ",
        html("strong", {}, evolution.stage_label)) : null,
      scoreBreakdown(item.scores)),
    html("p", { class: "story-summary" }, item.summary_zh ?? item.summary),
    evolution?.delta_note ? html("p", { class: "story-delta" },
      html("strong", {}, "时间线变化"), evolution.delta_note) : null,
    item.why_it_matters ? html("p", { class: "story-why" }, html("strong", {}, "选型判断"), item.why_it_matters) : null,
    evolution && domain ? storyHistory(evolution, domain.domain) : null,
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
      writeRoute(url, context.domain?.domain ?? null, "benchmarks", context.state.selectedDate);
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
  writeRoute(url, context.domain?.domain ?? null, "extensions", context.state.selectedDate);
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
  pipelinePulse: HTMLElement, navigation: BriefingNavigation) {
  const entry = context.state.modules.digest;
  const snapshot = entry.snapshot;
  if (!snapshot) return [hero("头版简报", "digest", context), unavailable(entry, context), pipelinePulse];
  const zone = context.domain?.timezone ?? "UTC";
  const isToday = !context.state.isHistorical && snapshot.snapshot_date === dateInZone(context.now(), zone);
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
        story(item, context, openRelated, navigation))))) : null;
  const weights = html("details", { class: "brief-weights" }, summarize(html("span", {}, "简报评分权重 ",
      html("span", { class: "small mono muted" }, snapshot.scoring_version))),
    html("dl", {}, ...(Object.keys(dimensions) as (keyof typeof dimensions)[]).map((key) => html("div", {},
      html("dt", {}, dimensions[key]), html("dd", { class: "mono" }, snapshot.weights_pct[key], "%")))));
  return [
    html("h1", { class: "sr-only" }, "头版简报"),
    moduleNotice(entry, context),
    html("div", { class: "front-page" }, html("div", { class: "editorial-column" },
      copyBriefingAction(snapshot, context),
      editorial,
      cover ? story(cover, context, openRelated, navigation, true) : empty()),
    html("aside", { class: "editorial-aside", "aria-label": "榜单与扩展速览" },
      leaders(context, openBoard), hotExtensions(context))),
    html("div", { class: "front-continuation" }, feed, briefAlerts(snapshot, context)),
    html("div", { class: "brief-notes" }, context.domain ? health(context) : null, pipelinePulse, weights),
  ];
}

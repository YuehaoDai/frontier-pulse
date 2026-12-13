import { isArsenalStatus } from "../arsenal.ts";
import type { Arsenal } from "../arsenal.ts";
import { dateInZone } from "../data/primitives.ts";
import type { Ecosystem, Tool } from "../data/module-schemas.ts";
import { categoryFilters, categoryKey, categoryLabel, categoryLabels, statuses } from "../taxonomy.ts";
import { hero, moduleNotice, unavailable } from "./context.ts";
import type { ViewContext } from "./context.ts";
import { action, empty, evidenceLinks, externalLink, focusAndScroll, html, icon, options, summarize, toggleGroup } from "./dom.ts";

const views = { trending: "热点异动", official: "官方与版本", directory: "工具名录" } as const;
type RadarView = keyof typeof views;
export type ToolFilters = { view: RadarView; category: string; status: string; search: string; target: string | null };
export const toolFilters = (): ToolFilters => ({
  view: "trending", category: "all", status: "all", search: "", target: null,
});

type ToolEvent = Ecosystem["events"][number];
const relationTypes = { alternative_to: "替代", integrates_with: "集成", related_to: "相关" };
const arsenalLabels = { ...statuses, dropped: "弃用" };
const whole = new Intl.NumberFormat("en-US");
const compact = new Intl.NumberFormat("en-US", { maximumFractionDigits: 1, notation: "compact" });
const windowLabels = { day: "今日", week: "本周", snapshot: "跨快照" };
const placeholders = /公开信源未提供简介|Hacker News 发现线索|^官方站点.*（Sitemap）|发布版本\s+\S+。?$|默认分支的最新提交为/;
const prerelease = /(?:^|[.+_-])(?:alpha|beta|rc|preview|nightly|canary|dev|pre)(?:[.+_\d-]|$)/i;
const isRelease = (event: ToolEvent) => event.signal_kind === "release_highlight" || event.kind === "release";
const isOfficial = (event: ToolEvent) => event.signal_kind === "official_update" ||
  (!event.signal_kind && event.kind !== "release");

function eventTiming(event: ToolEvent) {
  const primary = event.evidence.filter((proof) => proof.kind === "primary");
  const time = (proof: ToolEvent["evidence"][number]) => proof.published_at ?? proof.observed_at;
  const proof = (primary.length ? primary : event.evidence).reduce((newest, candidate) =>
    Date.parse(time(candidate)) > Date.parse(time(newest)) ? candidate : newest);
  return { event, date: time(proof), observed: !proof.published_at };
}

export function isDirectoryTool(tool: Tool, events: ToolEvent[]) {
  if (tool.verification_status) return tool.verification_status !== "community_signal";
  if (placeholders.test(tool.summary) || events.some((event) => event.signal_kind === "official_update")) return false;
  if (tool.relations.length) return true;
  return tool.evidence.some(({ source_id }) =>
    !/^(?:hacker_news_algolia|ainews|smol_ai_news)$|_sitemap$/.test(source_id));
}

export function releaseOrArticle(event: ToolEvent) {
  return (isRelease(event) || isOfficial(event))
    && !placeholders.test(event.summary)
    && !prerelease.test(event.version ?? "")
    && !/^merge (?:pull request|branch)\b/i.test(event.title);
}

function highlights(lines: string[], label?: string) {
  if (!lines.length) return null;
  const list = html("ul", { class: "radar-highlights" }, ...lines.map((line) => html("li", {}, line)));
  return label ? html("div", { class: "radar-notes" }, html("h4", {}, label), list) : list;
}

function popularity(tool: Tool) {
  const { stars, stars_delta: gain, delta_window: window } = tool;
  return html("div", { class: "radar-metrics", "aria-label": "GitHub 异动" },
    stars == null ? null : html("span", { class: "radar-metric mono", title: whole.format(stars) + " 星标" },
      "★ " + compact.format(stars).toLowerCase()),
    gain != null && window ? html("span", { class: "radar-metric radar-gain mono" },
      windowLabels[window] + " " + (gain > 0 ? "+" : "") + whole.format(gain)) : null,
    tool.evidence.some((proof) => proof.source_id === "hacker_news_algolia") ?
      html("span", { class: "radar-metric" }, "HN 共振") : null);
}

function hotSourceLinks(tool: Tool, sources: NonNullable<ViewContext["domain"]>["source_health"]) {
  return tool.evidence.map((proof) => {
    if (!proof.source_url || proof.source_url === tool.upstream_url) return null;
    const url = new URL(proof.source_url);
    const window = url.searchParams.get("since");
    const label = proof.source_id === "hacker_news_algolia" ? "HN 讨论" :
      window === "daily" && url.pathname === "/trending" ? "GitHub 日榜" :
      window === "weekly" && url.pathname === "/trending" ? "GitHub 周榜" :
      url.hostname === "api.github.com" && url.pathname === "/search/repositories" ? "GitHub Search" :
      sources.find((source) => source.source_id === proof.source_id)?.label ?? proof.source_id;
    return externalLink(proof.source_url, label);
  });
}

export function ecosystem(context: ViewContext, filter: ToolFilters, arsenal: Arsenal) {
  const entry = context.state.modules.ecosystem;
  const lead = [hero("工具雷达", "ecosystem", context), moduleNotice(entry, context)];
  const snapshot = entry.snapshot;
  if (!snapshot) return [...lead, unavailable(entry, context)];
  const { tools: snapshotTools, events: snapshotEvents } = snapshot;

  const domain = context.domain?.domain ?? "";
  const sources = context.domain?.source_health ?? [];
  const zone = context.domain?.timezone ?? "UTC";
  const labels = categoryLabels(domain, "ecosystem");
  const allTools = new Map(snapshotTools.map((tool) => [tool.id, tool]));
  const toolSearchIndex = new Map(snapshotTools.map((tool) => [
    tool.id,
    [tool.name, tool.repository ?? "", tool.language ?? "", tool.license ?? "",
      categoryLabel(labels, tool.category_id), tool.summary, tool.verdict ?? "", ...(tool.highlights ?? [])]
      .join(" ").toLocaleLowerCase(),
  ]));
  const eventSearchIndex = new Map(snapshotEvents.map((event) => {
    const parent = allTools.get(event.tool_id);
    return [
      event.id,
      [event.title, event.version ?? "", event.summary, parent?.name ?? "", ...(event.highlights ?? [])]
        .join(" ").toLocaleLowerCase(),
    ];
  }));
  const byTool = new Map<string, ToolEvent[]>();
  for (const event of snapshotEvents) {
    const prior = byTool.get(event.tool_id);
    if (prior) prior.push(event);
    else byTool.set(event.tool_id, [event]);
  }
  const hotTools = snapshotTools.filter((tool) => tool.verification_status === "verified_hot")
    .sort((a, b) => (b.momentum_score ?? 0) - (a.momentum_score ?? 0) ||
      (b.stars_delta ?? 0) - (a.stars_delta ?? 0) || a.name.localeCompare(b.name));
  const directory = snapshotTools.filter((tool) => isDirectoryTool(tool, byTool.get(tool.id) ?? []))
    .sort((a, b) => a.name.localeCompare(b.name, "zh-CN"));
  const ids = directory.map((tool) => tool.category_id);
  const usedTopics = new Set(ids.map((id) => categoryKey(labels, id)));
  const choices = Object.fromEntries(Object.entries(categoryFilters(labels, ids, "全部主题"))
    .filter(([key]) => key === "all" || usedTopics.has(key)));
  if (!Object.hasOwn(choices, filter.category)) filter.category = "all";

  const target = snapshotEvents.find((event) => event.id === filter.target);
  filter.target = null;
  if (target) filter.view = target.signal_kind === "trending_surge" ? "trending" : "official";
  const content = html("section", { id: "radar-content", class: "radar-content",
    "aria-label": views[filter.view] });
  const count = html("span", { class: "small mono muted", role: "status" });
  const search = html("input", {
    id: "ecosystem-search",
    type: "search",
    placeholder: "搜索工具、仓库或发布说明",
    "aria-label": "搜索工具雷达",
  });
  search.value = filter.search;
  search.addEventListener("input", () => {
    filter.search = search.value;
    render();
  });
  const clearSearch = () => action("清除搜索", () => {
    filter.search = "";
    search.value = "";
    render();
    search.focus();
  }, { class: "text-action", "data-clear-ecosystem-search": true });
  const navigation = toggleGroup("工具雷达视图", "radar-view", views, filter.view, (value) => {
    selectView(value as RadarView);
  });
  const topic = toggleGroup("工具主题", "eco-category", choices, filter.category, (value) => {
    filter.category = value;
    renderDirectory();
  });
  const status = toggleGroup("个人武器库状态", "arsenal-filter",
    { all: "全部状态", ...arsenalLabels }, filter.status, (value) => {
      filter.status = value;
      renderDirectory();
    });
  const tools = html("div", { id: "tool-list", class: "radar-list" });

  function selectView(view: RadarView) {
    filter.view = view;
    navigation.select(view);
    content.setAttribute("aria-label", views[view]);
    render();
  }

  function stateControl(tool: Tool, onChange?: (value: string) => void) {
    const current = arsenal.get(domain, tool.id);
    const update = html("select", { class: "control", "data-tool-status": tool.id, "data-state": current,
      "aria-label": "更新 " + tool.name + " 的武器库状态" });
    options(update, Object.entries(arsenalLabels), current);
    update.addEventListener("change", () => {
      const value = update.value;
      if (!isArsenalStatus(value)) return;
      const saved = arsenal.set(domain, tool.id, value);
      update.dataset.state = value;
      onChange?.(value);
      context.announce(tool.name + " 已设为" + arsenalLabels[value] + (saved ? "" : "，仅在本次打开时有效"));
    });
    return html("div", { class: "tool-state" },
      onChange ? null : html("span", { class: "radar-state-label small muted" }, "武器库状态"),
      update);
  }

  function hotRow(tool: Tool) {
    const event = byTool.get(tool.id)?.find((item) => item.signal_kind === "trending_surge");
    const contextNotes = tool.why_trending?.split(" · ")
      .filter((part) => !/^(?:总星标 [\d,]+|(?:今日|本周|跨快照) [+-][\d,]+ ★)$/.test(part)).join(" · ");
    const notes = tool.highlights ?? [];
    return html("article", { class: "radar-hot", tabindex: -1, "data-tool-card": tool.id,
      "data-tool-event": event?.id },
      html("header", { class: "radar-hot-head" },
        html("div", {},
          html("div", { class: "radar-topic small" }, categoryLabel(labels, tool.category_id)),
          html("h3", {}, externalLink(tool.upstream_url, tool.name) ?? tool.name),
          popularity(tool)),
        stateControl(tool)),
      html("div", { class: "radar-hot-body", "data-has-notes": notes.length ? "true" : null },
        html("div", { class: "radar-description" },
          html("p", { class: "radar-intro" }, tool.summary),
          tool.verdict ? html("p", { class: "radar-verdict" }, html("strong", {}, "价值判断"), " ", tool.verdict) : null,
          contextNotes ? html("p", { class: "radar-why" }, contextNotes) : null),
        highlights(notes, "核心亮点")),
      html("div", { class: "radar-meta byline" },
        tool.language ? html("span", {}, tool.language) : null,
        tool.license ? html("span", {}, tool.license) : null,
        tool.forks == null ? null : html("span", {}, "Forks " + whole.format(tool.forks)),
        ...hotSourceLinks(tool, sources)));
  }

  function timelineRow({ event, date, observed }: ReturnType<typeof eventTiming>) {
    const day = dateInZone(Date.parse(date), zone);
    const tool = allTools.get(event.tool_id);
    const notes = (event.highlights ?? []).filter((line) => line !== event.summary);
    return html("li", { class: "radar-event", "data-tool-event": event.id, tabindex: -1 },
      html("div", { class: "radar-date" },
        html("time", { class: "mono", datetime: date, title: date }, day.slice(5).replace("-", ".")),
        html("span", { class: "small muted" }, observed ? "收录" : day.slice(0, 4))),
      html("article", {},
        html("div", { class: "radar-byline byline" },
          tool && tool.name !== event.title ? html("span", { class: "radar-topic" }, tool.name) : null,
          event.version && event.version !== event.title ? html("span", { class: "mono" }, event.version) : null,
          event.metrics_summary ? html("span", { class: "muted" }, event.metrics_summary) : null),
        html("h3", {}, event.title),
        html("p", { class: "radar-summary" }, event.summary),
        highlights(notes),
        html("div", { class: "byline" }, ...evidenceLinks(event.evidence, sources))));
  }

  function renderOfficial() {
    const query = filter.search.trim().toLocaleLowerCase();
    const events = snapshotEvents.filter((event) =>
      (event === target || releaseOrArticle(event)) &&
      (!query || (eventSearchIndex.get(event.id)?.includes(query) ?? false)))
      .map(eventTiming).sort((a, b) =>
        Date.parse(b.date) - Date.parse(a.date) || a.event.id.localeCompare(b.event.id));
    const releaseRepos = new Set<string>();
    const releases = events.filter(({ event }) => {
      if (!isRelease(event) || (releaseRepos.has(event.tool_id) && event !== target)) return false;
      releaseRepos.add(event.tool_id);
      return true;
    });
    const articles = events.filter(({ event }) => !isRelease(event));
    count.textContent = releases.length + articles.length + " 条";
    if (query && !releases.length && !articles.length) {
      content.replaceChildren(empty("没有匹配的官方文章或版本更新", clearSearch()));
      return;
    }
    const column = (name: string, rows: typeof events, noItems: string) => html("section", {},
      html("h2", { class: "radar-section-title" }, name),
      rows.length ? html("ol", { class: "radar-timeline" }, ...rows.map(timelineRow)) : empty(noItems));
    content.replaceChildren(html("div", { class: "radar-official-grid" },
      column("官方文章", articles, "暂无官方文章"), column("版本更新", releases, "暂无正式版本更新")));
  }

  function directoryRow(tool: Tool) {
    const relations = tool.relations.map((item) =>
      html("details", { class: "tool-relation" },
        summarize(relationTypes[item.type] + " · " + (allTools.get(item.target_tool_id)?.name ?? "")),
        html("div", { class: "relation-detail small" }, html("strong", {}, item.criterion), html("p", {}, item.summary),
          html("div", { class: "byline" }, ...evidenceLinks(item.evidence, sources)))));
    return html("article", { class: "tool-row", "data-tool-card": tool.id, tabindex: -1 },
      html("div", { class: "tool-main" },
        html("h3", {}, externalLink(tool.upstream_url, tool.name) ?? tool.name),
        html("p", {}, tool.summary),
        html("div", { class: "byline" },
          html("span", { class: "radar-topic" }, categoryLabel(labels, tool.category_id)),
          tool.language ? html("span", {}, tool.language) : null,
          tool.stars == null ? null : html("span", { class: "mono" }, "★ " + whole.format(tool.stars)))),
      stateControl(tool, (value) => {
        if (filter.status === "all" || value === filter.status) return;
        renderDirectory();
        focusAndScroll(status.button(filter.status));
      }),
      relations.length ? html("div", { class: "relations" }, ...relations) : null);
  }

  function renderDirectory() {
    const query = filter.search.trim().toLocaleLowerCase();
    const selected = directory.filter((tool) =>
      (filter.category === "all" || categoryKey(labels, tool.category_id) === filter.category) &&
      (filter.status === "all" || arsenal.get(domain, tool.id) === filter.status) &&
      (!query || (toolSearchIndex.get(tool.id)?.includes(query) ?? false)));
    count.textContent = selected.length + " 项";
    if (!directory.length) tools.replaceChildren(empty());
    else if (!selected.length) tools.replaceChildren(empty("没有匹配的工具", action("清除筛选", () => {
      Object.assign(filter, { category: "all", status: "all", search: "" });
      topic.select("all");
      status.select("all");
      search.value = "";
      renderDirectory();
      topic.button("all")?.focus();
    }, { class: "text-action" })));
    else tools.replaceChildren(...selected.map(directoryRow));
  }

  function render() {
    const query = filter.search.trim().toLocaleLowerCase();
    switch (filter.view) {
      case "official": renderOfficial(); break;
      case "directory":
        content.replaceChildren(html("div", { class: "directory-filters" },
          html("div", { class: "filter-line" }, topic.group),
          html("div", { class: "filter-line" }, status.group,
            html("span", { class: "small muted" }, "状态保存在此浏览器"))), tools);
        renderDirectory();
        break;
      case "trending": {
        const filteredHot = query
          ? hotTools.filter((tool) => toolSearchIndex.get(tool.id)?.includes(query) ?? false)
          : hotTools;
        count.textContent = filteredHot.length + " 个仓库";
        if (filteredHot.length) content.replaceChildren(...filteredHot.map(hotRow));
        else if (query && hotTools.length) content.replaceChildren(empty("没有匹配的热点仓库", clearSearch()));
        else {
          content.replaceChildren(empty("当期暂无记录｜暂无已核实热点", action("查看官方与版本", () => {
            selectView("official");
            navigation.button("official")?.focus();
          }, { class: "control" })));
        }
        break;
      }
    }
  }

  render();
  return [...lead, html("div", { class: "radar-navigation" }, navigation.group,
    html("div", { class: "radar-tools" },
      html("label", { class: "control searchbox radar-search" }, icon("search"), search),
      count)), content];
}

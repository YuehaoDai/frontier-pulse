import { isArsenalStatus } from "../arsenal.ts";
import type { Arsenal } from "../arsenal.ts";
import { dateInZone } from "../data/primitives.ts";
import type { Ecosystem, Tool } from "../data/module-schemas.ts";
import { categoryFilters, categoryKey, categoryLabel, categoryLabels, statuses } from "../taxonomy.ts";
import { hero, moduleNotice, unavailable } from "./context.ts";
import type { ViewContext } from "./context.ts";
import { action, empty, evidenceLinks, externalLink, focusAndScroll, html, options, summarize, toggleGroup } from "./dom.ts";

export type ToolFilters = { category: string; status: string; showPrereleases: boolean; directoryOpen: boolean; target: string | null };
export const toolFilters = (): ToolFilters => ({
  category: "all", status: "all", showPrereleases: false, directoryOpen: false, target: null,
});
const relationTypes = { alternative_to: "替代", integrates_with: "集成", related_to: "相关" };
const eventTypes = { release: "发布", capability: "能力", compatibility: "兼容性", security: "安全" };
type ToolEvent = Ecosystem["events"][number];

function lowSignal(event: ToolEvent) {
  return (event.kind === "release" && /(?:^|[.+-])(?:alpha|beta|rc|preview|nightly)(?:[.\d-]|$)/i.test(event.version ?? "")) ||
    /^merge (?:pull request|branch)\b/i.test(event.title);
}

const comparisons = [
  { name: "Ego Lite", entry: "独立 Chromium 浏览器", observation: "TaskSpace、操作轨迹与人机接管",
    use: "需要观察并接管的页面操作", url: "https://lite.ego.app/" },
  { name: "Playwright MCP", entry: "已连接的 MCP 客户端", observation: "可访问树、快照和浏览器操作",
    use: "用现有 MCP 客户端验证网页流程", url: "https://github.com/microsoft/playwright-mcp" },
  { name: "Paseo 内置浏览器", entry: "Paseo 工作区", observation: "共享标签、快照和日志",
    use: "本地服务及工作区代码的界面验收", url: "https://github.com/getpaseo/paseo/blob/main/public-docs/browser.zh-CN.md" },
];

function browserComparison() {
  return html("details", { class: "comparison", open: true },
    summarize(html("span", { class: "heading" }, "浏览器方案对照")),
    html("div", { class: "compare-grid" }, ...comparisons.map(({ name, entry, observation, use, url }) =>
      html("section", {}, html("h3", {}, name), html("dl", {},
        html("dt", {}, "使用入口"), html("dd", {}, entry),
        html("dt", {}, "可观察性"), html("dd", {}, observation),
        html("dt", {}, "适用场景"), html("dd", {}, use)), externalLink(url, "上游文档")))));
}

export function ecosystem(context: ViewContext, filter: ToolFilters, arsenal: Arsenal) {
  const entry = context.state.modules.ecosystem;
  const snapshot = entry.snapshot;
  const domain = context.domain?.domain ?? "";
  const sources = context.domain?.source_health ?? [];
  const labels = categoryLabels(domain, "ecosystem");
  const lead = hero("工具雷达", "ecosystem", context);
  const zone = context.domain?.timezone ?? "UTC";
  const ids = [
    ...(snapshot?.tools.map((tool) => tool.category_id) ?? []),
    ...(snapshot?.events.flatMap((event) => event.category_id ? [event.category_id] : []) ?? []),
  ];
  const usedTopics = new Set(ids.map((id) => categoryKey(labels, id)));
  const choices = Object.fromEntries(Object.entries(categoryFilters(labels, ids, "全部主题"))
    .filter(([key]) => key === "all" || usedTopics.has(key)));
  if (snapshot && !Object.hasOwn(choices, filter.category)) filter.category = "all";

  const count = html("span", { id: "eco-count", class: "small mono muted", role: "status" });
  const list = html("div", { id: "tool-list" });
  const eventCount = html("span", { class: "small mono muted", role: "status" });
  const timeline = html("ol", { class: "radar-timeline" });
  const continuation = html("ol", { class: "radar-timeline", start: 5, "aria-label": "更多更新" });
  const noEvents = empty("当前主题暂无更新");
  const allTools = new Map(snapshot?.tools.map((tool) => [tool.id, tool]));
  const eventsByTool = new Map<string, ToolEvent[]>();
  const events = (snapshot?.events ?? []).map((event) => {
    const matching = eventsByTool.get(event.tool_id);
    if (matching) matching.push(event);
    else eventsByTool.set(event.tool_id, [event]);
    const evidence = event.evidence.find((item) => item.kind === "primary" && item.published_at) ??
      event.evidence.find((item) => item.published_at) ?? event.evidence[0];
    const date = evidence.published_at ?? evidence.observed_at;
    return { event, date, observed: evidence.published_at === null, quiet: lowSignal(event) };
  }).sort((a, b) => Date.parse(b.date) - Date.parse(a.date) || a.event.id.localeCompare(b.event.id));
  const eventsFor = (tool: Tool) => eventsByTool.get(tool.id) ?? [];
  const eventTopic = (event: ToolEvent) => event.category_id ?? allTools.get(event.tool_id)?.category_id ?? null;
  const matchesTopic = (topic: string | null | undefined) => filter.category === "all" ||
    (topic != null && categoryKey(labels, topic) === filter.category);
  if (filter.target) {
    if (events.some(({ event, quiet }) => event.id === filter.target && quiet)) filter.showPrereleases = true;
    filter.target = null;
  }
  const prereleases = action("含预发布与例行提交", () => {
    filter.showPrereleases = !filter.showPrereleases;
    renderTimeline();
  }, { class: "filter", "data-radar-prereleases": true });
  const category = toggleGroup("更新主题", "eco-category", choices, filter.category, (value) => {
    filter.category = value;
    render();
  });
  const status = toggleGroup("个人武器库状态", "arsenal-filter", { all: "全部状态", ...statuses }, filter.status, (value) => {
    filter.status = value;
    renderDirectory();
  });
  const bar = html("div", { class: "filters radar-filters", "aria-label": "雷达筛选" },
    html("div", { class: "filter-line" }, category.group, events.some(({ quiet }) => quiet) ? prereleases : null));

  function renderTimeline() {
    const selected = events.filter(({ event, quiet }) => matchesTopic(eventTopic(event)) && (filter.showPrereleases || !quiet));
    timeline.hidden = !selected.length;
    noEvents.hidden = !!selected.length;
    eventCount.textContent = selected.length + " 条";
    prereleases.setAttribute("aria-pressed", String(filter.showPrereleases));
    const rows = selected.map(({ event, date, observed }) => {
      const topic = eventTopic(event);
      const day = dateInZone(Date.parse(date), zone);
      const tool = allTools.get(event.tool_id);
      const links = evidenceLinks(event.evidence, sources);
      return html("li", { class: "radar-event", "data-tool-event": event.id, tabindex: -1 },
        html("div", { class: "radar-date" }, html("time", { class: "mono", datetime: date, title: date }, day.slice(5).replace("-", ".")),
          html("span", { class: "small muted" }, observed ? "收录" : day.slice(0, 4))),
        html("article", {}, html("h3", {}, event.title),
          html("div", { class: "byline radar-byline" },
            topic ? html("span", { class: "radar-topic" }, categoryLabel(labels, topic)) : null,
            tool && tool.name !== event.title ? html("span", { class: "muted" }, tool.name) : null,
            event.version ? html("span", { class: "version-label mono" }, event.version) :
              html("span", { class: "muted" }, eventTypes[event.kind])),
          html("p", { class: "radar-summary" }, event.summary),
          html("div", { class: "byline" }, ...links)));
    });
    const featured = domain === "ai" ? 4 : rows.length;
    timeline.replaceChildren(...rows.slice(0, featured));
    continuation.hidden = rows.length <= featured;
    continuation.replaceChildren(...rows.slice(featured));
  }

  function row(tool: Tool) {
    const current = arsenal.get(domain, tool.id);
    const update = html("select", { class: "control", "data-tool-status": tool.id, "data-state": current,
      "aria-label": "更新 " + tool.name + " 状态" });
    options(update, Object.entries(statuses), current);
    update.addEventListener("change", () => {
      const value = update.value;
      if (!isArsenalStatus(value)) return;
      const saved = arsenal.set(domain, tool.id, value);
      if (filter.status !== "all" && value !== filter.status) {
        renderDirectory();
        focusAndScroll(status.button(filter.status));
      } else update.dataset.state = value;
      context.announce(tool.name + " 已设为" + statuses[value] + (saved ? "" : "，仅在本次打开时有效"));
    });
    const relations = tool.relations.map((item) =>
      html("details", { class: "tool-relation" },
        summarize(relationTypes[item.type] + " · " + allTools.get(item.target_tool_id)?.name),
        html("div", { class: "relation-detail small" }, html("strong", {}, item.criterion), html("p", {}, item.summary),
          html("div", { class: "byline" }, ...evidenceLinks(item.evidence, sources)))));
    const related = eventsFor(tool).filter((event) => matchesTopic(tool.category_id) || matchesTopic(eventTopic(event)));
    return html("article", { class: "tool-row", "data-tool-card": tool.id, tabindex: -1 },
      html("div", { class: "tool-main" }, html("h3", {}, tool.name), html("p", {}, tool.summary),
        html("div", { class: "byline" }, html("span", { class: "info" }, categoryLabel(labels, tool.category_id)),
          externalLink(tool.upstream_url, "上游来源"))),
      html("div", { class: "tool-state" }, update),
      relations.length ? html("div", { class: "relations" }, ...relations) : null,
      related.length ? html("details", { class: "tool-events", open: !matchesTopic(tool.category_id) },
        summarize(html("span", {}, "跟踪事件 · ", html("span", { class: "mono" }, related.length))),
        html("ul", {}, ...related.map((event) => html("li", {},
          html("strong", {}, event.title), html("p", { class: "muted small" }, event.summary),
          html("div", { class: "byline" }, event.category_id ? html("span", { class: "info" },
            categoryLabel(labels, event.category_id)) : null, eventTypes[event.kind], event.version,
            ...evidenceLinks(event.evidence, sources)))))) : null);
  }

  function renderDirectory() {
    if (!snapshot) return;
    const selected = snapshot.tools.filter((tool) =>
      (matchesTopic(tool.category_id) || eventsFor(tool).some((event) => matchesTopic(eventTopic(event)))) &&
      (filter.status === "all" || arsenal.get(domain, tool.id) === filter.status));
    count.textContent = selected.length + " 项";
    if (!snapshot.tools.length) list.replaceChildren(empty());
    else if (!selected.length) list.replaceChildren(empty("没有匹配结果", action("清除筛选", () => {
      Object.assign(filter, { category: "all", status: "all" });
      category.select(filter.category);
      status.select(filter.status);
      render();
      category.button(filter.category)?.focus();
    }, { class: "text-action" })));
    else list.replaceChildren(...selected.map(row));
  }

  function render() {
    renderTimeline();
    renderDirectory();
  }

  const tools = html("details", { class: "tool-directory", open: filter.directoryOpen },
    summarize(html("span", { class: "heading" }, "工具名录与个人状态 ", count)),
    html("div", { class: "filter-line directory-filters" }, status.group,
      html("span", { class: "small muted" }, "个人状态保存在本浏览器")), list);
  tools.addEventListener("toggle", () => {
    if (tools.isConnected) filter.directoryOpen = tools.open;
  });
  const directoryLink = action("", () => {
    tools.open = true;
    focusAndScroll(tools.querySelector("summary"));
  }, { class: "text-action small" });
  directoryLink.append("工具名录", html("span", { class: "sr-only" }, "与个人状态"));
  const updates = html("section", { class: "radar-updates", "aria-labelledby": "radar-title" },
    html("header", { class: "rule-head" }, html("h2", { id: "radar-title" }, "最新更新"),
      html("div", { class: "byline radar-tools-link" }, eventCount, snapshot?.tools.length ? directoryLink : null)),
    timeline, noEvents);
  render();
  return [lead, moduleNotice(entry, context), bar,
    snapshot ? html("div", { class: "ecosystem-split" }, updates,
      domain === "ai" ? html("aside", { class: "radar-aside" }, browserComparison()) : null) : unavailable(entry, context),
    snapshot ? html("div", { class: "radar-continuation" }, continuation, tools) : null];
}

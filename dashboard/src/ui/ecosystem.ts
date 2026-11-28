import { isArsenalStatus } from "../arsenal.ts";
import type { Arsenal } from "../arsenal.ts";
import type { Tool } from "../data/module-schemas.ts";
import { categoryFilters, categoryKey, categoryLabel, categoryLabels, statuses } from "../taxonomy.ts";
import { hero, moduleNotice, unavailable } from "./context.ts";
import type { ViewContext } from "./context.ts";
import { action, empty, evidenceLinks, externalLink, focusAndScroll, html, options, summarize, toggleGroup } from "./dom.ts";

export type ToolFilters = { category: string; status: string };
export const toolFilters = (): ToolFilters => ({ category: "all", status: "all" });
const relationTypes = { alternative_to: "替代", integrates_with: "集成", related_to: "相关" };
const eventTypes = { release: "发布", capability: "能力", compatibility: "兼容性", security: "安全" };

const comparisons = [
  { name: "Ego Lite", entry: "独立 Chromium 浏览器", observation: "TaskSpace、操作轨迹与人机接管",
    use: "需要观察并接管的页面操作", url: "https://lite.ego.app/" },
  { name: "Playwright MCP", entry: "已连接的 MCP 客户端", observation: "可访问树、快照和浏览器操作",
    use: "用现有 MCP 客户端验证网页流程", url: "https://github.com/microsoft/playwright-mcp" },
  { name: "Paseo 内置浏览器", entry: "Paseo 工作区", observation: "共享标签、快照和日志",
    use: "本地服务及工作区代码的界面验收", url: "https://github.com/getpaseo/paseo/blob/main/public-docs/browser.zh-CN.md" },
];

function browserComparison() {
  return html("details", { class: "panel comparison", open: true },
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
  const lead = hero("工具雷达", "Ecosystem & Arsenal", "ecosystem", context);
  const choices = categoryFilters(labels, [
    ...(snapshot?.tools.map((tool) => tool.category_id) ?? []),
    ...(snapshot?.events.flatMap((event) => event.category_id ? [event.category_id] : []) ?? []),
  ], "全部类目");
  if (snapshot && !Object.hasOwn(choices, filter.category)) filter.category = "all";

  const count = html("span", { id: "eco-count", class: "small muted", role: "status" });
  const list = html("div", { id: "tool-list" });
  const category = toggleGroup("生态类目", "eco-category", choices, filter.category, (value) => {
    filter.category = value;
    render();
  });
  const status = toggleGroup("个人武器库状态", "arsenal-filter", { all: "全部状态", ...statuses }, filter.status, (value) => {
    filter.status = value;
    render();
  });
  const bar = html("div", { class: "filters", "aria-label": "工具筛选" },
    html("div", { class: "filter-line" }, html("span", { class: "filter-label", "aria-hidden": "true" }, "类目"), category.group),
    html("div", { class: "filter-line" }, html("span", { class: "filter-label", "aria-hidden": "true" }, "个人状态"), status.group));

  const allTools = new Map(snapshot?.tools.map((tool) => [tool.id, tool]));
  const eventsFor = (tool: Tool) => snapshot?.events.filter((event) => event.tool_id === tool.id) ?? [];
  const matchesTopic = (topic: string | null | undefined) => filter.category === "all" ||
    (topic != null && categoryKey(labels, topic) === filter.category);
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
        render();
        focusAndScroll(status.button(filter.status));
      } else update.dataset.state = value;
      context.announce(tool.name + " 已设为" + statuses[value] + (saved ? "" : "，仅在本次打开时有效"));
    });
    const relations = tool.relations.map((item) =>
      html("details", { class: "tool-relation" },
        summarize(relationTypes[item.type] + " · " + allTools.get(item.target_tool_id)?.name),
        html("div", { class: "relation-detail small" }, html("strong", {}, item.criterion), html("p", {}, item.summary),
          html("div", { class: "byline" }, ...evidenceLinks(item.evidence, sources)))));
    const events = eventsFor(tool).filter((event) => matchesTopic(tool.category_id) || matchesTopic(event.category_id));
    return html("article", { class: "tool-row", "data-tool-card": tool.id, tabindex: -1 },
      html("div", { class: "tool-main" }, html("h3", {}, tool.name), html("p", {}, tool.summary),
        html("div", { class: "byline" }, html("span", { class: "info" }, categoryLabel(labels, tool.category_id)),
          externalLink(tool.upstream_url, "上游来源"))),
      html("div", { class: "tool-state" }, update),
      relations.length ? html("div", { class: "relations" }, ...relations) : null,
      events.length ? html("details", { class: "tool-events", open: !matchesTopic(tool.category_id) },
        summarize("跟踪事件 · " + events.length),
        html("ul", {}, ...events.map((event) => html("li", { "data-tool-event": event.id, tabindex: -1 },
          html("strong", {}, event.title), html("p", { class: "muted small" }, event.summary),
          html("div", { class: "byline" }, event.category_id ? html("span", { class: "info" },
            categoryLabel(labels, event.category_id)) : null, eventTypes[event.kind], event.version,
            ...evidenceLinks(event.evidence, sources)))))) : null);
  }

  function render() {
    if (!snapshot) return;
    const selected = snapshot.tools.filter((tool) =>
      (matchesTopic(tool.category_id) || eventsFor(tool).some((event) => matchesTopic(event.category_id))) &&
      (filter.status === "all" || arsenal.get(domain, tool.id) === filter.status));
    count.textContent = selected.length + " 项";
    if (!snapshot.tools.length) list.replaceChildren(empty());
    else if (!selected.length) list.replaceChildren(empty("没有匹配结果", action("清除筛选", () => {
      Object.assign(filter, toolFilters());
      category.select(filter.category);
      status.select(filter.status);
      render();
      category.button(filter.category)?.focus();
    }, { class: "text-action" })));
    else list.replaceChildren(...selected.map(row));
  }

  render();
  const tools = html("section", { class: "panel", "aria-labelledby": "radar-title" },
    html("header", { class: "panel-head" }, html("div", { class: "list-summary" },
      html("h2", { id: "radar-title" }, "生态工具"), count),
    html("span", { class: "small muted" }, "个人状态保存在本浏览器")), list);
  return [lead, moduleNotice(entry, context), bar,
    snapshot ? html("div", { class: "split ecosystem-split" }, tools, domain === "ai" ? browserComparison() : null)
      : unavailable(entry, context)];
}

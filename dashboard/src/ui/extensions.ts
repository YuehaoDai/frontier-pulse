import { installCommand } from "../data/security.ts";
import type { SourceHealth } from "../data/contract.ts";
import type { Extension, ExtensionRanking, Extensions } from "../data/module-schemas.ts";
import { categoryFilters, categoryKey, categoryLabel, categoryLabels, extensionTypes } from "../taxonomy.ts";
import { hero, moduleNotice, unavailable } from "./context.ts";
import type { ViewContext } from "./context.ts";
import { action, empty, evidenceLinks, externalLink, focusAndScroll, html, icon, summarize, timestamp, toggleGroup } from "./dom.ts";

const rankingLabels = { established: "热门扩展", rising: "本周黑马" } as const;
const metricLabels = { stars: "星标", installs: "安装", downloads: "下载" };
const popularityLabels = { stars: "星标", installs: "累计安装", trending: "近期安装", rank: "官方排行" };
const securityLabels = {
  reviewed: ["check", "已复核", "good"], needs_review: ["alert", "待复核", "caution"],
  unreviewed: ["shield", "未审计", "caution"], blocked: ["stop", "已阻止", "bad"],
} as const;
const formatCount = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 0 });
const pageSize = 24;

export type ExtensionFilters = {
  ranking: ExtensionRanking["kind"];
  type: string;
  category: string;
  security: string;
  search: string;
  page: number;
  target: string | null;
};
export const extensionFilters = (): ExtensionFilters => ({
  ranking: "established", type: "all", category: "all", security: "all", search: "", page: 1, target: null,
});

type Listing = { item: Extension; value: string | null; metric: string; rank: number | null;
  group: ExtensionRanking | "unranked" | null };

function listings(snapshot: Extensions, items: Extension[], ranking: ExtensionRanking["kind"], sources: SourceHealth[]) {
  const byId = new Map(items.map((item) => [item.id, item]));
  const ranked = new Set<string>();
  const rows: Listing[] = [];
  const popularity = (a: Extension, b: Extension) => Number(Boolean(b.popularity_metric)) -
    Number(Boolean(a.popularity_metric)) || (b.popularity_score ?? 0) - (a.popularity_score ?? 0) ||
    a.name.localeCompare(b.name, "zh-CN");
  const recommended = ranking === "established" && snapshot.extensions.some((item) => item.popularity_metric);

  if (recommended) {
    for (const item of items.filter((item) => item.popularity_metric).sort(popularity)) {
      const metric = item.popularity_metric!;
      const source = sources.find((source) => source.source_id === metric.source_id);
      const value = (metric.kind === "rank" ? "#" : "") + formatCount.format(metric.value);
      rows.push({ item, value, metric: [popularityLabels[metric.kind], source?.label].filter(Boolean).join(" · "),
        rank: null, group: null });
      ranked.add(item.id);
    }
  } else {
    for (const group of snapshot.ranking_groups.filter((item) => item.kind === ranking)) {
      for (const entry of group.entries) {
        const item = byId.get(entry.extension_id);
        if (!item) continue;
        const sign = ranking === "rising" && entry.value > 0 ? "+" : "";
        rows.push({ item, value: sign + formatCount.format(entry.value), metric: metricLabels[group.metric],
          rank: entry.rank, group });
        ranked.add(item.id);
      }
    }
  }
  for (const item of items.filter((item) => !ranked.has(item.id)).sort(popularity)) {
    rows.push({ item, value: null, metric: "", rank: null, group: "unranked" });
  }
  return rows;
}

export function extensionHighlights(snapshot: Extensions, sources: SourceHealth[]) {
  const items = snapshot.extensions.filter((item) => item.type === "skill" || item.type === "mcp");
  const seen = new Set<string>();
  return listings(snapshot, items, "established", sources).filter(({ item, value }) => {
    if (value === null || seen.has(item.id)) return false;
    seen.add(item.id);
    return true;
  }).slice(0, 6);
}

function securityDetail(entry: Extension, context: ViewContext) {
  const sources = context.domain?.source_health ?? [];
  const zone = context.domain?.timezone ?? "UTC";
  const { security, install } = entry;
  const [mark, label, tone] = securityLabels[security.status];
  const summary = summarize(html("span", { class: "risk-chip " + tone }, icon(mark), label));
  summary.title = security.summary;
  summary.setAttribute("aria-label", entry.name + " · " + label + " · 查看风险");

  const describe = (items: string[] | null) =>
    items === null ? "待核对" : items.length ? items.join("、") : "经核对无";
  const detail = html("div", { class: "risk-copy" }, html("p", {}, security.summary),
    html("dl", { class: "detail-grid small" },
      html("dt", {}, "文件与会话权限"), html("dd", {}, describe(security.permissions)),
      html("dt", {}, "数据访问"), html("dd", {}, describe(security.data_access)),
      html("dt", {}, "网络目标"), html("dd", {}, describe(security.network_targets)),
      html("dt", {}, "复核版本"), html("dd", {}, security.reviewed_version ?? "—"),
      html("dt", {}, "复核时间"), html("dd", {}, timestamp(security.reviewed_at, zone))),
    html("div", { class: "byline" }, ...evidenceLinks(security.evidence, sources)));
  const command = installCommand(entry);
  if (command && install) {
    const field = html("textarea", { readonly: true, rows: 2, class: "mono copy-text",
      "aria-label": entry.name + " 安装命令原文" });
    field.value = command;
    const fallback = html("div", { class: "command-fallback", hidden: true }, field,
      html("p", { class: "small muted" }, "选择原文并用系统快捷键复制。"));
    const copy = action("复制命令", () => {
      void (async () => {
        try {
          if (!navigator.clipboard) throw new Error("Clipboard unavailable");
          await navigator.clipboard.writeText(command);
          if (!copy.isConnected) return;
          copy.textContent = "已复制";
          context.announce(entry.name + " 安装命令已复制");
        } catch {
          if (!copy.isConnected) return;
          fallback.hidden = false;
          field.focus();
          field.select();
          context.announce("剪贴板不可用。已显示 " + entry.name + " 安装命令原文");
        }
      })();
    }, { "data-copy": entry.id, class: "control", "aria-label": "复制 " + entry.name + " 安装命令" });
    detail.append(html("div", { class: "byline install-line" }, copy,
      externalLink(install.upstream_url, "固定版本分发入口"),
      html("span", { class: "muted" }, "已核验 ", timestamp(install.verified_at, zone))), fallback);
  }
  return html("details", { class: "risk-note" }, summary, detail);
}

export function extensions(context: ViewContext, filter: ExtensionFilters) {
  const entry = context.state.modules.extensions;
  const snapshot = entry.snapshot;
  const lead = hero("扩展库", "extensions", context);
  const labels = categoryLabels(context.domain?.domain ?? "", "extensions");
  const ids = snapshot?.extensions.flatMap((item) => item.category_ids) ?? [];
  const choices = categoryFilters(labels, ids, "全部赛道");
  if (snapshot && !Object.hasOwn(choices, filter.category)) filter.category = "all";
  const securityChoices = {
    all: "全部状态",
    reviewed: "已复核",
    needs_review: "待复核",
    unreviewed: "未审计",
    blocked: "已阻止",
  };
  if (!Object.hasOwn(securityChoices, filter.security)) filter.security = "all";
  const searchIndex = new Map(
    (snapshot?.extensions ?? []).map((item) => [
      item.id,
      [item.name, item.publisher, item.summary, extensionTypes[item.type],
        ...item.category_ids, ...item.category_ids.map((id) => categoryLabel(labels, id))]
        .join(" ").toLocaleLowerCase(),
    ]),
  );

  const search = html("input", { id: "extension-search", type: "search", placeholder: "搜索扩展名称、发布者或用途",
    "aria-label": "搜索扩展" });
  search.value = filter.search;
  const title = html("h2", { id: "extension-title", tabindex: -1 }, rankingLabels[filter.ranking]);
  const count = html("span", { id: "extension-count", class: "small muted mono", role: "status" });
  const list = html("div", { id: "extension-list" });
  const pageLabel = html("span", { class: "mono", "data-extension-page": true, role: "status" });
  const previous = action("", () => turnPage(-1), { class: "control", "data-extension-prev": true });
  previous.append(icon("back"), "上一页");
  const next = action("", () => turnPage(1), { class: "control", "data-extension-next": true });
  next.append("下一页", icon("arrow"));
  const pager = html("nav", { class: "pager", "aria-label": "扩展分页", hidden: true }, previous, pageLabel, next);
  const sources = context.domain?.source_health ?? [];
  const zone = context.domain?.timezone ?? "UTC";
  let results: Listing[] = [];
  let totalPages = 1;
  function turnPage(offset: number) {
    filter.page += offset;
    renderPage();
    focusAndScroll(title);
  }
  function resetPage() {
    filter.page = 1;
    render();
  }
  const ranking = toggleGroup("榜型", "extension-ranking", rankingLabels, filter.ranking, (value) => {
    if (value === "rising" || value === "established") filter.ranking = value;
    resetPage();
  });
  const type = toggleGroup("扩展形态", "extension-type", { all: "全部", ...extensionTypes }, filter.type, (value) => {
    filter.type = value;
    resetPage();
  });
  const category = toggleGroup("扩展用途赛道", "extension-category", choices, filter.category, (value) => {
    filter.category = value;
    resetPage();
  });
  const securityFilter = toggleGroup("安全复核状态", "extension-security", securityChoices, filter.security, (value) => {
    filter.security = value;
    resetPage();
  });
  search.addEventListener("input", () => { filter.search = search.value; resetPage(); });

  const bar = html("div", { class: "filters", "aria-label": "扩展筛选" },
    html("div", { class: "filter-line" }, ranking.group,
      html("div", { class: "filter-pair" },
        html("span", { class: "filter-label", "aria-hidden": "true" }, "安全"), securityFilter.group)),
    html("div", { class: "filter-line" }, html("span", { class: "filter-label", "aria-hidden": "true" }, "形态"), type.group,
      html("label", { class: "control searchbox" }, icon("search"), search)),
    html("div", { class: "filter-line" }, html("span", { class: "filter-label", "aria-hidden": "true" }, "赛道"), category.group));
  const section = html("section", { class: "catalog-sheet", "aria-labelledby": "extension-title" },
    html("header", { class: "rule-head" }, title, count), list, pager);

  function render() {
    title.textContent = rankingLabels[filter.ranking];
    if (!snapshot) return;
    const query = filter.search.trim().toLocaleLowerCase();
    const items = snapshot.extensions.filter((item) =>
      (filter.type === "all" || filter.type === item.type) &&
      (filter.security === "all" || filter.security === item.security.status) &&
      (filter.category === "all" || item.category_ids.some((id) => categoryKey(labels, id) === filter.category)) &&
      (!query || (searchIndex.get(item.id)?.includes(query) ?? false)));
    count.textContent = items.length + " 项";
    pager.hidden = true;
    if (!snapshot.extensions.length) {
      list.replaceChildren(empty());
      return;
    }
    if (!items.length) {
      list.replaceChildren(empty("没有匹配结果", action("清除筛选", () => {
        Object.assign(filter, { type: "all", category: "all", security: "all", search: "" });
        type.select(filter.type);
        category.select(filter.category);
        securityFilter.select(filter.security);
        search.value = "";
        resetPage();
        search.focus();
      }, { class: "text-action", "data-clear-extensions": true })));
      return;
    }
    results = listings(snapshot, items, filter.ranking, sources);
    totalPages = Math.max(1, Math.ceil(results.length / pageSize));
    if (filter.target) {
      const index = results.findIndex(({ item }) => item.id === filter.target);
      if (index >= 0) filter.page = Math.floor(index / pageSize) + 1;
      filter.target = null;
    }
    renderPage();
  }

  function groupHead(group: Listing["group"]) {
    if (group === null) return null;
    if (group === "unranked") return html("header", { class: "rank-group-head" },
      html("h3", {}, "暂无本榜统计"), html("p", { class: "small muted" },
        filter.ranking === "rising" ? "缺少同源七日增量" : "缺少同口径存量"));
    return html("header", { class: "rank-group-head" }, html("h3", {}, group.label),
      html("div", { class: "byline muted" }, group.scope, metricLabels[group.metric],
        html("span", {}, group.window_start ? "七日窗口结束 " : "统计时点 ", timestamp(group.observed_at, zone)),
        ...evidenceLinks(group.evidence, sources)));
  }

  function renderPage() {
    filter.page = Math.min(totalPages, Math.max(1, filter.page));
    const start = (filter.page - 1) * pageSize;
    let group: Listing["group"] | undefined;
    const fragment = document.createDocumentFragment();
    for (const listing of results.slice(start, start + pageSize)) {
      if (group !== listing.group) {
        group = listing.group;
        const heading = groupHead(group);
        if (heading) fragment.append(heading);
      }
      fragment.append(row(listing));
    }
    list.replaceChildren(fragment);
    pageLabel.textContent = filter.page + " / " + totalPages;
    pageLabel.setAttribute("aria-label", "第 " + filter.page + " 页，共 " + totalPages + " 页");
    previous.disabled = filter.page <= 1;
    next.disabled = filter.page >= totalPages;
    pager.hidden = false;
  }

  function row({ item, value, metric, rank }: Listing) {
    return html("article", { class: "catalog-row", "data-extension-card": item.id, tabindex: -1 },
      html("div", { class: "catalog-main" }, html("h3", {}, item.name),
        item.summary !== "目录未提供简介。" ? html("p", {}, item.summary) : null,
        html("div", { class: "byline" }, html("span", { class: "info" }, extensionTypes[item.type]),
          html("span", { class: "muted" }, [item.publisher, ...new Set(item.category_ids.map((id) => categoryLabel(labels, id))),
            item.version].filter(Boolean).join(" · ")), externalLink(item.upstream_url, "上游来源"),
          ...evidenceLinks(item.evidence.filter((evidence) => evidence.source_url !== item.upstream_url),
            context.domain?.source_health ?? []))),
      html("div", { class: "catalog-action num" }, html("strong", { class: "mono" }, value ?? "—"),
        html("span", { class: "small muted" }, metric, rank === null ? null :
          html("span", {}, " · 第 ", html("span", { class: "mono" }, rank), " 名"))),
      securityDetail(item, context));
  }

  render();
  return [lead, moduleNotice(entry, context), bar, snapshot ? section : unavailable(entry, context)];
}

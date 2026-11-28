import { installCommand } from "../data/security.ts";
import type { Extension, ExtensionRanking } from "../data/module-schemas.ts";
import { categoryFilters, categoryKey, categoryLabel, categoryLabels, extensionTypes } from "../taxonomy.ts";
import { hero, moduleNotice, unavailable } from "./context.ts";
import type { ViewContext } from "./context.ts";
import { action, empty, evidenceLinks, externalLink, html, icon, summarize, timestamp, toggleGroup } from "./dom.ts";

const rankingLabels = { established: "热门扩展", rising: "本周黑马" } as const;
const metricLabels = { stars: "星标", installs: "安装", downloads: "下载" };
const popularityLabels = { stars: "星标", installs: "累计安装", trending: "近期安装", rank: "官方排行" };
const securityLabels = {
  reviewed: ["✓", "已复核", "good"], needs_review: ["!", "待复核", "caution"],
  unreviewed: ["?", "未审计", "caution"], blocked: ["×", "已阻止", "bad"],
} as const;
const formatCount = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 0 });

export type ExtensionFilters = {
  ranking: ExtensionRanking["kind"];
  type: string;
  category: string;
  search: string;
};
export const extensionFilters = (): ExtensionFilters => ({ ranking: "established", type: "all", category: "all", search: "" });

function securityDetail(entry: Extension, context: ViewContext) {
  const sources = context.domain?.source_health ?? [];
  const zone = context.domain?.timezone ?? "UTC";
  const { security, install } = entry;
  const [mark, label, tone] = securityLabels[security.status];
  const summary = summarize(html("span", { class: "risk-chip " + tone },
    html("strong", { "aria-hidden": "true" }, mark), label));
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
  const lead = hero("扩展库", "Extensions", "extensions", context);
  const labels = categoryLabels(context.domain?.domain ?? "", "extensions");
  const ids = snapshot?.extensions.flatMap((item) => item.category_ids) ?? [];
  const choices = categoryFilters(labels, ids, "全部赛道");
  if (snapshot && !Object.hasOwn(choices, filter.category)) filter.category = "all";

  const search = html("input", { id: "extension-search", type: "search", placeholder: "搜索扩展名称、发布者或用途",
    "aria-label": "搜索扩展" });
  search.value = filter.search;
  const title = html("h2", { id: "extension-title" }, rankingLabels[filter.ranking]);
  const count = html("span", { id: "extension-count", class: "small muted", role: "status" });
  const list = html("div", { id: "extension-list" });
  const ranking = toggleGroup("榜型", "extension-ranking", rankingLabels, filter.ranking, (value) => {
    if (value === "rising" || value === "established") filter.ranking = value;
    render();
  });
  const type = toggleGroup("扩展形态", "extension-type", { all: "全部", ...extensionTypes }, filter.type, (value) => {
    filter.type = value;
    render();
  });
  const category = toggleGroup("扩展用途赛道", "extension-category", choices, filter.category, (value) => {
    filter.category = value;
    render();
  });
  search.addEventListener("input", () => { filter.search = search.value; render(); });

  const bar = html("div", { class: "filters", "aria-label": "扩展筛选" },
    html("div", { class: "filter-line" }, ranking.group),
    html("div", { class: "filter-line" }, html("span", { class: "filter-label", "aria-hidden": "true" }, "形态"), type.group,
      html("label", { class: "control searchbox" }, icon("search"), search)),
    html("div", { class: "filter-line" }, html("span", { class: "filter-label", "aria-hidden": "true" }, "赛道"), category.group));
  const section = html("section", { class: "panel", "aria-labelledby": "extension-title" },
    html("header", { class: "panel-head" }, html("div", { class: "list-summary" }, title, count)), list);

  function render() {
    title.textContent = rankingLabels[filter.ranking];
    if (!snapshot) return;
    const query = filter.search.trim().toLocaleLowerCase();
    const items = snapshot.extensions.filter((item) =>
      (filter.type === "all" || filter.type === item.type) &&
      (filter.category === "all" || item.category_ids.some((id) => categoryKey(labels, id) === filter.category)) &&
      [item.name, item.publisher, item.summary, extensionTypes[item.type],
        ...item.category_ids, ...item.category_ids.map((id) => categoryLabel(labels, id))]
        .join(" ").toLocaleLowerCase().includes(query));
    count.textContent = items.length + " 项";
    if (!snapshot.extensions.length) {
      list.replaceChildren(empty());
      return;
    }
    if (!items.length) {
      list.replaceChildren(empty("没有匹配结果", action("清除筛选", () => {
        Object.assign(filter, { type: "all", category: "all", search: "" });
        type.select(filter.type);
        category.select(filter.category);
        search.value = "";
        render();
        search.focus();
      }, { class: "text-action", "data-clear-extensions": true })));
      return;
    }
    const byId = new Map(items.map((item) => [item.id, item]));
    const ranked = new Set<string>();
    const groups: HTMLElement[] = [];
    const popularity = (a: Extension, b: Extension) => Number(Boolean(b.has_verified_metric)) -
      Number(Boolean(a.has_verified_metric)) || (b.popularity_score ?? 0) - (a.popularity_score ?? 0) ||
      a.name.localeCompare(b.name, "zh-CN");
    const recommended = filter.ranking === "established" &&
      snapshot.extensions.some((item) => item.has_verified_metric != null);
    if (recommended) {
      const verified = items.filter((item) => item.popularity_metric).sort(popularity);
      if (verified.length) groups.push(html("section", { class: "ranking-group" }, ...verified.map((item) => {
        ranked.add(item.id);
        const metric = item.popularity_metric!;
        const source = context.domain?.source_health.find((source) => source.source_id === metric.source_id);
        const label = [popularityLabels[metric.kind], source?.label].filter(Boolean).join(" · ");
        return row(item, (metric.kind === "rank" ? "#" : "") + formatCount.format(metric.value), label, null);
      })));
    }
    for (const group of snapshot.ranking_groups.filter((item) => !recommended && item.kind === filter.ranking)) {
      const rows = group.entries.flatMap((item) => {
        const extension = byId.get(item.extension_id);
        if (!extension) return [];
        ranked.add(extension.id);
        const mark = filter.ranking === "rising" && item.value > 0 ? "+" : "";
        return [row(extension, mark + formatCount.format(item.value), metricLabels[group.metric], item.rank)];
      });
      if (!rows.length) continue;
      const sources = context.domain?.source_health ?? [];
      const zone = context.domain?.timezone ?? "UTC";
      groups.push(html("section", { class: "ranking-group" }, html("header", { class: "rank-group-head" },
        html("h3", {}, group.label),
        html("div", { class: "byline muted" }, group.scope, " · ", metricLabels[group.metric],
          group.window_start ? " · 七日窗口结束 " : " · 统计时点 ", timestamp(group.observed_at, zone),
          ...evidenceLinks(group.evidence, sources))), ...rows));
    }
    const remaining = items.filter((item) => !ranked.has(item.id)).sort(popularity);
    if (remaining.length) {
      groups.push(html("section", { class: "ranking-group" },
        html("header", { class: "rank-group-head" }, html("h3", {}, "暂无本榜统计"), html("p", { class: "small muted" },
          filter.ranking === "rising" ? "缺少同源七日增量" : "缺少同口径存量")),
        ...remaining.map((item) => row(item, "—", "", null))));
    }
    list.replaceChildren(...groups);
  }

  function row(item: Extension, value: string, metric: string, rank: number | null) {
    return html("article", { class: "catalog-row", "data-extension-card": item.id, tabindex: -1 },
      html("div", { class: "catalog-main" }, html("h3", {}, item.name), html("p", {}, item.summary),
        html("div", { class: "byline" }, html("span", { class: "info" }, extensionTypes[item.type]),
          html("span", { class: "muted" }, [item.publisher, ...new Set(item.category_ids.map((id) => categoryLabel(labels, id))),
            item.version ?? "版本待核对"].filter(Boolean).join(" · ")), externalLink(item.upstream_url, "上游来源"),
          ...evidenceLinks(item.evidence.filter((evidence) => evidence.source_url !== item.upstream_url),
            context.domain?.source_health ?? []))),
      html("div", { class: "catalog-action num" }, html("strong", { class: "mono" }, value),
        html("span", { class: "small muted" }, rank === null ? metric : metric + " · 第 " + rank + " 名")),
      securityDetail(item, context));
  }

  render();
  return [lead, moduleNotice(entry, context), bar, snapshot ? section : unavailable(entry, context)];
}

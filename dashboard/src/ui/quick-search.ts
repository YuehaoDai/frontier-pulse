import { cohortName, runName } from "../analytics.ts";
import type { DashboardState } from "../data/loader.ts";
import type { View } from "../navigation.ts";
import { categoryLabel, categoryLabels, extensionTypes } from "../taxonomy.ts";
import { formatCost, formatScore } from "./chart.ts";
import { action, empty, html, icon } from "./dom.ts";
import { isDirectoryTool, releaseOrArticle } from "./ecosystem.ts";

export type QuickJumpTarget =
  | { kind: "view"; view: View }
  | { kind: "theme" }
  | { kind: "refresh" }
  | { kind: "briefing"; itemId: string }
  | { kind: "benchmark"; cohortId: string; runId: string | null }
  | { kind: "extension"; extensionId: string }
  | { kind: "ecosystem"; toolId?: string; eventId?: string; radarView: "trending" | "official" | "directory" };

type Entry = {
  id: string;
  section: string;
  badge: string;
  tone: "briefing" | "benchmarks" | "extensions" | "ecosystem" | "pipeline";
  title: string;
  meta: string;
  haystack: string;
  priority: number;
  target: QuickJumpTarget;
};

type QuickSearchOptions = {
  getState: () => DashboardState;
  onSelect: (target: QuickJumpTarget) => void;
  onOpen?: () => void;
};

const maxResults = 24;

function isImeComposing(event: KeyboardEvent): boolean {
  return event.isComposing || event.keyCode === 229;
}

export function createQuickSearch({ getState, onSelect, onOpen }: QuickSearchOptions) {
  let cachedSignature = "";
  let cachedEntries: Entry[] = [];
  let matches: Entry[] = [];
  let totalHits = 0;
  let activeIndex = 0;
  let opener: HTMLElement | null = null;
  let inertRestores: Array<() => void> = [];

  const input = html("input", {
    id: "quick-search-input",
    type: "search",
    role: "combobox",
    "aria-autocomplete": "list",
    "aria-haspopup": "listbox",
    "aria-expanded": "false",
    placeholder: "搜索简报、模型榜单、Skills / MCP、工具或快捷指令…",
    "aria-label": "全局检索关键词",
    "aria-controls": "quick-search-results",
    autocomplete: "off",
  });
  const count = html("span", { class: "mono small muted", "data-quick-count": true, role: "status" });
  const closeButton = action("关闭", () => close(), {
    class: "control quick-close",
    "data-quick-close": true,
    "aria-label": "关闭全局检索",
  });
  const list = html("ul", {
    id: "quick-search-results",
    class: "quick-results",
    role: "listbox",
    "aria-label": "全局检索结果",
  });
  const emptyBox = html("div", { class: "quick-empty", hidden: true }, empty("未找到匹配的情报条目或指令"));
  const hint = html("footer", { class: "quick-footer small muted" },
    html("span", {}, html("kbd", { class: "mono" }, "↑↓"), " 选择"),
    html("span", {}, html("kbd", { class: "mono" }, "Enter"), " 直达"),
    html("span", {}, html("kbd", { class: "mono" }, "Esc"), " 关闭"),
    html("span", { class: "quick-shortcuts" }, html("kbd", { class: "mono" }, "1-5"), " 切视图"));
  const sheet = html("div", {
    class: "quick-sheet",
    role: "dialog",
    tabindex: -1,
    "aria-modal": "true",
    "aria-label": "全局情报检索",
  },
    html("header", { class: "quick-head" },
      html("label", { class: "quick-input-wrap", for: "quick-search-input" }, icon("search"), input),
      count,
      closeButton),
    list,
    emptyBox,
    hint);
  const backdrop = html("div", { id: "quick-search", class: "quick-backdrop", hidden: true }, sheet);

  function setSiblingsInert(active: boolean) {
    if (!active) {
      for (const restore of inertRestores) restore();
      inertRestores = [];
      return;
    }
    if (inertRestores.length) return;
    const parent = backdrop.parentElement;
    if (!parent) return;
    for (const child of Array.from(parent.children)) {
      if (!(child instanceof HTMLElement) || child === backdrop || child.id === "action-status") continue;
      const hadAttr = child.hasAttribute("inert");
      const previous = Boolean(child.inert);
      child.inert = true;
      child.setAttribute("inert", "");
      inertRestores.push(() => {
        child.inert = previous;
        if (!hadAttr) child.removeAttribute("inert");
      });
    }
  }

  function buildEntries(state: DashboardState): Entry[] {
    const domain = state.domain?.domain ?? "";
    const signature = [
      domain,
      state.selectedDate ?? "latest",
      state.modules.digest.snapshot?.snapshot_id ?? "",
      state.modules.benchmarks.snapshot?.snapshot_id ?? "",
      state.modules.extensions.snapshot?.snapshot_id ?? "",
      String(Boolean(state.modules.extensions.isBrief)),
      String(state.modules.extensions.snapshot?.extensions.length ?? 0),
      state.modules.ecosystem.snapshot?.snapshot_id ?? "",
    ].join("|");
    if (signature === cachedSignature && cachedEntries.length) return cachedEntries;

    const entries: Entry[] = [
      {
        id: "cmd-briefing", section: "快捷导航", badge: "视图 1", tone: "briefing",
        title: "切换到 总览 · 头版简报", meta: "今日研判、精选报道与关键异动",
        haystack: "总览 头版 简报 briefing overview 1", priority: 10,
        target: { kind: "view", view: "briefing" },
      },
      {
        id: "cmd-benchmarks", section: "快捷导航", badge: "视图 2", tone: "benchmarks",
        title: "切换到 榜单实验室 · Benchmark Lab", meta: "帕累托前沿、能力成本与多榜百分位",
        haystack: "榜单 实验室 benchmark pareto 帕累托 模型 harness 2", priority: 9,
        target: { kind: "view", view: "benchmarks" },
      },
      {
        id: "cmd-extensions", section: "快捷导航", badge: "视图 3", tone: "extensions",
        title: "切换到 扩展库 · Skills & MCP", meta: "热门扩展、黑马榜单与安全审计",
        haystack: "扩展库 skill skills mcp plugin cli 安全 3", priority: 8,
        target: { kind: "view", view: "extensions" },
      },
      {
        id: "cmd-ecosystem", section: "快捷导航", badge: "视图 4", tone: "ecosystem",
        title: "切换到 工具雷达 · Ecosystem & Arsenal", meta: "GitHub 热点异动、官方发布与个人武器库",
        haystack: "工具雷达 生态 热点 官方 武器库 ecosystem arsenal 4", priority: 7,
        target: { kind: "view", view: "ecosystem" },
      },
      {
        id: "cmd-pipeline", section: "快捷导航", badge: "视图 5", tone: "pipeline",
        title: "切换到 情报管线 · Pipeline", meta: "五层流水线拓扑、Jev 初筛与遥测回放",
        haystack: "情报管线 流水线 pipeline jev llm 遥测 5", priority: 6,
        target: { kind: "view", view: "pipeline" },
      },
      {
        id: "cmd-theme", section: "快捷操作", badge: "操作", tone: "pipeline",
        title: "切换深色 / 浅色阅读主题", meta: "立即切换看板配色主题",
        haystack: "主题 深色 浅色 暗黑 theme dark light", priority: 5,
        target: { kind: "theme" },
      },
      {
        id: "cmd-refresh", section: "快捷操作", badge: "操作", tone: "pipeline",
        title: "立即刷新并重验证最新快照", meta: "重新拉取清单与变更模块",
        haystack: "刷新 重试 同步 refresh reload", priority: 4,
        target: { kind: "refresh" },
      },
    ];

    const digest = state.modules.digest.snapshot;
    if (digest) {
      for (const item of digest.items) {
        const title = item.title_zh ?? item.title;
        const summary = item.summary_zh ?? item.summary;
        entries.push({
          id: "brief-" + item.id,
          section: "头版简报",
          badge: "精选 #" + item.rank,
          tone: "briefing",
          title,
          meta: "精选分 " + item.score.toFixed(1) + " · " + summary.slice(0, 72),
          haystack: [title, item.title, summary, item.summary, item.why_it_matters ?? ""].join(" ").toLocaleLowerCase(),
          priority: 100 - item.rank,
          target: { kind: "briefing", itemId: item.id },
        });
      }
    }

    const benchmarks = state.modules.benchmarks.snapshot;
    if (benchmarks) {
      for (const cohort of benchmarks.cohorts) {
        const boardLabel = cohortName(cohort);
        entries.push({
          id: "cohort-" + cohort.id,
          section: "榜单实验室",
          badge: "榜单",
          tone: "benchmarks",
          title: boardLabel,
          meta: cohort.runs.length + " 条运行 · " + cohort.metric.label,
          haystack: [boardLabel, cohort.benchmark.name, cohort.benchmark.id, cohort.layer].join(" ").toLocaleLowerCase(),
          priority: 65,
          target: { kind: "benchmark", cohortId: cohort.id, runId: null },
        });
        for (const run of cohort.runs) {
          const label = runName(run);
          const hasEffortInLabel = Boolean(
            run.effort && label.toLocaleLowerCase().includes("(" + run.effort.toLocaleLowerCase() + ")"),
          );
          const title = label + (run.effort && !hasEffortInLabel ? " (" + run.effort + ")" : "");
          const costPart = run.cost !== null ? " · " + formatCost(run.cost) : "";
          entries.push({
            id: "run-" + cohort.id + "-" + run.subject_id,
            section: "榜单实验室",
            badge: cohort.benchmark.name,
            tone: "benchmarks",
            title,
            meta: formatScore(run.score, cohort) + costPart + (run.rank !== null ? " · #" + run.rank : ""),
            haystack: [label, run.model?.name ?? "", run.harness?.name ?? "", run.effort ?? "",
              run.variant ?? "", boardLabel].join(" ").toLocaleLowerCase(),
            priority: run.rank !== null ? Math.max(20, 60 - run.rank) : 25,
            target: { kind: "benchmark", cohortId: cohort.id, runId: run.subject_id },
          });
        }
      }
    }

    const extSnapshot = state.modules.extensions.snapshot;
    if (extSnapshot) {
      const extCategories = categoryLabels(domain, "extensions");
      for (const ext of extSnapshot.extensions) {
        const typeLabel = extensionTypes[ext.type] ?? ext.type;
        const cats = ext.category_ids.map((id) => categoryLabel(extCategories, id)).join(" / ");
        entries.push({
          id: "ext-" + ext.id,
          section: "扩展库",
          badge: typeLabel,
          tone: "extensions",
          title: ext.name,
          meta: [ext.publisher, cats, ext.summary.slice(0, 60)].filter(Boolean).join(" · "),
          haystack: [ext.name, ext.publisher ?? "", typeLabel, cats, ext.summary, ...ext.category_ids]
            .join(" ").toLocaleLowerCase(),
          priority: 30 + Math.min(25, Math.round(ext.popularity_score ?? 0)),
          target: { kind: "extension", extensionId: ext.id },
        });
      }
    }

    const ecoSnapshot = state.modules.ecosystem.snapshot;
    if (ecoSnapshot) {
      const ecoCategories = categoryLabels(domain, "ecosystem");
      const toolsById = new Map(ecoSnapshot.tools.map((tool) => [tool.id, tool]));
      const eventsByTool = new Map<string, typeof ecoSnapshot.events>();
      for (const event of ecoSnapshot.events) {
        const list = eventsByTool.get(event.tool_id);
        if (list) list.push(event);
        else eventsByTool.set(event.tool_id, [event]);
      }
      for (const tool of ecoSnapshot.tools) {
        const isHot = tool.verification_status === "verified_hot";
        if (!isHot && !isDirectoryTool(tool, eventsByTool.get(tool.id) ?? [])) continue;
        entries.push({
          id: "tool-" + tool.id,
          section: "工具雷达",
          badge: isHot ? "热点仓库" : "工具",
          tone: "ecosystem",
          title: tool.name,
          meta: [categoryLabel(ecoCategories, tool.category_id), tool.summary.slice(0, 64)].filter(Boolean).join(" · "),
          haystack: [tool.name, tool.repository ?? "", tool.language ?? "",
            categoryLabel(ecoCategories, tool.category_id), tool.summary, tool.verdict ?? ""]
            .join(" ").toLocaleLowerCase(),
          priority: isHot ? 55 : 28,
          target: { kind: "ecosystem", toolId: tool.id, radarView: isHot ? "trending" : "directory" },
        });
      }
      for (const event of ecoSnapshot.events) {
        if (event.signal_kind === "trending_surge" || !releaseOrArticle(event)) continue;
        const parent = toolsById.get(event.tool_id);
        entries.push({
          id: "event-" + event.id,
          section: "工具雷达",
          badge: event.kind === "release" ? "版本发布" : "官方动态",
          tone: "ecosystem",
          title: event.title,
          meta: [parent && parent.name !== event.title ? parent.name : null, event.version, event.summary.slice(0, 64)]
            .filter(Boolean).join(" · "),
          haystack: [event.title, parent?.name ?? "", event.version ?? "", event.summary, ...(event.highlights ?? [])]
            .join(" ").toLocaleLowerCase(),
          priority: 38,
          target: { kind: "ecosystem", eventId: event.id, radarView: "official" },
        });
      }
    }

    for (const item of entries) {
      item.haystack = [item.title, item.meta, item.badge, item.section, item.haystack].join(" ").toLocaleLowerCase();
    }
    cachedSignature = signature;
    cachedEntries = entries;
    return entries;
  }

  function rankMatches(query: string, entries: Entry[]) {
    const trimmed = query.trim().toLocaleLowerCase();
    if (!trimmed) {
      const featured = entries.filter((item) => item.id.startsWith("brief-")).slice(0, 5);
      const commands = entries.filter((item) => item.id.startsWith("cmd-"));
      const combined = [...featured, ...commands];
      return { items: combined, total: combined.length };
    }
    const tokens = trimmed.split(/\s+/).filter(Boolean);
    const scored: { entry: Entry; score: number }[] = [];
    for (const entry of entries) {
      if (!tokens.every((token) => entry.haystack.includes(token))) continue;
      const lowerTitle = entry.title.toLocaleLowerCase();
      const exactTitle = lowerTitle === trimmed ? 200 : lowerTitle.startsWith(trimmed) ? 120 :
        lowerTitle.includes(trimmed) ? 70 : 0;
      scored.push({ entry, score: exactTitle + entry.priority });
    }
    scored.sort((a, b) => b.score - a.score || a.entry.title.localeCompare(b.entry.title, "zh-CN"));
    return {
      items: scored.slice(0, maxResults).map(({ entry }) => entry),
      total: scored.length,
    };
  }

  function updateSelection() {
    const nodes = [...list.querySelectorAll<HTMLElement>("[data-quick-index]")];
    for (const node of nodes) {
      const selected = Number(node.dataset.quickIndex) === activeIndex;
      node.setAttribute("aria-selected", String(selected));
      if (selected) {
        input.setAttribute("aria-activedescendant", node.id);
        node.scrollIntoView?.({ block: "nearest" });
      }
    }
    if (!nodes.length) input.removeAttribute("aria-activedescendant");
  }

  function choose(index: number) {
    const chosen = matches[index];
    if (!chosen) return;
    const keepOpenerFocus = chosen.target.kind === "theme" || chosen.target.kind === "refresh";
    close(keepOpenerFocus);
    onSelect(chosen.target);
  }

  function render() {
    const entries = buildEntries(getState());
    const ranked = rankMatches(input.value, entries);
    matches = ranked.items;
    totalHits = ranked.total;
    activeIndex = Math.min(activeIndex, Math.max(0, matches.length - 1));
    count.textContent = input.value.trim()
      ? (totalHits > matches.length ? matches.length + " / " + totalHits + " 项" : totalHits + " 项")
      : "推荐";
    emptyBox.hidden = matches.length > 0;
    list.hidden = matches.length === 0;
    input.setAttribute("aria-expanded", String(!backdrop.hidden && matches.length > 0));
    const fragment = document.createDocumentFragment();
    for (const [index, entry] of matches.entries()) {
      const option = html("li", {
        id: "quick-opt-" + index,
        class: "quick-option",
        role: "option",
        "data-quick-index": index,
        "data-quick-tone": entry.tone,
        "aria-selected": String(index === activeIndex),
      },
        html("div", { class: "quick-option-top" },
          html("span", { class: "quick-badge mono" }, entry.badge),
          html("strong", { class: "quick-title" }, entry.title)),
        html("p", { class: "quick-meta muted small" }, entry.meta));
      option.addEventListener("pointerenter", () => {
        if (activeIndex === index) return;
        activeIndex = index;
        updateSelection();
      });
      option.addEventListener("click", () => choose(index));
      fragment.append(option);
    }
    list.replaceChildren(fragment);
    updateSelection();
  }

  function resolveFallbackFocus(): HTMLElement | null {
    if (opener && opener.isConnected && opener !== document.body && opener !== document.documentElement) {
      return opener;
    }
    return document.getElementById("quick-search-open");
  }

  function open(trigger?: HTMLElement | null) {
    const activeEl = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const candidate = trigger ?? activeEl;
    opener = candidate && candidate !== document.body && candidate !== document.documentElement
      ? candidate
      : document.getElementById("quick-search-open");
    backdrop.hidden = false;
    setSiblingsInert(true);
    activeIndex = 0;
    onOpen?.();
    render();
    input.focus();
    input.select();
  }

  function close(restoreFocus = true) {
    if (backdrop.hidden) return;
    backdrop.hidden = true;
    input.setAttribute("aria-expanded", "false");
    setSiblingsInert(false);
    const target = restoreFocus ? resolveFallbackFocus() : null;
    opener = null;
    target?.focus({ preventScroll: true });
  }

  input.addEventListener("input", () => {
    activeIndex = 0;
    render();
  });
  input.addEventListener("keydown", (event) => {
    if (isImeComposing(event)) return;
    if (!matches.length) return;
    if (event.key === "ArrowDown") {
      event.preventDefault();
      activeIndex = (activeIndex + 1) % matches.length;
      updateSelection();
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      activeIndex = (activeIndex + matches.length - 1) % matches.length;
      updateSelection();
    } else if (event.key === "Enter") {
      event.preventDefault();
      choose(activeIndex);
    }
  });
  sheet.addEventListener("keydown", (event) => {
    if (isImeComposing(event)) return;
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      close();
      return;
    }
    if (event.key !== "Tab") return;
    const activeEl = document.activeElement;
    if (event.shiftKey) {
      if (activeEl === input || activeEl === sheet || !sheet.contains(activeEl)) {
        event.preventDefault();
        closeButton.focus();
      }
    } else if (activeEl === closeButton || activeEl === sheet || !sheet.contains(activeEl)) {
      event.preventDefault();
      input.focus();
    }
  });
  backdrop.addEventListener("click", (event) => {
    if (event.target === backdrop) close();
  });

  return {
    element: backdrop,
    isOpen: () => !backdrop.hidden,
    open,
    close,
    refresh: () => { if (!backdrop.hidden) render(); },
  };
}

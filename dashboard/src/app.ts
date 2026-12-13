import { Arsenal } from "./arsenal.ts";
import { isExpired, modules } from "./data/contract.ts";
import { DashboardLoader, initialState } from "./data/loader.ts";
import type { DashboardState, Fetch } from "./data/loader.ts";
import type { Digest } from "./data/module-schemas.ts";
import { browserStorage, readStored, writeStored } from "./data/storage.ts";
import { readRoute, views, writeRoute } from "./navigation.ts";
import type { View } from "./navigation.ts";
import { derivePipeline } from "./pipeline-model.ts";
import { benchmarkChoice, benchmarks } from "./ui/benchmarks.ts";
import { briefing } from "./ui/briefing.ts";
import type { ViewContext } from "./ui/context.ts";
import { action, focusAndScroll, html, icon, options, timestamp } from "./ui/dom.ts";
import { ecosystem, toolFilters } from "./ui/ecosystem.ts";
import { extensionFilters, extensions } from "./ui/extensions.ts";
import { pipelinePulse, pipelineView } from "./ui/pipeline.ts";
import { createQuickSearch } from "./ui/quick-search.ts";
import type { QuickJumpTarget } from "./ui/quick-search.ts";

const viewLabels = {
  briefing: ["总览", "brief"],
  benchmarks: ["榜单实验室", "bench"],
  extensions: ["扩展库", "ext"],
  ecosystem: ["工具雷达", "radar"],
  pipeline: ["情报管线", "branch"],
} as const;

const themeKey = "frontier-pulse.theme.v1";
type Theme = "light" | "dark";
type Setup = { root: HTMLElement; base: URL; fetcher?: Fetch; now?: () => number };

export function mountDashboard({ root, base, fetcher = window.fetch.bind(window), now = Date.now }: Setup) {
  const storage = browserStorage();
  const arsenal = new Arsenal(storage, now);
  const loader = new DashboardLoader(base, fetcher, storage);
  const lifetime = new AbortController();
  const { signal } = lifetime;
  let state = initialState;
  const initialUrl = new URL(location.href);
  const initial = readRoute(initialUrl);
  let requestedDomain = initial.domain;
  let requestedDate = initial.date;
  let requestedItem = initial.item;
  let targetPending = requestedItem !== null;
  let fromLatest = window.history.state?.fromLatest === true;
  let requestedBoard = initial.view === "benchmarks" ? initialUrl.searchParams.get("board") : null;
  let active = initial.view;
  let selectedDomain: string | null = null;
  let fallbackLabel: string | null = null;
  let fatalRetry = false;
  let board = benchmarkChoice();
  let extension = extensionFilters();
  let tools = toolFilters();
  let viewDependencies: unknown[] = [];
  let viewEditionScope = "";
  let pendingExtensionFocus: string | null = null;
  let lastVisibilityCheckAt = -Infinity;
  let disposeView: ((keepCinema?: boolean) => void) | undefined;

  const main = html("main", { id: "main-content", class: "shell main", tabindex: -1 });
  const skip = html("a", { class: "skip-link", href: "#main-content" }, "跳到主要内容");
  skip.addEventListener("click", (event) => { event.preventDefault(); focusAndScroll(main); });

  const domainSwitch = html("select", { id: "domain-switch", class: "control mono",
    "aria-label": "领域切换 / Domain Switcher" });
  domainSwitch.addEventListener("change", () => {
    requestedDomain = domainSwitch.value;
    requestedDate = requestedItem = null;
    fromLatest = targetPending = false;
    requestedBoard = null;
    fallbackLabel = null;
    updateRoute("push");
    refresh();
  });

  const themeToggle = action("", () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark"),
    { id: "theme-toggle", class: "control icon-button" });
  function setTheme(theme: Theme, persist = true) {
    document.documentElement.dataset.theme = theme;
    const next = theme === "dark" ? "切换浅色主题" : "切换深色主题";
    themeToggle.replaceChildren(icon(theme === "dark" ? "sun" : "moon"));
    themeToggle.setAttribute("aria-label", next);
    themeToggle.title = next;
    if (persist) writeStored(storage, themeKey, theme);
  }
  setTheme(readStored(storage, themeKey) === "dark" ? "dark" : "light", false);

  const refreshButton = action("", refresh, { id: "refresh-dashboard", class: "control icon-button",
    title: "刷新快照", "aria-label": "刷新快照" });
  refreshButton.append(icon("refresh"));
  const quickSearch = createQuickSearch({
    getState: () => state,
    onSelect: (target) => handleQuickJump(target),
    onOpen: () => {
      if (state.modules.extensions.isBrief) void loader.ensureFullModule("extensions", receive);
    },
  });
  const quickSearchButton = action("", () => quickSearch.open(quickSearchButton), {
    id: "quick-search-open",
    class: "control quick-trigger",
    title: "全局检索 (Ctrl+K 或 /)",
    "aria-label": "全局检索",
  });
  quickSearchButton.append(icon("search"), html("span", { class: "quick-trigger-label" }, "检索"),
    html("kbd", { class: "mono quick-kbd", "aria-hidden": "true" }, "/"));
  const editionSwitch = html("select", { id: "edition-switch", class: "edition-date mono", "aria-label": "切换刊期" });
  editionSwitch.addEventListener("change", () => chooseEdition(editionSwitch.value));
  const editionStep = (offset: number, direction: "back" | "arrow", label: string) => {
    const button = action("", () => {
      const index = state.archiveDates.indexOf(editionSwitch.value) + offset;
      const date = state.archiveDates[index];
      if (date) chooseEdition(date);
    }, { class: "edition-step", title: label, "aria-label": label });
    button.append(icon(direction));
    return button;
  };
  const previousEdition = editionStep(-1, "back", "上一期");
  const nextEdition = editionStep(1, "arrow", "下一期");
  const editionControl = html("div", { class: "edition-control", role: "group", "aria-label": "刊期导航", hidden: true },
    previousEdition, editionSwitch, nextEdition);
  const editionDate = html("time", { class: "edition-date mono", hidden: true });
  const editionName = html("span", { class: "edition-name" });
  const editionSync = html("span", { class: "edition-sync", hidden: true });
  const editionPlaceholder = html("span", { class: "muted" });
  const metadata = html("div", { class: "publication", "aria-label": "刊期与同步状态" },
    editionControl, editionDate, editionName, editionSync, editionPlaceholder);
  const header = html("header", { class: "shell masthead" },
    html("div", { class: "masthead-grid" }, metadata,
      html("div", { class: "brand" }, html("span", { class: "nameplate", lang: "en" }, "Frontier Pulse"),
        html("span", { class: "brand-caption" }, icon("pulse", "brand-mark"), "前沿内参")),
      html("div", { class: "utility" }, quickSearchButton, html("label", { class: "domain" },
        html("span", { class: "muted small", "aria-hidden": "true" }, "领域"),
        domainSwitch), themeToggle, refreshButton)));

  const tabList = html("div", { class: "shell tabs", role: "tablist", "aria-label": "情报视图" });
  const tabs = new Map<View, HTMLButtonElement>();
  const sections = new Map<View, HTMLElement>();
  for (const [index, view] of views.entries()) {
    const [label, symbol] = viewLabels[view];
    const button = action("", () => selectView(view), {
      class: "tab", role: "tab", id: "tab-" + view, "aria-controls": "view-" + view,
    });
    button.append(icon(symbol), label);
    button.addEventListener("keydown", (event) => {
      const move = new Map([
        ["ArrowRight", (index + 1) % views.length], ["ArrowLeft", (index + views.length - 1) % views.length],
        ["Home", 0], ["End", views.length - 1],
      ]).get(event.key);
      if (move === undefined) return;
      event.preventDefault();
      selectView(views[move], true);
    });
    const section = html("section", { id: "view-" + view, class: "view", role: "tabpanel",
      "aria-labelledby": "tab-" + view, tabindex: 0 });
    tabs.set(view, button);
    sections.set(view, section);
    tabList.append(button);
    main.append(section);
  }
  const navigation = html("nav", { class: "tab-bar", "aria-label": "看板导航" }, tabList);
  function updateTabOverflow() {
    const maxScroll = tabList.scrollWidth - tabList.clientWidth;
    navigation.dataset.overflowLeft = String(tabList.scrollLeft > 2);
    navigation.dataset.overflowRight = String(maxScroll > 2 && tabList.scrollLeft < maxScroll - 2);
  }
  tabList.addEventListener("scroll", updateTabOverflow, { passive: true, signal });
  window.addEventListener("resize", updateTabOverflow, { passive: true, signal });
  const status = html("div", { class: "shell site-meta" });
  const domainNotice = html("p", { id: "domain-notice", class: "notice", role: "status", hidden: true });
  const networkNotice = html("div", { class: "notice", role: "status", hidden: true });
  const archiveIssue = html("p", { class: "archive-message", role: "status", hidden: true });
  const archiveCaption = html("span", { class: "archive-caption", role: "status" });
  const archiveBanner = html("div", { class: "archive-banner", hidden: true }, archiveCaption,
    action("回到最新一期", () => chooseEdition(null), { class: "text-action" }));
  status.append(domainNotice, networkNotice, archiveIssue, archiveBanner);
  const footer = html("footer", { class: "shell footer" });
  const live = html("div", { id: "action-status", class: "sr-only", role: "status", "aria-live": "polite", "aria-atomic": "true" });
  root.replaceChildren(skip, header, navigation, status, main, footer, quickSearch.element, live);
  main.addEventListener("click", (event) => {
    const link = (event.target as Element).closest<HTMLAnchorElement>("a[data-edition-link]");
    if (!link || event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey ||
        event.altKey || event.shiftKey) return;
    event.preventDefault();
    const { date, item } = readRoute(new URL(link.href));
    chooseEdition(date, item, !state.isHistorical);
  }, { signal });

  function announce(message: string) {
    live.textContent = message;
  }

  function updateRoute(mode: "push" | "replace") {
    const url = new URL(location.href);
    writeRoute(url, requestedDomain, active, requestedDate, requestedItem);
    if (active === "benchmarks" && requestedBoard) url.searchParams.set("board", requestedBoard);
    else url.searchParams.delete("board");
    if (url.href === location.href) return;
    if (mode === "push") window.history.pushState({ fromLatest }, "", url);
    else window.history.replaceState({ fromLatest }, "", url);
  }

  const shouldDeferExtensions = () =>
    active !== "extensions" && active !== "pipeline" && !quickSearch.isOpen();

  function loadCurrentEdition() {
    void loader.load(requestedDomain, receive, requestedDate, {
      deferFullExtensions: shouldDeferExtensions(),
    });
  }

  function chooseEdition(date: string | null, item: string | null = null, linkedFromLatest = false) {
    const next = date === state.latestDate ? null : date;
    const changed = next !== requestedDate;
    requestedDate = next;
    requestedItem = item;
    targetPending = item !== null;
    fromLatest = linkedFromLatest;
    updateRoute("push");
    if (!item) scrollToTop();
    if (changed) loadCurrentEdition();
    else {
      renderStatus();
      renderView();
      focusReport();
    }
  }

  function scrollToTop() {
    document.scrollingElement?.scrollTo?.({ top: 0, behavior: "instant" });
  }

  function focusReport() {
    if (state.busy || !targetPending || !requestedItem || active !== "briefing") return;
    targetPending = false;
    const target = document.getElementById("brief-" + requestedItem);
    if (!target || !sections.get("briefing")!.contains(target)) {
      announce("本期未找到指定报道，已停留在刊期顶部");
      main.focus({ preventScroll: true });
      scrollToTop();
      return;
    }
    target.classList.add("is-targeted");
    target.focus({ preventScroll: true });
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    const fits = target.offsetHeight < window.innerHeight - status.offsetHeight;
    target.scrollIntoView?.({ block: fits ? "center" : "start", behavior: reduced ? "instant" : "smooth" });
  }

  function resetFilters() {
    board = benchmarkChoice();
    extension = extensionFilters();
    tools = toolFilters();
  }

  function selectView(view: View, focus = false, write = true) {
    const switched = active !== view;
    active = view;
    root.dataset.activeView = view;
    if (write) {
      if (view !== "briefing") {
        requestedItem = null;
        targetPending = false;
      }
      updateRoute("push");
    }
    for (const [name, tab] of tabs) {
      const selected = name === active;
      tab.setAttribute("aria-selected", String(selected));
      tab.tabIndex = selected ? 0 : -1;
      sections.get(name)!.hidden = !selected;
    }
    if ((view === "extensions" || view === "pipeline") && state.modules.extensions.isBrief) {
      void loader.ensureFullModule("extensions", receive);
    }
    renderView();
    if (switched) scrollToTop();
    const activeTab = tabs.get(active);
    if (tabList.scrollWidth > tabList.clientWidth + 2) {
      activeTab?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
    }
    updateTabOverflow();
    if (focus) activeTab?.focus({ preventScroll: true });
  }

  function followPipelineLink(view: View) {
    selectView(view);
    focusAndScroll(tabs.get(view));
  }

  function applyBoard(id: string, run: string | null = null) {
    const cohort = state.modules.benchmarks.snapshot?.cohorts.find((item) => item.id === id);
    if (!cohort) return false;
    Object.assign(board, {
      mode: "pareto", layer: cohort.layer, board: cohort.id, run, brand: null, baseline: null, search: "",
    });
    viewDependencies = [];
    return true;
  }

  function focusBenchmarkRun(runId: string) {
    const section = sections.get("benchmarks");
    if (!section) return;
    const escaped = typeof CSS !== "undefined" && CSS.escape ? CSS.escape(runId) : runId;
    const rowButton = section.querySelector<HTMLElement>(`[data-select-run="${escaped}"]`);
    const inspector = section.querySelector<HTMLElement>(".run-inspector");
    focusAndScroll(rowButton ?? inspector ?? tabs.get("benchmarks"), "center");
  }

  function focusExtensionCard(extensionId: string) {
    const card = [...sections.get("extensions")!.querySelectorAll<HTMLElement>("[data-extension-card]")]
      .find((node) => node.getAttribute("data-extension-card") === extensionId);
    if (card) {
      pendingExtensionFocus = null;
      focusAndScroll(card, "center");
      return true;
    }
    return false;
  }

  function openBoard(id: string, run: string | null = null) {
    if (!applyBoard(id, run)) return;
    requestedBoard = id;
    if (run) {
      selectView("benchmarks", false);
      focusBenchmarkRun(run);
    } else {
      selectView("benchmarks", true);
    }
  }

  function handleQuickJump(target: QuickJumpTarget) {
    switch (target.kind) {
      case "view":
        selectView(target.view, true);
        break;
      case "theme":
        setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
        break;
      case "refresh":
        refresh();
        break;
      case "briefing":
        requestedItem = target.itemId;
        targetPending = true;
        selectView("briefing", false);
        updateRoute("push");
        focusReport();
        break;
      case "benchmark":
        openBoard(target.cohortId, target.runId);
        break;
      case "extension": {
        extension = { ...extensionFilters(), target: target.extensionId };
        viewDependencies = [];
        pendingExtensionFocus = target.extensionId;
        selectView("extensions", false);
        if (!focusExtensionCard(target.extensionId)) {
          focusAndScroll(tabs.get("extensions"));
        }
        break;
      }
      case "ecosystem": {
        tools = { ...toolFilters(), view: target.radarView, target: target.eventId ?? null };
        viewDependencies = [];
        selectView("ecosystem", false);
        const attr = target.eventId ? "data-tool-event" : "data-tool-card";
        const wanted = target.eventId ?? target.toolId ?? "";
        const card = [...sections.get("ecosystem")!.querySelectorAll<HTMLElement>("[" + attr + "]")]
          .find((node) => node.getAttribute(attr) === wanted);
        const details = card?.closest("details");
        if (details) details.open = true;
        focusAndScroll(card ?? tabs.get("ecosystem"), "center");
        break;
      }
    }
  }

  function openRelated(item: Digest["items"][number]) {
    if (!item.related) return;
    const { record_id, cohort_id } = item.related;
    if (item.module === "benchmarks" && cohort_id) { openBoard(cohort_id, record_id); return; }
    const view = item.module === "extensions" ? "extensions" : "ecosystem";
    if (view === "extensions") {
      extension = { ...extensionFilters(), target: record_id };
      pendingExtensionFocus = record_id;
    } else {
      tools = { ...toolFilters(), target: record_id };
    }
    viewDependencies = [];
    selectView(view, false);
    if (view === "extensions") {
      if (!focusExtensionCard(record_id)) focusAndScroll(tabs.get(view));
      return;
    }
    const node = [...sections.get(view)!.querySelectorAll<HTMLElement>("[data-tool-event]")]
      .find((element) => element.getAttribute("data-tool-event") === record_id);
    const details = node?.closest("details");
    if (details) details.open = true;
    focusAndScroll(node ?? tabs.get(view), "center");
  }

  function renderView() {
    const domain = state.domain;
    const domainId = domain?.domain ?? null;
    const editionScope = state.selectedDate ?? "latest";
    // Same-domain, same-edition background revalidation keeps active DOM controls & focus intact while busy.
    if (
      state.busy &&
      viewDependencies.length > 0 &&
      viewDependencies[0] === active &&
      viewDependencies[1] === domainId &&
      viewEditionScope === editionScope
    ) {
      return;
    }
    const checkedAt = now();
    const deadlines = () => modules.map((module) => {
      const { descriptor } = state.modules[module];
      return descriptor && !state.isHistorical ? isExpired(descriptor, checkedAt) : false;
    });
    let dependencies: unknown[];
    if (active === "pipeline") {
      const files = modules.map((module) => {
        const { status, snapshot, issue, cached, isBrief } = state.modules[module];
        return [status, snapshot?.snapshot_id, snapshot?.generated_at, issue, cached, Boolean(isBrief)];
      });
      dependencies = [active, domainId, JSON.stringify([domain, state.manifest?.generated_at, state.manifest?.publication,
        state.manifestCached, files, deadlines()])];
    } else {
      dependencies = [active, domainId, domain, state.modules[active === "briefing" ? "digest" : active]];
      if (active === "briefing") dependencies.push(state.manifest, state.modules.benchmarks,
        state.modules.extensions, state.modules.ecosystem, state.latestDate, state.selectedDate, requestedItem, ...deadlines());
    }
    if (dependencies.length === viewDependencies.length && dependencies.every((item, i) => item === viewDependencies[i])) return;
    viewDependencies = dependencies;
    viewEditionScope = editionScope;
    const section = sections.get(active)!;
    const focused = active === "pipeline" && section.contains(document.activeElement) ? document.activeElement : null;
    disposeView?.(active === "pipeline" && root.hasAttribute("data-pipeline-cinema"));
    disposeView = undefined;
    for (const [view, section] of sections) {
      if (view !== active) section.replaceChildren();
    }

    const context: ViewContext = { state, domain, now, announce, retry: refresh };
    const healthOpen = section.querySelector<HTMLDetailsElement>(".health")?.open;
    if (active === "pipeline") {
      const rendered = pipelineView(derivePipeline(state, checkedAt), root, followPipelineLink);
      section.replaceChildren(rendered.view);
      disposeView = rendered.mount();
      if (focused && focused !== section) {
        const marker = focused.getAttributeNames().find((name) => name.startsWith("data-pipeline-"));
        const matching = focused.id ? document.getElementById(focused.id) : marker
          ? [...section.querySelectorAll<HTMLElement>("[" + marker + "]")]
            .find((node) => node.getAttribute(marker) === focused.getAttribute(marker))
          : null;
        (matching && !matching.closest("[hidden]") ? matching : section).focus({ preventScroll: true });
      }
    } else if (active === "benchmarks") {
      const rendered = benchmarks(context, board, (signal) => domain ? loader.history(domain, signal) : Promise.resolve([]),
        (id) => { requestedBoard = id; updateRoute("push"); });
      section.replaceChildren(rendered.view);
      disposeView = rendered.dispose;
    } else {
      const content = active === "briefing" ? briefing(context, openRelated, openBoard,
        pipelinePulse(derivePipeline(state, checkedAt), () => followPipelineLink("pipeline")), {
          targetItem: requestedDate === state.selectedDate ? requestedItem : null, returnLatest: () => chooseEdition(null),
        }) :
        active === "extensions" ? extensions(context, extension) : ecosystem(context, tools, arsenal);
      section.replaceChildren(...content.filter((node): node is HTMLElement => !!node));
      if (healthOpen) {
        const disclosure = section.querySelector<HTMLDetailsElement>(".health");
        if (disclosure) disclosure.open = true;
      }
    }
  }

  function renderStatus() {
    const { domain, manifest, manifestCached, manifestIssue, busy } = state;
    const zone = domain?.timezone ?? "UTC";
    const bootstrap = manifest?.publication === "bootstrap";
    const sources = domain?.source_health ?? [];
    const latestSuccess = sources.reduce<string | null>((last, item) => {
      const success = item.last_success_at;
      return success && (!last || Date.parse(success) > Date.parse(last)) ? success : last;
    }, null);
    const edition = state.selectedDate ?? state.latestDate;
    const hasChoices = state.archiveDates.length >= 2 && edition !== null;
    editionControl.hidden = !hasChoices;
    editionDate.hidden = hasChoices || edition === null;
    editionSync.hidden = !manifest;
    editionPlaceholder.hidden = !!manifest;
    if (hasChoices) {
      const labels: [string, string][] = state.archiveDates.map((date) =>
        [date, date.replaceAll("-", ".") + (date === state.latestDate ? " · 最新" : "")]);
      if (labels.length !== editionSwitch.options.length ||
          labels.some(([date, label], index) => editionSwitch.options[index].value !== date ||
            editionSwitch.options[index].text !== label)) {
        options(editionSwitch, labels, edition);
      } else editionSwitch.value = edition;
      const index = state.archiveDates.indexOf(edition);
      previousEdition.disabled = index <= 0;
      nextEdition.disabled = edition === state.latestDate || index >= state.archiveDates.length - 1;
    }
    if (manifest) {
      const weekday = new Intl.DateTimeFormat("zh-CN", { timeZone: zone, weekday: "long" })
        .format(new Date(manifest.generated_at));
      const publishTime = new Intl.DateTimeFormat("zh-CN", { timeZone: zone, hour: "2-digit", minute: "2-digit",
        hourCycle: "h23" }).format(new Date(manifest.generated_at));
      const sync = busy ? "同步中" : manifestCached ? "缓存快照" : bootstrap ? "内置初始快照" : "快照同步";
      editionDate.dateTime = edition ?? "";
      editionDate.textContent = edition?.replaceAll("-", ".") ?? "";
      editionName.textContent = weekday + " · 日刊";
      editionSync.replaceChildren(html("span", { class: "sync-dot", "aria-hidden": "true" }),
        state.isHistorical ? (busy ? "读取归档" : "归档发布") : sync,
        html("time", { class: "mono", datetime: manifest.generated_at, title: manifest.generated_at }, publishTime));
    } else {
      editionName.textContent = "";
      editionPlaceholder.textContent = busy ? "正在读取刊期…" : "刊期暂不可用";
    }

    options(domainSwitch, state.availableDomains.map((item) => [item.domain, item.label]),
      domain?.domain ?? requestedDomain);
    domainSwitch.disabled = !manifest;
    main.setAttribute("aria-busy", String(busy));
    refreshButton.setAttribute("aria-busy", String(busy));
    domainNotice.hidden = fallbackLabel === null;
    domainNotice.textContent = fallbackLabel === null ? "" : "未知领域，已切换到默认领域 " + fallbackLabel + "。";
    networkNotice.hidden = !manifestIssue;
    if (manifestIssue) networkNotice.replaceChildren(
      html("span", {}, manifestIssue + (manifestCached ? " · 正在使用已校验的浏览器缓存" : "")),
      action("重试清单", refresh, { class: "control" }));
    archiveIssue.hidden = !state.archiveIssue;
    archiveIssue.textContent = state.archiveIssue ?? "";
    archiveBanner.hidden = !state.isHistorical;
    archiveCaption.replaceChildren("正在回溯往期归档 · ",
      html("time", { class: "mono", datetime: state.selectedDate }, state.selectedDate), " 期",
      ...(fromLatest ? [html("span", { class: "archive-origin" }, "来自最新期时间线跳转")] : []));
    footer.replaceChildren(html("span", { class: "footer-name" }, "Frontier Pulse"),
      ...(latestSuccess ? [html("span", { class: "muted" }, "信源上次成功 ", timestamp(latestSuccess, zone))] : []),
      html("span", { class: "mono" }, domain
        ? domain.label + " · Schema " + manifest?.schema_version + " · 分类 v" + domain.taxonomy_version : "情报看板"));
  }

  function receive(update: DashboardState) {
    if (signal.aborted) return;
    state = update;
    if (update.domain && update.domain.domain !== selectedDomain) {
      if (selectedDomain !== null) resetFilters();
      selectedDomain = update.domain.domain;
    }
    if (update.domain && (update.unknownDomain || (requestedDomain === null && update.manifest))) {
      if (update.unknownDomain && requestedDomain !== update.domain.domain) fallbackLabel = update.domain.label;
      requestedDomain = update.domain.domain;
      updateRoute("replace");
    }
    if (!update.busy && update.manifest) {
      requestedDate = update.selectedDate;
      if (update.archiveIssue) {
        requestedItem = null;
        targetPending = fromLatest = false;
        scrollToTop();
      }
      updateRoute("replace");
    }
    if (active === "benchmarks" && requestedBoard && requestedBoard !== board.board) applyBoard(requestedBoard);
    renderStatus();
    renderView();
    if (active === "extensions" && pendingExtensionFocus && !update.modules.extensions.isBrief) {
      extension.target = pendingExtensionFocus;
      viewDependencies = [];
      renderView();
      focusExtensionCard(pendingExtensionFocus);
    }
    quickSearch.refresh();
    if (!update.busy && fatalRetry) {
      fatalRetry = false;
      announce(update.archiveIssue ?? update.manifestIssue ?? "快照已重验证");
    }
    focusReport();
  }

  function refresh() {
    fatalRetry = true;
    loadCurrentEdition();
  }

  function revalidate() {
    if (state.busy) return;
    const stamp = typeof performance !== "undefined" ? performance.now() : Date.now();
    if (stamp - lastVisibilityCheckAt < 15_000) return;
    lastVisibilityCheckAt = stamp;
    fatalRetry = false;
    loadCurrentEdition();
  }

  function restoreRoute() {
    const url = new URL(location.href);
    const route = readRoute(url);
    const shouldLoad = requestedDomain !== route.domain || requestedDate !== route.date;
    if (shouldLoad || requestedItem !== route.item) targetPending = route.item !== null;
    requestedDate = route.date;
    requestedItem = route.item;
    fromLatest = window.history.state?.fromLatest === true;
    requestedBoard = route.view === "benchmarks" ? url.searchParams.get("board") : null;
    if (requestedBoard && requestedBoard !== board.board && requestedDomain === route.domain) applyBoard(requestedBoard);
    selectView(route.view, false, false);
    if (shouldLoad) {
      requestedDomain = route.domain;
      fallbackLabel = null;
      if (!requestedItem) scrollToTop();
      loadCurrentEdition();
    } else {
      renderStatus();
      focusReport();
    }
  }

  function isEditableTarget(target: EventTarget | null) {
    if (!(target instanceof HTMLElement)) return false;
    return Boolean(target.closest("input, textarea, select, [contenteditable='true'], [contenteditable='']"));
  }

  window.addEventListener("keydown", (event) => {
    if (event.isComposing || event.keyCode === 229) return;
    if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === "k") {
      event.preventDefault();
      if (quickSearch.isOpen()) quickSearch.close();
      else quickSearch.open();
      return;
    }
    if (quickSearch.isOpen()) {
      if (event.key === "Escape") {
        event.preventDefault();
        quickSearch.close();
      }
      return;
    }
    if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey || isEditableTarget(event.target)) {
      return;
    }
    if (event.key === "/") {
      event.preventDefault();
      quickSearch.open();
      return;
    }
    if (event.key >= "1" && event.key <= "5") {
      const nextView = views[Number(event.key) - 1];
      if (nextView) {
        event.preventDefault();
        selectView(nextView, true);
      }
      return;
    }
    if ((event.key === "[" || event.key === "]") && state.archiveDates.length >= 2) {
      const currentEdition = state.selectedDate ?? state.latestDate;
      if (!currentEdition) return;
      const offset = event.key === "[" ? -1 : 1;
      const nextDate = state.archiveDates[state.archiveDates.indexOf(currentEdition) + offset];
      if (nextDate) {
        event.preventDefault();
        chooseEdition(nextDate);
      }
    }
  }, { signal });
  window.addEventListener("hashchange", restoreRoute, { signal });
  window.addEventListener("popstate", restoreRoute, { signal });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && requestedDate === null) revalidate();
  }, { signal });
  const clock = window.setInterval(() => {
    if (active === "pipeline" || active === "briefing") renderView();
    const checkedAt = now();
    for (const node of main.querySelectorAll<HTMLElement>("[data-stale-after]")) {
      node.hidden = !isExpired({ stale_after: node.getAttribute("data-stale-after") }, checkedAt);
      const notice = node.closest<HTMLElement>("[data-module-notice]");
      if (notice) notice.hidden = node.hidden && notice.dataset.degraded !== "true";
    }
  }, 30_000);
  selectView(active, false, false);
  loadCurrentEdition();

  return () => {
    quickSearch.close(false);
    lifetime.abort();
    window.clearInterval(clock);
    disposeView?.();
  };
}

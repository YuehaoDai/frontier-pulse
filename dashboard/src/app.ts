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
  const initial = readRoute(new URL(location.href));
  let requestedDomain = initial.domain;
  let active = initial.view;
  let selectedDomain: string | null = null;
  let fallbackLabel: string | null = null;
  let fatalRetry = false;
  let board = benchmarkChoice();
  let extension = extensionFilters();
  let tools = toolFilters();
  let viewDependencies: unknown[] = [];
  let disposeView: ((keepCinema?: boolean) => void) | undefined;

  const main = html("main", { id: "main-content", class: "shell main", tabindex: -1 });
  const skip = html("a", { class: "skip-link", href: "#main-content" }, "跳到主要内容");
  skip.addEventListener("click", (event) => { event.preventDefault(); focusAndScroll(main); });

  const domainSwitch = html("select", { id: "domain-switch", class: "control mono",
    "aria-label": "领域切换 / Domain Switcher" });
  domainSwitch.addEventListener("change", () => {
    requestedDomain = domainSwitch.value;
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
  setTheme(readStored(storage, themeKey) === "light" ? "light" : "dark", false);

  const refreshButton = action("", refresh, { id: "refresh-dashboard", class: "control icon-button",
    title: "刷新快照", "aria-label": "刷新快照" });
  refreshButton.append(icon("refresh"));
  const header = html("header", { class: "topbar" },
    html("div", { class: "shell masthead" },
      html("div", { class: "brand" }, icon("pulse", "brand-mark"), html("strong", {}, "Frontier Pulse")),
      html("div", { class: "utility" }, html("label", { class: "domain" },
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
    if (view === "pipeline") {
      button.setAttribute("aria-label", "情报管线 · Pipeline");
      button.append(html("span", { class: "pipeline-tab-name", "aria-hidden": "true" }, " · Pipeline"));
    }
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
  const status = html("div", { class: "shell site-meta" });
  const domainNotice = html("p", { id: "domain-notice", class: "notice", role: "status", hidden: true });
  const networkNotice = html("div", { class: "notice", role: "status", hidden: true });
  const metadata = html("div", { class: "publication" });
  status.append(metadata, domainNotice, networkNotice);
  const footer = html("footer", { class: "shell footer" });
  const live = html("div", { id: "action-status", class: "sr-only", role: "status", "aria-live": "polite", "aria-atomic": "true" });
  root.replaceChildren(skip, header, navigation, status, main, footer, live);

  function announce(message: string) {
    live.textContent = message;
  }

  function updateRoute(mode: "push" | "replace") {
    const url = new URL(location.href);
    writeRoute(url, requestedDomain, active);
    if (url.href === location.href) return;
    if (mode === "push") window.history.pushState(null, "", url);
    else window.history.replaceState(null, "", url);
  }

  function resetFilters() {
    board = benchmarkChoice();
    extension = extensionFilters();
    tools = toolFilters();
  }

  function selectView(view: View, focus = false, write = true) {
    active = view;
    root.dataset.activeView = view;
    if (write) updateRoute("push");
    for (const [name, tab] of tabs) {
      const selected = name === active;
      tab.setAttribute("aria-selected", String(selected));
      tab.tabIndex = selected ? 0 : -1;
      sections.get(name)!.hidden = !selected;
    }
    renderView();
    if (focus) tabs.get(active)?.focus({ preventScroll: true });
  }

  function followPipelineLink(view: View) {
    selectView(view);
    focusAndScroll(tabs.get(view));
  }

  function openBoard(id: string, run: string | null = null) {
    const cohort = state.modules.benchmarks.snapshot?.cohorts.find((item) => item.id === id);
    if (!cohort) return;
    Object.assign(board, { mode: "pareto", layer: cohort.layer, board: cohort.id, run });
    viewDependencies = [];
    selectView("benchmarks", true);
  }

  function openRelated(item: Digest["items"][number]) {
    if (!item.related) return;
    const { record_id, cohort_id } = item.related;
    if (item.module === "benchmarks" && cohort_id) { openBoard(cohort_id, record_id); return; }
    const view = item.module === "extensions" ? "extensions" : "ecosystem";
    if (view === "extensions") extension = extensionFilters();
    else tools = toolFilters();
    viewDependencies = [];
    selectView(view);
    const field = view === "extensions" ? "data-extension-card" : "data-tool-event";
    const node = [...sections.get(view)!.querySelectorAll<HTMLElement>("[" + field + "]")]
      .find((element) => element.getAttribute(field) === record_id);
    const details = view === "ecosystem" ? node?.closest("details") : null;
    if (details) details.open = true;
    focusAndScroll(node ?? tabs.get(view));
  }

  function renderView() {
    const domain = state.domain;
    const checkedAt = now();
    const deadlines = () => modules.map((module) => {
      const { descriptor } = state.modules[module];
      return descriptor ? isExpired(descriptor, checkedAt) : false;
    });
    let dependencies: unknown[];
    if (active === "pipeline") {
      const domainId = domain?.domain ?? null;
      // Revalidation of the same domain keeps the controls mounted while the new snapshot set loads.
      if (state.busy && viewDependencies[0] === active && viewDependencies[1] === domainId) return;
      const files = modules.map((module) => {
        const { status, snapshot, issue, cached } = state.modules[module];
        return [status, snapshot?.snapshot_id, snapshot?.generated_at, issue, cached];
      });
      dependencies = [active, domainId, JSON.stringify([domain, state.manifest?.generated_at, state.manifest?.publication,
        state.manifestCached, files, deadlines()])];
    } else {
      dependencies = [active, domain, state.modules[active === "briefing" ? "digest" : active]];
      if (active === "briefing") dependencies.push(state.manifest, state.modules.benchmarks,
        state.modules.extensions, state.modules.ecosystem, ...deadlines());
    }
    if (dependencies.length === viewDependencies.length && dependencies.every((item, i) => item === viewDependencies[i])) return;
    viewDependencies = dependencies;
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
      const rendered = benchmarks(context, board, (signal) => domain ? loader.history(domain, signal) : Promise.resolve([]));
      section.replaceChildren(rendered.view);
      disposeView = rendered.dispose;
    } else {
      const content = active === "briefing" ? briefing(context, openRelated, openBoard,
        pipelinePulse(derivePipeline(state, checkedAt), () => followPipelineLink("pipeline"))) :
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
    metadata.replaceChildren();
    if (manifest) metadata.append(
      bootstrap ? html("span", { class: "publication-flag" }, "内置初始快照") : html("span", { class: "publication-label" }, "最新发布"),
      html("span", { class: "publication-time" }, timestamp(manifest.generated_at, zone)),
      html("span", { class: "successful-time muted" }, "信源上次成功 ", timestamp(latestSuccess, zone)));
    else if (busy) metadata.append(html("span", { class: "muted" }, "正在读取清单…"));

    options(domainSwitch, manifest?.domains.map((item) => [item.domain, item.label]) ?? [["", "—"]],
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
    footer.replaceChildren(html("span", {}, "Frontier Pulse"),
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
    renderStatus();
    renderView();
    if (!update.busy && fatalRetry) {
      fatalRetry = false;
      announce(update.manifestIssue ?? "快照已重验证");
    }
  }

  function refresh() {
    fatalRetry = true;
    void loader.load(requestedDomain, receive);
  }

  function restoreRoute() {
    const route = readRoute(new URL(location.href));
    selectView(route.view, false, false);
    if (requestedDomain !== route.domain) {
      requestedDomain = route.domain;
      fallbackLabel = null;
      refresh();
    }
  }

  window.addEventListener("hashchange", restoreRoute, { signal });
  window.addEventListener("popstate", restoreRoute, { signal });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") refresh();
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
  void loader.load(requestedDomain, receive);

  return () => { lifetime.abort(); window.clearInterval(clock); disposeView?.(); };
}

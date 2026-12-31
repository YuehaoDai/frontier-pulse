import { isExpired } from "../data/contract.ts";
import type { DomainEntry, Module } from "../data/contract.ts";
import type { DashboardState, ModuleState } from "../data/loader.ts";
import { action, empty, html, icon, timestamp } from "./dom.ts";

export type ViewContext = {
  state: DashboardState;
  domain: DomainEntry | null;
  now: () => number;
  retry: () => void;
  openSourceHealth?: () => void;
  announce: (message: string) => void;
};

function sourceHealthLink(context: ViewContext) {
  const link = html("a", { class: "control", href: "#briefing" }, "查看信源健康");
  if (context.openSourceHealth) {
    link.addEventListener("click", (event) => {
      if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey ||
          event.altKey || event.shiftKey) return;
      event.preventDefault();
      context.openSourceHealth!();
    });
  }
  return link;
}

export function hero(title: string, module: Module, context: ViewContext) {
  const entry = context.state.modules[module];
  const time = entry.snapshot?.generated_at;
  const timezone = context.domain?.timezone ?? "UTC";
  return html("header", { class: "hero" },
    html("h1", {}, title),
    time ? html("div", { class: "hero-note" }, "快照生成", timestamp(time, timezone)) : null);
}

export function unavailable<K extends Module>(entry: ModuleState<K>, context: ViewContext) {
  if (entry.status === "loading") return html("div", { class: "panel skeleton", role: "status" }, "正在加载快照…");
  return html("div", { class: "panel" }, empty(
    entry.issue ? "模块暂不可用 · " + entry.issue : "模块暂不可用",
    action("重试快照", context.retry, { class: "control" }),
  ));
}

export function moduleNotice<K extends Module>(entry: ModuleState<K>, context: ViewContext) {
  if (!entry.snapshot) return null;
  const conditions = [];
  if (entry.status === "partial") conditions.push("部分信源未更新");
  if (entry.status === "stale") conditions.push("沿用上次快照");
  if (entry.cached) conditions.push("浏览器缓存");
  const expired = Boolean(entry.descriptor && !context.state.isHistorical && isExpired(entry.descriptor, context.now()));
  const deadline = context.state.isHistorical ? null : html("span", { "data-stale-after": entry.descriptor?.stale_after,
    hidden: !expired }, "快照已过期");
  const canRetry = entry.cached || entry.status === "stale" || context.state.manifestCached || expired;
  const control = canRetry ? action("重试", context.retry, { class: "control" })
    : entry.status === "partial" ? sourceHealthLink(context) : null;
  const state = html("div", { class: "notice", "data-module-notice": true,
    "data-degraded": conditions.length > 0 ? "true" : null },
    icon("alert"), conditions.length ? html("strong", {}, conditions.join(" · ")) : null, deadline,
    entry.issue ? html("span", {}, entry.issue) : null, control);
  state.hidden = !conditions.length && (deadline?.hidden ?? true);
  return state;
}

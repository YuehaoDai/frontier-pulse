// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mountDashboard } from "../src/app.ts";
import { readRoute } from "../src/navigation.ts";
import { records } from "./records.ts";
import { deadline, fixture, generated, modules } from "./fixtures.ts";

let dispose: (() => void) | undefined;
const element = <T extends HTMLElement = HTMLElement>(selector: string) => document.querySelector<T>(selector)!;
const click = (selector: string) => element(selector).click();
const change = (selector: string, value: string) => {
  const field = element<HTMLInputElement | HTMLSelectElement>(selector);
  field.value = value;
  field.dispatchEvent(new Event("change", { bubbles: true }));
};
const visible = () => element(".view:not([hidden])");
let manifestCalls = 0;

async function start(path = "?domain=ai#briefing", empty = false, now = () => Date.parse(generated)) {
  window.history.replaceState(null, "", "/" + path);
  const sample = empty ? fixture() : records();
  const other = fixture("infra", "infra-one");
  sample.manifest.domains.push(other.entry);
  dispose = mountDashboard({ root: document.body, base: new URL("/project/data/", location.href),
    now, fetcher: async (request) => {
      const path = new URL(request).pathname;
      if (path.endsWith("/manifest.json")) {
        manifestCalls += 1;
        return Response.json(sample.manifest);
      }
      if (path.endsWith("/archive-index.json")) return Response.json({ schema_version: 1, domains: {} });
      for (const key of modules) {
        if (path.endsWith(sample.entry.modules[key].path)) return Response.json(sample.files[key]);
        if (path.endsWith(other.entry.modules[key].path)) return Response.json(other.files[key]);
      }
      return new Response(null, { status: 404 });
    },
  });
  await vi.waitFor(() => expect(element("#main-content").getAttribute("aria-busy")).toBe("false"));
}

beforeEach(() => { manifestCalls = 0; window.localStorage.clear(); });
afterEach(() => { dispose?.(); dispose = undefined; vi.useRealTimers(); vi.unstubAllGlobals(); });

describe("dashboard views", () => {
  it("parses a deep link and falls back from unknown domains without changing the tab", async () => {
    expect(readRoute(new URL("https://example.com/app/?domain=ai#briefing"))).toEqual({ domain: "ai", view: "briefing" });
    await start("?domain=unknown#extensions");
    expect(visible().id).toBe("view-extensions");
    expect(element<HTMLSelectElement>("#domain-switch").value).toBe("ai");
    expect(location.search + location.hash).toBe("?domain=ai#extensions");
    expect(element("#domain-notice").textContent).toMatch(/未知领域.*AI/);
    click("#theme-toggle");
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(window.localStorage.getItem("frontier-pulse.theme.v1")).toBe('"light"');
  });

  it("remembers filters across tabs and resets them on a domain switch", async () => {
    await start("?domain=ai#extensions");
    click('[data-extension-type="mcp"]');
    click("#tab-ecosystem");
    click("#tab-extensions");
    expect(element('[data-extension-type="mcp"]').getAttribute("aria-pressed")).toBe("true");
    change("#domain-switch", "infra");
    await vi.waitFor(() => expect(element("#main-content").getAttribute("aria-busy")).toBe("false"));
    expect(visible().id).toBe("view-extensions");
    expect(element('[data-extension-type="all"]').getAttribute("aria-pressed")).toBe("true");
    expect(location.search + location.hash).toBe("?domain=infra#extensions");
  });

  it("starts the extension view with verified popularity ahead of catalog entries", async () => {
    await start("?domain=ai#extensions");
    expect(element('[data-extension-ranking="established"]').getAttribute("aria-pressed")).toBe("true");
    const top = element("[data-extension-card]");
    expect(top.dataset.extensionCard).toBe("mcp-tool");
    expect(top.textContent).toContain("42");
    expect(top.textContent).toContain("星标");
  });

  it("revalidates on return to the foreground and on explicit refresh", async () => {
    await start();
    const current = manifestCalls;
    document.dispatchEvent(new Event("visibilitychange"));
    await vi.waitFor(() => expect(manifestCalls).toBe(current + 1));
    click("#refresh-dashboard");
    await vi.waitFor(() => expect(manifestCalls).toBe(current + 2));
  });

  it("reveals a fresh snapshot's expiry notice when the periodic check reaches the deadline", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    let now = Date.parse(deadline) - 1;
    await start("?domain=ai#benchmarks", false, () => now);
    const notice = element("[data-module-notice]");
    const badge = element("[data-stale-after]");
    expect(notice.hidden).toBe(true);
    expect(badge.hidden).toBe(true);

    now = Date.parse(deadline);
    vi.advanceTimersByTime(30_000);

    expect(notice.hidden).toBe(false);
    expect(badge.hidden).toBe(false);
  });

  it("opens source health and jumps to the referenced briefing then to the matching run", async () => {
    await start();
    expect(visible().textContent).toMatch(/1 未运行/);
    click(".health summary");
    expect(element<HTMLDetailsElement>(".health").open).toBe(true);
    expect(visible().textContent).toMatch(/待运行来源/);
    expect(visible().textContent).toMatch(/暂无同口径基线/);
    click('[data-alert="new_leader"]');
    expect(document.activeElement?.id).toBe("brief-new");
    click("#brief-new [data-related]");
    expect(visible().id).toBe("view-benchmarks");
    expect(element(".run-summary").textContent).toContain("PAIR-A");
  });

  it("supports roving tab focus and activates a view with End and arrow keys", async () => {
    await start();
    const tab = element("#tab-briefing");
    tab.focus();
    tab.dispatchEvent(new KeyboardEvent("keydown", { key: "End", bubbles: true }));
    expect(visible().id).toBe("view-pipeline");
    expect(document.activeElement?.id).toBe("tab-pipeline");
    document.activeElement?.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true }));
    expect(visible().id).toBe("view-ecosystem");
    document.activeElement?.dispatchEvent(new KeyboardEvent("keydown", { key: "Home", bubbles: true }));
    expect(document.activeElement?.id).toBe("tab-briefing");
  });

  it("links scatter focus, Enter selection, Escape dismissal and rank table selection", async () => {
    await start("?domain=ai#benchmarks");
    const point = element('[data-run-point="pair-b"]');
    point.dispatchEvent(new FocusEvent("focus"));
    expect(element(".chart-tooltip").hidden).toBe(false);
    point.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(element(".run-summary").textContent).toContain("PAIR-B");
    expect(element('[data-ranking-id="pair-b"]').dataset.selected).toBe("true");
    point.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(element(".chart-tooltip").hidden).toBe(true);
    click('[data-select-run="pair-a"]');
    expect(element('[data-run-point="pair-a"]').getAttribute("aria-pressed")).toBe("true");
    expect(visible().textContent).toMatch(/1 条缺成本/);
  });

  it("isolates each benchmark layer and shows composite coverage and history empty state", async () => {
    await start("?domain=ai#benchmarks");
    click('[data-layer="model"]');
    expect(document.querySelector('[data-run-point="pair-a"]')).toBeNull();
    click('[data-benchmark-mode="percentiles"]');
    expect(visible().textContent).toMatch(/1\/2/);
    expect(element("[data-composite-id=c]").textContent).toContain("—");
    click('[data-layer="harness"]');
    expect(visible().textContent).toMatch(/当期暂无同层合成榜/);
    click('[data-benchmark-mode="pareto"]');
    expect(element<HTMLSelectElement>("#benchmark-board").selectedOptions[0].textContent).toContain("FIXED-MODEL");
    click(".history summary");
    await vi.waitFor(() => expect(element(".history").textContent).toMatch(/暂无同口径历史样本/));
  });

  it("combines extension filters, renders unknown categories and never parses record markup", async () => {
    await start("?domain=ai#extensions");
    expect(document.querySelector("[data-injected]")).toBeNull();
    const record = element('[data-extension-card="sample-cli"]');
    expect(record.textContent).toContain("<strong data-injected>");
    expect(record.querySelector('a[href^="http:"]')).toBeNull();
    click('[data-extension-ranking="established"]');
    click('[data-extension-type="mcp"]');
    click('[data-extension-category="unknown"]');
    expect(element("#extension-count").textContent).toBe("1 项");
    expect(visible().textContent).toContain("未识别分类");
    const search = element<HTMLInputElement>("#extension-search");
    search.value = "no result";
    search.dispatchEvent(new Event("input", { bubbles: true }));
    expect(visible().textContent).toContain("没有匹配结果");
    click("[data-clear-extensions]");
    expect(document.activeElement).toBe(search);
    expect(element("#extension-count").textContent).toBe("3 项");
  });

  it("shows permission details before copying and offers selectable text if the clipboard rejects", async () => {
    Object.defineProperty(navigator, "clipboard", {
      configurable: true, value: { writeText: () => Promise.reject(new Error("not allowed")) },
    });
    await start("?domain=ai#extensions");
    const entry = '[data-extension-card="mcp-tool"]';
    expect(document.querySelector('[data-extension-card="blocked-tool"] [data-copy]')).toBeNull();
    expect(element(entry + " details").textContent).toContain("读取工作区");
    click(entry + " summary");
    click(entry + " [data-copy]");
    await vi.waitFor(() => expect(element<HTMLTextAreaElement>(entry + " textarea").value).toBe("npm install -g fixture-cli@1.2.3"));
    expect(document.activeElement).toBe(element(entry + " textarea"));
    Reflect.deleteProperty(navigator, "clipboard");
  });

  it("preserves a tool state filter, returns focus and reloads domain-scoped personal status", async () => {
    await start("?domain=ai#ecosystem");
    click(".tool-row details summary");
    expect(visible().textContent).toContain("对照浏览器操作入口");
    click('[data-arsenal-filter="to_try"]');
    change('[data-tool-status="ego-lite"]', "daily_driver");
    expect(document.querySelector('[data-tool-card="ego-lite"]')).toBeNull();
    expect(document.activeElement?.getAttribute("data-arsenal-filter")).toBe("to_try");
    expect(element("#action-status").textContent).toMatch(/Ego Lite.*主力/);
    dispose?.();
    await start("?domain=ai#ecosystem");
    expect(element<HTMLSelectElement>('[data-tool-status="ego-lite"]').value).toBe("daily_driver");
    expect(visible().textContent).toContain("浏览器方案对照");
  });

  it.each(["briefing", "benchmarks", "extensions", "ecosystem"])("shows a valid empty snapshot for %s", async (view) => {
    await start("?domain=ai#" + view, true);
    expect(visible().textContent).toMatch(/当期暂无记录/);
    expect(visible().textContent).not.toMatch(/模块暂不可用/);
  });
});

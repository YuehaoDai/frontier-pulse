// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mountDashboard } from "../src/app.ts";
import { parseManifest, parseSnapshot } from "../src/data/contract.ts";
import { initialState } from "../src/data/loader.ts";
import { readRoute } from "../src/navigation.ts";
import { moduleNotice } from "../src/ui/context.ts";
import type { ViewContext } from "../src/ui/context.ts";
import { archiveEditions, board, records, run } from "./records.ts";
import { deadline, evidence, extension, fixture, generated, modules } from "./fixtures.ts";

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

type DashboardFixture = Omit<ReturnType<typeof fixture>, "files"> & { files: Record<typeof modules[number], unknown> };

async function start(path = "?domain=ai#briefing", empty = false, now = () => Date.parse(generated),
  sample: DashboardFixture = empty ? fixture() : records(), archives: DashboardFixture[] = []) {
  window.history.replaceState(null, "", "/" + path);
  const other = fixture("infra", "infra-one");
  sample.manifest.domains.push(other.entry);
  dispose = mountDashboard({ root: document.body, base: new URL("/project/data/", location.href),
    now, fetcher: async (request) => {
      const path = new URL(request).pathname;
      if (path === "/project/data/manifest.json") {
        manifestCalls += 1;
        return Response.json(sample.manifest);
      }
      const archiveDate = (edition: DashboardFixture) => edition.manifest.generated_at.slice(0, 10);
      if (path.endsWith("/archive-index.json")) {
        return Response.json({ schema_version: 1, domains: { ai: archives.map(archiveDate) } });
      }
      for (const edition of archives) {
        if (path.endsWith("/archives/ai/" + archiveDate(edition) + "/manifest.json")) return Response.json(edition.manifest);
      }
      for (const edition of [sample, other, ...archives]) {
        for (const key of modules) {
          if (path.endsWith(edition.entry.modules[key].path)) return Response.json(edition.files[key]);
        }
      }
      return new Response(null, { status: 404 });
    },
  });
  await vi.waitFor(() => expect(element("#main-content").getAttribute("aria-busy")).toBe("false"));
}

beforeEach(() => { manifestCalls = 0; window.localStorage.clear(); });
afterEach(() => { dispose?.(); dispose = undefined; vi.useRealTimers(); vi.unstubAllGlobals(); });

describe("edition navigation", () => {
  const open = (path?: string) => {
    const { latest, older, earlier } = archiveEditions();
    return start(path, false, () => Date.parse("2026-11-29T04:00:00Z"), latest, [older, earlier]);
  };
  const settled = () => vi.waitFor(() => expect(element("#main-content").getAttribute("aria-busy")).toBe("false"));

  it("switches issues with the select and arrows and returns from the archive banner", async () => {
    await open("?domain=ai&date=2026-11-29#briefing");
    const select = () => element<HTMLSelectElement>("#edition-switch");
    expect(select().value).toBe("2026-11-29");
    expect(location.search).toBe("?domain=ai");
    expect(element<HTMLButtonElement>('[aria-label="下一期"]').disabled).toBe(true);
    click('[aria-label="上一期"]');
    await settled();
    expect(select().value).toBe("2026-11-28");
    expect(element(".archive-banner").textContent).toContain("2026-11-28");
    change("#edition-switch", "2026-11-27");
    await settled();
    expect(element<HTMLButtonElement>('[aria-label="上一期"]').disabled).toBe(true);
    click('[aria-label="下一期"]');
    await settled();
    expect(select().value).toBe("2026-11-28");
    click(".archive-banner button");
    await settled();
    expect(element(".archive-banner").hidden).toBe(true);
    expect(select().value).toBe("2026-11-29");
  });

  it("follows a real milestone link and focuses the archived report", async () => {
    await open();
    expect(element(".story-delta").textContent).toContain("本次支持批量导出");
    expect(element(".story-meta").textContent).toContain("Fixture · 重大版本");
    click(".evolution-trail summary");
    expect(element<HTMLDetailsElement>(".evolution-trail").open).toBe(true);
    expect([...visible().querySelectorAll(".evolution-trail time")].map((time) => time.textContent))
      .toEqual(["2026-11-28", "2026-11-27"]);
    const link = element<HTMLAnchorElement>(".story-evolution a[data-edition-link]");
    expect(readRoute(new URL(link.href))).toMatchObject({ date: "2026-11-28", item: "previous", view: "briefing" });
    const modified = new MouseEvent("click", { bubbles: true, cancelable: true, ctrlKey: true });
    link.dispatchEvent(modified);
    expect(modified.defaultPrevented).toBe(false);
    expect(location.search).toBe("?domain=ai");
    link.click();
    await settled();
    const target = element("#brief-previous");
    expect(target.classList.contains("is-targeted")).toBe(true);
    expect(document.activeElement).toBe(target);
    expect(element(".archive-banner").textContent).toContain("来自最新期时间线跳转");
    expect(visible().textContent).toContain("本期研判");
    expect(visible().querySelector("[data-stale-after]")).toBeNull();
    document.dispatchEvent(new Event("visibilitychange"));
    expect(location.search).toContain("date=2026-11-28");
    click("#brief-previous [data-return-latest]");
    await settled();
    expect(location.search).toBe("?domain=ai");
    expect(visible().querySelector("#brief-new")).not.toBeNull();
  });

  it("opens direct links and clears the item when changing tabs", async () => {
    await open("?domain=ai&date=2026-11-28&item=previous#briefing");
    expect(document.activeElement?.id).toBe("brief-previous");
    click("#tab-extensions");
    expect(location.search).toBe("?domain=ai&date=2026-11-28");
  });

  it("announces a missing report and stays in its edition", async () => {
    await open("?date=2026-11-28&item=missing#briefing");
    expect(location.search).toContain("date=2026-11-28");
    expect(element("#action-status").textContent).toMatch(/未找到.*报道/);
    expect(document.activeElement).toBe(element("#main-content"));
  });

  it("shows the latest with a notice for an unknown edition", async () => {
    await open("?date=2026-11-24&item=previous#briefing");
    expect(location.search).toBe("?domain=ai");
    expect(element(".site-meta").textContent).toContain("未找到 2026-11-24 归档，已显示最新一期");
  });
});

describe("dashboard views", () => {
  it("opens on light newsprint for new readers and restores a chosen dark theme", async () => {
    await start();
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(element("header.masthead").textContent).toContain("前沿内参");
    click("#theme-toggle");
    expect(document.documentElement.dataset.theme).toBe("dark");
    dispose?.();
    await start();
    expect(document.documentElement.dataset.theme).toBe("dark");
  });

  it("parses a deep link and falls back from unknown domains without changing the tab", async () => {
    expect(readRoute(new URL("https://example.com/app/?domain=ai#briefing"))).toEqual({
      domain: "ai", view: "briefing", date: null, item: null,
    });
    await start("?domain=unknown#extensions");
    expect(visible().id).toBe("view-extensions");
    expect(element<HTMLSelectElement>("#domain-switch").value).toBe("ai");
    expect(location.search + location.hash).toBe("?domain=ai#extensions");
    expect(element("#domain-notice").textContent).toMatch(/未知领域.*AI/);
    click("#theme-toggle");
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(window.localStorage.getItem("frontier-pulse.theme.v1")).toBe('"dark"');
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

  it("renders 24 extensions at a time and returns to page one when searching", async () => {
    const sample = records();
    sample.files.extensions.extensions = Array.from({ length: 50 }, (_, index) => ({
      ...extension(), type: "skill", id: "skill-" + index, name: "Fixture Skill " + index,
      popularity_score: 50 - index, has_verified_metric: true,
      popularity_metric: { kind: "installs", value: 200 - index, source_id: "upstream" },
    }));
    sample.files.extensions.ranking_groups = [];
    await start("?domain=ai#extensions", false, undefined, sample);
    const cards = () => [...visible().querySelectorAll<HTMLElement>("[data-extension-card]")];
    expect(cards()).toHaveLength(24);
    expect(element("[data-extension-page]").textContent).toContain("1 / 3");
    expect(element<HTMLButtonElement>("[data-extension-prev]").disabled).toBe(true);
    click("[data-extension-next]");
    expect(cards()[0].dataset.extensionCard).toBe("skill-24");
    click("[data-extension-next]");
    expect(cards()).toHaveLength(2);
    expect(element<HTMLButtonElement>("[data-extension-next]").disabled).toBe(true);
    click("[data-extension-prev]");
    expect(cards()[0].dataset.extensionCard).toBe("skill-24");
    const field = element<HTMLInputElement>("#extension-search");
    field.value = "Fixture Skill 49";
    field.dispatchEvent(new Event("input", { bubbles: true }));
    expect(element("[data-extension-page]").textContent).toContain("1 / 1");
    expect(cards().map((card) => card.dataset.extensionCard)).toEqual(["skill-49"]);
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
    expect(notice.querySelector("button.control")?.textContent).toBe("重试");
  });

  it("links live partial module banners to briefing source health instead of offering a futile retry", async () => {
    const sample = records();
    const partialIssue = { code: "incomplete", message: "部分信源或数据口径暂未完整覆盖。" };
    Object.assign(sample.entry.modules.extensions, { status: "partial", issue: partialIssue });
    Object.assign(sample.entry.modules.digest, { status: "partial", issue: partialIssue });
    await start("?domain=ai#extensions", false, () => Date.parse(generated), sample);

    const extNotice = visible().querySelector<HTMLElement>("[data-module-notice]")!;
    expect(extNotice.hidden).toBe(false);
    expect(extNotice.textContent).toContain("部分信源未更新");
    expect(extNotice.querySelector("button")).toBeNull();
    const healthLink = extNotice.querySelector<HTMLAnchorElement>("a.control")!;
    expect(healthLink.getAttribute("href")).toBe("#briefing");
    expect(healthLink.textContent).toBe("查看信源健康");

    const before = manifestCalls;
    healthLink.click();
    expect(visible().id).toBe("view-briefing");
    expect(location.search + location.hash).toBe("?domain=ai#briefing");
    expect(manifestCalls).toBe(before);
    const disclosure = element<HTMLDetailsElement>(".health");
    expect(disclosure.open).toBe(true);

    disclosure.open = false;
    const briefNotice = visible().querySelector<HTMLElement>("[data-module-notice]")!;
    expect(briefNotice.querySelector("button")).toBeNull();
    briefNotice.querySelector<HTMLAnchorElement>("a.control")!.click();
    expect(disclosure.open).toBe(true);
    expect(manifestCalls).toBe(before);
  });

  it("retains the retry button on stale, expired or browser-cached notices", async () => {
    const staleSample = records();
    Object.assign(staleSample.entry.modules.extensions, {
      status: "stale",
      issue: { code: "upstream_unavailable", message: "上游信源暂时不可用。" },
    });
    await start("?domain=ai#extensions", false, () => Date.parse(generated), staleSample);
    const staleNotice = visible().querySelector<HTMLElement>("[data-module-notice]")!;
    expect(staleNotice.querySelector("a.control")).toBeNull();
    const staleRetry = staleNotice.querySelector<HTMLButtonElement>("button.control")!;
    expect(staleRetry.textContent).toBe("重试");
    const callsBefore = manifestCalls;
    staleRetry.click();
    await vi.waitFor(() => expect(manifestCalls).toBe(callsBefore + 1));
    dispose?.();

    const expiredPartial = records();
    Object.assign(expiredPartial.entry.modules.extensions, {
      status: "partial",
      issue: { code: "incomplete", message: "部分信源或数据口径暂未完整覆盖。" },
    });
    await start("?domain=ai#extensions", false, () => Date.parse(deadline), expiredPartial);
    const expiredNotice = visible().querySelector<HTMLElement>("[data-module-notice]")!;
    expect(expiredNotice.querySelector<HTMLElement>("[data-stale-after]")?.hidden).toBe(false);
    expect(expiredNotice.querySelector("a.control")).toBeNull();
    expect(expiredNotice.querySelector("button.control")?.textContent).toBe("重试");
    dispose?.();

    let offline = false;
    const cachedSample = records();
    window.history.replaceState(null, "", "/?domain=ai#extensions");
    dispose = mountDashboard({
      root: document.body, base: new URL("/project/data/", location.href),
      now: () => Date.parse(generated),
      fetcher: async (request) => {
        if (offline) throw new TypeError("offline");
        const path = new URL(request).pathname;
        if (path === "/project/data/manifest.json") return Response.json(cachedSample.manifest);
        if (path.endsWith("/archive-index.json")) return Response.json({ schema_version: 1, domains: { ai: [] } });
        for (const key of modules) {
          if (path.endsWith(cachedSample.entry.modules[key].path)) return Response.json(cachedSample.files[key]);
        }
        return new Response(null, { status: 404 });
      },
    });
    await vi.waitFor(() => expect(element("#main-content").getAttribute("aria-busy")).toBe("false"));
    offline = true;
    click("#refresh-dashboard");
    await vi.waitFor(() => expect(element("#main-content").getAttribute("aria-busy")).toBe("false"));
    const cachedNotice = visible().querySelector<HTMLElement>("[data-module-notice]")!;
    expect(cachedNotice.textContent).toContain("浏览器缓存");
    expect(cachedNotice.querySelector("a.control")).toBeNull();
    expect(cachedNotice.querySelector("button.control")?.textContent).toBe("重试");

    const parsedDomain = parseManifest(cachedSample.manifest).domains[0];
    const descriptor = parsedDomain.modules.extensions!;
    const snapshot = parseSnapshot("extensions", cachedSample.files.extensions, parsedDomain, descriptor);
    const partialEntry = { status: "partial" as const, snapshot, descriptor, cached: false, issue: "部分覆盖" };
    const baseContext: ViewContext = {
      state: { ...initialState, busy: false, domain: parsedDomain, manifest: parseManifest(cachedSample.manifest) },
      domain: parsedDomain, now: () => Date.parse(generated), retry: () => {}, announce: () => {},
    };
    expect(moduleNotice(partialEntry, baseContext)?.querySelector("a.control")?.textContent).toBe("查看信源健康");
    expect(moduleNotice({ ...partialEntry, cached: true }, baseContext)?.querySelector("button.control")?.textContent)
      .toBe("重试");
    expect(moduleNotice(partialEntry, {
      ...baseContext, state: { ...baseContext.state, manifestCached: true },
    })?.querySelector("button.control")?.textContent).toBe("重试");
  });

  it("opens source health and jumps to the referenced briefing then to the matching run", async () => {
    await start();
    expect(visible().textContent).toMatch(/1 未运行/);
    click(".health summary");
    expect(element<HTMLDetailsElement>(".health").open).toBe(true);
    expect(visible().textContent).toMatch(/待运行来源/);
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
    expect(element(".run-summary").textContent).toContain("PAIR-B");
    point.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(element(".run-summary").textContent).toContain("PAIR-B");
    expect(element('[data-ranking-id="pair-b"]').dataset.selected).toBe("true");
    point.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(element(".chart-tooltip").hidden).toBe(true);
    click('[data-select-run="pair-a"]');
    expect(element('[data-run-point="pair-a"]').getAttribute("aria-pressed")).toBe("true");
    expect(visible().textContent).toMatch(/1 条缺成本/);
  });

  it("filters scatter points and matrix rows through the brand legend, then restores both", async () => {
    const sample = records();
    const runs = sample.files.benchmarks.cohorts[0].runs;
    runs[0].model!.name = "Claude Opus";
    runs[1].model!.name = "GPT-6 Sol";
    await start("?domain=ai#benchmarks", false, undefined, sample);
    const legend = '[data-brand-filter="openai"]';
    const points = () => [...visible().querySelectorAll("[data-run-point]:not([data-brand-hidden])")];
    expect(element(legend).querySelector("svg")).not.toBeNull();
    expect(element(legend).textContent).toContain("OpenAI");
    click(legend);
    expect(element(legend).getAttribute("aria-pressed")).toBe("true");
    expect(points().map((point) => point.getAttribute("data-run-point"))).toEqual(["pair-b"]);
    expect(visible().querySelectorAll("[data-ranking-id]")).toHaveLength(1);
    expect(element(".run-summary").textContent).toContain("GPT-6 Sol");
    click(legend);
    expect(points()).toHaveLength(4);
    expect(visible().querySelectorAll("[data-ranking-id]")).toHaveLength(5);
  });

  it("opens an unpriced board from the rail and draws the top 12 branded bars", async () => {
    const sample = records();
    const runs = Array.from({ length: 14 }, (_, index) => ({
      ...run("almanac-" + index, 90 - index, null, index + 1),
      model: { id: "almanac-model-" + index, name: (index % 2 ? "Gemini " : "Claude ") + index, version: "1" },
    }));
    sample.files.benchmarks.cohorts.push(board("almanac", runs,
      { benchmark: { id: "benchmark_almanac", name: "Benchmark Almanac", version: "1.0" }, cost_basis: null }));
    await start("?domain=ai#benchmarks", false, undefined, sample);
    click('[data-board-shortcut="almanac"]');
    expect(element<HTMLSelectElement>("#benchmark-board").value).toBe("almanac");
    expect(visible().querySelector("#pareto-chart")).toBeNull();
    expect(visible().querySelectorAll("[data-bar-run]")).toHaveLength(12);
    expect(element("[data-bar-run] svg").getAttribute("data-brand")).toBe("anthropic");
    click('[data-brand-filter="google"]');
    expect(visible().querySelectorAll("[data-bar-run]")).toHaveLength(7);
    expect(element("[data-bar-run]").textContent).toContain("Gemini 1");
  });

  it("switches a priced board to branded bars, ranks by cost or value and keeps the selected run", async () => {
    const sample = records();
    const [first] = sample.files.benchmarks.cohorts[0].runs;
    first.model!.name = "Claude Opus";
    first.harness!.name = "Codex";
    await start("?domain=ai#benchmarks", false, undefined, sample);
    expect(element('[data-chart-view="scatter"]').getAttribute("aria-pressed")).toBe("true");
    click('[data-chart-view="bars"]');
    const order = () => [...visible().querySelectorAll("[data-bar-run]")].map((node) => node.getAttribute("data-bar-run"));
    expect(visible().querySelector("#pareto-chart")).toBeNull();
    expect(order()).toEqual(["pair-a", "pair-b", "pair-d", "pair-e", "pair-c"]);
    expect([...element('[data-bar-run="pair-a"]').querySelectorAll("svg")].map((node) => node.dataset.brand))
      .toEqual(["anthropic", "openai"]);
    click('[data-bar-sort="cost"]');
    expect(order()).toEqual(["pair-c", "pair-b", "pair-d", "pair-a"]);
    click('[data-bar-sort="value"]');
    expect(order()).toEqual(["pair-b", "pair-d", "pair-a"]);
    click('[data-bar-run="pair-b"]');
    expect(element(".run-summary").textContent).toContain("PAIR-B");
    expect(element('[data-bar-run="pair-b"]').getAttribute("aria-pressed")).toBe("true");
    click('[data-chart-view="scatter"]');
    expect(element('[data-run-point="pair-b"]').getAttribute("aria-pressed")).toBe("true");
  });

  it("sorts the benchmark matrix by cost and pins a run from anywhere on its row", async () => {
    await start("?domain=ai#benchmarks");
    const rows = () => [...visible().querySelectorAll<HTMLTableRowElement>("[data-ranking-id]")];
    click('[data-sort-runs="cost"]');
    expect(rows().map((row) => row.dataset.rankingId)).toEqual(["pair-c", "pair-b", "pair-d", "pair-a", "pair-e"]);
    rows()[2].click();
    expect(element(".run-summary").textContent).toContain("PAIR-D");
    expect(element('[data-run-point="pair-d"]').getAttribute("aria-pressed")).toBe("true");
    click('[data-sort-runs="cost"]');
    expect(rows()[0].dataset.rankingId).toBe("pair-a");
    expect(rows().at(-1)?.dataset.rankingId).toBe("pair-e");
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
    click('[data-radar-view="directory"]');
    click(".tool-row details summary");
    expect(visible().textContent).toContain("对照浏览器操作入口");
    click('[data-arsenal-filter="to_try"]');
    change('[data-tool-status="ego-lite"]', "daily_driver");
    expect(document.querySelector('[data-tool-card="ego-lite"]')).toBeNull();
    expect(document.activeElement?.getAttribute("data-arsenal-filter")).toBe("to_try");
    expect(element("#action-status").textContent).toMatch(/Ego Lite.*主力/);
    dispose?.();
    await start("?domain=ai#ecosystem");
    click('[data-radar-view="directory"]');
    expect(element<HTMLSelectElement>('[data-tool-status="ego-lite"]').value).toBe("daily_driver");
    expect(visible().textContent).not.toContain("浏览器方案对照");
  });

  it("offers the official view when a historical snapshot has no verified hotspots", async () => {
    const sample = records();
    Object.assign(sample.files.ecosystem, { events: [
      { id: "alpha", tool_id: "ego-lite", kind: "release", version: "v2.0.0-alpha.1", title: "Ego Lite alpha",
        summary: "预发布说明", category_id: "coding_agents", evidence },
      { id: "official", tool_id: "ego-lite", kind: "capability", version: null, title: "Browser controls update",
        summary: "官方站点提供的能力说明", category_id: "engineering_architecture",
        evidence: [{ ...evidence[0], published_at: "2026-11-27T12:00:00Z" }] },
    ] });
    await start("?domain=ai#ecosystem", false, undefined, sample);
    expect(visible().textContent).toMatch(/暂无.*热点/);
    expect(visible().querySelector("aside")).toBeNull();
    element<HTMLButtonElement>(".radar-content .empty button").click();
    const event = element('[data-tool-event="official"]');
    expect(event.textContent).toContain("Browser controls update");
    expect(event.querySelector("time")?.dateTime).toBe("2026-11-27T12:00:00Z");
    expect(event.querySelector("a")?.href).toBe(evidence[0].source_url);
    expect(visible().querySelector('[data-tool-event="alpha"]')).toBeNull();
  });

  it("ranks verified hotspots, renders their evidence, and shares their arsenal state with the directory", async () => {
    const sample = records();
    const base = sample.files.ecosystem.tools[0];
    const hot = {
      ...base, id: "repo", name: "lab/context-stack", repository: "lab/context-stack",
      relations: [], category_id: "open_source_frameworks", verification_status: "verified_hot",
      upstream_url: "https://github.com/lab/context-stack", stars: 18420, stars_delta: 2480, delta_window: "week",
      forks: 1201, language: "Python", license: "Apache-2.0", momentum_score: 94,
      summary: "为 LLM 应用构建可复用的检索与索引流程",
      verdict: "可替代现有检索管线中的索引组件",
      why_trending: "总星标 18,420 · 本周 +2,480 ★ · HN 共振（56 条评论）",
      highlights: ["本地增量索引", "回答链接到原文段落"],
      evidence: [...evidence, { ...evidence[0], source_id: "hacker_news_algolia",
        source_url: "https://news.ycombinator.com/item?id=123", kind: "discovery" }],
    };
    Object.assign(sample.files.ecosystem, { tools: [
      { ...hot, id: "slow", momentum_score: 34, stars_delta: 400, name: "lab/smaller-tool" },
      hot, ...sample.files.ecosystem.tools,
      { ...base, id: "news", name: "CEO resigns", relations: [], summary: "A report about the resignation",
        evidence: [{ ...evidence[0], source_id: "hacker_news_algolia", kind: "discovery" }] },
    ] });
    await start("?domain=ai#ecosystem", false, undefined, sample);
    const first = element(".radar-hot");
    expect(first.dataset.toolCard).toBe("repo");
    expect(first.querySelector<HTMLAnchorElement>("h3 a")?.href).toBe("https://github.com/lab/context-stack");
    for (const text of ["18.4k", "本周 +2,480", "可替代现有检索管线", "56 条评论", "回答链接到原文段落",
      "Python", "Apache-2.0", "Forks", "HN 共振"]) expect(first.textContent).toContain(text);
    change('[data-tool-status="repo"]', "tried");
    click('[data-radar-view="directory"]');
    click('[data-arsenal-filter="tried"]');
    expect(element<HTMLSelectElement>('[data-tool-status="repo"]').value).toBe("tried");
    expect(document.querySelector('[data-tool-card="slow"]')).toBeNull();
    click('[data-arsenal-filter="all"]');
    expect(document.querySelector('[data-tool-card="news"]')).toBeNull();
    click('[data-eco-category="open_source_frameworks"]');
    expect(document.querySelector('[data-tool-card="ego-lite"]')).toBeNull();
  });

  it("opens official release notes through a linked briefing record", async () => {
    const sample = records();
    Object.assign(sample.files.ecosystem, { events: [
      { id: "stable", tool_id: "ego-lite", kind: "release", version: "v1.2.2", title: "Session restore",
        summary: "工作区恢复支持共用配置", evidence, signal_kind: "release_highlight",
        metrics_summary: "合并同周 3 个小补丁", highlights: ["修复恢复会话时的冲突"] },
      { id: "official", tool_id: "ego-lite", kind: "capability", version: null, title: "Official article",
        summary: "发布新的开发工具文档", signal_kind: "official_update", evidence },
    ] });
    Object.assign(sample.files.digest.items[0], {
      module: "ecosystem", related: { snapshot_id: "batch-one", record_id: "stable", cohort_id: null },
    });
    await start("?domain=ai#briefing", false, undefined, sample);
    click("#brief-new [data-related]");
    expect(visible().id).toBe("view-ecosystem");
    expect(element('[data-radar-view="official"]').getAttribute("aria-pressed")).toBe("true");
    const release = element('[data-tool-event="stable"]');
    expect(document.activeElement).toBe(release);
    expect(release.textContent).toContain("合并同周 3 个小补丁");
    expect(release.textContent).toContain("修复恢复会话时的冲突");
    expect(element('[data-tool-event="official"]').textContent).toContain("发布新的开发工具文档");
  });

  it.each(["briefing", "benchmarks", "extensions", "ecosystem"])("shows a valid empty snapshot for %s", async (view) => {
    await start("?domain=ai#" + view, true);
    expect(visible().textContent).toMatch(/当期暂无记录/);
    expect(visible().textContent).not.toMatch(/模块暂不可用/);
  });
});

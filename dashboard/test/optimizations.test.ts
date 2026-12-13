// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mountDashboard } from "../src/app.ts";
import { DashboardLoader } from "../src/data/loader.ts";
import type { DashboardState, Fetch } from "../src/data/loader.ts";
import { fixture, generated, modules } from "./fixtures.ts";
import { archiveEditions, records } from "./records.ts";

let dispose: (() => void) | undefined;
const element = <T extends HTMLElement = HTMLElement>(selector: string) => document.querySelector<T>(selector)!;
const visible = () => element(".view:not([hidden])");

type DashboardFixture = Omit<ReturnType<typeof fixture>, "files"> & { files: Record<typeof modules[number], unknown> };

async function start(
  path = "?domain=ai#briefing",
  sample: DashboardFixture = records(),
  archives: DashboardFixture[] = [],
) {
  window.history.replaceState(null, "", "/" + path);
  const requests: string[] = [];
  dispose = mountDashboard({
    root: document.body,
    base: new URL("/project/data/", location.href),
    now: () => Date.parse(generated),
    fetcher: async (request) => {
      const urlPath = new URL(request).pathname;
      requests.push(urlPath);
      if (urlPath === "/project/data/manifest.json") return Response.json(sample.manifest);
      const archiveDate = (edition: DashboardFixture) => edition.manifest.generated_at.slice(0, 10);
      if (urlPath.endsWith("/archive-index.json")) {
        return Response.json({ schema_version: 1, domains: { ai: archives.map(archiveDate) } });
      }
      for (const edition of archives) {
        if (urlPath.endsWith("/archives/ai/" + archiveDate(edition) + "/manifest.json")) {
          return Response.json(edition.manifest);
        }
      }
      for (const edition of [sample, ...archives]) {
        for (const key of modules) {
          if (urlPath.endsWith(edition.entry.modules[key].path)) return Response.json(edition.files[key]);
        }
      }
      return new Response(null, { status: 404 });
    },
  });
  await vi.waitFor(() => expect(element("#main-content").getAttribute("aria-busy")).toBe("false"));
  return { requests };
}

beforeEach(() => { window.localStorage.clear(); });
afterEach(() => { dispose?.(); dispose = undefined; Reflect.deleteProperty(navigator, "clipboard"); });

describe("immutable snapshot cache and zero-flicker revalidation", () => {
  it("reuses validated immutable snapshots on foreground refresh without blanking active modules", async () => {
    const base = new URL("https://owner.github.io/project/data/");
    const sample = fixture();
    const calls: string[] = [];
    const fetch: Fetch = async (url) => {
      const path = new URL(url).pathname.slice(base.pathname.length);
      calls.push(path);
      if (path === "manifest.json") return Response.json(sample.manifest);
      if (path === "archive-index.json") return Response.json({ schema_version: 1, domains: { ai: [] } });
      const mod = modules.find((key) => sample.entry.modules[key].path === path);
      return mod ? Response.json(sample.files[mod]) : new Response(null, { status: 404 });
    };
    const loader = new DashboardLoader(base, fetch, null);
    const firstStates: DashboardState[] = [];
    await loader.load("ai", (state) => firstStates.push(state));
    const afterInitialCount = calls.length;
    expect(afterInitialCount).toBe(6);

    const refreshStates: DashboardState[] = [];
    await loader.load("ai", (state) => refreshStates.push(state));
    // Only manifest.json and archive-index.json are re-fetched; 0 redundant immutable snapshot downloads!
    expect(calls.slice(afterInitialCount).sort()).toEqual(["archive-index.json", "manifest.json"]);
    // Never wiped existing validated snapshots back to "loading" during same-edition revalidation.
    expect(refreshStates.every((state) => state.modules.digest.snapshot !== null)).toBe(true);
  });

  it("caches immutable benchmark snapshots across repeated history() calls", async () => {
    const base = new URL("https://owner.github.io/project/data/");
    const { latest, older } = archiveEditions();
    const olderDate = older.files.digest.snapshot_date;
    let benchFetches = 0;
    const fetch: Fetch = async (url) => {
      const path = new URL(url).pathname.slice(base.pathname.length);
      if (path === "archive-index.json") return Response.json({ schema_version: 1, domains: { ai: [olderDate] } });
      if (path === "archives/ai/" + olderDate + "/manifest.json") return Response.json(older.manifest);
      if (path === older.entry.modules.benchmarks.path) {
        benchFetches += 1;
        return Response.json(older.files.benchmarks);
      }
      return Response.json(latest.manifest);
    };
    const loader = new DashboardLoader(base, fetch, null);
    let loaded!: DashboardState;
    await loader.load("ai", (s) => { loaded = s; });
    const controller = new AbortController();
    const h1 = await loader.history(loaded.domain!, controller.signal);
    const h2 = await loader.history(loaded.domain!, controller.signal);
    expect(h1).toHaveLength(1);
    expect(h2).toHaveLength(1);
    expect(benchFetches).toBe(1);
  });
});

describe("global quick search, keyboard shortcuts, and UX enhancements", () => {
  it("opens quick search with / or Ctrl+K, navigates cross-module results, and ignores / inside inputs", async () => {
    await start("?domain=ai#briefing");
    const modal = element("#quick-search");
    expect(modal.hidden).toBe(true);

    window.dispatchEvent(new KeyboardEvent("keydown", { key: "/", bubbles: true }));
    expect(modal.hidden).toBe(false);
    const input = element<HTMLInputElement>("#quick-search-input");
    expect(document.activeElement).toBe(input);

    input.value = "Benchmark Lab";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    expect(modal.querySelectorAll("[data-quick-index]").length).toBeGreaterThan(0);

    // Should also match the MCP extension card.
    input.value = "Fixture MCP";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    expect(modal.querySelectorAll("[data-quick-index]").length).toBeGreaterThan(0);
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(modal.hidden).toBe(true);
    expect(visible().id).toBe("view-extensions");

    // Typing "/" inside #extension-search must NOT open the global quick search dialog.
    const extSearch = element<HTMLInputElement>("#extension-search");
    extSearch.focus();
    extSearch.dispatchEvent(new KeyboardEvent("keydown", { key: "/", bubbles: true }));
    expect(modal.hidden).toBe(true);

    // Ctrl+K toggles quick search even from inside an input, traps Tab focus inside the modal, and Escape closes it.
    extSearch.dispatchEvent(new KeyboardEvent("keydown", { key: "k", ctrlKey: true, bubbles: true }));
    expect(modal.hidden).toBe(false);
    const closeBtn = element<HTMLButtonElement>("[data-quick-close]");
    input.focus();
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Tab", shiftKey: true, bubbles: true, cancelable: true }));
    expect(document.activeElement).toBe(closeBtn);
    closeBtn.dispatchEvent(new KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true }));
    expect(document.activeElement).toBe(input);
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(modal.hidden).toBe(true);
  });

  it("supports 1-5 view hotkeys and [ / ] edition stepping", async () => {
    const { latest, older } = archiveEditions();
    await start("?domain=ai#briefing", latest, [older]);

    window.dispatchEvent(new KeyboardEvent("keydown", { key: "2", bubbles: true }));
    expect(visible().id).toBe("view-benchmarks");
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "4", bubbles: true }));
    expect(visible().id).toBe("view-ecosystem");

    window.dispatchEvent(new KeyboardEvent("keydown", { key: "[", bubbles: true }));
    await vi.waitFor(() => expect(element("#main-content").getAttribute("aria-busy")).toBe("false"));
    expect(element<HTMLSelectElement>("#edition-switch").value).toBe("2026-11-28");

    window.dispatchEvent(new KeyboardEvent("keydown", { key: "]", bubbles: true }));
    await vi.waitFor(() => expect(element("#main-content").getAttribute("aria-busy")).toBe("false"));
    expect(element<HTMLSelectElement>("#edition-switch").value).toBe("2026-11-29");
  });

  it("renders 5-dimension briefing scores and exports Markdown briefing to clipboard", async () => {
    let copied = "";
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: async (text: string) => { copied = text; } },
    });
    await start("?domain=ai#briefing");
    expect(element("[data-story-scores]").textContent).toMatch(/前沿 \d+ · 实用 \d+ · 权威 \d+ · 性价比 \d+ · 安全 \d+/);
    element("[data-copy-briefing]").click();
    await vi.waitFor(() => expect(copied).toContain("# Frontier Pulse 每日简报"));
    expect(element("#action-status").textContent).toContain("本期简报 Markdown 已复制");
  });

  it("filters benchmark matrix rows via instant search and computes pinned baseline deltas", async () => {
    await start("?domain=ai#benchmarks");
    // Pin PAIR-B as baseline, then select PAIR-A to compare score and cost delta.
    element('[data-select-run="pair-b"]').click();
    element("[data-pin-baseline]").click();
    expect(element("[data-run-delta]").textContent).toContain("当前已钉住为对比基线");

    element('[data-select-run="pair-a"]').click();
    expect(element("[data-run-delta]").textContent).toMatch(/对比基线差值 · 得分 [+-]\d+\.\d+ pp/);
    expect(element("[data-run-delta]").textContent).toMatch(/费用 \d+\.\d+×/);

    // Pin zero-cost PAIR-C as baseline and confirm additive cost delta against PAIR-A.
    element('[data-select-run="pair-c"]').click();
    element("[data-pin-baseline]").click();
    element('[data-select-run="pair-a"]').click();
    expect(element("[data-run-delta]").textContent).toContain("费用 +$3.00");

    // Filter matrix rows by instant search.
    const matrixSearch = element<HTMLInputElement>("#benchmark-search");
    matrixSearch.value = "PAIR-D";
    matrixSearch.dispatchEvent(new Event("input", { bubbles: true }));
    const visibleIds = [...visible().querySelectorAll<HTMLElement>("[data-ranking-id]")]
      .map((row) => row.dataset.rankingId);
    expect(visibleIds).toEqual(["pair-d"]);
    expect(element("[data-matrix-count]").textContent).toBe("1 / 5 条");

    // Zero-match search shows an explicit empty state with a clear-filter recovery action.
    matrixSearch.value = "no-such-model-xyz";
    matrixSearch.dispatchEvent(new Event("input", { bubbles: true }));
    expect(visible().querySelectorAll("[data-ranking-id]")).toHaveLength(0);
    expect(visible().textContent).toContain("没有匹配的对比运行");
    element("[data-clear-matrix-search]").click();
    expect(matrixSearch.value).toBe("");
    expect(visible().querySelectorAll("[data-ranking-id]")).toHaveLength(5);
  });

  it("filters extensions by security status and filters Tool Radar by instant search", async () => {
    await start("?domain=ai#extensions");
    element('[data-extension-security="blocked"]').click();
    expect(element("#extension-count").textContent).toBe("1 项");
    expect(element("[data-extension-card]").dataset.extensionCard).toBe("blocked-tool");

    element("#tab-ecosystem").click();
    element('[data-radar-view="directory"]').click();
    const ecoSearch = element<HTMLInputElement>("#ecosystem-search");
    ecoSearch.value = "nonexistent-tool-xyz";
    ecoSearch.dispatchEvent(new Event("input", { bubbles: true }));
    expect(visible().textContent).toContain("没有匹配的工具");
    ecoSearch.value = "Ego Lite";
    ecoSearch.dispatchEvent(new Event("input", { bubbles: true }));
    expect(visible().querySelectorAll("[data-tool-card]")).toHaveLength(1);
  });

  it("excludes unrendered sitemap/community pseudo-tools from quick search and isolates Escape from pipeline cinema", async () => {
    const sample: DashboardFixture = records();
    const baseEco = sample.files.ecosystem as {
      tools: Record<string, unknown>[];
      events: Record<string, unknown>[];
    };
    const publisherEvidence = [{
      source_id: "openai_sitemap",
      source_url: "https://openai.com/index/gpt-6-3-astra/",
      observed_at: generated,
      published_at: generated,
      external_id: "ev-1",
      kind: "primary",
    }];
    sample.entry.source_health.push({
      source_id: "openai_sitemap",
      label: "OpenAI Sitemap",
      source_url: "https://openai.com/sitemap.xml",
      cadence: "daily",
      status: "ok",
      attempted_at: generated,
      last_success_at: generated,
      next_due_at: null,
      issue: null,
    });
    sample.entry.modules.ecosystem.source_ids.push("openai_sitemap");
    sample.files.ecosystem = {
      ...baseEco,
      tools: [
        ...baseEco.tools,
        {
          id: "tool-openai-sitemap",
          name: "OpenAI Updates and Research",
          category_id: "agent_interaction_surfaces",
          summary: "官方站点更新（Sitemap）",
          upstream_url: "https://openai.com/news/",
          evidence: publisherEvidence,
          relations: [],
        },
        {
          id: "tool-community-unverified",
          name: "Unverified HN Rumor",
          verification_status: "community_signal",
          category_id: "agent_interaction_surfaces",
          summary: "社区线索",
          upstream_url: "https://example.com/rumor",
          evidence: publisherEvidence,
          relations: [],
        },
      ],
      events: [
        {
          id: "evt-openai-official",
          tool_id: "tool-openai-sitemap",
          kind: "capability",
          signal_kind: "official_update",
          title: "GPT-6.3 Astra System Card",
          summary: "公布推理、持久化代理模式与评测边界。",
          version: null,
          evidence: publisherEvidence,
        },
        {
          id: "evt-sitemap-placeholder",
          tool_id: "tool-openai-sitemap",
          kind: "capability",
          signal_kind: "official_update",
          title: "Placeholder Sitemap Entry",
          summary: "官方站点首次观察到该页面（Sitemap）",
          version: null,
          evidence: publisherEvidence,
        },
      ],
    };

    await start("?domain=ai#pipeline", sample);

    // IME composition on digit keys must not switch tabs.
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "1", isComposing: true, bubbles: true }));
    expect(visible().id).toBe("view-pipeline");

    // Enter Pipeline Cinema mode, open Quick Search, Tab to Close button, press Escape -> Cinema stays active!
    element<HTMLButtonElement>(".pipeline-cinema-toggle").click();
    expect(document.body.hasAttribute("data-pipeline-cinema")).toBe(true);

    window.dispatchEvent(new KeyboardEvent("keydown", { key: "k", ctrlKey: true, bubbles: true }));
    const modal = element("#quick-search");
    expect(modal.hidden).toBe(false);
    const closeBtn = element<HTMLButtonElement>("[data-quick-close]");
    closeBtn.focus();
    closeBtn.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    expect(modal.hidden).toBe(true);
    expect(document.body.hasAttribute("data-pipeline-cinema")).toBe(true);

    // Exit cinema cleanly, then verify Quick Search skips unrendered pseudo-tools and lands on official event.
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    expect(document.body.hasAttribute("data-pipeline-cinema")).toBe(false);

    window.dispatchEvent(new KeyboardEvent("keydown", { key: "/", bubbles: true }));
    const input = element<HTMLInputElement>("#quick-search-input");

    input.value = "Unverified HN Rumor";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    expect(modal.querySelectorAll("[data-quick-index]")).toHaveLength(0);

    input.value = "Placeholder Sitemap";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    expect(modal.querySelectorAll("[data-quick-index]")).toHaveLength(0);

    input.value = "OpenAI Updates";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    const options = [...modal.querySelectorAll<HTMLElement>("[data-quick-index]")];
    expect(options).toHaveLength(1);
    expect(options[0].textContent).toContain("GPT-6.3 Astra System Card");
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(visible().id).toBe("view-ecosystem");
    expect(visible().querySelector('[data-tool-event="evt-openai-official"]')).not.toBeNull();
  });
});

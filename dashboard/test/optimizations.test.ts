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

  it("defers full extensions.json on #briefing via extensions-brief.json and upgrades on demand", async () => {
    const sample: DashboardFixture = records();
    const fullExt = sample.files.extensions as {
      schema_version: number;
      domain: string;
      snapshot_id: string;
      snapshot_date: string;
      generated_at: string;
      extensions: Array<Record<string, unknown>>;
      ranking_groups: unknown[];
    };
    const manyExtensions = Array.from({ length: 120 }, (_, idx) => ({
      ...fullExt.extensions[0],
      id: "bulk-skill-" + idx,
      name: "Bulk Skill " + idx,
      type: idx % 2 === 0 ? "skill" : "mcp",
      popularity_score: 200 - idx,
      has_verified_metric: true,
      popularity_metric: { kind: "stars", value: 500 - idx, source_id: "upstream" },
    }));
    sample.files.extensions = { ...fullExt, extensions: manyExtensions, ranking_groups: [] };
    const briefPayload = {
      ...fullExt,
      extensions: manyExtensions.slice(0, 8),
      ranking_groups: [],
      brief_stats: {
        total_extensions: 120,
        extra_evidence_observations: 112,
        extra_unique_evidence: 0,
        security_counts: { unreviewed: 0, blocked: 0, needs_review: 120, reviewed: 0 },
      },
    };
    const extPath = sample.entry.modules.extensions.path;
    const briefPath = extPath.replace(/\/extensions\.json$/, "/extensions-brief.json");

    window.history.replaceState(null, "", "/?domain=ai#briefing");
    const fetched: Array<{ path: string; cache?: RequestCache }> = [];
    dispose = mountDashboard({
      root: document.body,
      base: new URL("/project/data/", location.href),
      now: () => Date.parse(generated),
      fetcher: async (req, init) => {
        const urlPath = new URL(req).pathname;
        fetched.push({ path: urlPath, cache: init?.cache });
        if (urlPath === "/project/data/manifest.json") return Response.json(sample.manifest);
        if (urlPath.endsWith("/archive-index.json")) {
          return Response.json({ schema_version: 1, domains: { ai: [] } });
        }
        if (urlPath.endsWith(briefPath)) return Response.json(briefPayload);
        for (const key of modules) {
          if (urlPath.endsWith(sample.entry.modules[key].path)) return Response.json(sample.files[key]);
        }
        return new Response(null, { status: 404 });
      },
    });
    await vi.waitFor(() => expect(element("#main-content").getAttribute("aria-busy")).toBe("false"));

    // First paint on #briefing fetched extensions-brief.json (with force-cache) and NOT full extensions.json!
    expect(fetched.some((r) => r.path.endsWith(briefPath) && r.cache === "force-cache")).toBe(true);
    expect(fetched.some((r) => r.path.endsWith(extPath))).toBe(false);
    expect(fetched.find((r) => r.path.endsWith("/manifest.json"))?.cache).toBe("no-cache");
    expect(visible().querySelectorAll(".skill-list li")).toHaveLength(6);

    // Navigating to #extensions upgrades seamlessly to full 120 items.
    element("#tab-extensions").click();
    await vi.waitFor(() => expect(element("#extension-count").textContent).toBe("120 项"));
    expect(fetched.some((r) => r.path.endsWith(extPath))).toBe(true);
  });

  it("caps localStorage quota usage and evicts stale snapshot keys on QuotaExceededError without losing theme", async () => {
    const { writeStored } = await import("../src/data/storage.ts");
    const store = new Map<string, string>();
    let failFirstSnapshotWrite = true;
    const mockStorage: Storage = {
      get length() { return store.size; },
      key: (i) => [...store.keys()][i] ?? null,
      getItem: (k) => store.get(k) ?? null,
      removeItem: (k) => { store.delete(k); },
      clear: () => { store.clear(); },
      setItem: (k, v) => {
        if (k.startsWith("frontier-pulse.snapshot.v1.") && failFirstSnapshotWrite) {
          failFirstSnapshotWrite = false;
          throw new DOMException("QuotaExceededError", "QuotaExceededError");
        }
        store.set(k, v);
      },
    };
    store.set("frontier-pulse.theme.v1", '"dark"');
    store.set("frontier-pulse.snapshot.v1.ai.digest", '{"stale":true}');
    store.set("frontier-pulse.snapshot.v1.ai.extensions", '{"old":true}');

    // Quota failure evicts old snapshot entries, preserves theme, and succeeds on retry.
    expect(writeStored(mockStorage, "frontier-pulse.snapshot.v1.ai.digest", { fresh: true })).toBe(true);
    expect(store.get("frontier-pulse.theme.v1")).toBe('"dark"');
    expect(store.get("frontier-pulse.snapshot.v1.ai.digest")).toBe('{"fresh":true}');
    expect(store.has("frontier-pulse.snapshot.v1.ai.extensions")).toBe(false);

    // Oversized item (> 512K chars) removes stale key rather than leaving stale data trapped.
    const huge = "x".repeat(600_000);
    expect(writeStored(mockStorage, "frontier-pulse.snapshot.v1.ai.digest", huge)).toBe(false);
    expect(store.has("frontier-pulse.snapshot.v1.ai.digest")).toBe(false);
  });

  it("preserves DOM state, focus, open details, sort, and scale across visibilitychange revalidation", async () => {
    await start("?domain=ai#benchmarks");
    // Sort by cost, switch scale to linear, focus search input with multi-token query.
    element('[data-sort-runs="cost"]').click();
    element('[data-cost-scale="linear"]').click();
    const searchInput = element<HTMLInputElement>("#benchmark-search");
    searchInput.focus();
    searchInput.value = "PAIR-B";
    searchInput.dispatchEvent(new Event("input", { bubbles: true }));
    expect(document.activeElement).toBe(searchInput);

    // Clear live status, trigger visibilitychange -> must NOT announce "快照已重验证" or destroy DOM!
    element("#action-status").textContent = "";
    document.dispatchEvent(new Event("visibilitychange"));
    await vi.waitFor(() => expect(element("#main-content").getAttribute("aria-busy")).toBe("false"));

    expect(document.activeElement).toBe(searchInput);
    expect(searchInput.value).toBe("PAIR-B");
    expect(element("#action-status").textContent).toBe("");
    expect(element('[data-cost-scale="linear"]').getAttribute("aria-pressed")).toBe("true");
    expect(element('th[aria-sort]')?.getAttribute("aria-sort")).toBe("ascending");
  });

  it("deduplicates effort in Quick Search, plots non-curated selected runs, supports multi-token search, ARIA combobox, Tab trap, and semantic baseline badges", async () => {
    const sample: DashboardFixture = records();
    const bench = sample.files.benchmarks as { cohorts: Array<Record<string, unknown>> };
    const baseCohort = bench.cohorts[0] as {
      id: string;
      runs: Array<Record<string, unknown>>;
    };
    const templateRun = baseCohort.runs[0];
    const extraRuns = Array.from({ length: 30 }, (_, idx) => ({
      ...templateRun,
      subject_id: "deep-run-" + idx,
      display_name: idx === 28
        ? "Beam 1.0 × Devin CLI (high)"
        : idx === 29
          ? "Claude Sonnet 5.5"
          : "Model " + idx,
      model: {
        id: "m-" + idx,
        name: idx === 29 ? "Claude Sonnet 5.5" : "Model " + idx,
        version: "1",
      },
      harness: { id: "h-" + idx, name: idx === 28 ? "Devin CLI" : "Codex", version: "1" },
      effort: idx === 28 ? "high" : idx === 29 ? "xhigh" : "medium",
      rank: idx + 1,
      score: 95 - idx,
      cost: 1 + idx * 0.5,
    }));
    baseCohort.runs = extraRuns;

    await start("?domain=ai#briefing", sample);
    const trigger = element<HTMLButtonElement>("#quick-search-open");
    trigger.click();

    const input = element<HTMLInputElement>("#quick-search-input");
    expect(input.getAttribute("role")).toBe("combobox");
    expect(input.getAttribute("aria-autocomplete")).toBe("list");
    expect(input.getAttribute("aria-haspopup")).toBe("listbox");
    expect(input.getAttribute("aria-expanded")).toBe("true");
    expect((element("#main-content") as HTMLElement).inert).toBe(true);

    // Tab when .quick-sheet itself is focused must stay trapped inside modal.
    const sheet = element<HTMLElement>(".quick-sheet");
    sheet.focus();
    sheet.dispatchEvent(new KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true }));
    expect(document.activeElement).toBe(input);

    // IME keyCode 229 on Enter must not prematurely trigger selection.
    const composingEnter = new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true });
    Object.defineProperty(composingEnter, "keyCode", { value: 229 });
    input.focus();
    input.dispatchEvent(composingEnter);
    expect(element("#quick-search").hidden).toBe(false);

    // Total hit count shows "24 / N 项" when > 24 items match.
    input.value = "Model";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    expect(element("[data-quick-count]").textContent).toMatch(/^24 \/ \d+ 项$/);

    // No duplicated "(high) (high)" when display_name already contains "(high)".
    input.value = "Beam 1.0";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    const beamTitle = element(".quick-title").textContent ?? "";
    expect(beamTitle).toContain("Beam 1.0 × Devin CLI (high)");
    expect(beamTitle).not.toContain("(high) (high)");

    // Selecting non-curated rank #29 run jumps to benchmarks, plots it on scatter, and focuses its row button!
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(visible().id).toBe("view-benchmarks");
    expect((element("#main-content") as HTMLElement).inert).toBe(false);
    expect(visible().querySelector('[data-run-point="deep-run-28"]')?.getAttribute("aria-pressed")).toBe("true");
    expect(document.activeElement).toBe(element('[data-select-run="deep-run-28"]'));

    // Multi-token search "Claude xhigh" matches across model name + effort.
    const matrixSearch = element<HTMLInputElement>("#benchmark-search");
    matrixSearch.value = "Claude xhigh";
    matrixSearch.dispatchEvent(new Event("input", { bubbles: true }));
    const matchedIds = [...visible().querySelectorAll<HTMLElement>("[data-ranking-id]")].map((r) => r.dataset.rankingId);
    expect(matchedIds).toEqual(["deep-run-29"]);
    matrixSearch.value = "";
    matrixSearch.dispatchEvent(new Event("input", { bubbles: true }));

    // Pinning baseline highlights row with data-baseline + "基线" badge and renders semantic delta tones.
    element('[data-pin-baseline="deep-run-28"]').click();
    const baseRow = element('[data-ranking-id="deep-run-28"]');
    expect(baseRow.hasAttribute("data-baseline")).toBe(true);
    expect(baseRow.querySelector<HTMLElement>("[data-baseline-badge]")?.hidden).toBe(false);
    element('[data-select-run="deep-run-0"]').click();
    const tones = [...visible().querySelectorAll<HTMLElement>("[data-delta-tone]")].map((n) => n.dataset.deltaTone);
    expect(tones).toContain("better");

    // Theme command from Quick Search restores focus to trigger instead of dropping to BODY.
    trigger.click();
    input.value = "切换深色";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(document.activeElement).toBe(trigger);
  });
});

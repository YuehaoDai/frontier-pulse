// @vitest-environment jsdom
import { readFileSync } from "node:fs";
import { URL as FileURL } from "node:url";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mountDashboard } from "../src/app.ts";
import { modules, parseManifest, parseSnapshot } from "../src/data/contract.ts";
import type { Module } from "../src/data/contract.ts";
import { DashboardLoader, initialState } from "../src/data/loader.ts";
import type { DashboardState } from "../src/data/loader.ts";
import { derivePipeline, pipelineLineage, initialReplay, reduceReplay } from "../src/pipeline-model.ts";
import { fixture } from "./fixtures.ts";

const now = Date.parse("2026-11-28T09:00:00Z");
const published = (path: string): unknown => JSON.parse(readFileSync(
  new FileURL("../public/data/" + path, import.meta.url), "utf8",
));
const manifestData = () => published("manifest.json") as { domains: unknown[] };
const dataRoot = new URL("/data/", location.href);

async function fromBootstrap() {
  const loader = new DashboardLoader(dataRoot, async (request) =>
    Response.json(published(new URL(request).pathname.slice("/data/".length))), null);
  let state = initialState;
  await loader.load("ai", (value) => { state = value; });
  return state;
}

const edge = (state: DashboardState, id: string, checkedAt = now) =>
  derivePipeline(state, checkedAt).edges.find((item) => item.id === id);

describe("pipeline projection of schema v1 snapshots", () => {
  it("derives source health, snapshot evidence convergence and four output counts from the published files", async () => {
    const model = derivePipeline(await fromBootstrap(), now);
    expect(model.stages).toHaveLength(5);
    expect(model.sources).toHaveLength(11);
    expect(model.sourceCounts).toEqual({ ok: 9, degraded: 0, failed: 0, not_run: 2 });
    expect(model.funnel.evidence).toEqual({ observations: 104, retained: 49, rate: 49 / 104, modules: 4 });
    expect(model.funnel.run).toBeNull();
    expect(model.snapshots.map(({ module, count }) => [module, count])).toEqual([
      ["benchmarks", 50], ["extensions", 8], ["ecosystem", 4], ["digest", 5],
    ]);
    expect(model.snapshotIds).toEqual(["20261128T074500Z-bootstrap-v1"]);
    expect(model.routing.scored).toBe(5);
    expect(model.routing.channels.map(({ count, share }) => [count, share])).toEqual([
      [null, null], [null, null], [null, null],
    ]);
    expect(model.telemetry.find(({ id }) => id === "output:digest")).toMatchObject({
      time: "2026-11-28T07:45:00Z", module: "digest", count: 5, health: "ok",
    });
  });

  it("retains partial and stale snapshots and leaves unavailable counts unknown", async () => {
    const state = await fromBootstrap();
    state.modules.extensions = { ...state.modules.extensions, status: "stale", cached: true };
    state.modules.ecosystem = { ...initialState.modules.ecosystem, status: "unavailable", issue: "读取失败" };
    const model = derivePipeline(state, now);
    expect(model.snapshots.map(({ status, count }) => [status, count])).toEqual([
      ["partial", 50], ["stale", 8], ["unavailable", null], ["fresh", 5],
    ]);
    expect(model.funnel.evidence?.modules).toBe(3);
    expect(derivePipeline(state, Date.parse("2026-11-30T00:00:00Z")).snapshots.at(-1)?.status).toBe("stale");
    expect(derivePipeline(initialState, now).funnel.evidence).toBeNull();
  });

  it("reads Jev decisions and reports DeepSeek completion from the digest snapshot", async () => {
    const state = await fromBootstrap();
    const digest = state.modules.digest.snapshot!;
    const fields = {
      decision_stats: { evaluated: 41, fallback: 2, injection_blocked: 1, irrelevant: 15,
        stage2_candidates: 8, stage2_evaluated: 8 },
      model: "jev-latest", llm_model: "deepseek-v4.1-flash-1017",
    };
    state.modules.digest.snapshot = parseSnapshot("digest", {
      ...digest, ...fields, mode: "jev_plus_llm",
    }, state.domain!);
    const model = derivePipeline(state, now);
    const jev = model.nodes.find((node) => node.id === "route:system_one");
    const stageTwo = model.nodes.find((node) => node.id === "route:stage_two");
    expect(jev).toMatchObject({ count: 41, health: "ok", unit: "条已评估" });
    expect(jev?.facts).toContainEqual({ label: "模型", value: "jev-latest" });
    expect(stageTwo).toMatchObject({ count: 8, health: "ok" });
    expect(stageTwo?.caption).toContain("deepseek-v4.1-flash-1017");
    expect(stageTwo?.facts).toContainEqual({ label: "运行状态", value: "已完成" });

    state.modules.digest.snapshot = parseSnapshot("digest", {
      ...digest, ...fields, analysis_mode: "jev_stage1", llm_model: null,
      decision_stats: { evaluated: 41, stage2_candidates: 8 },
    }, state.domain!);
    const pending = derivePipeline(state, now).nodes.find((node) => node.id === "route:stage_two");
    expect(pending).toMatchObject({ count: 0, health: "not_run" });
    expect(pending?.facts).toContainEqual({ label: "候选条数", value: 8 });
  });

  it("marks Stage 3 decision pulse ok on healthy runs and degraded only on actual inference fallback", async () => {
    const base = await fromBootstrap();
    const digest = base.modules.digest.snapshot!;
    expect(derivePipeline(base, now).pulse[2]).toEqual({ count: 5, unit: "条可复算评分", health: "ok" });

    const withDigest = (extra: object): DashboardState => ({
      ...base,
      modules: {
        ...base.modules,
        digest: { ...base.modules.digest, snapshot: parseSnapshot("digest", { ...digest, ...extra }, base.domain!) },
      },
    });

    expect(derivePipeline(withDigest({
      mode: "jev_plus_llm", model: "jev-latest", llm_model: "deepseek-v4.1-flash-1017",
      decision_stats: { evaluated: 41, fallback: 2, stage2_candidates: 8, stage2_evaluated: 8 },
    }), now).pulse[2].health).toBe("ok");

    expect(derivePipeline(withDigest({
      mode: "llm_two_stage", llm_model: "deepseek-v4.1-flash-1017",
      decision_stats: { evaluated: 0, fallback: 0, stage2_candidates: 6, stage2_evaluated: 6 },
    }), now).pulse[2].health).toBe("ok");

    expect(derivePipeline(withDigest({
      mode: "llm_two_stage", llm_model: "deepseek-v4.1-flash-1017",
      decision_stats: { evaluated: 0, fallback: 6, stage2_candidates: 6, stage2_evaluated: 6 },
    }), now).pulse[2].health).toBe("degraded");

    expect(derivePipeline(withDigest({
      mode: "rules_only", model: "jev-latest", llm_model: "deepseek-v4.1-flash-1017",
      decision_stats: { evaluated: 12, fallback: 0, stage2_candidates: 1, stage2_evaluated: 0 },
    }), now).pulse[2].health).toBe("degraded");

    expect(derivePipeline({ ...base, manifestCached: true }, now).pulse[2].health).toBe("stale");
    expect(derivePipeline(base, Date.parse("2026-11-30T00:00:00Z")).pulse[2].health).toBe("stale");

    const missingDigest: DashboardState = {
      ...base, manifestCached: true,
      modules: { ...base.modules, digest: { ...initialState.modules.digest, status: "unavailable" } },
    };
    expect(derivePipeline(missingDigest, now).pulse[2]).toEqual({
      count: null, unit: "条可复算评分", health: "unavailable",
    });
  });

  it("marks Stage 2 security gate ok on fresh snapshots despite routine review statuses", async () => {
    const base = await fromBootstrap();
    const extensions = base.modules.extensions.snapshot!;
    const row = extensions.extensions[0];
    const mixedSnapshot = {
      ...extensions,
      extensions: [
        { ...row, security: { ...row.security, status: "blocked" as const } },
        ...extensions.extensions.slice(1),
      ],
    };
    const securityHealth = (state: DashboardState) => ({
      node: derivePipeline(state, now).nodes.find((item) => item.id === "security")?.health,
      event: derivePipeline(state, now).telemetry.find((item) => item.id === "security")?.health,
    });

    const freshState: DashboardState = {
      ...base,
      modules: { ...base.modules, extensions: { ...base.modules.extensions, status: "fresh", issue: null, snapshot: mixedSnapshot } },
    };
    expect(securityHealth(freshState)).toEqual({ node: "ok", event: "ok" });

    const partialState: DashboardState = {
      ...base,
      modules: { ...base.modules, extensions: { ...base.modules.extensions, status: "partial", snapshot: mixedSnapshot } },
    };
    expect(securityHealth(partialState)).toEqual({ node: "degraded", event: "degraded" });

    expect(securityHealth({ ...freshState, manifestCached: true })).toEqual({ node: "stale", event: "stale" });
    expect(securityHealth({
      ...base,
      modules: { ...base.modules, extensions: { ...base.modules.extensions, status: "stale", snapshot: mixedSnapshot } },
    })).toEqual({ node: "stale", event: "stale" });
    expect(securityHealth({
      ...base,
      modules: { ...base.modules, extensions: { ...initialState.modules.extensions, status: "unavailable" } },
    })).toEqual({ node: "unavailable", event: "unavailable" });
  });

  it("warns on partial, explicitly stale and client-expired snapshots while silencing an unavailable output", async () => {
    const state = await fromBootstrap();
    const id = "archive>output:extensions";
    const extensions = state.modules.extensions;
    expect(edge(state, id)).toMatchObject({ health: "degraded", tone: "warn", quiet: false, weight: 8 });
    expect(edge(state, id, Date.parse("2026-11-30T00:00:00Z"))).toMatchObject({
      health: "stale", tone: "warn", quiet: false, weight: 8,
    });
    state.modules.extensions = { ...extensions, status: "stale" };
    expect(edge(state, id)).toMatchObject({ health: "stale", tone: "warn", quiet: false, weight: 8 });
    state.modules.extensions = { ...initialState.modules.extensions, status: "unavailable" };
    expect(edge(state, id)).toMatchObject({ health: "unavailable", quiet: true, weight: null });
  });

  it("distinguishes one failed source from an entirely failed cluster", async () => {
    const state = await fromBootstrap();
    const domain = state.domain!;
    const id = "source:benchmarks>ingest";
    const ids = domain.modules.benchmarks!.source_ids;
    expect(edge(state, id)).toMatchObject({ memberFailed: false, weight: 3 });
    for (const failed of [ids.slice(0, 1), ids]) {
      state.domain = { ...domain, source_health: domain.source_health.map((source) =>
        failed.includes(source.source_id) ? { ...source, status: "failed",
          issue: { code: "upstream_unavailable", message: "QA 信源不可用" } } : source) };
      const expected = failed.length === 1
        ? { health: "degraded", tone: "warn", memberFailed: true, quiet: false, weight: 2 }
        : { health: "failed", tone: "red", memberFailed: true, quiet: true, weight: 0 };
      expect(edge(state, id)).toMatchObject(expected);
    }
  });

  it("calculates measured funnel and routing shares only from explicitly published counters", async () => {
    const state = await fromBootstrap();
    const telemetry = { observed_at: "2026-11-28T07:45:00Z", observations: { total: 200, deduplicated: 125 },
      decisions: { rules: 80, system_one: 15, stage_two: 5, system_one_status: "ready" },
      rejections: { prompt: 4, non_https: 2, command_injection: 0 } };
    const raw = manifestData();
    const manifest = parseManifest({ ...raw, domains: [{ ...(raw.domains[0] as object), pipeline_telemetry: telemetry }] });
    const model = derivePipeline({ ...state, manifest, domain: manifest.domains[0] }, now);
    expect(model.funnel.run).toEqual({ observations: 200, retained: 125, rate: 0.625 });
    expect(model.routing.channels.map(({ count, share }) => [count, share])).toEqual([
      [80, 0.8], [15, 0.15], [5, 0.05],
    ]);
    expect(model.routing.systemOneStatus).toBe("ready");
    expect(model.security.rejections).toEqual(telemetry.rejections);

    const invalid = parseManifest({ ...raw, domains: [{ ...(raw.domains[0] as object), pipeline_telemetry: {
      ...telemetry, observations: { total: 2, deduplicated: 3 }, decisions: { rules: -1 },
    } }] });
    expect(invalid.domains[0].pipeline_telemetry?.observations).toBeUndefined();
    expect(invalid.domains[0].pipeline_telemetry?.decisions).toBeUndefined();

    const empty = parseManifest({ ...raw, domains: [{ ...(raw.domains[0] as object), pipeline_telemetry: {
      ...telemetry, observations: { total: 0, deduplicated: 0 },
      decisions: { rules: 0, system_one: 0, stage_two: 0, system_one_status: "fallback" },
    } }] });
    const emptyModel = derivePipeline({ ...state, manifest: empty, domain: empty.domains[0] }, now);
    expect(emptyModel.funnel.run?.rate).toBeNull();
    expect(emptyModel.routing.channels.map(({ share }) => share)).toEqual([null, null, null]);
    expect(emptyModel.routing.systemOneStatus).toBe("fallback");
  });

  it("keeps domain exclusions separate from actual security review observations", async () => {
    const state = await fromBootstrap();
    const model = derivePipeline(state, now);
    expect(model.security.exclusions.map(({ host }) => host)).toEqual(["clawhub.ai"]);
    expect(model.security.reviews).toEqual({ unreviewed: 7, blocked: 0, needs_review: 1, reviewed: 0 });
    expect(model.security.rejections).toBeNull();
    const extensions = state.modules.extensions.snapshot!;
    const row = extensions.extensions[0];
    state.modules.extensions = { ...state.modules.extensions, snapshot: {
      ...extensions, extensions: [{ ...row, security: { ...row.security, status: "blocked" } }, ...extensions.extensions.slice(1)],
    } };
    expect(derivePipeline(state, now).security.reviews).toMatchObject({ blocked: 1, unreviewed: 6 });
    const infra = fixture("infra");
    expect(derivePipeline({ ...initialState, domain: parseManifest(infra.manifest).domains[0] }, now)
      .security.exclusions).toEqual([]);
  });

  it("traces upstream and downstream edges without crossing sibling routes or the exclusion wall", async () => {
    const { edges } = derivePipeline(await fromBootstrap(), now);
    const lineage = pipelineLineage(edges, "route:rules");
    expect([...lineage.nodes]).toEqual(expect.arrayContaining(["gateway", "ingest", "archive", "output:digest"]));
    expect(lineage.nodes.has("route:system_one")).toBe(false);
    expect(lineage.nodes.has("route:stage_two")).toBe(false);
    expect(lineage.nodes.has("security")).toBe(false);
    expect(lineage.edges.size).toBeGreaterThan(4);
    expect(pipelineLineage(edges, "firewall").edges.size).toBe(0);
    expect(pipelineLineage(edges, "output:extensions").nodes.has("output:benchmarks")).toBe(false);
  });
});

describe("replay machine", () => {
  it("pauses, steps through all five stages, completes and restarts at the selected speed", () => {
    let state = reduceReplay(initialReplay, "step");
    expect(state).toMatchObject({ stage: 1, mode: "paused" });
    state = reduceReplay(state, "speed");
    state = reduceReplay(state, "play");
    expect(state).toMatchObject({ speed: 2, mode: "playing", stage: 1 });
    state = reduceReplay(state, "tick");
    state = reduceReplay(state, "pause");
    expect(reduceReplay(state, "tick")).toBe(state);
    for (const stage of [3, 4, 5]) {
      state = reduceReplay(state, "step");
      expect(state).toMatchObject({ stage, mode: "paused" });
    }
    state = reduceReplay(reduceReplay(state, "play"), "tick");
    expect(state).toMatchObject({ stage: 5, mode: "complete" });
    expect(reduceReplay(state, "restart")).toEqual({ stage: 1, mode: "playing", speed: 2 });
  });
});

let unmount: (() => void) | undefined;
const node = <T extends HTMLElement = HTMLElement>(selector: string) => document.querySelector<T>(selector)!;
const click = (selector: string) => node(selector).click();
const snapshotModule = (path: string) => modules.find((module) => path.endsWith("/" + module + ".json")) as Module;
const boot = async (hash = "pipeline", resolve = published, clock = () => now) => {
  window.history.replaceState(null, "", "/?domain=ai#" + hash);
  const other = fixture("infra", "infra-one");
  unmount = mountDashboard({ root: document.body, base: dataRoot, now: clock,
    fetcher: async (request) => {
      const path = new URL(request).pathname.slice("/data/".length);
      if (path === "manifest.json") {
        const manifest = resolve(path) as ReturnType<typeof manifestData>;
        return Response.json({ ...manifest, domains: [...manifest.domains, other.entry] });
      }
      if (path.includes("/infra/")) return Response.json(other.files[snapshotModule(path)]);
      return Response.json(resolve(path));
    },
  });
  await vi.waitFor(() => expect(node("#main-content").getAttribute("aria-busy")).toBe("false"));
};

function mobileMedia(reduce = false) {
  vi.stubGlobal("matchMedia", (query: string) => Object.assign(new EventTarget(), {
    matches: query.includes("max-width") || reduce && query.includes("prefers-reduced-motion"),
  }));
}

const wire = (id: string) => document.querySelector<SVGGElement>('[data-pipeline-edge="' + id + '"]')!;
const metric = (label: string) => [...document.querySelectorAll("#pipeline-inspector dt")]
  .find((item) => item.textContent === label)?.nextElementSibling?.textContent;

beforeEach(() => window.localStorage.clear());
afterEach(() => { unmount?.(); unmount = undefined; vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.useRealTimers(); });

describe("pipeline dashboard integration", () => {
  it("opens from the overview and navigates from all four output terminals without losing the domain", async () => {
    await boot("briefing");
    expect(node(".health").nextElementSibling).toBe(node("[data-pipeline-pulse]"));
    click("[data-open-pipeline]");
    expect(location.search + location.hash).toBe("?domain=ai#pipeline");
    expect(document.activeElement?.id).toBe("tab-pipeline");
    for (const [module, view] of [["digest", "briefing"], ["benchmarks", "benchmarks"],
      ["extensions", "extensions"], ["ecosystem", "ecosystem"]]) {
      click('[data-pipeline-node="output:' + module + '"]');
      expect(location.search + location.hash).toBe("?domain=ai#" + view);
      expect(document.activeElement?.id).toBe("tab-" + view);
      click("#tab-pipeline");
    }
    const choice = node<HTMLSelectElement>("#domain-switch");
    choice.value = "infra";
    choice.dispatchEvent(new Event("change"));
    await vi.waitFor(() => expect(node("#main-content").getAttribute("aria-busy")).toBe("false"));
    expect(location.search + location.hash).toBe("?domain=infra#pipeline");
    expect(node('[data-pipeline-node="firewall"]')).toBeNull();
  });

  it("shows selected node details on focus and synchronizes step and playback with the log", async () => {
    await boot();
    const gateway = node('[data-pipeline-node="gateway"]');
    gateway.focus();
    expect(node("#pipeline-inspector").textContent).toContain("证据引用");
    gateway.click();
    expect(gateway.getAttribute("aria-pressed")).toBe("true");
    click("[data-pipeline-step]");
    expect(node<HTMLProgressElement>("[data-replay-progress]").value).toBe(1);
    expect(node("[data-pipeline-log]").textContent).toContain("FrontierHarness Eval");
    expect(node("[data-pipeline-log]").textContent).not.toContain("快照封存");
    click("[data-pipeline-step]");
    expect(node<HTMLProgressElement>("[data-replay-progress]").value).toBe(2);
    expect(node("[data-pipeline-log]").textContent).toContain("证据");

    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    click("[data-pipeline-speed]");
    click("[data-pipeline-restart]");
    expect(node<HTMLProgressElement>("[data-replay-progress]").value).toBe(1);
    vi.advanceTimersByTime(1600);
    expect(node<HTMLProgressElement>("[data-replay-progress]").value).toBe(2);
    click("[data-pipeline-play]");
    vi.advanceTimersByTime(3200);
    expect(node<HTMLProgressElement>("[data-replay-progress]").value).toBe(2);
  });

  it("labels all nine missing runtime facts and preserves explicitly reported zeros on refresh", async () => {
    let counters: object | undefined;
    await boot("pipeline", (path) => {
      if (path !== "manifest.json" || !counters) return published(path);
      const raw = manifestData();
      return { ...raw, domains: raw.domains.map((domain) => ({ ...(domain as object), pipeline_telemetry: counters })) };
    });
    const focus = (id: string) => node('[data-pipeline-node="' + id + '"]').focus();
    const funnelFields = ["观测总数", "去重收敛", "采集保留率"];
    const rejectionFields = ["prompt 提示指令拦截", "非公开 HTTPS 地址拦截", "命令注入语法拦截"];
    focus("gateway");
    expect(funnelFields.map(metric)).toEqual(["未上报", "未上报", "未上报"]);
    focus("security");
    expect(rejectionFields.map(metric)).toEqual(["未上报", "未上报", "未上报"]);
    expect(metric("已阻止扩展")).toBe("0");
    for (const route of ["rules", "system_one", "stage_two"]) {
      focus("route:" + route);
      expect(metric("执行条数")).toBe("未上报");
    }

    counters = { observed_at: "2026-11-28T07:45:00Z", observations: { total: 0, deduplicated: 0 },
      decisions: { rules: 0, system_one: 0, stage_two: 0 },
      rejections: { prompt: 0, non_https: 0, command_injection: 0 } };
    click("#refresh-dashboard");
    await vi.waitFor(() => expect(node("#main-content").getAttribute("aria-busy")).toBe("false"));
    focus("security");
    expect(rejectionFields.map(metric)).toEqual(["0", "0", "0"]);
    focus("gateway");
    expect(funnelFields.map(metric)).toEqual(["0", "0", "—"]);
    for (const route of ["rules", "system_one", "stage_two"]) {
      focus("route:" + route);
      expect(metric("执行条数")).toBe("0");
      expect(metric("占已上报决策")).toBe("—");
    }
  });

  it("shares warning colors between SVG and Canvas after the snapshot expires", async () => {
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 960, 540));
    vi.spyOn(document, "hidden", "get").mockReturnValue(false);
    const addColorStop = vi.fn();
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
      clearRect: vi.fn(), setTransform: vi.fn(), createLinearGradient: () => ({ addColorStop }),
      beginPath: vi.fn(), moveTo: vi.fn(), lineTo: vi.fn(), stroke: vi.fn(), arc: vi.fn(), fill: vi.fn(),
    } as unknown as CanvasRenderingContext2D);
    const frame = vi.spyOn(window, "requestAnimationFrame").mockReturnValue(123);
    await boot("pipeline", published, () => Date.parse("2026-11-30T00:00:00Z"));
    expect(wire("archive>output:extensions").dataset).toMatchObject({ health: "stale", tone: "warn" });
    expect(wire("archive>output:extensions").hasAttribute("data-quiet")).toBe(false);
    expect(wire("route:system_one>archive").dataset.quiet).toBe("true");
    node('[data-pipeline-node="output:extensions"]').focus();
    frame.mock.calls.at(-1)![0](16);
    expect(addColorStop).toHaveBeenCalledWith(1, "#ffb05e");
  });

  it("draws vertical Bézier paths without RAF in mobile reduced motion and repositions them with the inspector", async () => {
    mobileMedia(true);
    const source = '[data-pipeline-node="source:benchmarks"]';
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      if (this.hasAttribute("data-pipeline-topology")) return new DOMRect(0, 0, 362, 1400);
      if (this.matches(source)) return new DOMRect(30, 68, 135, 54);
      const expanded = !!document.querySelector(source + " + #pipeline-inspector");
      return new DOMRect(30, expanded ? 635 : 330, 300, 60);
    });
    const frame = vi.spyOn(window, "requestAnimationFrame");
    await boot();
    const svg = document.querySelector(".pipeline-wires")!;
    expect(svg.getAttribute("viewBox")).toBe("0 0 362 1400");
    const group = wire("source:benchmarks>ingest");
    const path = group.querySelector(".pipeline-wire-line")!;
    const original = path.getAttribute("d");
    expect(original).toMatch(/^M.+C.+[LV].+C/);
    click("[data-pipeline-step]");
    expect(wire("archive>output:extensions").hasAttribute("data-dim")).toBe(true);
    node(source).focus();
    expect(group.hasAttribute("data-related")).toBe(true);
    expect(wire("source:extensions>ingest").hasAttribute("data-dim")).toBe(true);
    expect(wire("archive>output:extensions").hasAttribute("data-related")).toBe(true);
    expect(wire("archive>output:extensions").hasAttribute("data-dim")).toBe(false);
    click(source);
    expect(path.getAttribute("d")).not.toBe(original);
    expect(node<HTMLCanvasElement>(".pipeline-particles").hidden).toBe(true);
    expect(frame).not.toHaveBeenCalled();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(document.activeElement?.getAttribute("data-pipeline-node")).toBe("source:benchmarks");
    expect(group.hasAttribute("data-related")).toBe(false);
  });

  it("reveals each mobile output's details on focus and keeps the output button as navigation", async () => {
    mobileMedia();
    await boot();
    click('[data-pipeline-node="gateway"]');
    click('[data-pipeline-node="gateway"]');
    expect(node("#pipeline-inspector").hidden).toBe(true);
    for (const [module, view, status] of [["digest", "briefing", "新鲜"], ["benchmarks", "benchmarks", "部分"],
      ["extensions", "extensions", "部分"], ["ecosystem", "ecosystem", "部分"]]) {
      const terminal = node('[data-pipeline-node="output:' + module + '"]');
      terminal.focus();
      const inspector = node("#pipeline-inspector");
      expect(inspector.hidden).toBe(false);
      expect(terminal.nextElementSibling?.id).toBe(inspector.id);
      expect(metric("快照状态")).toBe(status);
      expect(metric("snapshot_id")).toBe("20261128T074500Z-bootstrap-v1");
      expect(inspector.querySelectorAll(".pipeline-examples li").length).toBeGreaterThan(0);
      expect(wire("archive>output:" + module).hasAttribute("data-related")).toBe(true);
      node("#pipeline-node-details").focus();
      document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
      expect(inspector.hidden).toBe(true);
      expect(document.activeElement?.getAttribute("data-pipeline-node")).toBe("output:" + module);
      terminal.click();
      expect(location.hash).toBe("#" + view);
      expect(document.activeElement?.id).toBe("tab-" + view);
      click("#tab-pipeline");
    }
  });

  it("enters cinema, restores focus on Escape and clears cinema when navigating away", async () => {
    await boot();
    click("[data-pipeline-cinema-toggle]");
    expect(document.body.hasAttribute("data-pipeline-cinema")).toBe(true);
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(document.body.hasAttribute("data-pipeline-cinema")).toBe(false);
    expect(document.activeElement).toBe(node("[data-pipeline-cinema-toggle]"));
    click("[data-pipeline-cinema-toggle]");
    click('[data-pipeline-node="output:digest"]');
    expect(document.body.hasAttribute("data-pipeline-cinema")).toBe(false);
  });

  it("uses static SVG when motion is reduced and cancels queued frames on hidden state and disposal", async () => {
    let reduced = true;
    let hidden = false;
    const motion = Object.assign(new EventTarget(), { media: "(prefers-reduced-motion: reduce)" });
    Object.defineProperty(motion, "matches", { get: () => reduced });
    vi.stubGlobal("matchMedia", (query: string) => query.includes("prefers-reduced-motion") ? motion : new EventTarget());
    vi.spyOn(document, "hidden", "get").mockImplementation(() => hidden);
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 960, 540));
    const context = vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
      setTransform: vi.fn(), clearRect: vi.fn(),
    } as unknown as CanvasRenderingContext2D);
    const frame = vi.spyOn(window, "requestAnimationFrame").mockReturnValue(123);
    const cancel = vi.spyOn(window, "cancelAnimationFrame");
    await boot();
    expect(node("svg.pipeline-wires").querySelector("path")).not.toBeNull();
    expect(context).not.toHaveBeenCalled();
    expect(frame).not.toHaveBeenCalled();
    click("[data-pipeline-step]");
    expect(node<HTMLProgressElement>("[data-replay-progress]").value).toBe(1);

    reduced = false;
    motion.dispatchEvent(new Event("change"));
    expect(frame).toHaveBeenCalledTimes(1);
    reduced = true;
    frame.mock.calls[0][0](10);
    expect(node<HTMLCanvasElement>(".pipeline-particles").hidden).toBe(true);
    reduced = false;
    motion.dispatchEvent(new Event("change"));
    expect(frame).toHaveBeenCalledTimes(2);
    hidden = true;
    document.dispatchEvent(new Event("visibilitychange"));
    expect(cancel).toHaveBeenCalledWith(123);
    expect(node("[data-pipeline-topology]").hasAttribute("data-suspended")).toBe(true);
    hidden = false;
    document.dispatchEvent(new Event("visibilitychange"));
    expect(frame).toHaveBeenCalledTimes(3);
    click("#tab-briefing");
    expect(cancel).toHaveBeenCalledTimes(2);
    expect(node("[data-pipeline-topology]")).toBeNull();
    motion.dispatchEvent(new Event("change"));
    expect(frame).toHaveBeenCalledTimes(3);
  });

  it("keeps focus on the terminal when the periodic clock marks its snapshot stale", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    let time = now;
    await boot("pipeline", published, () => time);
    const output = '[data-pipeline-node="output:digest"]';
    node(output).focus();
    time = Date.parse("2026-11-30T00:00:00Z");
    vi.advanceTimersByTime(30_000);
    expect(node(output).dataset.health).toBe("stale");
    expect(wire("archive>output:digest").dataset).toMatchObject({ health: "stale", tone: "warn" });
    expect(document.activeElement).toBe(node(output));
  });

  it("treats snapshot labels as text after parsing the source contract", async () => {
    const payload = '<img src="x" alt="fixture">';
    const state = await fromBootstrap();
    const extensions = state.modules.extensions.snapshot!;
    const badLabel = { ...extensions, extensions: extensions.extensions.map((entry, index) =>
      index === 0 ? { ...entry, name: payload } : entry) };
    await boot("pipeline", (path) => path.endsWith("/extensions.json") ? badLabel : published(path));
    node('[data-pipeline-node="output:extensions"]').focus();
    expect(node("#pipeline-inspector").textContent).toContain(payload);
    expect(node("#pipeline-inspector img")).toBeNull();
  });
});

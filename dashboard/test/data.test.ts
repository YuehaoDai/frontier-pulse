import { describe, expect, it } from "vitest";
import { isExpired, parseManifest, parseSnapshot } from "../src/data/contract.ts";
import { DashboardLoader } from "../src/data/loader.ts";
import { installCommand, publicHttps } from "../src/data/security.ts";
import { deadline, evidence, extension, fixture, generated, modules, upstream } from "./fixtures.ts";
import type { DashboardState, Fetch } from "../src/data/loader.ts";
import { digestSchema } from "../src/data/module-schemas.ts";
import { archiveEditions } from "./records.ts";

const base = new URL("https://owner.github.io/project/data/");

function memoryStorage(): Storage {
  const data = new Map<string, string>();
  return {
    get length() { return data.size; },
    key: (index) => [...data.keys()][index] ?? null,
    getItem: (key) => data.get(key) ?? null,
    setItem: (key, value) => { data.set(key, value); },
    removeItem: (key) => { data.delete(key); },
    clear: () => { data.clear(); },
  };
}

function server(sample = fixture(), manifest: unknown = sample.manifest, overrides: Record<string, unknown> = {}) {
  const requests: { path: string; cache?: RequestCache; signal?: AbortSignal | null }[] = [];
  const fetch: Fetch = async (url, options) => {
    const path = new URL(url).pathname.slice(base.pathname.length);
    requests.push({ path, cache: options?.cache, signal: options?.signal });
    if (path === "manifest.json") return Response.json(manifest);
    const module = modules.find((key) => sample.entry.modules[key].path === path);
    if (Object.hasOwn(overrides, path)) return Response.json(overrides[path]);
    return module ? Response.json(sample.files[module]) : new Response(null, { status: 404 });
  };
  return { fetch, requests };
}

async function read(fetch: Fetch, domain: string | null = null, storage = memoryStorage()) {
  const states: DashboardState[] = [];
  const loader = new DashboardLoader(base, fetch, storage);
  await loader.load(domain, (state) => states.push(state));
  return states.at(-1)!;
}

describe("manifest and module validation", () => {
  it.each([
    "../benchmarks/latest.json", "/snapshots/ai/now/x/benchmarks.json", "//outside.example/x",
    "https://outside.example/x", "snapshots/ai/%2e%2e/x/benchmarks.json",
    "snapshots\\ai\\2026-11-28\\batch-one\\benchmarks.json", "benchmarks/latest.json",
  ])("isolates an unsafe or mutable descriptor %s", async (path) => {
    const sample = fixture();
    sample.entry.modules.benchmarks.path = path;
    const { fetch, requests } = server(sample);
    const state = await read(fetch);
    expect(state.modules.benchmarks.status).toBe("unavailable");
    expect(state.modules.extensions.status).toBe("fresh");
    expect(requests.map((request) => request.path)).not.toContain(path);
    expect(requests).toHaveLength(5);
  });

  it.each([
    { domain: "other" }, { snapshot_id: "other" }, { generated_at: "2026-11-28T00:31:00Z" },
    { snapshot_date: "2026-11-27" },
  ])("degrades identity mismatch %j without dropping other modules", async (fields) => {
    const sample = fixture();
    const { fetch } = server(sample, sample.manifest, {
      [sample.entry.modules.benchmarks.path]: { ...sample.files.benchmarks, ...fields },
    });
    const state = await read(fetch);
    expect(state.modules.benchmarks).toMatchObject({ status: "unavailable", issue: expect.stringMatching(/不匹配/) });
    expect(state.modules.digest.status).toBe("fresh");
  });

  it("shows a manifest version error before fetching any modules", async () => {
    const sample = fixture();
    const { fetch, requests } = server(sample, { ...sample.manifest, schema_version: 2 });
    const state = await read(fetch);
    expect(state.manifestIssue).toMatch(/清单.*版本.*2/);
    expect(requests.map(({ path }) => path).sort()).toEqual(["archive-index.json", "manifest.json"]);
    expect(requests[0].cache).toBe("no-cache");
  });

  it("reports an unsupported module version and preserves siblings", async () => {
    const sample = fixture();
    const { fetch } = server(sample, sample.manifest, {
      [sample.entry.modules.ecosystem.path]: { ...sample.files.ecosystem, schema_version: 2 },
    });
    const state = await read(fetch);
    expect(state.modules.ecosystem.issue).toMatch(/版本.*2/);
    expect(state.modules.extensions.status).toBe("fresh");
  });

  it("models partial, stale and unavailable modules independently", async () => {
    const sample = fixture();
    const issue = { code: "incomplete", message: "元数据不完整" };
    Object.assign(sample.entry.modules.extensions, { status: "partial", issue });
    Object.assign(sample.entry.modules.benchmarks, { status: "stale", issue });
    Object.assign(sample.entry.modules.ecosystem, {
      status: "unavailable", issue, path: null, snapshot_id: null, generated_at: null, stale_after: null,
    });
    const { fetch } = server(sample);
    const state = await read(fetch);
    expect(state.modules.extensions).toMatchObject({ status: "partial", issue: "元数据不完整" });
    expect(state.modules.benchmarks).toMatchObject({ status: "stale", descriptor: { generated_at: generated } });
    expect(state.modules.ecosystem).toMatchObject({ status: "unavailable", issue: "元数据不完整" });
  });

  it("marks a fresh snapshot expired at the instant the client reaches stale_after", () => {
    const descriptor = parseManifest(fixture().manifest).domains[0].modules.benchmarks!;
    expect(isExpired(descriptor, Date.parse(deadline) - 1)).toBe(false);
    expect(isExpired(descriptor, Date.parse(deadline))).toBe(true);
    expect(isExpired(descriptor, Date.parse(deadline) + 1)).toBe(true);
  });

  it("rejects descriptor source IDs that are absent from source health", () => {
    const sample = fixture();
    sample.entry.modules.digest.source_ids = ["missing"];
    expect(parseManifest(sample.manifest).domains[0].modules.digest).toBeNull();
  });

  it("recovers validated snapshots with their original publication time when offline", async () => {
    const storage = memoryStorage();
    await read(server().fetch, null, storage);
    const state = await read(async () => { throw new TypeError("offline"); }, null, storage);
    expect(state.manifestCached).toBe(true);
    expect(state.modules.digest).toMatchObject({
      status: "stale", cached: true, snapshot: { generated_at: generated, domain: "ai" },
    });
  });

  it("recovers a validated module independently if a new manifest points at a corrupt file", async () => {
    const storage = memoryStorage();
    await read(server().fetch, null, storage);
    const sample = fixture("ai", "batch-two");
    const { fetch } = server(sample, sample.manifest, {
      [sample.entry.modules.digest.path]: { schema_version: 1 },
    });
    const state = await read(fetch, null, storage);
    expect(state.modules.digest).toMatchObject({
      cached: true, status: "stale", snapshot: { snapshot_id: "batch-one" },
    });
    expect(state.modules.extensions.snapshot?.snapshot_id).toBe("batch-two");
  });

  it("revalidates the manifest on retry and discards late responses even after a transport ignores abort", async () => {
    const sample = fixture();
    const second = fixture("infra", "batch-two");
    sample.manifest.domains.push(second.entry);
    const origin = server(sample);
    let oldSignal: AbortSignal | null | undefined;
    let release!: (result: Response) => void;
    let started!: () => void;
    const firstModuleStarted = new Promise<void>((resolve) => { started = resolve; });
    const firstResponse = new Promise<Response>((resolve) => { release = resolve; });
    const fetch: Fetch = (url, options) => {
      if (String(url).endsWith(sample.entry.modules.benchmarks.path)) {
        oldSignal = options?.signal;
        started();
        return firstResponse;
      }
      const module = modules.find((key) => String(url).endsWith(second.entry.modules[key].path));
      return module ? Promise.resolve(Response.json(second.files[module])) : origin.fetch(url, options);
    };
    const loader = new DashboardLoader(base, fetch, memoryStorage());
    const states: DashboardState[] = [];
    const consume = (state: DashboardState) => states.push(state);
    const first = loader.load("ai", consume);
    await firstModuleStarted;
    await loader.load("infra", consume);
    const last = states.at(-1);
    release(Response.json(sample.files.benchmarks));
    await first;
    expect(oldSignal?.aborted).toBe(true);
    expect(states.at(-1)).toBe(last);
    expect(last?.modules.benchmarks.snapshot?.domain).toBe("infra");
    expect(origin.requests.filter((entry) => entry.path === "manifest.json").map((entry) => entry.cache))
      .toEqual(["no-cache", "no-cache"]);
  });

  it("does not follow redirects for contract files or ignore the project base", async () => {
    const optionsLog: Array<RequestInit | undefined> = [];
    const responses = server();
    await read((url, options) => {
      expect(String(url)).toMatch(/^https:\/\/owner\.github\.io\/project\/data\//);
      optionsLog.push(options);
      return responses.fetch(url, options);
    });
    expect(optionsLog).toHaveLength(6);
    expect(optionsLog.every((options) => options?.redirect === "error")).toBe(true);
  });
});

describe("digest evolution", () => {
  const { latest, article, evolution } = archiveEditions();
  const { snapshot_date } = latest.files.digest;
  const parse = (fields: unknown) => digestSchema.safeParse({
    ...latest.files.digest, items: [{ ...article, evolution: fields }],
  });

  it("preserves a valid evolution and accepts pre-evolution digests", () => {
    expect(parse(evolution).data?.items[0].evolution).toEqual(evolution);
    expect(parse(undefined).success).toBe(true);
    expect(parse(null).success).toBe(true);
    expect(parse({ ...evolution, previous: undefined, recent_milestones: undefined }).data?.items[0].evolution)
      .toMatchObject({ previous: null, recent_milestones: [] });
  });

  it.each([
    { history_count: 2 },
    { previous: null },
    { previous: { ...evolution.previous, summary: "不一致" } },
    { recent_milestones: [evolution.previous, { ...evolution.previous }] },
    { recent_milestones: [evolution.previous, { ...evolution.previous, date: snapshot_date }] },
    { previous: { ...evolution.previous, date: snapshot_date },
      recent_milestones: [{ ...evolution.previous, date: snapshot_date }] },
  ])("rejects inconsistent evolution %j", (fields) => {
    expect(parse({ ...evolution, ...fields }).success).toBe(false);
  });
});

describe("archive loading", () => {
  const { latest, older } = archiveEditions();
  const olderDate = older.files.digest.snapshot_date;
  const latestDate = latest.files.digest.snapshot_date;
  const archivePath = "archives/ai/" + olderDate + "/manifest.json";
  const index = { schema_version: 1, domains: { ai: [olderDate, olderDate] } };
  const archiveServer = (overrides = {}) => server(latest, latest.manifest, {
    "archive-index.json": index, [archivePath]: older.manifest,
    ...Object.fromEntries(modules.map((key) => [older.entry.modules[key].path, older.files[key]])),
    ...overrides,
  });

  it("loads the selected archive while preserving the latest cache", async () => {
    const storage = memoryStorage();
    const { fetch, requests } = archiveServer();
    const loader = new DashboardLoader(base, fetch, storage);
    await loader.load("ai", () => {});
    const entries = () => Array.from({ length: storage.length }, (_, index) => storage.getItem(storage.key(index)!));
    const before = entries();
    expect(before.length).toBeGreaterThan(0);
    let state!: DashboardState;
    await loader.load("ai", (update) => { state = update; }, olderDate);
    expect(state).toMatchObject({ archiveDates: [olderDate, latestDate], selectedDate: olderDate, latestDate,
      isHistorical: true, modules: { digest: { snapshot: { snapshot_date: olderDate }, cached: false } } });
    expect(requests.some(({ path }) => path === archivePath)).toBe(true);
    expect(entries()).toEqual(before);
  });

  it("never substitutes the latest cache for an invalid archived module", async () => {
    const storage = memoryStorage();
    await read(archiveServer().fetch, null, storage);
    const { fetch } = archiveServer({ [older.entry.modules.digest.path]: { schema_version: 99 } });
    const loader = new DashboardLoader(base, fetch, storage);
    let state!: DashboardState;
    await loader.load("ai", (update) => { state = update; }, olderDate);
    expect(state.modules.digest).toMatchObject({ status: "unavailable", snapshot: null, cached: false });
    expect(state.modules.extensions.snapshot?.snapshot_date).toBe(olderDate);
  });

  it.each([["2026-11-24", true], ["2026-11-29", false]])("normalizes %s to latest", async (date, missing) => {
    const { fetch, requests } = archiveServer();
    const loader = new DashboardLoader(base, fetch, memoryStorage());
    let state!: DashboardState;
    await loader.load("ai", (update) => { state = update; }, date);
    expect(state).toMatchObject({ selectedDate: null, isHistorical: false, latestDate });
    expect(state.archiveIssue).toBe(missing ? "未找到 " + date + " 归档，已显示最新一期" : null);
    expect(requests.some(({ path }) => path.startsWith("archives/"))).toBe(false);
  });

  it("degrades to the only known date when the archive index is unavailable", async () => {
    const state = await read(server(latest).fetch);
    expect(state.archiveDates).toEqual([latestDate]);
  });

  it("loads the latest modules even when the index is still pending", async () => {
    const { fetch } = archiveServer();
    let releaseIndex!: (response: Response) => void;
    const pendingIndex = new Promise<Response>((resolve) => { releaseIndex = resolve; });
    const loader = new DashboardLoader(base, (url, options) => String(url).endsWith("archive-index.json")
      ? pendingIndex : fetch(url, options), memoryStorage());
    let ready!: (state: DashboardState) => void;
    const editionReady = new Promise<DashboardState>((resolve) => { ready = resolve; });
    const loaded = loader.load("ai", (state) => { if (!state.busy) ready(state); });
    try {
      expect((await editionReady).modules.digest.snapshot?.snapshot_date).toBe(latestDate);
    } finally {
      releaseIndex(Response.json(index));
      await loaded;
    }
  });
});

describe("public links and install policy", () => {
  it.each([
    "http://example.com", "javascript:alert(1)", "//example.com", "https://localhost/path",
    "https://127.0.0.1", "https://[::1]/", "https://intranet.local/", "https://local.example.test/",
    "https://person@example.com", "https://example.com/pair/a-value", "https://example.com/?access_token=value",
  ])("omits unsafe external link %s", (url) => {
    expect(publicHttps(url)).toBeNull();
  });

  it("retains a normal versioned HTTPS release link", () => {
    expect(publicHttps(upstream)).toBe(upstream);
  });

  it.each([
    ["reviewed", "npm install -g fixture-cli@1.2.3"],
    ["needs_review", "npm install -g fixture-cli@1.2.3"],
    ["unreviewed", null], ["blocked", null],
  ])("permits only eligible installs for %s", (status, command) => {
    const sample = fixture();
    const safe = parseSnapshot("extensions", { ...sample.files.extensions, extensions: [extension(status)] },
      parseManifest(sample.manifest).domains[0]);
    expect(installCommand(safe.extensions[0])).toBe(command);
  });

  it.each(["npm install -g fixture-cli@latest", "npm install -g fixture-cli@^1.2.3",
    "npm install -g fixture-cli@1.2.30", "npm install -g fixture-cli@1.2.3\nnext",
    "npm install -g fixture-cli@1.2.3 && installer", "npm install -g fixture-cli@latest --version 1.2.3",
    "npm install -g fixture-cli@1.2.3 other@latest",
  ])("drops an unpinned or unsafe command while preserving its risk note", (command) => {
    const sample = fixture();
    const record = extension("needs_review");
    record.install.command = command;
    const safe = parseSnapshot("extensions", { ...sample.files.extensions, extensions: [record] },
      parseManifest(sample.manifest).domains[0]);
    expect(safe.extensions[0].security.summary).toBe("核对工作区范围");
    expect(installCommand(safe.extensions[0])).toBeNull();
  });

  it("omits unsafe or missing links without discarding verifiable records", () => {
    const sample = fixture();
    const record = { ...extension("needs_review"), upstream_url: undefined,
      evidence: [{ ...evidence[0], source_url: "http://example.com" }] };
    const safe = parseSnapshot("extensions", { ...sample.files.extensions, extensions: [record] },
      parseManifest(sample.manifest).domains[0]);
    expect(safe.extensions[0]).toMatchObject({ upstream_url: null, evidence: [{ source_url: null }] });
  });

  it("accepts rising extension ranking windows within 6 to 8 days for CI jitter and rejects out-of-range windows", () => {
    const sample = fixture();
    const domain = parseManifest(sample.manifest).domains[0];
    const item = extension("needs_review");
    const observedMs = Date.parse(generated);
    const windowFor = (days: number) => new Date(observedMs - days * 86_400_000).toISOString().replace(".000Z", "Z");
    const parseWithWindow = (kind: "rising" | "established", window_start: string | null) =>
      () => parseSnapshot("extensions", {
        ...sample.files.extensions,
        extensions: [item],
        ranking_groups: [{
          id: "weekly-delta", kind, label: "七日增量", source_id: "upstream",
          metric: "installs", scope: "Weekly Installs", observed_at: generated, window_start,
          entries: [{ extension_id: item.id, value: 120, rank: 1 }], evidence,
        }],
      }, domain);

    for (const days of [6, 6.75, 7, 7.35, 8]) {
      expect(parseWithWindow("rising", windowFor(days))().ranking_groups).toHaveLength(1);
    }
    for (const bad of [null, windowFor(5.99), windowFor(8.01)]) {
      expect(parseWithWindow("rising", bad)).toThrow();
    }
    expect(parseWithWindow("established", null)().ranking_groups).toHaveLength(1);
    expect(parseWithWindow("established", windowFor(7))).toThrow();
  });
});

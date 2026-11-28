import { describe, expect, it } from "vitest";
import { isExpired, parseManifest, parseSnapshot } from "../src/data/contract.ts";
import { DashboardLoader } from "../src/data/loader.ts";
import { installCommand, publicHttps } from "../src/data/security.ts";
import { deadline, evidence, extension, fixture, generated, modules, upstream } from "./fixtures.ts";
import type { DashboardState, Fetch } from "../src/data/loader.ts";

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
    expect(requests).toHaveLength(4);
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
    expect(requests).toHaveLength(1);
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
    expect(optionsLog).toHaveLength(5);
    expect(optionsLog.every((options) => options?.redirect === "error")).toBe(true);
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
});

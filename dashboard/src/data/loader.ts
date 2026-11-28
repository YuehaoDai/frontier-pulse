import { archiveDates, ContractError, modules, parseDescriptor, parseManifest, parseSnapshot } from "./contract.ts";
import type { DomainEntry, Manifest, Module, ModuleFile, SnapshotMap } from "./contract.ts";
import { readStored, writeStored } from "./storage.ts";

export type Fetch = (url: string | URL, init?: RequestInit) => Promise<Response>;
export type ModuleState<K extends Module> = {
  status: ModuleFile["status"] | "loading";
  snapshot: SnapshotMap[K] | null;
  descriptor: ModuleFile | null;
  cached: boolean;
  issue: string | null;
};
type ModuleStates = { [K in Module]: ModuleState<K> };

export type DashboardState = {
  manifest: Manifest | null;
  domain: DomainEntry | null;
  unknownDomain: boolean;
  busy: boolean;
  manifestCached: boolean;
  manifestIssue: string | null;
  modules: ModuleStates;
};

const manifestKey = "frontier-pulse.manifest.v1";
const snapshotKey = (domain: string, module: Module) => "frontier-pulse.snapshot.v1." + domain + "." + module;

function moduleEmpty(status: "loading" | "unavailable", issue: string | null = null) {
  return { status, issue, cached: false, descriptor: null, snapshot: null };
}

function moduleStates(status: "loading" | "unavailable") {
  return Object.fromEntries(modules.map((module) => [module, moduleEmpty(status)])) as ModuleStates;
}

export const initialState: DashboardState = {
  manifest: null, domain: null, unknownDomain: false, busy: true, manifestCached: false, manifestIssue: null,
  modules: moduleStates("loading"),
};

export function selectDomain(manifest: Manifest, requested: string | null) {
  const selected = manifest.domains.find((item) => item.domain === requested);
  const domain = selected ?? manifest.domains.find((item) => item.domain === manifest.default_domain)!;
  return { domain, unknownDomain: requested !== null && !selected };
}

export class DashboardLoader {
  private request?: AbortController;
  private current = initialState;

  constructor(private readonly base: URL, private readonly fetcher: Fetch, private readonly storage: Storage | null) {}

  async load(requestedDomain: string | null, publish: (state: DashboardState) => void) {
    this.request?.abort();
    const controller = new AbortController();
    this.request = controller;
    const { signal } = controller;
    let state: DashboardState = { ...this.current, busy: true, manifestIssue: null };
    if (requestedDomain && requestedDomain !== state.domain?.domain) {
      const selected = state.manifest?.domains.find((entry) => entry.domain === requestedDomain) ?? null;
      state = { ...state, domain: selected, modules: moduleStates("loading") };
    }

    const emit = () => {
      if (signal.aborted) return;
      this.current = state;
      publish(state);
    };
    emit();

    let manifest: Manifest | null = null;
    let manifestIssue: string | null = null;
    let manifestCached = false;
    try {
      manifest = parseManifest(await this.json("manifest.json", signal));
      if (signal.aborted) return;
      writeStored(this.storage, manifestKey, manifest);
    } catch (error) {
      if (signal.aborted) return;
      manifestIssue = error instanceof ContractError ? error.message : "清单暂不可用";
      // An explicitly incompatible or damaged manifest must remain visible as a version or contract error.
      if (!(error instanceof ContractError)) {
        try {
          manifest = parseManifest(readStored(this.storage, manifestKey));
          manifestCached = true;
        } catch { /* No usable cached manifest. */ }
      }
    }

    if (!manifest) {
      state = { ...initialState, busy: false, manifestIssue, modules: moduleStates("unavailable") };
      emit();
      return;
    }
    const { domain, unknownDomain } = selectDomain(manifest, requestedDomain);
    state = { manifest, domain, unknownDomain, busy: true, manifestCached, manifestIssue, modules: moduleStates("loading") };
    emit();

    const loadModule = async <K extends Module>(module: K) => {
      const result = await this.loadModule(module, domain, signal, manifestCached);
      if (signal.aborted) return;
      state = { ...state, modules: { ...state.modules, [module]: result } };
      emit();
    };

    await Promise.all(modules.map(loadModule));
    state = { ...state, busy: false };
    emit();
  }

  private async loadModule<K extends Module>(
    module: K, domain: DomainEntry, signal: AbortSignal, offline: boolean,
  ): Promise<ModuleState<K>> {
    const descriptor = domain.modules[module];
    if (descriptor?.status === "unavailable" && !offline) {
      return { ...moduleEmpty("unavailable", descriptor.issue.message), descriptor };
    }
    const key = snapshotKey(domain.domain, module);
    let issue = offline ? "清单重验证失败" : "快照描述符无效";
    if (!offline && descriptor?.path) {
      try {
        const snapshot = parseSnapshot(module, await this.json(descriptor.path, signal), domain);
        if (!signal.aborted) writeStored(this.storage, key, { snapshot, descriptor });
        return { snapshot, descriptor, status: descriptor.status, cached: false, issue: descriptor.issue?.message ?? null };
      } catch (error) {
        issue = error instanceof ContractError ? error.message : "快照暂时无法读取";
      }
    }
    if (!signal.aborted) {
      const stored = readStored(this.storage, key);
      if (stored && typeof stored === "object" && "descriptor" in stored && "snapshot" in stored) {
        try {
          const cached = parseDescriptor(module, stored.descriptor, domain);
          const snapshot = parseSnapshot(module, stored.snapshot, domain, cached);
          return { status: "stale", snapshot, descriptor: cached, cached: true,
            issue: [issue, cached.issue?.message].filter(Boolean).join(" · ") };
        } catch { /* Ignore a corrupt or incompatible cache entry. */ }
      }
    }
    return moduleEmpty("unavailable", issue);
  }

  async history(domain: DomainEntry, signal: AbortSignal) {
    try {
      const index = await this.json("archive-index.json", signal);
      const dates = archiveDates(index, domain.domain).slice(-30);
      const snapshots = await Promise.all(dates.map(async (date) => {
        try {
          const manifest = parseManifest(await this.json(
            "archives/" + domain.domain + "/" + date + "/manifest.json", signal,
          ));
          const entry = manifest.domains.find((item) => item.domain === domain.domain);
          const descriptor = entry?.modules.benchmarks;
          if (!entry || !descriptor?.path || entry.timezone !== domain.timezone) return { date, snapshot: null };
          const snapshot = parseSnapshot("benchmarks", await this.json(descriptor.path, signal), entry);
          return { date, snapshot: snapshot.snapshot_date === date ? snapshot : null };
        } catch { return { date, snapshot: null }; }
      }));
      return signal.aborted ? [] : snapshots;
    } catch { return []; }
  }

  private async json(path: string, signal: AbortSignal): Promise<unknown> {
    const url = new URL(path, this.base);
    if (url.origin !== this.base.origin || !url.pathname.startsWith(this.base.pathname)) {
      throw new ContractError("快照相对路径无效");
    }
    const response = await this.fetcher(url, { signal, cache: "no-cache", mode: "same-origin", redirect: "error" });
    if (!response.ok) throw new Error("数据请求未成功");
    try { return await response.json(); }
    catch { throw new ContractError("数据 JSON 无效"); }
  }
}

import { archiveDates, ContractError, modules, parseDescriptor, parseManifest, parseSnapshot } from "./contract.ts";
import { dateInZone } from "./primitives.ts";
import type { DomainEntry, Manifest, Module, ModuleFile, SnapshotMap } from "./contract.ts";
import type { Extension, Extensions } from "./module-schemas.ts";
import { readStored, writeStored } from "./storage.ts";

export type Fetch = (url: string | URL, init?: RequestInit) => Promise<Response>;
export type LoadOptions = { deferFullExtensions?: boolean };
export type ModuleState<K extends Module> = {
  status: ModuleFile["status"] | "loading";
  snapshot: SnapshotMap[K] | null;
  descriptor: ModuleFile | null;
  cached: boolean;
  issue: string | null;
  isBrief?: boolean;
};
type ModuleStates = { [K in Module]: ModuleState<K> };

export type DashboardState = {
  manifest: Manifest | null;
  domain: DomainEntry | null;
  availableDomains: DomainEntry[];
  unknownDomain: boolean;
  busy: boolean;
  manifestCached: boolean;
  manifestIssue: string | null;
  archiveIssue: string | null;
  archiveDates: string[];
  selectedDate: string | null;
  latestDate: string | null;
  isHistorical: boolean;
  modules: ModuleStates;
};

const manifestKey = "frontier-pulse.manifest.v1";
const snapshotKey = (domain: string, module: Module) => "frontier-pulse.snapshot.v1." + domain + "." + module;
const maxImmutableCache = 96;
const historyConcurrency = 6;
const maxStoredExtensions = 64;

function moduleEmpty(status: "loading" | "unavailable", issue: string | null = null) {
  return { status, issue, cached: false, descriptor: null, snapshot: null };
}

function moduleStates(status: "loading" | "unavailable") {
  return Object.fromEntries(modules.map((module) => [module, moduleEmpty(status)])) as ModuleStates;
}

export const initialState: DashboardState = {
  manifest: null, domain: null, availableDomains: [], unknownDomain: false, busy: true, manifestCached: false, manifestIssue: null,
  archiveIssue: null, archiveDates: [], selectedDate: null, latestDate: null, isHistorical: false,
  modules: moduleStates("loading"),
};

export function selectDomain(manifest: Manifest, requested: string | null) {
  const selected = manifest.domains.find((item) => item.domain === requested);
  const domain = selected ?? manifest.domains.find((item) => item.domain === manifest.default_domain)!;
  return { domain, unknownDomain: requested !== null && !selected };
}

function compactExtensionsForStorage(snapshot: Extensions): Extensions {
  if (snapshot.extensions.length <= maxStoredExtensions) return snapshot;
  const popularity = (a: Extension, b: Extension) =>
    Number(Boolean(b.popularity_metric)) - Number(Boolean(a.popularity_metric)) ||
    (b.popularity_score ?? 0) - (a.popularity_score ?? 0) ||
    a.name.localeCompare(b.name, "zh-CN");
  const keepIds = new Set<string>();
  for (const group of snapshot.ranking_groups) {
    for (const entry of group.entries.slice(0, 12)) keepIds.add(entry.extension_id);
  }
  for (const item of [...snapshot.extensions].sort(popularity)) {
    if (keepIds.size >= maxStoredExtensions) break;
    keepIds.add(item.id);
  }
  const retained = snapshot.extensions.filter((item) => keepIds.has(item.id));
  const retainedIds = new Set(retained.map((item) => item.id));
  const rankingGroups = snapshot.ranking_groups.flatMap((group) => {
    const entries = group.entries.filter((entry) => retainedIds.has(entry.extension_id));
    if (!entries.length) return [];
    let prevValue: number | null = null;
    let prevRank = 1;
    return [{
      ...group,
      entries: entries.map((entry, idx) => {
        const rank = prevValue !== null && entry.value === prevValue ? prevRank : idx + 1;
        prevValue = entry.value;
        prevRank = rank;
        return { ...entry, rank };
      }),
    }];
  });
  return { ...snapshot, extensions: retained, ranking_groups: rankingGroups };
}

function compactForStorage<K extends Module>(module: K, snapshot: SnapshotMap[K]): SnapshotMap[K] {
  if (module === "extensions") {
    return compactExtensionsForStorage(snapshot as Extensions) as SnapshotMap[K];
  }
  return snapshot;
}

function sameModuleState<K extends Module>(a: ModuleState<K>, b: ModuleState<K>): boolean {
  return (
    a.status === b.status &&
    a.snapshot === b.snapshot &&
    a.cached === b.cached &&
    a.issue === b.issue &&
    Boolean(a.isBrief) === Boolean(b.isBrief) &&
    JSON.stringify(a.descriptor) === JSON.stringify(b.descriptor)
  );
}

export class DashboardLoader {
  private request?: AbortController;
  private fullExtInflight?: Promise<void>;
  private current = initialState;
  private readonly immutableSnapshots = new Map<string, unknown>();
  private readonly immutableBriefSnapshots = new Map<string, Extensions>();
  private readonly historyCache = new Map<string, { date: string; snapshot: SnapshotMap["benchmarks"] | null }[]>();

  constructor(private readonly base: URL, private readonly fetcher: Fetch, private readonly storage: Storage | null) {}

  private rememberImmutable<T>(key: string, snapshot: T): T {
    if (this.immutableSnapshots.has(key)) this.immutableSnapshots.delete(key);
    else if (this.immutableSnapshots.size >= maxImmutableCache) {
      const oldest = this.immutableSnapshots.keys().next().value;
      if (oldest !== undefined) this.immutableSnapshots.delete(oldest);
    }
    this.immutableSnapshots.set(key, snapshot);
    return snapshot;
  }

  private immutableKey(module: Module, domain: DomainEntry, descriptor: ModuleFile) {
    return [domain.domain, module, descriptor.path, descriptor.snapshot_id, descriptor.generated_at].join("|");
  }

  async load(
    requestedDomain: string | null,
    publish: (state: DashboardState) => void,
    requestedDate: string | null = null,
    options: LoadOptions = {},
  ) {
    this.request?.abort();
    const controller = new AbortController();
    this.request = controller;
    const { signal } = controller;
    const previousState = this.current;
    let state: DashboardState = { ...previousState, busy: true, manifestIssue: null, archiveIssue: null };
    if (requestedDomain && requestedDomain !== state.domain?.domain) {
      const selected = state.availableDomains.find((entry) => entry.domain === requestedDomain) ?? null;
      state = { ...initialState, manifest: state.manifest, availableDomains: state.availableDomains, domain: selected };
    }

    const emit = () => {
      if (signal.aborted) return;
      this.current = state;
      publish(state);
    };
    emit();

    const index = this.json("archive-index.json", signal).catch(() => null);
    let manifest: Manifest | null = null;
    let manifestIssue: string | null = null;
    let manifestCached = false;
    try {
      manifest = parseManifest(await this.json("manifest.json", signal));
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

    if (signal.aborted) return;
    if (!manifest) {
      state = { ...initialState, busy: false, manifestIssue, modules: moduleStates("unavailable") };
      emit();
      return;
    }
    let availableDomains = manifest.domains;
    const { domain: latestDomain, unknownDomain } = selectDomain(manifest, requestedDomain);
    const latestDate = dateInZone(manifest.generated_at, latestDomain.timezone);
    const dates = index.then((value) => [...new Set([...archiveDates(value, latestDomain.domain), latestDate])].sort());
    let domain = latestDomain;
    let selectedDate: string | null = null;
    let archiveIssue: string | null = null;
    const archiveRequested = requestedDate !== null && requestedDate !== latestDate;
    const previousDates = latestDate === state.latestDate ? state.archiveDates : [latestDate];
    const editions = archiveRequested ? await dates : previousDates;
    if (signal.aborted) return;
    if (archiveRequested) {
      if (!editions.includes(requestedDate)) {
        archiveIssue = "未找到 " + requestedDate + " 归档，已显示最新一期";
      } else {
        try {
          const { manifest: archived, domain: entry } = await this.archivedEdition(latestDomain, requestedDate, signal);
          manifest = archived;
          domain = entry;
          selectedDate = requestedDate;
        } catch {
          archiveIssue = "暂时无法读取 " + requestedDate + " 归档，已显示最新一期";
        }
      }
    }
    if (signal.aborted) return;
    const isHistorical = selectedDate !== null;
    if (!isHistorical && !manifestCached) writeStored(this.storage, manifestKey, manifest);

    // Preserve referential identity of manifest & domain when unchanged on revalidation.
    if (
      previousState.manifest &&
      previousState.isHistorical === isHistorical &&
      previousState.selectedDate === selectedDate &&
      JSON.stringify(previousState.manifest) === JSON.stringify(manifest)
    ) {
      manifest = previousState.manifest;
      availableDomains = previousState.availableDomains.length ? previousState.availableDomains : availableDomains;
      if (previousState.domain && previousState.domain.domain === domain.domain) {
        domain = previousState.domain;
      }
    }

    const preserveModules = state.domain?.domain === domain.domain &&
      state.isHistorical === isHistorical &&
      state.selectedDate === selectedDate &&
      !(manifestCached && !isHistorical) &&
      !state.manifestCached;
    state = { manifest, domain, availableDomains, unknownDomain, busy: true,
      manifestCached: manifestCached && !isHistorical, manifestIssue,
      archiveDates: editions, archiveIssue, selectedDate, latestDate, isHistorical,
      modules: preserveModules ? state.modules : moduleStates("loading") };
    emit();

    const loadModule = async <K extends Module>(module: K) => {
      const deferExt = module === "extensions" && Boolean(options.deferFullExtensions);
      const nextResult = await this.loadModule(
        module, domain, signal, manifestCached && !isHistorical, isHistorical, deferExt,
      );
      if (signal.aborted) return;
      const prevResult = state.modules[module];
      const stableResult = sameModuleState(prevResult, nextResult) ? prevResult : nextResult;
      state = { ...state, modules: { ...state.modules, [module]: stableResult } };
      emit();
    };

    await Promise.all([
      Promise.all(modules.map(loadModule)).then(() => {
        state = { ...state, busy: false };
        emit();
      }),
      dates.then((nextDates) => {
        if (archiveRequested) return;
        const unchanged = state.archiveDates.length === nextDates.length &&
          state.archiveDates.every((d, idx) => d === nextDates[idx]);
        state = { ...state, archiveDates: unchanged ? state.archiveDates : nextDates };
        emit();
      }),
    ]);
  }

  async ensureFullModule(module: "extensions", publish: (state: DashboardState) => void) {
    const { domain, isHistorical, manifestCached } = this.current;
    const currentMod = this.current.modules[module];
    const descriptor = domain?.modules[module] ?? currentMod.descriptor;
    if (!domain || !descriptor?.path || manifestCached) return;
    const cacheKey = this.immutableKey(module, domain, descriptor);
    if (!currentMod.isBrief && this.immutableSnapshots.has(cacheKey)) return;
    if (this.fullExtInflight) {
      await this.fullExtInflight;
      return;
    }
    const signal = this.request?.signal ?? new AbortController().signal;
    const task = (async () => {
      try {
        const cachedFull = this.immutableSnapshots.get(cacheKey) as SnapshotMap["extensions"] | undefined;
        const snapshot = cachedFull
          ? this.rememberImmutable(cacheKey, cachedFull)
          : this.rememberImmutable(
              cacheKey,
              parseSnapshot(module, await this.json(descriptor.path!, signal), domain),
            );
        if (signal.aborted) return;
        if (!isHistorical) {
          writeStored(this.storage, snapshotKey(domain.domain, module), {
            snapshot: compactForStorage(module, snapshot),
            descriptor,
          });
        }
        if (this.current.domain?.domain !== domain.domain ||
            this.current.modules[module].descriptor?.path !== descriptor.path) {
          return;
        }
        const upgraded: ModuleState<"extensions"> = {
          snapshot,
          descriptor,
          status: descriptor.status,
          cached: false,
          issue: descriptor.issue?.message ?? null,
          isBrief: false,
        };
        this.current = {
          ...this.current,
          modules: { ...this.current.modules, [module]: upgraded },
        };
        publish(this.current);
      } catch {
        /* Keep the validated brief snapshot visible if full upgrade fails transiently. */
      } finally {
        this.fullExtInflight = undefined;
      }
    })();
    this.fullExtInflight = task;
    await task;
  }

  private async loadModule<K extends Module>(
    module: K,
    domain: DomainEntry,
    signal: AbortSignal,
    offline: boolean,
    historical: boolean,
    deferFullExtensions = false,
  ): Promise<ModuleState<K>> {
    const descriptor = domain.modules[module];
    if (descriptor?.status === "unavailable" && !offline) {
      return { ...moduleEmpty("unavailable", descriptor.issue.message), descriptor };
    }
    const key = snapshotKey(domain.domain, module);
    let issue = offline ? "清单重验证失败" : "快照描述符无效";
    if (!offline && descriptor?.path) {
      const cacheKey = this.immutableKey(module, domain, descriptor);
      if (this.immutableSnapshots.has(cacheKey)) {
        const snapshot = this.immutableSnapshots.get(cacheKey) as SnapshotMap[K];
        this.rememberImmutable(cacheKey, snapshot);
        return {
          snapshot,
          descriptor,
          status: descriptor.status,
          cached: false,
          issue: descriptor.issue?.message ?? null,
          ...(module === "extensions" ? { isBrief: false } : {}),
        };
      }
      if (module === "extensions" && deferFullExtensions) {
        const cachedBrief = this.immutableBriefSnapshots.get(cacheKey);
        if (cachedBrief) {
          return {
            snapshot: cachedBrief as SnapshotMap[K],
            descriptor,
            status: descriptor.status,
            cached: false,
            issue: descriptor.issue?.message ?? null,
            isBrief: true,
          };
        }
        const briefPath = descriptor.path.replace(/\/extensions\.json$/, "/extensions-brief.json");
        if (briefPath !== descriptor.path) {
          try {
            const briefSnap = parseSnapshot("extensions", await this.json(briefPath, signal), domain);
            this.immutableBriefSnapshots.set(cacheKey, briefSnap);
            if (!signal.aborted && !historical) {
              writeStored(this.storage, key, { snapshot: briefSnap, descriptor });
            }
            return {
              snapshot: briefSnap as SnapshotMap[K],
              descriptor,
              status: descriptor.status,
              cached: false,
              issue: descriptor.issue?.message ?? null,
              isBrief: true,
            };
          } catch (error) {
            if (signal.aborted) return moduleEmpty("unavailable", issue);
            if (error instanceof ContractError) throw error;
            // Fall through to full `extensions.json` when `extensions-brief.json` is absent (404).
          }
        }
      }
      try {
        const snapshot = parseSnapshot(module, await this.json(descriptor.path, signal), domain);
        this.rememberImmutable(cacheKey, snapshot);
        if (!signal.aborted && !historical) {
          writeStored(this.storage, key, {
            snapshot: compactForStorage(module, snapshot),
            descriptor,
          });
        }
        return {
          snapshot,
          descriptor,
          status: descriptor.status,
          cached: false,
          issue: descriptor.issue?.message ?? null,
          ...(module === "extensions" ? { isBrief: false } : {}),
        };
      } catch (error) {
        issue = error instanceof ContractError ? error.message : "快照暂时无法读取";
      }
    }
    if (!signal.aborted && !historical) {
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

  private async archivedEdition(domain: DomainEntry, date: string, signal: AbortSignal) {
    const manifest = parseManifest(await this.json("archives/" + domain.domain + "/" + date + "/manifest.json", signal));
    const [entry] = manifest.domains;
    if (manifest.domains.length !== 1 || entry.domain !== domain.domain || entry.timezone !== domain.timezone ||
        dateInZone(manifest.generated_at, entry.timezone) !== date) {
      throw new ContractError("归档领域或日期与清单不匹配");
    }
    return { manifest, domain: entry };
  }

  async history(domain: DomainEntry, signal: AbortSignal) {
    try {
      const index = await this.json("archive-index.json", signal);
      const dates = archiveDates(index, domain.domain).slice(-30);
      const historyKey = domain.domain + "|" + dates.join(",");
      const cachedHistory = this.historyCache.get(historyKey);
      if (cachedHistory) return cachedHistory;

      const snapshots = new Array<{ date: string; snapshot: SnapshotMap["benchmarks"] | null }>(dates.length);
      let cursor = 0;
      const worker = async () => {
        while (cursor < dates.length && !signal.aborted) {
          const position = cursor;
          cursor += 1;
          const date = dates[position];
          try {
            const { domain: entry } = await this.archivedEdition(domain, date, signal);
            const descriptor = entry.modules.benchmarks;
            if (!descriptor?.path) { snapshots[position] = { date, snapshot: null }; continue; }
            const cacheKey = this.immutableKey("benchmarks", entry, descriptor);
            const cached = this.immutableSnapshots.get(cacheKey) as SnapshotMap["benchmarks"] | undefined;
            const snapshot = cached
              ? this.rememberImmutable(cacheKey, cached)
              : this.rememberImmutable(cacheKey, parseSnapshot("benchmarks", await this.json(descriptor.path, signal), entry));
            snapshots[position] = { date, snapshot: snapshot.snapshot_date === date ? snapshot : null };
          } catch {
            snapshots[position] = { date, snapshot: null };
          }
        }
      };
      await Promise.all(Array.from({ length: Math.min(historyConcurrency, dates.length) }, () => worker()));
      if (signal.aborted) return [];
      if (dates.length > 0 && snapshots.some((entry) => entry.snapshot !== null)) {
        this.historyCache.set(historyKey, snapshots);
      }
      return snapshots;
    } catch { return []; }
  }

  private async json(path: string, signal: AbortSignal): Promise<unknown> {
    const url = new URL(path, this.base);
    if (url.origin !== this.base.origin || !url.pathname.startsWith(this.base.pathname)) {
      throw new ContractError("快照相对路径无效");
    }
    const cache: RequestCache = path.startsWith("snapshots/") ? "force-cache" : "no-cache";
    const response = await this.fetcher(url, { signal, cache, mode: "same-origin", redirect: "error" });
    if (!response.ok) throw new Error("数据请求未成功");
    try { return await response.json(); }
    catch { throw new ContractError("数据 JSON 无效"); }
  }
}

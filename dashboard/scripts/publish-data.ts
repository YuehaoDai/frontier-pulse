import { lstat, mkdir, mkdtemp, readFile, readdir, rename, rm, writeFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { isDeepStrictEqual } from "node:util";
import { modules, parseManifest, parseSnapshot } from "../src/data/contract.ts";
import type { DomainEntry, Manifest, Module, SnapshotMap } from "../src/data/contract.ts";
import { digestPipeline } from "../src/data/digest-pipeline.ts";
import type { Digest, Evidence, Extension, Extensions } from "../src/data/module-schemas.ts";
import { dateInZone, dateKey, domainId } from "../src/data/primitives.ts";
import { publicHttps } from "../src/data/security.ts";

const publicData = fileURLToPath(new URL("../public/data", import.meta.url));
const archiveIndex = "archive-index.json";
const compactModules = new Set<Module>(["benchmarks", "extensions", "ecosystem"]);
type DataFiles = Map<string, Buffer>;
type LoadedEntry = { bytes: Buffer; value: unknown; compactBytes?: Buffer };

async function localFile(root: string, relative: string) {
  let target = root;
  for (const part of relative.split("/")) {
    target = join(target, part);
    if ((await lstat(target)).isSymbolicLink()) throw new Error("数据路径包含符号链接 · " + relative);
  }
  return readFile(target);
}

function validateLinks(value: unknown, path: string) {
  if (Array.isArray(value)) {
    for (const item of value) validateLinks(item, path);
  } else if (value !== null && typeof value === "object") {
    for (const [key, item] of Object.entries(value)) {
      if ((key === "source_url" || key === "upstream_url") && item !== null && !publicHttps(item)) {
        throw new Error(path + " 含无效的公开 HTTPS 地址");
      }
      validateLinks(item, path);
    }
  }
}

function json(buffer: Buffer, path: string): unknown {
  try { return JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(buffer)); }
  catch { throw new Error(path + " 不是有效的 UTF-8 JSON"); }
}

async function directories(directory: string): Promise<string[]> {
  try { return (await readdir(directory, { withFileTypes: true })).filter((entry) => entry.isDirectory())
    .map((entry) => entry.name).sort(); }
  catch (error) {
    if (error && typeof error === "object" && "code" in error && error.code === "ENOENT") return [];
    throw error;
  }
}

function evidenceKey(entry: Evidence): string | null {
  if (entry.source_url === null && !entry.external_id) return null;
  return JSON.stringify([entry.source_id, entry.source_url, entry.external_id]);
}

function buildExtensionsBrief(
  rawValue: Record<string, unknown>,
  snapshot: Extensions,
  domain: DomainEntry,
  relatedIds: Set<string>,
): Buffer {
  const popularity = (a: Extension, b: Extension) =>
    Number(Boolean(b.popularity_metric)) - Number(Boolean(a.popularity_metric)) ||
    (b.popularity_score ?? 0) - (a.popularity_score ?? 0) ||
    a.name.localeCompare(b.name, "zh-CN");

  const keepIds = new Set<string>(relatedIds);
  const skillMcp = snapshot.extensions
    .filter((item) => item.type === "skill" || item.type === "mcp")
    .sort(popularity);
  for (const item of skillMcp.slice(0, 12)) keepIds.add(item.id);
  for (const group of snapshot.ranking_groups) {
    if (group.kind !== "established") continue;
    for (const entry of group.entries.slice(0, 8)) keepIds.add(entry.extension_id);
  }
  for (const item of snapshot.extensions) {
    if (keepIds.size >= 24) break;
    if (item.security.status === "blocked" || item.security.status === "unreviewed") {
      keepIds.add(item.id);
    }
  }

  const rawExtensions = Array.isArray(rawValue.extensions)
    ? (rawValue.extensions as Record<string, unknown>[])
    : [];
  const rawById = new Map<string, Record<string, unknown>>();
  for (const row of rawExtensions) {
    if (row && typeof row.id === "string") rawById.set(row.id, row);
  }
  const selectedRaw = snapshot.extensions
    .filter((item) => keepIds.has(item.id))
    .map((item) => rawById.get(item.id))
    .filter((item): item is Record<string, unknown> => Boolean(item));

  const retainedEvidenceKeys = new Set<string>();
  const omittedEvidenceKeys = new Set<string>();
  let extraObservations = 0;
  let extraUnkeyed = 0;
  const securityCounts = { unreviewed: 0, blocked: 0, needs_review: 0, reviewed: 0 };

  for (const item of snapshot.extensions) {
    securityCounts[item.security.status] += 1;
    const retained = keepIds.has(item.id);
    for (const entry of item.evidence) {
      const key = evidenceKey(entry);
      if (retained) {
        if (key !== null) retainedEvidenceKeys.add(key);
      } else {
        extraObservations += 1;
        if (key === null) extraUnkeyed += 1;
        else omittedEvidenceKeys.add(key);
      }
    }
  }
  let extraUnique = extraUnkeyed;
  for (const key of omittedEvidenceKeys) {
    if (!retainedEvidenceKeys.has(key)) extraUnique += 1;
  }

  const rawGroups = Array.isArray(rawValue.ranking_groups)
    ? (rawValue.ranking_groups as Record<string, unknown>[])
    : [];
  const filteredGroups: Record<string, unknown>[] = [];
  for (const group of snapshot.ranking_groups) {
    if (group.kind !== "established") continue;
    const rawGroup = rawGroups.find((candidate) => candidate.id === group.id);
    if (!rawGroup) continue;
    const keptEntries = group.entries.filter((entry) => keepIds.has(entry.extension_id));
    if (!keptEntries.length) continue;
    let prevValue: number | null = null;
    let prevRank = 1;
    const reindexed = keptEntries.map((entry, idx) => {
      const rank = prevValue !== null && entry.value === prevValue ? prevRank : idx + 1;
      prevValue = entry.value;
      prevRank = rank;
      return { extension_id: entry.extension_id, value: entry.value, rank };
    });
    filteredGroups.push({ ...rawGroup, entries: reindexed });
  }

  const briefObject = {
    schema_version: snapshot.schema_version,
    domain: snapshot.domain,
    snapshot_id: snapshot.snapshot_id,
    snapshot_date: snapshot.snapshot_date,
    generated_at: snapshot.generated_at,
    extensions: selectedRaw,
    ranking_groups: filteredGroups,
    brief_stats: {
      total_extensions: snapshot.extensions.length,
      extra_evidence_observations: extraObservations,
      extra_unique_evidence: extraUnique,
      security_counts: securityCounts,
    },
  };
  parseSnapshot("extensions", briefObject, domain);
  return Buffer.from(JSON.stringify(briefObject) + "\n");
}

async function gather(root: string, compactForStage = false) {
  const assets: DataFiles = new Map();
  const loaded = new Map<string, LoadedEntry>();
  const validatedSnapshots = new Map<string, SnapshotMap[Module]>();
  const generatedBriefs = new Set<string>();
  const paths = new Set<string>();

  const load = async (relative: string): Promise<LoadedEntry> => {
    const existing = loaded.get(relative);
    if (existing) return existing;
    const bytes = await localFile(root, relative);
    const value = json(bytes, relative);
    validateLinks(value, relative);
    const entry: LoadedEntry = { bytes, value };
    loaded.set(relative, entry);
    assets.set(relative, bytes);
    return entry;
  };

  const compactBuffer = (entry: LoadedEntry): Buffer => {
    if (!entry.compactBytes) {
      entry.compactBytes = Buffer.from(JSON.stringify(entry.value) + "\n");
    }
    return entry.compactBytes;
  };

  async function attachSnapshots(manifest: Manifest, aliases: boolean) {
    for (const domain of manifest.domains) {
      const prefix = domain.domain === manifest.default_domain ? "" : "domains/" + domain.domain + "/";
      if (domain.pipeline_path && !domain.modules.digest?.path) throw new Error("流水线遥测缺少对应简报");

      let digestSnapshot: Digest | null = null;
      const loadedModules = new Map<Module, { descriptorPath: string; entry: LoadedEntry; snapshot: SnapshotMap[Module] }>();

      for (const module of modules) {
        const descriptor = domain.modules[module];
        if (!descriptor) throw new Error(domain.domain + " 的 " + module + " 描述符无效");
        if (!descriptor.path) continue;
        const fileEntry = await load(descriptor.path);
        const snapKey = [module, domain.domain, domain.timezone, descriptor.path, descriptor.generated_at].join("|");
        let snapshot = validatedSnapshots.get(snapKey);
        if (!snapshot) {
          snapshot = parseSnapshot(module, fileEntry.value, domain);
          if (
            module === "extensions" &&
            "extensions" in snapshot &&
            fileEntry.value &&
            typeof fileEntry.value === "object" &&
            "extensions" in fileEntry.value &&
            Array.isArray(fileEntry.value.extensions)
          ) {
            const rawExtensions = fileEntry.value.extensions;
            if (snapshot.extensions.some((entry, index) => rawExtensions[index].install !== null && !entry.install)) {
              throw new Error(descriptor.path + " 含未经校验的安装命令");
            }
          }
          validatedSnapshots.set(snapKey, snapshot);
        }
        if (module === "digest" && "digest_id" in snapshot) {
          digestSnapshot = snapshot;
          if (domain.pipeline_path) {
            const path = descriptor.path.replace(/\/digest\.json$/, "/pipeline.json");
            if (domain.pipeline_path !== path) throw new Error("流水线遥测路径与简报不匹配");
            const telemetry = await load(path);
            if (!isDeepStrictEqual(telemetry.value, digestPipeline(snapshot))) {
              throw new Error("流水线遥测与简报统计不一致");
            }
            if (aliases) {
              const alias = prefix + "pipeline.json";
              if (!(await localFile(root, alias)).equals(telemetry.bytes)) {
                throw new Error(alias + " 与流水线快照的字节不一致");
              }
              assets.set(alias, telemetry.bytes);
            }
          }
        }
        paths.add(descriptor.path);
        const outputBytes = compactForStage && compactModules.has(module)
          ? compactBuffer(fileEntry)
          : fileEntry.bytes;
        assets.set(descriptor.path, outputBytes);
        if (aliases) {
          const alias = prefix + module + "/latest.json";
          if (!(await localFile(root, alias)).equals(fileEntry.bytes)) {
            throw new Error(alias + " 与清单引用快照的字节不一致");
          }
          assets.set(alias, outputBytes);
        }
        loadedModules.set(module, { descriptorPath: descriptor.path, entry: fileEntry, snapshot });
      }

      if (compactForStage) {
        const extLoaded = loadedModules.get("extensions");
        if (
          extLoaded &&
          "extensions" in extLoaded.snapshot &&
          extLoaded.entry.value &&
          typeof extLoaded.entry.value === "object"
        ) {
          const briefPath = extLoaded.descriptorPath.replace(/\/extensions\.json$/, "/extensions-brief.json");
          if (briefPath !== extLoaded.descriptorPath && !generatedBriefs.has(briefPath)) {
            const relatedExtIds = new Set<string>();
            if (digestSnapshot) {
              for (const item of digestSnapshot.items) {
                if (item.module === "extensions" && item.related) {
                  relatedExtIds.add(item.related.record_id);
                }
              }
            }
            assets.set(
              briefPath,
              buildExtensionsBrief(
                extLoaded.entry.value as Record<string, unknown>,
                extLoaded.snapshot,
                domain,
                relatedExtIds,
              ),
            );
            generatedBriefs.add(briefPath);
          }
        }
      }
    }
  }

  const manifest = parseManifest((await load("manifest.json")).value);
  await attachSnapshots(manifest, true);

  const dates: Record<string, string[]> = Object.create(null);
  const domains = new Set(manifest.domains.map((entry) => entry.domain));
  for (const domain of await directories(join(root, "archives"))) {
    if (!domainId.safeParse(domain).success || !domains.has(domain)) continue;
    for (const date of await directories(join(root, "archives", domain))) {
      if (!dateKey.safeParse(date).success) continue;
      const path = "archives/" + domain + "/" + date + "/manifest.json";
      const archived = parseManifest((await load(path)).value);
      if (archived.domains.length !== 1 || archived.default_domain !== domain ||
          dateInZone(archived.generated_at, archived.domains[0].timezone) !== date) {
        throw new Error(path + " 与归档领域或日期不匹配");
      }
      await attachSnapshots(archived, false);
      (dates[domain] ??= []).push(date);
    }
  }
  assets.set(archiveIndex, Buffer.from(JSON.stringify({ schema_version: 1, domains: dates }, null, 2) + "\n"));
  return { assets, domainCount: manifest.domains.length, snapshotCount: paths.size };
}

export async function inspectData(root: string) {
  const { assets, domainCount, snapshotCount } = await gather(root, false);
  const index = json(await localFile(root, archiveIndex), archiveIndex);
  if (!isDeepStrictEqual(index, json(assets.get(archiveIndex)!, archiveIndex))) {
    throw new Error("历史索引与发布数据不一致");
  }
  return { domainCount, snapshotCount };
}

function missing(error: unknown) {
  return error !== null && typeof error === "object" && "code" in error && error.code === "ENOENT";
}

export async function stageData(source: string, destination: string) {
  try {
    const manifest = await lstat(join(source, "manifest.json"));
    if (!manifest.isFile() || manifest.isSymbolicLink()) throw new Error("归档清单必须是普通文件");
  } catch (error) {
    if (!missing(error)) throw error;
    return { bootstrap: true, ...await inspectData(destination) };
  }
  const { assets, domainCount, snapshotCount } = await gather(source, true);
  const target = resolve(destination);
  const parent = dirname(target);
  await mkdir(parent, { recursive: true });
  const staging = await mkdtemp(join(parent, ".data-stage-"));
  const contents = join(staging, "published");
  const previous = join(staging, "previous");
  let retained = false;
  let backedUp = false;
  try {
    await Promise.all([...assets].map(async ([path, bytes]) => {
      const file = join(contents, path);
      await mkdir(dirname(file), { recursive: true });
      await writeFile(file, bytes);
    }));
    try {
      await rename(target, previous);
      backedUp = true;
    } catch (error) {
      if (!missing(error)) throw error;
    }
    try { await rename(contents, target); }
    catch (error) {
      if (backedUp) {
        retained = true;
        await rename(previous, target);
        retained = false;
      }
      throw error;
    }
  } finally {
    if (!retained) await rm(staging, { recursive: true, force: true });
  }
  return { bootstrap: false, domainCount, snapshotCount };
}

if (import.meta.main) {
  try {
    if (process.argv[2] === "--stage") {
      const source = process.argv[3];
      if (!source) throw new Error("请提供归档目录");
      const result = await stageData(source, publicData);
      console.log(result.bootstrap
        ? "No manifest.json on data; keeping the validated built-in snapshot."
        : "Staged validated data: " + result.domainCount + " domains, " + result.snapshotCount + " immutable snapshots.");
    } else {
      const { domainCount, snapshotCount } = await inspectData(publicData);
      console.log("Dashboard data valid: " + domainCount + " domains, " + snapshotCount + " immutable snapshots.");
    }
  } catch (error) {
    console.error(error instanceof Error ? error.message : "数据未通过发布校验");
    process.exitCode = 1;
  }
}

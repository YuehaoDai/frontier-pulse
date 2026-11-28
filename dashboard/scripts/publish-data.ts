import { lstat, mkdir, mkdtemp, readFile, readdir, rename, rm, writeFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { isDeepStrictEqual } from "node:util";
import { modules, parseManifest, parseSnapshot } from "../src/data/contract.ts";
import type { Manifest } from "../src/data/contract.ts";
import { digestPipeline } from "../src/data/digest-pipeline.ts";
import { dateInZone, dateKey, domainId } from "../src/data/primitives.ts";
import { publicHttps } from "../src/data/security.ts";

const publicData = fileURLToPath(new URL("../public/data", import.meta.url));
const archiveIndex = "archive-index.json";
type DataFiles = Map<string, Buffer>;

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

async function gather(root: string) {
  const assets: DataFiles = new Map();
  const paths = new Set<string>();
  const load = async (relative: string) => {
    const bytes = assets.get(relative) ?? await localFile(root, relative);
    const value = json(bytes, relative);
    validateLinks(value, relative);
    assets.set(relative, bytes);
    return { bytes, value };
  };

  async function attachSnapshots(manifest: Manifest, aliases: boolean) {
    for (const domain of manifest.domains) {
      const prefix = domain.domain === manifest.default_domain ? "" : "domains/" + domain.domain + "/";
      if (domain.pipeline_path && !domain.modules.digest?.path) throw new Error("流水线遥测缺少对应简报");
      for (const module of modules) {
        const descriptor = domain.modules[module];
        if (!descriptor) throw new Error(domain.domain + " 的 " + module + " 描述符无效");
        if (!descriptor.path) continue;
        const { bytes, value } = await load(descriptor.path);
        const snapshot = parseSnapshot(module, value, domain);
        if (module === "digest" && "digest_id" in snapshot && domain.pipeline_path) {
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
        if (module === "extensions" && "extensions" in snapshot && value && typeof value === "object" &&
            "extensions" in value && Array.isArray(value.extensions)) {
          const rawExtensions = value.extensions;
          if (snapshot.extensions.some((entry, index) => rawExtensions[index].install !== null && !entry.install)) {
            throw new Error(descriptor.path + " 含未经校验的安装命令");
          }
        }
        paths.add(descriptor.path);
        if (aliases) {
          const alias = prefix + module + "/latest.json";
          if (!(await localFile(root, alias)).equals(bytes)) {
            throw new Error(alias + " 与清单引用快照的字节不一致");
          }
          assets.set(alias, bytes);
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
  const { assets, domainCount, snapshotCount } = await gather(root);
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
  const { assets, domainCount, snapshotCount } = await gather(source);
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

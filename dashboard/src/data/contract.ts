import { z } from "zod";
import { count, dateInZone, distinct, domainId, id, issue, positiveInteger, publicLink, text, utcTime } from "./primitives.ts";
import { benchmarksSchema, digestSchema, ecosystemSchema, extensionsSchema } from "./module-schemas.ts";
import type { Benchmarks, Digest, Ecosystem, Extensions } from "./module-schemas.ts";

export type SnapshotMap = { benchmarks: Benchmarks; extensions: Extensions; ecosystem: Ecosystem; digest: Digest };
export type Module = keyof SnapshotMap;
const schemas: { [K in Module]: z.ZodType<SnapshotMap[K]> } = {
  benchmarks: benchmarksSchema, extensions: extensionsSchema, ecosystem: ecosystemSchema, digest: digestSchema,
};
export const modules = Object.keys(schemas) as Module[];

const sourceHealth = z.object({
  source_id: id, label: text, source_url: publicLink, cadence: z.enum(["daily", "weekly"]),
  status: z.enum(["ok", "degraded", "failed", "not_run"]),
  attempted_at: utcTime.nullable(), last_success_at: utcTime.nullable(), next_due_at: utcTime.nullable(),
  issue: issue.nullable(),
}).refine((source) => {
  if (source.status === "not_run") return source.attempted_at === null && source.last_success_at === null;
  return (source.status === "ok" || source.issue !== null) && source.attempted_at !== null;
}, "信源状态与时间或原因不一致");

const descriptorFields = z.object({
  path: z.string().nullable(), snapshot_id: id.nullable(), generated_at: utcTime.nullable(),
  stale_after: utcTime.nullable(), source_ids: z.array(id).refine((items) => new Set(items).size === items.length),
  issue: issue.nullable(),
});
const file = z.discriminatedUnion("status", [
  descriptorFields.extend({ status: z.literal("unavailable"), path: z.null(), snapshot_id: z.null(),
    generated_at: z.null(), stale_after: z.null(), issue }),
  descriptorFields.extend({ status: z.literal("fresh"), path: z.string().min(1), snapshot_id: id,
    generated_at: utcTime, stale_after: utcTime, issue: z.null() }),
  descriptorFields.extend({ status: z.enum(["partial", "stale"]), path: z.string().min(1), snapshot_id: id,
    generated_at: utcTime, stale_after: utcTime, issue }),
]);

const timeZone = text.refine((value) => {
  try { new Intl.DateTimeFormat("zh-CN", { timeZone: value }); return !/^[+-]/.test(value); }
  catch { return false; }
}, "时区无效");

// Optional v1 telemetry. A malformed counter group is ignored independently of the snapshots.
const pipelineTelemetry = z.object({
  observed_at: utcTime,
  observations: z.object({ total: count, deduplicated: count })
    .refine(({ total, deduplicated }) => deduplicated <= total).optional().catch(undefined),
  decisions: z.object({
    rules: count, system_one: count, stage_two: count,
    system_one_status: z.enum(["ready", "fallback", "not_run"]).optional(),
  }).refine(({ rules, system_one, stage_two }) => Number.isSafeInteger(rules + system_one + stage_two))
    .optional().catch(undefined),
  rejections: z.object({ prompt: count, non_https: count, command_injection: count }).optional().catch(undefined),
}).optional().catch(undefined);

const domainEntry = z.object({
  domain: domainId, label: text, timezone: timeZone, taxonomy_version: positiveInteger,
  source_health: z.array(sourceHealth).refine((items) => distinct(items, (item) => item.source_id)),
  modules: z.record(z.string(), z.unknown()),
  pipeline_telemetry: pipelineTelemetry,
  pipeline_path: text.nullish(),
});

const manifestSchema = z.object({
  schema_version: z.literal(1), generated_at: utcTime, default_domain: domainId,
  publication: z.literal("bootstrap").optional(),
  domains: z.array(domainEntry).min(1),
}).refine(({ domains, default_domain }) => distinct(domains, (item) => item.domain) &&
  domains.some((item) => item.domain === default_domain), "默认领域缺失或领域重复");

export type ModuleFile = z.infer<typeof file>;
export type SourceHealth = z.infer<typeof sourceHealth>;
export type DomainEntry = Omit<z.infer<typeof domainEntry>, "modules"> & {
  modules: Record<Module, ModuleFile | null>;
};
export type Manifest = Omit<z.infer<typeof manifestSchema>, "domains"> & { domains: DomainEntry[] };

export class ContractError extends Error {
  readonly kind: "invalid" | "version";
  constructor(message: string, kind: "invalid" | "version" = "invalid") {
    super(message);
    this.kind = kind;
  }
}

function checkVersion(value: unknown, name: string) {
  if (value && typeof value === "object" && "schema_version" in value) {
    const version = value.schema_version;
    if (typeof version === "number" && Number.isSafeInteger(version) && version !== 1) {
      throw new ContractError(name + "数据版本 " + version + " 不受支持（支持版本 1）", "version");
    }
  }
}

function checked<T>(schema: z.ZodType<T>, value: unknown, label: string): T {
  const result = schema.safeParse(value);
  if (!result.success) {
    const first = result.error.issues[0];
    const field = first.path.join(".");
    throw new ContractError(label + "字段无效" + (field ? "（" + field + "）" : ""));
  }
  return result.data;
}

type DomainIdentity = Pick<DomainEntry, "domain" | "timezone">;

export function parseDescriptor(module: Module, value: unknown, domain: DomainIdentity): ModuleFile {
  const descriptor = checked(file, value, "快照描述符");
  if (descriptor.status === "unavailable") return descriptor;
  const date = dateInZone(descriptor.generated_at, domain.timezone);
  const expected = ["snapshots", domain.domain, date, descriptor.snapshot_id, module + ".json"].join("/");
  // Exact contract paths exclude dot segments, encodings, origins, redirects and mutable aliases.
  if (descriptor.path !== expected || Date.parse(descriptor.stale_after) < Date.parse(descriptor.generated_at)) {
    throw new ContractError("快照相对路径或期限无效");
  }
  return descriptor;
}

export function parseManifest(value: unknown): Manifest {
  checkVersion(value, "清单");
  const manifest = checked(manifestSchema, value, "清单");
  return {
    ...manifest,
    domains: manifest.domains.map((entry) => {
      const sources = new Set(entry.source_health.map((source) => source.source_id));
      const entries = modules.map((module) => {
        try {
          const descriptor = parseDescriptor(module, entry.modules[module], entry);
          return [module, descriptor.source_ids.every((source) => sources.has(source)) ? descriptor : null];
        } catch (error) {
          if (!(error instanceof ContractError)) throw error;
          return [module, null];
        }
      });
      const telemetry = entry.pipeline_telemetry;
      return { ...entry, modules: Object.fromEntries(entries) as DomainEntry["modules"],
        pipeline_telemetry: telemetry && Date.parse(telemetry.observed_at) <= Date.parse(manifest.generated_at)
          ? telemetry : undefined };
    }),
  };
}

export function parseSnapshot<K extends Module>(
  module: K, value: unknown, domain: DomainIdentity & { modules: DomainEntry["modules"] },
  descriptor: ModuleFile | null = domain.modules[module],
): SnapshotMap[K] {
  if (!descriptor || descriptor.status === "unavailable") throw new ContractError("缺少有效快照描述符");
  checkVersion(value, "模块");
  const result = checked(schemas[module], value, "快照");
  if (result.domain !== domain.domain || result.snapshot_id !== descriptor.snapshot_id ||
      result.generated_at !== descriptor.generated_at ||
      result.snapshot_date !== dateInZone(result.generated_at, domain.timezone)) {
    throw new ContractError("快照领域、版本标识或生成时点与清单不匹配");
  }
  return result;
}

export function isExpired({ stale_after }: Pick<ModuleFile, "stale_after">, now: number): boolean {
  return stale_after !== null && now >= Date.parse(stale_after);
}

export function archiveDates(value: unknown, domain: string): string[] {
  const result = z.object({ schema_version: z.literal(1), domains: z.record(domainId, z.array(z.iso.date())) })
    .safeParse(value);
  return result.success ? [...new Set(result.data.domains[domain] ?? [])].sort() : [];
}

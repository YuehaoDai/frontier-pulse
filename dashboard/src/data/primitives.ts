import { z } from "zod";
import { publicHttps } from "./security.ts";

export const id = z.string().regex(/^[A-Za-z0-9][A-Za-z0-9_.-]*$/);
export const domainId = z.string().regex(/^[a-z][a-z0-9_]*$/);
export const text = z.string().trim().min(1);
export const number = z.number().finite();
export const positiveInteger = number.int().positive();
export const count = number.int().nonnegative();
export const percent = number.min(0).max(100);
export const utcTime = z.iso.datetime().refine((value) =>
  /T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$/.test(value) && Number.isFinite(Date.parse(value)));
export const dateKey = z.iso.date();

export const publicLink = z.unknown().transform(publicHttps);
export const issue = z.object({
  code: z.enum(["upstream_unavailable", "rate_limited", "parse_error", "incomplete", "no_snapshot", "other"]),
  message: text,
});

const evidenceItem = z.object({
  source_id: id, source_url: publicLink, observed_at: utcTime, published_at: utcTime.nullable(),
  external_id: z.string().nullable(), kind: z.enum(["primary", "discovery"]),
});

export function distinct<T>(items: T[], key: (item: T) => unknown) {
  return new Set(items.map(key)).size === items.length;
}

export const evidence = z.array(evidenceItem).refine((items) => distinct(items,
  (item) => JSON.stringify([item.source_id, item.source_url, item.external_id])), "证据重复");
export const requiredEvidence = evidence.refine((items) => items.length > 0, "缺少证据");
export const primaryEvidence = requiredEvidence.refine((items) => items.some((item) => item.kind === "primary"),
  "缺少一手证据");

export const snapshot = z.object({
  schema_version: z.literal(1), domain: domainId, snapshot_id: id, snapshot_date: dateKey, generated_at: utcTime,
});

export function near(left: number, right: number) {
  return Math.abs(left - right) <= 1e-8;
}

export function dateInZone(value: string | number, timeZone: string) {
  return new Intl.DateTimeFormat("sv-SE", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" })
    .format(new Date(value));
}

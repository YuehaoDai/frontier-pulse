import { dateKey } from "./data/primitives.ts";

export const views = ["briefing", "benchmarks", "extensions", "ecosystem", "pipeline"] as const;
export type View = typeof views[number];

function reportItem(view: View, item: string | null) {
  return view === "briefing" ? item?.trim() || null : null;
}

export function readRoute(url: URL) {
  const view = views.find((name) => name === url.hash.slice(1)) ?? "briefing";
  return {
    domain: url.searchParams.get("domain"), view,
    date: dateKey.safeParse(url.searchParams.get("date")).data ?? null,
    item: reportItem(view, url.searchParams.get("item")),
  };
}

export function writeRoute(url: URL, domain: string | null, view: View, date: string | null = null,
  item: string | null = null, latestDate: string | null = null) {
  if (domain === null) url.searchParams.delete("domain");
  else url.searchParams.set("domain", domain);
  const edition = dateKey.safeParse(date).data;
  if (edition && edition !== latestDate) url.searchParams.set("date", edition);
  else url.searchParams.delete("date");
  const report = reportItem(view, item);
  if (report) url.searchParams.set("item", report);
  else url.searchParams.delete("item");
  url.hash = view;
}

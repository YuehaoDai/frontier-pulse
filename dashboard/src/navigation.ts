export const views = ["briefing", "benchmarks", "extensions", "ecosystem", "pipeline"] as const;
export type View = typeof views[number];

export function readRoute(url: URL): { domain: string | null; view: View } {
  const hash = url.hash.slice(1);
  return { domain: url.searchParams.get("domain"), view: views.find((name) => name === hash) ?? "briefing" };
}

export function writeRoute(url: URL, domain: string | null, view: View) {
  if (domain === null) url.searchParams.delete("domain");
  else url.searchParams.set("domain", domain);
  url.hash = view;
}

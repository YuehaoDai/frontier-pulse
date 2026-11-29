export const generated = "2026-11-28T00:30:00Z";
export const deadline = "2026-11-29T00:30:00Z";
export const day = "2026-11-28";
export const upstream = "https://example.com/releases/v1.2.3";
export const evidence = [{
  source_id: "upstream",
  source_url: upstream,
  observed_at: generated,
  published_at: null,
  external_id: null,
  kind: "primary",
}];
export const modules = ["benchmarks", "extensions", "ecosystem", "digest"] as const;
export const weights = { novelty: 30, utility: 25, authority: 20, value: 10, safety: 15 };

export function fixture(domain = "ai", id = "batch-one", date = day) {
  const day = date;
  const generated = date + "T00:30:00Z";
  const deadline = new Date(Date.parse(generated) + 86_400_000).toISOString().replace(".000Z", "Z");
  const header = { schema_version: 1, domain, snapshot_id: id, snapshot_date: day, generated_at: generated };
  const files = {
    benchmarks: { ...header, cohorts: [], composites: [] },
    extensions: { ...header, extensions: [], ranking_groups: [] },
    ecosystem: { ...header, tools: [], events: [] },
    digest: { ...header, digest_id: "digest-one", scoring_version: "weight-v1", daily_limit: 10,
      weights_pct: weights, items: [], alerts: [] },
  };
  const descriptor = (module: keyof typeof files) => ({
    status: "fresh",
    path: ["snapshots", domain, day, id, module + ".json"].join("/"),
    snapshot_id: id, generated_at: generated, stale_after: deadline, source_ids: ["upstream"], issue: null,
  });
  const entry = {
    domain,
    label: domain.toUpperCase(),
    timezone: "Asia/Shanghai",
    taxonomy_version: 1,
    source_health: [{
      source_id: "upstream", label: "Upstream", source_url: upstream, cadence: "weekly", status: "ok",
      attempted_at: generated as string | null, last_success_at: generated as string | null, next_due_at: null, issue: null,
    }],
    modules: {
      benchmarks: descriptor("benchmarks"), extensions: descriptor("extensions"),
      ecosystem: descriptor("ecosystem"), digest: descriptor("digest"),
    },
  };
  const manifest = { schema_version: 1, generated_at: generated, default_domain: domain, domains: [entry] };
  return { files, entry, manifest };
}

export function extension(status = "reviewed", version = "1.2.3") {
  return {
    id: "sample-cli", name: "Fixture CLI", type: "cli", category_ids: ["data_devops"], publisher: "Publisher",
    version, summary: "Release details", upstream_url: upstream, evidence,
    security: {
      status, summary: "核对工作区范围", reviewed_at: generated, reviewed_version: version,
      permissions: ["读取工作区"], data_access: [], network_targets: [], evidence,
    },
    install: { command: "npm install -g fixture-cli@" + version, version, upstream_url: upstream, verified_at: generated },
  };
}

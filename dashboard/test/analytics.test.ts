import { describe, expect, it } from "vitest";
import { compareHistory, midrankTable, pareto, rankRuns } from "../src/analytics.ts";
import { parseManifest, parseSnapshot } from "../src/data/contract.ts";
import { records } from "./records.ts";

function benchmarks() {
  const { files, manifest } = records();
  return parseSnapshot("benchmarks", files.benchmarks, parseManifest(manifest).domains[0]);
}

describe("benchmark analytics", () => {
  it("keeps a zero-cost front, identifies the knee and excludes a missing cost", () => {
    const result = pareto(benchmarks().cohorts[0]);
    expect(result.points.map((item) => item.subject_id)).not.toContain("pair-e");
    expect([...result.front]).toEqual(["pair-c", "pair-b", "pair-a"]);
    expect(result.lowestCost).toEqual(new Set(["pair-c"]));
    expect(result.knee).toBe("pair-b");
    expect(result.missingCost).toBe(1);
  });

  it("uses lower-is-better metrics while preserving equal undominated coordinates", () => {
    const cohort = structuredClone(benchmarks().cohorts[0]);
    cohort.metric.better = "lower";
    const [first, second, third, fourth] = cohort.runs;
    Object.assign(first, { score: 50, cost: 1 });
    Object.assign(second, { score: 50, cost: 1 });
    Object.assign(third, { score: 60, cost: 1 });
    Object.assign(fourth, { score: 51, cost: 2 });
    expect([...pareto(cohort).front]).toEqual(["pair-a", "pair-b"]);
    expect(pareto(cohort).knee).toBeNull();
  });

  it("preserves upstream rank and marks a score-derived rank separately", () => {
    const cohort = benchmarks().cohorts[0];
    cohort.runs[0].rank = null;
    const rows = rankRuns(cohort);
    expect(rows[0].run.subject_id).toBe("pair-b");
    expect(rows.at(-1)).toMatchObject({ run: { subject_id: "pair-a" }, rank: 1, calculated: true });
  });

  it("uses weighted midranks and only combines members with all components", () => {
    const { cohorts, composites } = benchmarks();
    const table = midrankTable(composites[0], cohorts);
    expect(table.components.map((item) => item.sampleCount)).toEqual([3, 2]);
    expect(table.rows).toMatchObject([
      { id: "b", values: [25, 100], coverage: 2, combined: 62.5 },
      { id: "a", values: [100, 0], coverage: 2, combined: 50 },
      { id: "c", values: [25, null], coverage: 1, combined: null },
    ]);
  });

  it("keeps version changes, unavailable dates and absent runs as gaps", () => {
    const current = benchmarks();
    const cohort = current.cohorts[0];
    const changed = structuredClone(current);
    changed.cohorts[0].protocol.settings_id = "different";
    const noRun = structuredClone(current);
    noRun.cohorts[0].runs.shift();
    const samples = [
      { date: "2026-11-24", snapshot: current },
      { date: "2026-11-25", snapshot: changed },
      { date: "2026-11-26", snapshot: noRun },
      { date: "2026-11-27", snapshot: null },
    ];
    const points = compareHistory(cohort, "pair-a", current, samples);
    expect(points.map((item) => item.score)).toEqual([82, null, null, null, 82]);
  });
});

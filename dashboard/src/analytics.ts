import type { BenchmarkRun, Benchmarks, Cohort, Composite } from "./data/module-schemas.ts";

export function runName(run: BenchmarkRun) {
  return run.display_name ?? [run.model?.name, run.harness?.name].filter(Boolean).join(" × ");
}

export function cohortName(board: Cohort) {
  return board.label ?? [board.benchmark.name, board.benchmark.version, cohortQualifier(board)].filter(Boolean).join(" · ");
}

export function cohortQualifier(board: Cohort) {
  if (board.fixed_model) return "固定 " + board.fixed_model.name;
  if (board.fixed_harness) return "固定 " + board.fixed_harness.name;
  return null;
}

export function representativeBoards(boards: Cohort[]) {
  const byBenchmark = new Map<string, Cohort>();
  for (const board of boards) {
    const id = board.benchmark.id;
    if ((byBenchmark.get(id)?.runs.length ?? -1) < board.runs.length) byBenchmark.set(id, board);
  }
  return [...byBenchmark.values()];
}

function byScore(direction: Cohort["metric"]["better"], left: number, right: number) {
  return direction === "higher" ? right - left : left - right;
}

function scores(board: Cohort) {
  return board.runs.filter((run): run is BenchmarkRun & { score: number } => run.score !== null)
    .sort((a, b) => byScore(board.metric.better, a.score, b.score));
}

export function rankRuns(board: Cohort) {
  const ranks = new Map<string, number>();
  scores(board).forEach((run, index, ordered) => {
    const previous = ordered[index - 1];
    ranks.set(run.subject_id, previous?.score === run.score ? ranks.get(previous.subject_id)! : index + 1);
  });
  return board.runs.map((run) => {
    const rank = run.rank ?? ranks.get(run.subject_id) ?? null;
    return { run, rank, calculated: run.rank === null && rank !== null };
  }).sort((a, b) => {
    const priority = (item: typeof a) => item.run.rank === null ? (item.rank === null ? 2 : 1) : 0;
    return priority(a) - priority(b) || (a.rank ?? 0) - (b.rank ?? 0) ||
      a.run.subject_id.localeCompare(b.run.subject_id);
  });
}

type PlotRun = BenchmarkRun & { cost: number; score: number };

export function pareto(board: Cohort) {
  const points = board.runs.filter((run): run is PlotRun => run.cost !== null && run.score !== null)
    .sort((a, b) => a.cost - b.cost || byScore(board.metric.better, a.score, b.score));
  const front = new Set<string>();
  const frontier: PlotRun[] = [];
  let best: PlotRun | undefined;
  for (const point of points) {
    const improvement = best ? byScore(board.metric.better, point.score, best.score) : -1;
    if (improvement < 0) {
      best = point;
      frontier.push(point);
    }
    if (best?.score === point.score && best.cost === point.cost) front.add(point.subject_id);
  }
  const lowestCost = new Set(points.filter((point) => point.cost === points[0]?.cost).map((point) => point.subject_id));
  const missingCost = board.runs.filter((run) => run.cost === null).length;
  const missingScore = board.runs.filter((run) => run.cost !== null && run.score === null).length;

  const first = frontier[0];
  const last = frontier.at(-1);
  let knee: string | null = null;
  if (first && last && frontier.length >= 3) {
    let distance = 1e-12;
    for (const point of frontier.slice(1, -1)) {
      const x = (point.cost - first.cost) / (last.cost - first.cost);
      const y = (point.score - first.score) / (last.score - first.score);
      const candidate = Math.abs(x - y) / Math.SQRT2;
      if (candidate > distance + 1e-12) {
        knee = point.subject_id;
        distance = candidate;
      }
    }
  }
  return { points, front, frontier, lowestCost, knee, missingCost, missingScore };
}

function percentiles(board: Cohort) {
  const ranked = scores(board);
  const values = new Map<string, number>();
  for (let start = 0; start < ranked.length && ranked.length > 1;) {
    let end = start + 1;
    while (end < ranked.length && ranked[end].score === ranked[start].score) end += 1;
    const midrank = (start + 1 + end) / 2;
    const percentile = 100 * (ranked.length - midrank) / (ranked.length - 1);
    for (const run of ranked.slice(start, end)) values.set(run.subject_id, percentile);
    start = end;
  }
  return { values, sampleCount: ranked.length };
}

export function midrankTable(composite: Composite, boards: Cohort[]) {
  const lookup = new Map(boards.map((board) => [board.id, board]));
  const members = new Map<string, string>();
  const components = composite.components.map(({ cohort_id, weight_pct }) => {
    const board = lookup.get(cohort_id)!;
    for (const run of board.runs) members.set(run.subject_id, runName(run));
    return { board, weight_pct, ...percentiles(board) };
  });
  const rows = [...members].map(([id, name]) => {
    const values = components.map(({ values }) => values.get(id) ?? null);
    const coverage = values.filter((value) => value !== null).length;
    const combined = coverage === components.length
      ? components.reduce((sum, item, index) => sum + values[index]! * item.weight_pct / 100, 0) : null;
    return { id, name, values, coverage, combined };
  }).sort((a, b) => (b.combined ?? -1) - (a.combined ?? -1) || a.id.localeCompare(b.id));
  return { components, rows };
}

export type HistorySample = { date: string; snapshot: Benchmarks | null };

function signature(board: Cohort) {
  const { id, layer, benchmark, task_set, protocol, fixed_model, fixed_harness, metric, cost_basis } = board;
  const { evaluator_version, environment_id, settings_id, budget_id } = protocol;
  return JSON.stringify([id, layer, benchmark.id, benchmark.version, task_set, evaluator_version,
    environment_id, settings_id, budget_id, fixed_model?.id, fixed_model?.version, fixed_harness?.id,
    fixed_harness?.version, metric.id, metric.unit, metric.better, metric.scale_min, metric.scale_max, cost_basis]);
}

export function compareHistory(board: Cohort, subject: string, current: Benchmarks, archives: HistorySample[]) {
  const key = signature(board);
  const dates = new Map(archives.map(({ date, snapshot }) => [date, snapshot]));
  dates.set(current.snapshot_date, current);
  return [...dates].sort(([a], [b]) => a.localeCompare(b)).map(([date, snapshot]) => {
    const same = snapshot?.domain === current.domain ? snapshot.cohorts.find((item) => signature(item) === key) : null;
    const run = same?.runs.find((item) => item.subject_id === subject);
    return { date, score: run?.score ?? null, cost: run?.cost ?? null };
  });
}

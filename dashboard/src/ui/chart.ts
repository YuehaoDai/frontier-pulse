import { rankRuns, runName } from "../analytics.ts";
import type { pareto, compareHistory } from "../analytics.ts";
import type { BenchmarkRun, Cohort } from "../data/module-schemas.ts";
import { action, evidenceLinks, html, svg, dataTable, cell, empty, toggleGroup } from "./dom.ts";
import type { SourceHealth } from "../data/contract.ts";
import { brandFor, brandIcon, brandStyle, runBrand } from "./brands.ts";
import type { Brand } from "./brands.ts";

const displayed = new Intl.NumberFormat("en-US", { maximumFractionDigits: 4 });
const preciseCost = new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 4 });
const shortNumber = new Intl.NumberFormat("en-US", { maximumSignificantDigits: 3, useGrouping: false });
const scoreUnits = { percentage_points: "%", points: " 分", seconds: " 秒" };
const pickRadius = 36;
const curatedLimit = 24;
const curatedHighScores = 18;

type PlotRun = ReturnType<typeof pareto>["points"][number];
type Position = { x: number; y: number };
type Box = Position & { width: number; height: number };
type PlotPoint = Position & { run: PlotRun; brand: Brand; model: string; node: SVGGElement };
type Nameplate = { point: PlotPoint; node: SVGGElement; connector: SVGLineElement; text: SVGTextElement; box: SVGRectElement };
type AxisTick = { node: SVGTextElement; box: Box };
type Inspect = (id: string | null) => void;
type AxisScale = "log" | "linear";

function axisNumber(value: number) {
  if (Math.abs(value) >= 10_000 || (value !== 0 && Math.abs(value) < 0.001)) return value.toExponential(1);
  return shortNumber.format(value);
}

export function formatScore(value: number | null, board: Cohort) {
  if (value === null) return "—";
  return displayed.format(value) + scoreUnits[board.metric.unit];
}

export function formatCost(value: number | null) {
  if (value === null) return "—";
  return "$" + (value > 0 && value < 0.0001 ? value.toExponential(2) : preciseCost.format(value));
}

export function costUnit(board: Cohort) {
  if (!board.cost_basis) return "计价口径未公布";
  return {
    usd_per_task: "USD / 任务", usd_per_trial: "USD / 试验", usd_per_rollout: "USD / rollout",
    usd_per_pass: "USD / 通过任务", usd_per_1m_tokens: "USD / 百万 tokens",
  }[board.cost_basis.unit];
}

function line(x1: number, y1: number, x2: number, y2: number, className: string) {
  return svg("line", { x1, x2, y1, y2, class: className });
}

function label(x: number, y: number, value: string, anchor: "start" | "middle" | "end" = "start",
  className = "axis-label") {
  return svg("text", { x, y, class: className, "text-anchor": anchor }, value);
}

function range(values: number[], min: number | null, max: number | null) {
  let low = min ?? Math.min(...values);
  let high = max ?? Math.max(...values);
  if (low === high) {
    const margin = Math.abs(low) * 0.1 || 1;
    low = low - margin;
    high = high + margin;
  }
  return { low, high };
}

export function scoreRuler(board: Cohort) {
  const values = board.runs.flatMap(({ score }) => score === null ? [] : [score]);
  const low = board.metric.scale_min ?? Math.min(0, ...values);
  const peak = Math.max(low, ...values);
  const step = 10 ** Math.floor(Math.log10(peak - low || 1));
  const high = board.metric.scale_max ?? low + (Math.floor((peak - low) / step) + 1) * step;
  return (score: number | null) => score === null ? 0 :
    Math.min(1, Math.max(0, (score - low) / (high - low || 1)));
}

export function scoreTrack(fraction: number) {
  return html("span", { class: "score-track", "aria-hidden": "true" },
    html("span", { style: "width:" + (fraction * 100).toFixed(2) + "%" }));
}

function byPerformance(board: Cohort, a: number, b: number) {
  return board.metric.better === "higher" ? b - a : a - b;
}

function comparePlotRuns(board: Cohort, a: PlotRun, b: PlotRun) {
  return byPerformance(board, a.score, b.score) || a.cost - b.cost || a.subject_id.localeCompare(b.subject_id);
}

function modelIdentity(run: PlotRun) {
  const entity = run.model ?? run.harness;
  return entity ? JSON.stringify([entity.id, entity.version]) : run.subject_id;
}

function groupBy<T>(values: Iterable<T>, key: (value: T) => string) {
  const groups = new Map<string, T[]>();
  for (const value of values) {
    const id = key(value);
    const group = groups.get(id);
    if (group) group.push(value);
    else groups.set(id, [value]);
  }
  return groups;
}

function reasoningGroups(board: Cohort, points: PlotRun[]) {
  // A change of Harness, version, or evaluation set is a different experiment.
  const groups = groupBy(points.filter((run) => run.model),
    (run) => JSON.stringify([modelIdentity(run), run.harness?.id, run.harness?.version, run.evaluation_set ?? null]));
  return [...groups.values()].flatMap((runs) => {
    const settings = new Set(runs.map((run) => JSON.stringify([run.effort ?? null, run.variant ?? null])));
    if (settings.size < 2) return [];
    const best = runs.reduce((a, b) => comparePlotRuns(board, a, b) <= 0 ? a : b);
    return [{ runs, best }];
  });
}

function costAxis(points: PlotRun[], scale: AxisScale) {
  const max = points.at(-1)?.cost || 1;
  if (scale === "linear") {
    const order = 10 ** Math.floor(Math.log10(max) - Math.log10(5));
    const step = [1, 2, 5, 10].map((factor) => order * factor).find((amount) => amount >= max / 5 && amount > 0);
    const high = step ? step * Math.ceil(max / step) : max;
    if (step && Number.isFinite(high)) {
      const ticks = Array.from({ length: Math.round(high / step) + 1 }, (_, index) => index * step);
      return { position: (cost: number) => cost / high, ticks, floor: null };
    }
    return { position: (cost: number) => cost / max, ticks: [...new Set([0, max / 2, max])], floor: null };
  }

  const peak = Math.log10(max);
  const min = points.find((run) => run.cost > 0)!.cost;
  // Bound the logarithmic range so a near-zero price cannot compress the rest of the board.
  const threshold = Math.max(Math.log10(min), peak - 6);
  const nice: number[] = [];
  for (let exponent = Math.floor(peak) - 7; exponent <= Math.ceil(peak) + 1; exponent += 1) {
    for (const factor of [1, 2, 5]) {
      const amount = Number(factor + "e" + exponent);
      if (amount > 0 && Number.isFinite(amount) && amount !== nice.at(-1)) nice.push(amount);
    }
  }
  const start = Math.max(0, nice.findLastIndex((amount) => Math.log10(amount) <= threshold));
  const end = nice.findIndex((amount) => amount >= max);
  const ticks = nice.slice(start, end < 0 ? undefined : Math.max(start + 1, end + 1));
  if (ticks.length === 1 && nice[start + 1]) ticks.push(nice[start + 1]);
  if (ticks.length === 1 && nice[start - 1]) ticks.unshift(nice[start - 1]);
  if (ticks.at(-1)! < max) ticks.push(max);
  const lower = ticks[0];
  const base = Math.log10(lower);
  const span = Math.log10(ticks.at(-1)!) - base || 1;
  return {
    position: (cost: number) => (Math.log10(Math.max(lower, cost)) - base) / span,
    ticks,
    floor: points[0]?.cost < lower ? lower : null,
  };
}

function scoreAxis(board: Cohort, points: PlotRun[], divisions: number) {
  const { low, high } = range(points.map(({ score }) => score), null, null);
  const interval = (high - low) / (divisions + 1);
  const order = 10 ** Math.floor(Math.log10(interval));
  const step = [1, 2, 2.5, 5, 10].map((factor) => order * factor).find((size) => size >= interval && size > 0);
  if (!step || !Number.isFinite(step)) return { low, high, ticks: [low, high] };
  const first = Math.floor(low / step);
  const last = Math.ceil(high / step);
  const min = Math.max(board.metric.scale_min ?? low - step, first * step);
  const max = Math.min(board.metric.scale_max ?? high + step, last * step);
  const ticks = Array.from({ length: last - first + 1 }, (_, index) => (first + index) * step)
    .filter((value) => value >= min && value <= max);
  return { low: min, high: max === min ? high : max, ticks };
}

function overlaps(a: Box, b: Box, gap = 0) {
  return a.x < b.x + b.width + gap && a.x + a.width + gap > b.x &&
    a.y < b.y + b.height + gap && a.y + a.height + gap > b.y;
}

function nameplatePosition(point: Position, width: number, height: number, area: Box, occupied: Box[]) {
  const fits = (box: Box) => box.x >= area.x && box.y >= area.y &&
    box.x + width <= area.x + area.width && box.y + height <= area.y + area.height &&
    occupied.every((other) => !overlaps(box, other, 2));
  const { x, y } = point;
  for (const gap of [9, 14, 21, 30, 43, 60]) {
    const candidates = [
      [x + gap, y - height / 2], [x - width / 2, y - height - gap],
      [x - width - gap, y - height / 2], [x - width / 2, y + gap],
      [x + gap, y - height], [x - width - gap, y - height], [x + gap, y], [x - width - gap, y],
    ];
    for (const [x, y] of candidates) {
      const candidate = { x, y, width, height };
      if (fits(candidate)) return candidate;
    }
  }
  let closest: Box | undefined;
  let distance = Infinity;
  for (let y = area.y; y <= area.y + area.height - height; y += 10) {
    for (let x = area.x; x <= area.x + area.width - width; x += 12) {
      const delta = Math.hypot(x + width / 2 - point.x, y + height / 2 - point.y);
      const candidate = { x, y, width, height };
      if (delta < distance && fits(candidate)) { closest = candidate; distance = delta; }
    }
  }
  return closest;
}

function pointPath(runs: PlotRun[], position: (run: PlotRun) => Position) {
  return runs.map((run, index) => {
    const { x, y } = position(run);
    return (index ? "L" : "M") + x + " " + y;
  }).join("");
}

function coordinates(node: Element, values: Record<string, number>) {
  for (const [attribute, value] of Object.entries(values)) node.setAttribute(attribute, String(value));
}

function pointTransform(node: SVGGElement, x: number, y: number) {
  node.setAttribute("transform", "translate(" + x + " " + y + ")");
}

function scoreIsDominated(board: Cohort, base: PlotRun, other: PlotRun) {
  const score = byPerformance(board, base.score, other.score);
  return other.cost >= base.cost && score <= 0 && (score < 0 || other.cost > base.cost);
}

function pointName(run: BenchmarkRun) {
  return run.model?.name ?? run.harness?.name ?? runName(run);
}

export type ParetoPlotPrefs = {
  scale?: AxisScale | null;
  scope?: "curated" | "all" | null;
  effort?: "best" | "levels" | null;
  onChange?: (prefs: { scale: AxisScale; scope: "curated" | "all"; effort: "best" | "levels" }) => void;
};

export function paretoPlot(board: Cohort, data: ReturnType<typeof pareto>, sources: SourceHealth[],
  selected: string | null, choose: (id: string) => void, inspect: Inspect = () => {},
  prefs: ParetoPlotPrefs = {}) {
  const { points, front, frontier, missingCost, missingScore } = data;
  const hasLog = points.some(({ cost }) => cost > 0);
  const groups = reasoningGroups(board, points);
  const alternative = new Set(groups.flatMap(({ runs, best }) =>
    runs.filter((run) => run !== best && !front.has(run.subject_id))));
  const ranks = new Map(rankRuns(board).map((row) => [row.run.subject_id, row]));
  const brands = new Map(points.map((run) => [run, runBrand(run)]));
  const highScores = [...points].sort((a, b) => comparePlotRuns(board, a, b));
  const defaultScale: AxisScale = hasLog ? "log" : "linear";
  let scale: AxisScale = prefs.scale && (prefs.scale === "linear" || hasLog) ? prefs.scale : defaultScale;
  const defaultScope: "curated" | "all" = board.runs.length > curatedLimit ? "curated" : "all";
  let scope: "curated" | "all" = prefs.scope ?? defaultScope;
  let effort: "best" | "levels" = prefs.effort ?? "best";
  const emitPrefs = () => prefs.onChange?.({ scale, scope, effort });
  let brand: string | null = null;
  let current = selected;
  let locked: string | null = null;
  let hovered: PlotPoint | undefined;
  let focused: PlotPoint | undefined;
  let active: PlotPoint | undefined;
  let measured = "";
  const plotted = new Map<string, PlotPoint>();
  let traces: { runs: PlotRun[]; node: SVGPathElement }[] = [];
  let plates: Nameplate[] = [];
  let xTicks: AxisTick[] = [];
  let yTicks: AxisTick[] = [];
  let frame = { left: 0, right: 0, top: 0, bottom: 0, width: 0, height: 0 };

  const axes = svg("g", { "aria-hidden": "true" });
  const zone = svg("rect", { class: "kill-zone", hidden: true, "aria-hidden": "true" });
  const reveal = svg("path", { pathLength: 1, class: "frontier-reveal" });
  const mask = svg("mask", { id: "pareto-front-reveal", maskUnits: "userSpaceOnUse", x: 0, y: 0 }, reveal);
  const frontierLine = svg("path", { class: "frontier-line plot-geometry", mask: "url(#pareto-front-reveal)",
    "data-frontier-line": true });
  const lines = svg("g", { "aria-hidden": "true" });
  const marks = svg("g");
  const labels = svg("g", { "aria-hidden": "true" });
  const connectors = svg("g", { "aria-hidden": "true" });
  const crossX = line(0, 0, 0, 0, "crosshair-rule");
  const crossY = line(0, 0, 0, 0, "crosshair-rule");
  function readout() {
    const rect = svg("rect", { rx: 4, class: "readout-box" });
    const text = label(0, 0, "", "middle", "axis-readout");
    return { group: svg("g", {}, rect, text), rect, text };
  }
  const costBadge = readout();
  const scoreBadge = readout();
  const crosshair = svg("g", { class: "plot-crosshair", hidden: true, "aria-hidden": "true" },
    crossX, crossY, costBadge.group, scoreBadge.group);
  const svgChart = svg("svg", {
    id: "pareto-chart", role: "group", "aria-label": "能力成本散点图，按 Enter 锁定比较基准，按 Esc 解除",
  }, svg("defs", {}, mask), axes, zone, lines, marks, connectors, labels, crosshair);
  const tooltip = html("div", { class: "chart-tooltip", "aria-hidden": "true", hidden: true });
  const wrap = html("div", { class: "plot-wrap" }, svgChart, tooltip);
  const count = html("span", { class: "mono plot-count" });
  const floorNote = html("span", { class: "log-floor-note", hidden: true });
  const status = html("span", { role: "status" }, "点击散点，锁定比较基准");
  const clear = action("解除锁定", () => setLocked(null), { class: "plot-unlock", hidden: true,
    title: "点击图中空白、再次点击基准或按 Esc" });
  const statusBar = html("div", { class: "plot-status" }, status, clear);

  const scopeControl = toggleGroup("显示范围", "plot-scope", { curated: "精选前沿", all: "全部 " + points.length + " 条" },
    scope, (value) => {
      const next = value === "all" ? "all" : "curated";
      if (scope === next && (next !== "all" || effort === "levels" || !groups.length)) return;
      scope = next;
      if (scope === "all" && groups.length) {
        effort = "levels";
        effortControl.select(effort);
      }
      emitPrefs();
      rebuild();
    });
  const effortControl = toggleGroup("推理档位", "plot-effort", { best: "各模型最佳", levels: "全部档位轨迹" },
    effort, (value) => {
      const next = value === "levels" ? "levels" : "best";
      if (effort === next) return;
      effort = next;
      emitPrefs();
      rebuild(effort === "levels");
    });
  const scaleControl = toggleGroup("费用横轴", "cost-scale", { log: "对数", linear: "线性" }, scale, (value) => {
    const next = value === "log" ? "log" : "linear";
    if (scale === next) return;
    scale = next;
    emitPrefs();
    layout(true);
  });
  const toolbar = html("div", { class: "plot-controls" },
    board.runs.length > curatedLimit ? scopeControl.group : null, groups.length ? effortControl.group : null);
  toolbar.hidden = !toolbar.childElementCount;
  const legend = html("div", { class: "plot-key" },
    html("span", {}, html("i", { class: "key-frontier", "aria-hidden": "true" }), "完整榜单前沿"),
    html("span", {}, html("i", { class: "key-shape " + board.layer, "aria-hidden": "true" }),
      { model: "模型", model_harness: "模型 × Harness", harness: "Harness" }[board.layer]),
    floorNote,
    (missingCost || missingScore) ? html("span", { class: "mono" }, [
      missingCost ? missingCost + " 条缺成本" : null, missingScore ? missingScore + " 条缺得分" : null,
    ].filter(Boolean).join("、") + "，未绘入散点") : null);
  const source = points[0]?.evidence.filter((item) => item.kind === "primary").slice(0, 1) ?? [];
  if (source.length) legend.append(...evidenceLinks(source, sources, true).filter((node): node is HTMLAnchorElement => !!node));
  const figure = html("figure", { class: "plot-panel", "aria-labelledby": "plot-title" },
    html("figcaption", { class: "plot-head" }, html("h3", { id: "plot-title" }, "帕累托前沿"),
      html("div", { class: "plot-meta" }, count, hasLog ? scaleControl.group : null)),
    toolbar, points.length ? wrap : empty(), legend, points.length ? statusBar : null);

  function visibleRuns() {
    const pinnedIds = new Set([current, locked].filter((id): id is string => Boolean(id)));
    const candidates = highScores.filter((run) => (!brand || brands.get(run)!.id === brand) &&
      (effort === "levels" || !alternative.has(run) || pinnedIds.has(run.subject_id)));
    if (scope === "all") return candidates;

    const retained = new Set(candidates.slice(0, curatedHighScores));
    const providers = new Set<string>();
    for (const run of candidates) {
      const id = brands.get(run)!.id;
      if (pinnedIds.has(run.subject_id) || front.has(run.subject_id) ||
          (!id.startsWith("unlisted-") && !providers.has(id))) {
        retained.add(run);
      }
      providers.add(id);
    }
    if (effort === "levels") {
      for (const { runs } of groups) {
        if (runs.some((run) => retained.has(run))) runs.forEach((run) => retained.add(run));
      }
    }
    return candidates.filter((run) => retained.has(run));
  }

  function makePoint(run: PlotRun): PlotPoint {
    const id = run.subject_id;
    const provider = brands.get(run)!;
    const ahead = front.has(id);
    const rank = ranks.get(id)?.rank;
    const detail = [runName(run), run.effort, run.variant, formatScore(run.score, board), formatCost(run.cost),
      costUnit(board), rank ? "第 " + rank + " 名" : null, ahead ? "前沿" : null].filter(Boolean).join(" · ");
    const mark = board.layer === "model_harness" ? svg("path", { d: "M0 -6 6 0 0 6 -6 0Z" }) :
      board.layer === "harness" ? svg("rect", { x: -4.5, y: -4.5, width: 9, height: 9 }) : svg("circle", { r: 5 });
    mark.setAttribute("class", "point-mark");
    const node = svg("g", { class: "plot-point plot-geometry" + (ahead ? " on-front" : ""), role: "button",
      tabindex: 0, "aria-label": detail, "aria-pressed": String(current === id), "data-run-point": id,
      "data-brand": provider.id, style: brandStyle(provider) },
    svg("circle", { class: "point-ring", r: 10 }), svg("circle", { class: "point-hit", r: 11 }), mark);
    const point = { run, node, brand: provider, model: modelIdentity(run), x: 0, y: 0 };
    node.addEventListener("focus", () => { focused = point; paintSpotlight(); });
    node.addEventListener("blur", () => { focused = undefined; paintSpotlight(); });
    node.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      setLocked(locked === id ? null : id);
    });
    return point;
  }

  function rebuild(enter = false) {
    const runs = visibleRuns();
    const previousFocus = focused?.run.subject_id;
    clearSpotlight();
    plotted.clear();
    // Put frontier marks on top of the points behind them.
    const ordered = [...runs].sort((a, b) => Number(front.has(a.subject_id)) - Number(front.has(b.subject_id)));
    const newMarks = ordered.map((run) => {
      const point = makePoint(run);
      plotted.set(run.subject_id, point);
      return point.node;
    });
    marks.replaceChildren(...newMarks);
    const visibleGroups = effort === "levels" ? groups.flatMap(({ runs, best }) => {
      const visible = runs.filter((run) => plotted.has(run.subject_id));
      return visible.length > 1 ? [{ runs: visible, best }] : [];
    }) : [];
    traces = visibleGroups.map(({ runs }) => {
      const provider = brands.get(runs[0])!;
      return { runs, node: svg("path", { class: "model-trace plot-geometry", pathLength: 1,
        "data-brand": provider.id, style: brandStyle(provider), "data-model-trace": runs[0].model!.id }) };
    });
    reveal.classList.toggle("trace-enter", enter);
    if (enter) traces.forEach(({ node }) => node.classList.add("trace-enter"));
    lines.replaceChildren(frontierLine, ...traces.map(({ node }) => node));

    const tagged = new Set(runs.filter((run) => front.has(run.subject_id)));
    for (const { best } of visibleGroups) if (plotted.has(best.subject_id)) tagged.add(best);
    const duplicates = groupBy(tagged, pointName);
    plates = [...tagged].map((run) => {
      const point = plotted.get(run.subject_id)!;
      const duplicate = duplicates.get(pointName(run))!;
      const harness = run.harness?.name;
      let name = pointName(run);
      if (harness && run.model && (board.benchmark.id === "terminal_bench" ||
        duplicate.some((other) => other.harness?.id !== run.harness?.id))) name += " · " + harness;
      if (duplicate.some((other) => other !== run && other.harness?.id === run.harness?.id)) {
        const setting = run.effort ?? run.variant;
        if (setting) name += " (" + setting + ")";
      }
      const text = label(8, 14, name, "start", "nameplate-text");
      const box = svg("rect", { rx: 4, height: 20 });
      const node = svg("g", { class: "plot-nameplate plot-geometry", "data-plate-for": run.subject_id,
        "data-caption": name, "data-brand": point.brand.id, style: brandStyle(point.brand) }, box, text);
      const connector = line(0, 0, 0, 0, "nameplate-leader");
      connector.setAttribute("style", brandStyle(point.brand));
      connector.setAttribute("data-brand", point.brand.id);
      return { point, node, connector, text, box };
    });
    labels.replaceChildren(...plates.map(({ node }) => node));
    connectors.replaceChildren(...plates.map(({ connector }) => connector));
    if (locked && !plotted.has(locked)) locked = null;
    count.textContent = "显示 " + runs.length + " / " + points.length + " 条";
    layout();
    if (previousFocus) plotted.get(previousFocus)?.node.focus({ preventScroll: true });
  }

  function textWidth(node: SVGTextElement) {
    return node.getComputedTextLength?.() || [...(node.textContent ?? "")].reduce((width, character) =>
      width + (character.codePointAt(0)! > 255 ? 12 : 7), 0);
  }

  function layout(animate = false) {
    if (!points.length) return;
    const bounds = svgChart.getBoundingClientRect();
    const width = Math.max(235, Math.round(bounds.width || 720));
    const height = Math.round(bounds.height || 420);
    measured = width + "x" + height;
    svgChart.dataset.scale = scale;
    svgChart.toggleAttribute("data-moving", animate);
    svgChart.setAttribute("viewBox", "0 0 " + width + " " + height);
    const ruler = costAxis(points, scale);
    const left = width < 430 ? 60 : 69;
    const top = 32;
    const right = width - 33;
    const bottom = height - 48;
    frame = { left, top, right, bottom, width, height };
    const { low, high, ticks: scoreTicks } = scoreAxis(board, points, height < 350 ? 4 : 5);
    const x = (cost: number) => left + ruler.position(cost) * (right - left);
    const y = (score: number) => bottom - (score - low) / (high - low) * (bottom - top);
    const position = (run: PlotRun) => ({ x: x(run.cost), y: y(run.score) });

    axes.replaceChildren(svg("path", { class: "axis-baseline", fill: "none",
      d: "M" + left + " " + top + "V" + bottom + "H" + right }),
      label(5, 15, board.metric.label + (board.metric.better === "lower" ? " ↓ 越低越好" : " ↑ 越高越好")),
      label(width - 5, height - 5, costUnit(board), "end"));
    yTicks = [];
    for (const score of scoreTicks) {
      const tickY = y(score);
      const node = label(left - 9, tickY + 4, axisNumber(score), "end");
      axes.append(line(left, tickY, right, tickY, "axis-grid"), node);
      const width = textWidth(node);
      yTicks.push({ node, box: { x: left - 9 - width, y: tickY - 7, width, height: 14 } });
    }

    xTicks = [];
    const ticks = ruler.ticks.map((cost, index) => {
      const text = (index === 0 && ruler.floor !== null ? "≤" : "") + "$" + axisNumber(cost);
      const node = label(x(cost), bottom + 25, text, "middle");
      node.dataset.xTick = String(cost);
      axes.append(node);
      const size = textWidth(node);
      const center = Math.max(size / 2 + 3, Math.min(width - size / 2 - 3, x(cost)));
      node.setAttribute("x", String(center));
      return { node, cost, box: { x: center - size / 2, y: bottom + 13, width: size, height: 15 } };
    });
    const last = ticks.at(-1);
    for (const [index, tick] of ticks.entries()) {
      if (index !== 0 && tick !== last && (overlaps(tick.box, last!.box, 9) ||
        overlaps(tick.box, xTicks.at(-1)!.box, 9))) {
        tick.node.remove();
        continue;
      }
      axes.insertBefore(line(x(tick.cost), top, x(tick.cost), bottom, "axis-grid"), tick.node);
      xTicks.push(tick);
    }
    floorNote.hidden = ruler.floor === null;
    floorNote.textContent = ruler.floor === null ? "" : "$0 与低于下界的费用绘于 ≤$" + axisNumber(ruler.floor);

    coordinates(mask, { width, height });
    const path = pointPath(frontier, position);
    frontierLine.toggleAttribute("hidden", frontier.length < 2 || brand !== null);
    frontierLine.setAttribute("d", path);
    reveal.setAttribute("d", path);
    for (const trace of traces) trace.node.setAttribute("d", pointPath(trace.runs, position));
    for (const point of plotted.values()) {
      Object.assign(point, position(point.run));
      pointTransform(point.node, point.x, point.y);
    }
    placeNameplates();
    paintLock();
    paintSpotlight(true);
  }

  function placeNameplates() {
    const { left, right, top, bottom, width } = frame;
    const occupied = [...plotted.values()].map(({ x, y }) => ({ x: x - 6, y: y - 6, width: 12, height: 12 }));
    const area = { x: left + 2, y: top - 9, width: width - left - 8, height: bottom - top + 6 };
    const maxText = Math.min(238, Math.max(95, (right - left) * .72)) - 16;
    for (const { point, node, box, text, connector } of plates) {
      node.removeAttribute("hidden");
      text.textContent = node.dataset.caption!;
      const letters = [...text.textContent];
      while (textWidth(text) > maxText && letters.length > 1) {
        letters.pop();
        text.textContent = letters.join("").trimEnd() + "…";
      }
      const position = nameplatePosition(point, Math.ceil(textWidth(text)) + 16, 20, area, occupied);
      node.toggleAttribute("hidden", !position);
      connector.toggleAttribute("hidden", !position);
      if (!position) continue;
      occupied.push(position);
      pointTransform(node, position.x, position.y);
      coordinates(box, { width: position.width });
      const x2 = Math.max(position.x, Math.min(point.x, position.x + position.width));
      const y2 = Math.max(position.y, Math.min(point.y, position.y + position.height));
      coordinates(connector, { x1: point.x, y1: point.y, x2, y2 });
    }
  }

  function paintLock() {
    const base = locked ? plotted.get(locked) : undefined;
    const higher = board.metric.better === "higher";
    let dominated = 0;
    for (const point of plotted.values()) {
      const grey = !!base && scoreIsDominated(board, base.run, point.run);
      point.node.toggleAttribute("data-dominated", grey);
      point.node.toggleAttribute("data-locked", point === base);
      if (grey) dominated += 1;
    }
    for (const { node, connector, point } of plates) {
      const grey = point.node.hasAttribute("data-dominated");
      node.toggleAttribute("data-zone-label", grey);
      connector.toggleAttribute("data-zone-label", grey);
    }
    zone.toggleAttribute("hidden", !base);
    clear.hidden = !base;
    statusBar.toggleAttribute("data-locked", !!base);
    const message = base ? "基准 · " + pointName(base.run) + " · 已标灰 " + dominated + " 条费用不低、表现不优的运行" :
      "点击散点，锁定比较基准";
    if (status.textContent !== message) status.textContent = message;
    if (base) coordinates(zone, { x: base.x, y: higher ? base.y : frame.top,
      width: Math.max(0, frame.right - base.x), height: higher ? frame.bottom - base.y : base.y - frame.top });
  }

  function setLocked(id: string | null) {
    locked = id;
    if (id) choose(id);
    paintLock();
  }

  function setBadge(badge: ReturnType<typeof readout>, value: string, x: number, y: number, width: number) {
    badge.text.textContent = value;
    const box = { x, y, width, height: 20 };
    coordinates(badge.rect, box);
    coordinates(badge.text, { x: x + width / 2, y: y + 14 });
    return box;
  }

  function showSpotlight(point: PlotPoint) {
    const { left, bottom, width, height } = frame;
    const { run, brand, x, y } = point;
    crosshair.removeAttribute("hidden");
    crosshair.setAttribute("style", brandStyle(brand));
    crosshair.setAttribute("data-brand", brand.id);
    coordinates(crossX, { x1: x, y1: y, x2: x, y2: bottom + 6 });
    coordinates(crossY, { x1: left, y1: y, x2: x, y2: y });
    const price = formatCost(run.cost);
    costBadge.text.textContent = price;
    const costWidth = textWidth(costBadge.text) + 13;
    const costBox = setBadge(costBadge, price, Math.max(4, Math.min(width - costWidth - 4, x - costWidth / 2)),
      bottom + 11, costWidth);
    const score = displayed.format(run.score);
    scoreBadge.text.textContent = score;
    const scoreWidth = textWidth(scoreBadge.text) + 13;
    const scoreBox = setBadge(scoreBadge, score, Math.max(2, left - scoreWidth - 5), y - 10, scoreWidth);
    for (const tick of xTicks) tick.node.toggleAttribute("data-covered", overlaps(costBox, tick.box, 3));
    for (const tick of yTicks) tick.node.toggleAttribute("data-covered", overlaps(scoreBox, tick.box, 3));

    const ranked = ranks.get(run.subject_id);
    const settings = [run.effort, run.variant].filter(Boolean).join(" · ");
    const metric = (label: string, value: string) => html("div", {}, html("dt", {}, label), html("dd", { class: "mono" }, value));
    const tooltipContent = [
      html("div", { class: "tooltip-model" }, brandIcon(brand), html("strong", {}, pointName(run))),
      run.model && run.harness ? html("div", { class: "tooltip-harness" }, brandIcon(brandFor(run.harness.name)), run.harness.name) : null,
      settings ? html("div", { class: "tooltip-setting" }, "推理档位 · " + settings) : null,
      html("dl", { class: "tooltip-numbers" }, metric(board.metric.label, String(run.score) + scoreUnits[board.metric.unit]),
        metric(costUnit(board), "$" + String(run.cost)),
        metric(ranked?.calculated ? "组内名次" : "名次", ranked?.rank ? "#" + ranked.rank : "—")),
    ];
    tooltip.replaceChildren(...tooltipContent.filter((node) => node !== null));
    tooltip.hidden = false;
    const w = tooltip.offsetWidth;
    const h = tooltip.offsetHeight;
    const tipX = x + w + 15 <= width - 5 ? x + 13 : x - w - 13;
    const tipY = y - h - 10 >= 5 ? y - h - 10 : y + 12;
    tooltip.style.left = Math.max(5, Math.min(width - w - 5, tipX)) + "px";
    tooltip.style.top = Math.max(5, Math.min(height - h - 5, tipY)) + "px";
  }

  function paintSpotlight(refresh = false) {
    const point = hovered ?? focused;
    if (!refresh && active === point) return;
    active = point;
    svgChart.toggleAttribute("data-pointer-near", !!hovered);
    frontierLine.toggleAttribute("data-dimmed", !!point);
    const dim = (entry: PlotPoint) => !!point && entry.model !== point.model;
    for (const entry of plotted.values()) {
      entry.node.toggleAttribute("data-hovered", entry === point);
      entry.node.toggleAttribute("data-dimmed", dim(entry));
    }
    for (const trace of traces) trace.node.toggleAttribute("data-dimmed", dim(plotted.get(trace.runs[0].subject_id)!));
    for (const plate of plates) {
      plate.node.toggleAttribute("data-dimmed", dim(plate.point));
      plate.connector.toggleAttribute("data-dimmed", dim(plate.point));
    }
    if (point) showSpotlight(point);
    else {
      crosshair.setAttribute("hidden", "");
      tooltip.hidden = true;
      for (const { node } of [...xTicks, ...yTicks]) node.removeAttribute("data-covered");
    }
    inspect(point?.run.subject_id ?? null);
  }

  function clearSpotlight() {
    focused = hovered = undefined;
    paintSpotlight();
  }

  function nearestPoint(event: MouseEvent) {
    const matrix = svgChart.getScreenCTM?.();
    if (!matrix) return undefined;
    let nearest: PlotPoint | undefined;
    let best = pickRadius ** 2;
    const moving = svgChart.hasAttribute("data-moving") &&
      marks.getAnimations?.({ subtree: true }).some(({ playState }) => playState === "running");
    for (const point of plotted.values()) {
      const actual = moving ? point.node.getScreenCTM?.() : null;
      const x = actual?.e ?? matrix.a * point.x + matrix.c * point.y + matrix.e;
      const y = actual?.f ?? matrix.b * point.x + matrix.d * point.y + matrix.f;
      const distance = (x - event.clientX) ** 2 + (y - event.clientY) ** 2;
      if (distance < best || (distance === best && (!nearest || point.run.subject_id < nearest.run.subject_id))) {
        nearest = point;
        best = distance;
      }
    }
    return nearest;
  }

  svgChart.addEventListener("pointermove", (event) => {
    if (event.pointerType === "touch") return;
    hovered = nearestPoint(event);
    paintSpotlight();
  });
  svgChart.addEventListener("pointerleave", () => { hovered = undefined; paintSpotlight(); });
  svgChart.addEventListener("mousedown", (event) => {
    if (event.target instanceof Element && event.target.closest("[data-run-point]")) event.preventDefault();
  });
  svgChart.addEventListener("click", (event) => {
    const id = event.detail === 0 && event.target instanceof Element
      ? event.target.closest("[data-run-point]")?.getAttribute("data-run-point") : null;
    const point = id ? plotted.get(id) : nearestPoint(event);
    setLocked(point && point.run.subject_id !== locked ? point.run.subject_id : null);
    if (!point) clearSpotlight();
  });

  function select(id: string | null) {
    current = id;
    if (locked !== id) locked = null;
    if (measured && id && !plotted.has(id) && points.some((run) => run.subject_id === id &&
        (!brand || brands.get(run)!.id === brand))) {
      rebuild();
    }
    for (const [key, { node }] of plotted) node.setAttribute("aria-pressed", String(key === id));
    paintLock();
  }

  function filter(id: string | null) {
    if (id === brand) return;
    brand = id;
    if (measured) rebuild();
  }

  function mount() {
    rebuild(true);
    const dismiss = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      if (locked) setLocked(null);
      clearSpotlight();
    };
    document.addEventListener("keydown", dismiss);
    const observer = typeof ResizeObserver === "undefined" || !points.length ? null : new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      if (width && height && measured !== Math.round(width) + "x" + Math.round(height)) layout();
    });
    observer?.observe(svgChart);
    return () => {
      observer?.disconnect();
      document.removeEventListener("keydown", dismiss);
      clearSpotlight();
    };
  }

  return { figure, select, filter, mount };
}

export function scoreBars(board: Cohort, selected: string | null, choose: Inspect, inspect: Inspect) {
  const ranked = rankRuns(board);
  const hasCosts = board.runs.some(({ cost }) => cost !== null);
  const limit = hasCosts ? 15 : 12;
  const lower = board.metric.better === "lower";
  const rows = html("ol", { class: "bar-ranking" });
  const legend = html("div", { class: "plot-key" });
  const noScores = empty("当前筛选暂无可绘制的运行");
  const count = html("span", { class: "mono plot-count" });
  const sortLabels = { score: "按得分", cost: "按成本", value: "性价比" };
  let sort: keyof typeof sortLabels = "score";
  let scope = "top";
  let provider: string | null = null;
  let current = selected;
  const sortControl = toggleGroup("柱图排序", "bar-sort", sortLabels, sort, (value) => {
    if (value !== "score" && value !== "cost" && value !== "value") return;
    sort = value;
    draw();
  });
  const scopeControl = toggleGroup("柱图显示范围", "bar-scope", { top: "Top " + limit, all: "全部运行" }, scope, (value) => {
    scope = value;
    draw();
  });
  const figure = html("figure", { class: "plot-panel", "aria-labelledby": "plot-title" },
    html("figcaption", { class: "plot-head" }, html("h3", { id: "plot-title" }, "品牌排行"),
      html("div", { class: "plot-meta" }, count, hasCosts ? sortControl.group : null)),
    html("div", { class: "plot-controls", hidden: ranked.length <= limit }, scopeControl.group),
    legend, rows, noScores);
  const ratio = scoreRuler(board);

  function barValue(run: BenchmarkRun) {
    if (sort === "score") return run.score;
    if (sort === "cost") return run.cost;
    if (run.score === null || run.cost === null) return null;
    if (!lower && run.cost === 0) return null;
    const value = lower ? run.score * run.cost : run.score / run.cost;
    return Number.isFinite(value) ? value : null;
  }

  function draw() {
    const entries = ranked.flatMap(({ run }) => {
      const value = barValue(run);
      return value === null ? [] : [{ run, value, brand: runBrand(run) }];
    });
    const max = Math.max(0, ...entries.map(({ value }) => value));
    const lowerFirst = sort === "cost" || lower;
    const ordered = entries.filter(({ brand }) => provider === null || provider === brand.id)
      .sort((a, b) => (lowerFirst ? a.value - b.value : b.value - a.value));
    let visible = scope === "all" ? ordered : ordered.slice(0, limit);
    if (current && !visible.some(({ run }) => run.subject_id === current)) {
      const extra = ordered.find(({ run }) => run.subject_id === current);
      if (extra) visible = [...visible, extra];
    }
    count.textContent = "显示 " + visible.length + " / " + ordered.length + " 条";
    noScores.hidden = visible.length > 0;
    const unit = sort === "score" ? board.metric.label : sort === "cost" ? costUnit(board) :
      board.metric.label + (lower ? " × 费用" : " / USD");
    legend.textContent = unit + (lowerFirst ? " · 越低越好" : " · 越高越好") +
      (sort === "value" && !lower ? " · 按非零费用计算" : "");
    rows.replaceChildren(...visible.map(({ run, value, brand }, index) => {
      const name = pointName(run);
      const harness = run.model && run.harness ? run.harness : null;
      const settings = [harness?.name, run.effort, run.variant].filter(Boolean).join(" · ");
      const amount = sort === "score" ? formatScore(value, board) : sort === "cost" ? formatCost(value) : axisNumber(value);
      const fraction = sort === "score" ? ratio(value) : Math.max(0, value) / (max || 1);
      const button = action("", () => choose(run.subject_id), { class: "bar-row",
        "data-bar-run": run.subject_id, "aria-pressed": String(run.subject_id === current),
        "aria-label": [name, settings, amount].filter(Boolean).join(" · "), style: brandStyle(brand) });
      button.append(html("span", { class: "mono bar-rank", "aria-hidden": "true" }, index + 1),
        html("span", { class: "bar-brands", "aria-hidden": "true" }, brandIcon(brand),
          harness ? brandIcon(brandFor(harness.name)) : null),
        html("span", { class: "bar-entity" }, html("strong", {}, name),
          settings ? html("span", { class: "bar-setting" }, settings) : null),
        scoreTrack(fraction),
        html("span", { class: "mono bar-value", title: String(value) }, amount));
      button.addEventListener("pointerenter", () => inspect(run.subject_id));
      button.addEventListener("focus", () => inspect(run.subject_id));
      button.addEventListener("pointerleave", () => { if (document.activeElement !== button) inspect(null); });
      button.addEventListener("blur", () => inspect(null));
      return html("li", {}, button);
    }));
  }

  const select = (id: string | null) => {
    current = id;
    if (id && !rows.querySelector(`[data-bar-run="${CSS.escape ? CSS.escape(id) : id}"]`)) {
      draw();
    }
    for (const button of rows.querySelectorAll<HTMLElement>("[data-bar-run]")) {
      button.setAttribute("aria-pressed", String(button.dataset.barRun === id));
    }
  };
  const filter = (id: string | null) => {
    if (provider === id) return;
    provider = id;
    draw();
  };

  draw();
  return { figure, select, filter, mount: () => () => {} };
}


export function historicalChart(board: Cohort, points: ReturnType<typeof compareHistory>) {
  const values = points.flatMap((point) => point.score === null ? [] : [point.score]);
  if (values.length < 2) return empty("暂无同口径历史样本");
  const plot = svg("svg", { class: "history-chart", viewBox: "0 0 450 166", role: "img",
    "aria-label": "同口径得分走势，缺测或口径变更保留间隔" });
  const { low, high } = range(values, null, null);
  const x = (index: number) => 56 + index * 366 / (points.length - 1);
  const y = (score: number) => 123 - (score - low) / (high - low) * 97;
  const middle = (low + high) / 2;
  for (const score of [low, middle, high]) {
    plot.append(line(55, y(score), 422, y(score), "axis-grid"), label(47, y(score) + 4, axisNumber(score), "end"));
  }
  const labels = new Set([0, Math.floor((points.length - 1) / 2), points.length - 1]);
  let previous: number | null = null;
  points.forEach((point, index) => {
    if (labels.has(index)) plot.append(label(x(index), 147, point.date.slice(5), "middle"));
    if (point.score !== null) {
      if (previous !== null) plot.append(line(x(index - 1), y(previous), x(index), y(point.score), "frontier-line"));
      plot.append(svg("circle", { cx: x(index), cy: y(point.score), r: 3, class: "history-point" }));
    }
    previous = point.score;
  });
  const rows = points.map(({ date, score, cost }) => html("tr", { role: "row" },
    cell("日期", date), cell("得分", formatScore(score, board), true), cell("成本", formatCost(cost), true)));
  return html("div", { class: "history-data" }, plot, dataTable(["日期", "得分", "成本"], rows, "历史样本", [1, 2]));
}

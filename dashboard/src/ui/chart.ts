import { rankRuns, runName } from "../analytics.ts";
import type { pareto, compareHistory } from "../analytics.ts";
import type { Cohort } from "../data/module-schemas.ts";
import { action, evidenceLinks, html, svg, dataTable, cell, empty } from "./dom.ts";
import type { SourceHealth } from "../data/contract.ts";
import { brandIcon, brandStyle, runBrand } from "./brands.ts";

const displayed = new Intl.NumberFormat("en-US", { maximumFractionDigits: 4 });
const preciseCost = new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 4 });
const shortNumber = new Intl.NumberFormat("en-US", { maximumSignificantDigits: 3, useGrouping: false });
const pickRadius = 14;

type PlotPoint = { id: string; brand: string; x: number; y: number; name: string; value: string; node: SVGGElement };
type Inspect = (id: string | null) => void;

function axisNumber(value: number) {
  if (Math.abs(value) >= 10_000 || (value !== 0 && Math.abs(value) < 0.001)) return value.toExponential(1);
  return shortNumber.format(value);
}

export function formatScore(value: number | null, board: Cohort) {
  if (value === null) return "—";
  const units = { percentage_points: "%", points: " 分", seconds: " 秒" };
  return displayed.format(value) + units[board.metric.unit];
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

export function paretoPlot(board: Cohort, data: ReturnType<typeof pareto>, sources: SourceHealth[],
  selected: string | null, choose: (id: string) => void, inspect: Inspect = () => {}) {
  const { points, front, frontier, lowestCost, knee, missingCost, missingScore } = data;
  const svgChart = svg("svg", { id: "pareto-chart", role: "group", "aria-label": "能力成本散点图，可选择运行查看详情" });
  const tooltip = html("div", { class: "chart-tooltip", "aria-hidden": "true", hidden: true });
  const wrap = html("div", { class: "plot-wrap" }, svgChart, tooltip);
  const legend = html("div", { class: "plot-key" },
    html("span", {}, html("i", { class: "key-frontier", "aria-hidden": "true" }), "完整榜单前沿"),
    html("span", {}, html("i", { class: "key-shape " + board.layer, "aria-hidden": "true" }),
      { model: "模型", model_harness: "模型 × Harness", harness: "Harness" }[board.layer]),
    (missingCost || missingScore) ? html("span", { class: "mono" }, [
      missingCost ? missingCost + " 条缺成本" : null, missingScore ? missingScore + " 条缺得分" : null,
    ].filter(Boolean).join("、") + "，仅列在排名表") : null);
  const figure = html("figure", { class: "plot-panel", "aria-labelledby": "plot-title" },
    html("figcaption", { class: "plot-head" }, html("h3", { id: "plot-title" }, "帕累托前沿"),
      html("span", { class: "mono small muted" }, points.length + " 个散点 · " + front.size + " 个前沿")),
    points.length ? wrap : empty(), legend);
  const source = points[0]?.evidence.filter((item) => item.kind === "primary").slice(0, 1) ?? [];
  if (source.length) legend.append(...evidenceLinks(source, sources, true).filter((node): node is HTMLAnchorElement => !!node));

  let current = selected;
  let brand: string | null = null;
  const plotted = new Map<string, PlotPoint>();
  let hovered: PlotPoint | undefined;
  let focused: string | null = null;
  let previousSize = "";
  let observer: ResizeObserver | undefined;

  const hide = () => { tooltip.hidden = true; };
  const dismiss = (event: KeyboardEvent) => { if (event.key === "Escape" && !tooltip.hidden) hide(); };
  const select = (id: string | null) => {
    current = id;
    for (const [key, { node }] of plotted) node.setAttribute("aria-pressed", String(key === id));
  };
  const updateVisibility = (point: PlotPoint) => {
    const hidden = brand !== null && point.brand !== brand;
    point.node.toggleAttribute("data-brand-hidden", hidden);
    point.node.setAttribute("tabindex", hidden ? "-1" : "0");
    point.node.setAttribute("aria-hidden", String(hidden));
  };

  function filter(id: string | null) {
    brand = id;
    focused = null;
    hover();
    hide();
    for (const point of plotted.values()) updateVisibility(point);
    for (const mark of svgChart.querySelectorAll<SVGElement>("[data-annotation-brand]")) {
      mark.toggleAttribute("data-brand-hidden", id !== null && mark.dataset.annotationBrand !== id);
    }
  }

  function show({ x, y, name, value }: PlotPoint) {
    tooltip.replaceChildren(html("strong", {}, name), html("span", { class: "mono" }, value));
    tooltip.hidden = false;
    const maximum = wrap.clientWidth - tooltip.offsetWidth - 6;
    tooltip.style.left = Math.max(6, Math.min(x + 14, maximum)) + "px";
    const position = y - tooltip.offsetHeight - 5;
    tooltip.style.top = (position > 5 ? position : y + 12) + "px";
  }

  function nearestPoint(event: MouseEvent) {
    const inverse = svgChart.getScreenCTM()?.inverse();
    if (!inverse) return;
    const x = inverse.a * event.clientX + inverse.c * event.clientY + inverse.e;
    const y = inverse.b * event.clientX + inverse.d * event.clientY + inverse.f;
    let nearest: PlotPoint | undefined;
    let best = pickRadius ** 2;
    for (const point of plotted.values()) {
      if (brand && point.brand !== brand) continue;
      const distance = (point.x - x) ** 2 + (point.y - y) ** 2;
      if (distance < best || (distance === best && (!nearest || point.id < nearest.id))) {
        nearest = point;
        best = distance;
      }
    }
    return nearest;
  }

  function hover(point?: PlotPoint) {
    if (hovered === point) return;
    hovered?.node.removeAttribute("data-hovered");
    hovered = point;
    svgChart.toggleAttribute("data-pointer-near", point !== undefined);
    if (point) {
      point.node.setAttribute("data-hovered", "");
      show(point);
      inspect(point.id);
    } else {
      const focus = focused ? plotted.get(focused) : undefined;
      if (focus) show(focus);
      else hide();
      inspect(focus?.id ?? null);
    }
  }

  svgChart.addEventListener("pointermove", (event) => {
    if (event.pointerType !== "touch") hover(nearestPoint(event));
  });
  svgChart.addEventListener("click", (event) => {
    // A click synthesized by assistive technology can identify a button without screen coordinates.
    const id = event.detail === 0 && event.target instanceof Element
      ? event.target.closest("[data-run-point]")?.getAttribute("data-run-point") : null;
    const point = id ? plotted.get(id) : nearestPoint(event);
    if (!point) return;
    choose(point.id);
    point.node.focus({ preventScroll: true });
    show(point);
  });

  function draw() {
    if (!points.length) return;
    const bounds = svgChart.getBoundingClientRect();
    const width = Math.max(235, Math.round(bounds.width || 720));
    const height = Math.round(bounds.height || 313);
    const measured = width + "x" + height;
    if (previousSize === measured) return;
    previousSize = measured;
    const restoreFocus = focused;

    const left = 52;
    const top = 35;
    const right = width - 27;
    const bottom = height - 48;
    const maxCost = points.at(-1)?.cost || 1;
    const { low, high } = range(points.map((point) => point.score), board.metric.scale_min, board.metric.scale_max);
    const x = (cost: number) => left + cost / maxCost * (right - left);
    const y = (score: number) => bottom - (score - low) / (high - low) * (bottom - top);
    const axes = svg("g", { "aria-hidden": "true" }, svg("rect", { width, height, fill: "transparent" }));
    const ticks = width < 420 ? 3 : 4;
    for (let index = 0; index <= ticks; index += 1) {
      const ratio = index / ticks;
      const yTick = bottom - ratio * (bottom - top);
      const cost = ratio * maxCost;
      axes.append(line(left, yTick, right, yTick, "axis-grid"),
        label(left - 9, yTick + 4, axisNumber(low + (high - low) * ratio), "end"),
        line(x(cost), top, x(cost), bottom, "axis-grid"),
        label(x(cost), bottom + 20, axisNumber(cost), "middle"));
    }
    axes.append(svg("path", { class: "axis-baseline", fill: "none",
      d: "M" + left + " " + top + "V" + bottom + "H" + right }),
      label(12, 17, board.metric.label + (board.metric.better === "lower" ? " ↓ 越低越好" : " ↑ 越高越好")),
      label(right, height - 7, costUnit(board), "end"));
    if (frontier.length > 1) axes.append(svg("polyline", { class: "frontier-line",
      points: frontier.map((point) => x(point.cost) + "," + y(point.score)).join(" ") }));
    const marks = svg("g", { "aria-hidden": "true" });
    const min = points[0];
    const bend = points.find((point) => point.subject_id === knee);
    function annotate(point: typeof min, text: string, offset: number) {
      const center = x(point.cost);
      const position = Math.max(10, Math.min(center + 10, width - 75));
      const height = y(point.score) + offset;
      const annotation = label(position, height, text, "start", "plot-annotation");
      annotation.dataset.annotationBrand = runBrand(point).id;
      annotation.toggleAttribute("data-brand-hidden", brand !== null && annotation.dataset.annotationBrand !== brand);
      marks.append(annotation);
    }
    annotate(min, "最低成本", y(min.score) > bottom - 25 ? -14 : 22);
    if (bend) annotate(bend, "甜点", y(bend.score) < top + 17 ? 19 : -12);

    hover();
    plotted.clear();
    const nodes = [...points].sort((a, b) => Number(front.has(a.subject_id)) - Number(front.has(b.subject_id))).map((run) => {
      const id = run.subject_id;
      const ahead = front.has(id);
      const name = runName(run);
      const value = formatScore(run.score, board) + " · " + formatCost(run.cost) + " " + costUnit(board);
      const note = [ahead ? "前沿" : "被支配", lowestCost.has(id) ? "最低成本" : "", knee === id ? "甜点" : ""]
        .filter(Boolean).join(" · ");
      const centerX = x(run.cost);
      const centerY = y(run.score);
      const provider = runBrand(run);
      const group = svg("g", { class: "plot-point" + (ahead ? " on-front" : ""), role: "button", tabindex: 0,
        "aria-label": name + " · " + value + " · " + note, "aria-pressed": String(current === id),
        "data-run-point": id, "data-brand": provider.id, style: brandStyle(provider),
        transform: "translate(" + centerX + " " + centerY + ")" },
        svg("circle", { class: "point-ring", r: 12 }),
        ahead ? svg("circle", { class: "point-front", r: 8.5 }) : svg("circle", { class: "point-hit", r: 12 }),
        board.layer === "model_harness" ? svg("path", { class: "point-mark", d: "M0 -6 6 0 0 6 -6 0Z" }) :
          board.layer === "harness" ? svg("rect", { class: "point-mark", x: -4.5, y: -4.5, width: 9, height: 9 }) :
            svg("circle", { class: "point-mark", r: 4.7 }));
      const point: PlotPoint = { id, brand: provider.id, x: centerX, y: centerY, name, value, node: group };
      updateVisibility(point);
      plotted.set(id, point);
      group.addEventListener("focus", () => { focused = id; show(point); inspect(id); });
      group.addEventListener("blur", () => {
        focused = null;
        if (!hovered) hide();
        inspect(hovered?.id ?? null);
      });
      group.addEventListener("keydown", (event) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        choose(id);
      });
      return group;
    });
    svgChart.setAttribute("viewBox", "0 0 " + width + " " + height);
    svgChart.replaceChildren(axes, ...nodes, marks);
    hide();
    if (restoreFocus) plotted.get(restoreFocus)?.node.focus({ preventScroll: true });
  }

  wrap.addEventListener("pointerleave", () => { hover(); if (!focused) hide(); });
  function mount() {
    draw();
    document.addEventListener("keydown", dismiss);
    if (typeof ResizeObserver !== "undefined" && points.length) {
      observer = new ResizeObserver(draw);
      observer.observe(svgChart);
    }
    return () => {
      observer?.disconnect();
      document.removeEventListener("keydown", dismiss);
    };
  }

  return { figure, select, filter, mount };
}

export function scoreBars(board: Cohort, selected: string | null, choose: Inspect, inspect: Inspect) {
  const scored = rankRuns(board).filter(({ run }) => run.score !== null);
  const rows = html("ol", { class: "bar-ranking" });
  const legend = html("div", { class: "plot-key" }, html("span", {}, board.metric.label),
    html("span", {}, board.metric.better === "lower" ? "越低越好" : "越高越好"), html("span", {}, "来源未提供可绘图的费用"));
  const noScores = empty("当前筛选暂无有效得分");
  const figure = html("figure", { class: "plot-panel", "aria-labelledby": "plot-title" },
    html("figcaption", { class: "plot-head" }, html("h3", { id: "plot-title" }, "得分排名"),
      html("span", { class: "small mono muted", "data-bar-count": true })),
    rows, noScores, legend);
  const count = figure.querySelector("[data-bar-count]")!;
  const ratio = scoreRuler(board);
  let current = selected;
  const select = (id: string | null) => {
    current = id;
    for (const button of rows.querySelectorAll<HTMLElement>("[data-bar-run]")) {
      button.setAttribute("aria-pressed", String(button.dataset.barRun === id));
    }
  };
  const filter = (id: string | null) => {
    const entries = scored.filter(({ run }) => !id || runBrand(run).id === id).slice(0, 12);
    count.textContent = entries.length ? "Top " + entries.length : "";
    noScores.hidden = entries.length > 0;
    rows.replaceChildren(...entries.map(({ run, rank, calculated }) => {
      const name = runName(run);
      const provider = runBrand(run);
      const button = action("", () => choose(run.subject_id), { class: "bar-row",
        "data-bar-run": run.subject_id, "aria-pressed": String(run.subject_id === current),
        style: brandStyle(provider), title: name });
      button.append(html("span", { class: "mono muted" }, rank, calculated ? "*" : null), brandIcon(provider),
        html("span", { class: "bar-name" }, name), scoreTrack(ratio(run.score)),
        html("span", { class: "mono" }, formatScore(run.score, board)));
      button.addEventListener("pointerenter", () => inspect(run.subject_id));
      button.addEventListener("focus", () => inspect(run.subject_id));
      button.addEventListener("pointerleave", () => { if (document.activeElement !== button) inspect(null); });
      button.addEventListener("blur", () => inspect(null));
      return html("li", {}, button);
    }));
  };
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
